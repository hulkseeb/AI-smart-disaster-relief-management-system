"""
Train and evaluate the demand forecaster.

Run from the backend directory:
    python -m app.ml.train

The split is scenario-based: scenario.Split='train' is used for fitting,
scenario.Split='test' is held out for evaluation, and 'demo' is never used.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

from app.db import execute, query


NUMERIC_FEATURES = [
    "Day_Since_Onset",
    "Horizon",
    "Affected_People",
    "Displaced_People",
    "Children_Under5",
    "Elderly_60Plus",
    "Pregnant_Women",
    "Severity_Score",
    "Rainfall_mm",
    "River_Level_m",
    "Road_Access_Score",
    "Zone_Population",
    "Shelter_Capacity",
    "Displaced_Yesterday",
    "River_Change_3d",
    "Feature_Baseline_Qty",
]
CATEGORICAL_FEATURES = ["Disaster_Type", "Resource_ID"]
FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES


TRAINING_SQL = """
SELECT
    zds.Zone_ID,
    zds.Disaster_ID,
    sc.Split,
    d.Disaster_Type,
    zds.Status_Date AS Feature_Date,
    f.Forecast_Date AS Target_Date,
    DATEDIFF(f.Forecast_Date, zds.Status_Date) AS Horizon,
    zds.Day_Since_Onset,
    zds.Affected_People,
    zds.Displaced_People,
    zds.Children_Under5,
    zds.Elderly_60Plus,
    zds.Pregnant_Women,
    zds.Severity_Score,
    zds.Rainfall_mm,
    zds.River_Level_m,
    zds.Road_Access_Score,
    COALESCE(z.Population, 0) AS Zone_Population,
    COALESCE(sh.Shelter_Capacity, 0) AS Shelter_Capacity,
    COALESCE(prev.Displaced_People, zds.Displaced_People) AS Displaced_Yesterday,
    COALESCE(zds.River_Level_m - old.River_Level_m, 0) AS River_Change_3d,
    f.Resource_ID,
    rs.Per_Person_Per_Day,
    rs.One_Time_Per_Person,
    rs.Applies_To,
    f.Actual_Qty
FROM zone_daily_status zds
JOIN scenario sc ON sc.Disaster_ID = zds.Disaster_ID
JOIN disaster d ON d.Disaster_ID = zds.Disaster_ID
JOIN demand_forecast f
  ON f.Zone_ID = zds.Zone_ID
 AND f.Disaster_ID = zds.Disaster_ID
 AND f.Forecast_Date > zds.Status_Date
 AND f.Forecast_Date <= DATE_ADD(zds.Status_Date, INTERVAL 7 DAY)
 AND f.Actual_Qty IS NOT NULL
JOIN resource_standard rs ON rs.Resource_ID = f.Resource_ID
LEFT JOIN zone z ON z.Zone_ID = zds.Zone_ID
LEFT JOIN (
    SELECT Zone_ID, SUM(COALESCE(Capacity, 0)) AS Shelter_Capacity
    FROM shelter GROUP BY Zone_ID
) sh ON sh.Zone_ID = zds.Zone_ID
LEFT JOIN zone_daily_status prev
  ON prev.Zone_ID = zds.Zone_ID
 AND prev.Disaster_ID = zds.Disaster_ID
 AND prev.Status_Date = DATE_SUB(zds.Status_Date, INTERVAL 1 DAY)
LEFT JOIN zone_daily_status old
  ON old.Zone_ID = zds.Zone_ID
 AND old.Disaster_ID = zds.Disaster_ID
 AND old.Status_Date = DATE_SUB(zds.Status_Date, INTERVAL 3 DAY)
WHERE sc.Split IN ('train', 'test')
ORDER BY zds.Disaster_ID, zds.Zone_ID, zds.Status_Date, f.Resource_ID, f.Forecast_Date
"""


def _baseline(row: pd.Series) -> float:
    applies = row["Applies_To"]
    if applies == "under5":
        people = row["Children_Under5"]
    elif applies == "elderly":
        people = row["Elderly_60Plus"]
    elif applies == "pregnant":
        people = row["Pregnant_Women"]
    else:
        people = row["Affected_People"]
    return max(
        0.0,
        float(row["Per_Person_Per_Day"] or 0) * float(people or 0)
        + float(row["One_Time_Per_Person"] or 0) * float(row["Displaced_People"] or 0),
    )


def load_training_frame() -> pd.DataFrame:
    rows = query(TRAINING_SQL)
    if not rows:
        raise RuntimeError("No training rows found. Check scenario, zone_daily_status and demand_forecast data.")
    df = pd.DataFrame(rows)
    df["Feature_Baseline_Qty"] = df.apply(_baseline, axis=1)
    df["Actual_Qty"] = pd.to_numeric(df["Actual_Qty"], errors="coerce")
    df["Target_Ratio"] = df["Actual_Qty"] / df["Feature_Baseline_Qty"].replace(0, np.nan)
    df = df.replace([np.inf, -np.inf], np.nan)
    df = df.dropna(subset=["Target_Ratio", "Actual_Qty"])
    df = df[df["Feature_Baseline_Qty"] > 0].copy()
    for col in NUMERIC_FEATURES:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)
    for col in CATEGORICAL_FEATURES:
        df[col] = df[col].fillna("Unknown").astype(str)
    if df.empty or not (df["Split"] == "train").any() or not (df["Split"] == "test").any():
        raise RuntimeError("Both train and test scenario rows are required after removing zero-baseline samples.")
    return df


def _pipeline(estimator) -> Pipeline:
    prep = ColumnTransformer(
        transformers=[
            ("numeric", "passthrough", NUMERIC_FEATURES),
            ("categorical", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL_FEATURES),
        ]
    )
    return Pipeline([("features", prep), ("model", estimator)])


def _predict_qty(model, X, baseline):
    ratio = np.maximum(0, model.predict(X))
    return ratio * baseline


def train_and_save() -> dict:
    df = load_training_frame()
    train = df[df["Split"] == "train"].copy()
    test = df[df["Split"] == "test"].copy()

    X_train, y_train = train[FEATURES], train["Target_Ratio"]
    X_test, y_test = test[FEATURES], test["Target_Ratio"]
    base_test = test["Feature_Baseline_Qty"].to_numpy(dtype=float)
    actual_test = test["Actual_Qty"].to_numpy(dtype=float)

    candidates = {
        "gradient_boosting": _pipeline(
            GradientBoostingRegressor(
                n_estimators=160, learning_rate=0.04, max_depth=2,
                min_samples_leaf=3, loss="huber", random_state=42,
            )
        ),
        "random_forest": _pipeline(
            RandomForestRegressor(
                n_estimators=300, max_depth=12, min_samples_leaf=2,
                max_features=0.8, random_state=42, n_jobs=-1,
            )
        ),
    }

    scores = {}
    for name, model in candidates.items():
        model.fit(X_train, y_train)
        pred = _predict_qty(model, X_test, base_test)
        # Average resource-level normalized MAE avoids water's larger unit scale
        # dominating the model-selection decision.
        resource_scores = []
        for resource_id, group_idx in test.groupby("Resource_ID").groups.items():
            idx = test.index.get_indexer(group_idx)
            denom = max(float(np.mean(actual_test[idx])), 1.0)
            resource_scores.append(mean_absolute_error(actual_test[idx], pred[idx]) / denom)
        scores[name] = {
            "model": model,
            "pred": pred,
            "selection_score": float(np.mean(resource_scores)),
            "mae": float(mean_absolute_error(actual_test, pred)),
            "rmse": float(np.sqrt(mean_squared_error(actual_test, pred))),
        }

    winner_name = min(scores, key=lambda name: scores[name]["selection_score"])
    winner = scores[winner_name]["model"]
    pred_test = scores[winner_name]["pred"]
    baseline_pred = base_test

    # Quantile models supply empirical 10th/90th percentile demand bands.
    lower_model = _pipeline(
        GradientBoostingRegressor(
            loss="quantile", alpha=0.10, n_estimators=160,
            learning_rate=0.04, max_depth=2, min_samples_leaf=3, random_state=43,
        )
    )
    upper_model = _pipeline(
        GradientBoostingRegressor(
            loss="quantile", alpha=0.90, n_estimators=160,
            learning_rate=0.04, max_depth=2, min_samples_leaf=3, random_state=44,
        )
    )
    lower_model.fit(X_train, y_train)
    upper_model.fit(X_train, y_train)
    lower_test = np.maximum(0, lower_model.predict(X_test)) * base_test
    upper_test = np.maximum(0, upper_model.predict(X_test)) * base_test
    lo = np.minimum(lower_test, upper_test)
    hi = np.maximum(lower_test, upper_test)
    coverage = float(np.mean((actual_test >= lo) & (actual_test <= hi)) * 100)

    per_resource = {}
    for resource_id, group in test.assign(
        Model_Pred=pred_test, Baseline_Pred=baseline_pred
    ).groupby("Resource_ID"):
        per_resource[resource_id] = {
            "mae": round(float(mean_absolute_error(group["Actual_Qty"], group["Model_Pred"])), 4),
            "baseline_mae": round(float(mean_absolute_error(group["Actual_Qty"], group["Baseline_Pred"])), 4),
            "rows": int(len(group)),
        }

    version = "forecaster-" + datetime.now().strftime("%Y%m%d-%H%M")
    bundle = {
        "version": version,
        "model_name": winner_name,
        "model": winner,
        "lower_model": lower_model,
        "upper_model": upper_model,
        "features": FEATURES,
        "numeric_features": NUMERIC_FEATURES,
        "categorical_features": CATEGORICAL_FEATURES,
        "trained_at": datetime.now().isoformat(timespec="seconds"),
    }

    model_dir = Path(__file__).resolve().parent / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    model_path = model_dir / "forecaster_latest.joblib"
    joblib.dump(bundle, model_path)

    notes = {
        "selected_model": winner_name,
        "selection_metric": "mean resource-level normalized MAE",
        "candidate_scores": {
            k: round(v["selection_score"], 6) for k, v in scores.items()
        },
        "per_resource": per_resource,
        "interval": "Gradient Boosting quantile regression, alpha=0.10 and 0.90",
        "split": "scenario.Split=train for fitting; scenario.Split=test for evaluation; demo excluded",
        "target": "Actual_Qty / Sphere baseline calculated from feature-date status",
    }
    execute(
        """INSERT INTO ml_model_run
           (Model_Name, Version, Train_Rows, Test_Rows, MAE, RMSE,
            Baseline_MAE, Coverage_Pct, Baseline_Coverage_Pct, Notes)
           VALUES ('forecaster', %s, %s, %s, %s, %s, %s, %s, NULL, %s)""",
        (
            version, int(len(train)), int(len(test)),
            scores[winner_name]["mae"], scores[winner_name]["rmse"],
            float(mean_absolute_error(actual_test, baseline_pred)),
            coverage, json.dumps(notes, ensure_ascii=False),
        ),
    )

    return {
        "version": version,
        "model": winner_name,
        "train_rows": int(len(train)),
        "test_rows": int(len(test)),
        "mae": scores[winner_name]["mae"],
        "rmse": scores[winner_name]["rmse"],
        "baseline_mae": float(mean_absolute_error(actual_test, baseline_pred)),
        "coverage_pct": coverage,
        "per_resource": per_resource,
        "model_path": str(model_path),
    }


if __name__ == "__main__":
    print(json.dumps(train_and_save(), indent=2))
