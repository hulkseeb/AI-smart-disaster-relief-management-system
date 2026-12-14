"""Runtime inference and persistence for the demand forecaster."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import joblib
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import numpy as np
import pandas as pd

from ..db import execute, execute_many, query
from ..ml.train import FEATURES, NUMERIC_FEATURES, CATEGORICAL_FEATURES


MODEL_PATH = Path(__file__).resolve().parents[1] / "ml" / "models" / "forecaster_latest.joblib"


def load_model():
    if not MODEL_PATH.exists():
        raise RuntimeError("No trained forecaster found. Run: python -m app.ml.train")
    return joblib.load(MODEL_PATH)


def _population_for_standard(status, applies_to):
    if applies_to == "under5":
        return status["Children_Under5"]
    if applies_to == "elderly":
        return status["Elderly_60Plus"]
    if applies_to == "pregnant":
        return status["Pregnant_Women"]
    return status["Affected_People"]


def _sphere_baseline(status, standard):
    per_day = float(standard["Per_Person_Per_Day"] or 0)
    one_time = float(standard["One_Time_Per_Person"] or 0)
    population = float(_population_for_standard(status, standard["Applies_To"]) or 0)
    displaced = float(status["Displaced_People"] or 0)
    return max(0.0, per_day * population + one_time * displaced)


def _latest_status(disaster_id: str, division_scope: str | None):
    sql = """
    SELECT
        s.Zone_ID, z.Zone_Name, z.Division, z.Latitude, z.Longitude, z.Population AS Zone_Population,
        s.Disaster_ID, d.Disaster_Type, s.Status_Date, s.Day_Since_Onset,
        s.Affected_People, s.Displaced_People, s.Children_Under5,
        s.Elderly_60Plus, s.Pregnant_Women, s.Severity_Score,
        s.Rainfall_mm, s.River_Level_m, s.Road_Access_Score,
        COALESCE(sh.Shelter_Capacity, 0) AS Shelter_Capacity,
        COALESCE(prev.Displaced_People, s.Displaced_People) AS Displaced_Yesterday,
        COALESCE(s.River_Level_m - old.River_Level_m, 0) AS River_Change_3d
    FROM zone_daily_status s
    JOIN (
        SELECT Zone_ID, Disaster_ID, MAX(Status_Date) AS Latest_Date
        FROM zone_daily_status
        WHERE Disaster_ID=%s
        GROUP BY Zone_ID, Disaster_ID
    ) latest
      ON latest.Zone_ID=s.Zone_ID
     AND latest.Disaster_ID=s.Disaster_ID
     AND latest.Latest_Date=s.Status_Date
    JOIN zone z ON z.Zone_ID=s.Zone_ID
    JOIN disaster d ON d.Disaster_ID=s.Disaster_ID
    LEFT JOIN (
        SELECT Zone_ID, SUM(COALESCE(Capacity, 0)) AS Shelter_Capacity
        FROM shelter GROUP BY Zone_ID
    ) sh ON sh.Zone_ID=s.Zone_ID
    LEFT JOIN zone_daily_status prev
      ON prev.Zone_ID=s.Zone_ID AND prev.Disaster_ID=s.Disaster_ID
     AND prev.Status_Date=DATE_SUB(s.Status_Date, INTERVAL 1 DAY)
    LEFT JOIN zone_daily_status old
      ON old.Zone_ID=s.Zone_ID AND old.Disaster_ID=s.Disaster_ID
     AND old.Status_Date=DATE_SUB(s.Status_Date, INTERVAL 3 DAY)
    WHERE s.Disaster_ID=%s
    """
    params = [disaster_id, disaster_id]
    if division_scope:
        sql += " AND FIND_IN_SET(z.Division, %s)"
        params.append(division_scope)
    sql += " ORDER BY s.Zone_ID"
    return query(sql, tuple(params))


def _resource_standards():
    return query(
        """SELECT rs.Resource_ID, rs.Per_Person_Per_Day, rs.One_Time_Per_Person,
                  rs.Applies_To, r.Resource_Name, r.Unit
           FROM resource_standard rs
           JOIN resource r ON r.Resource_ID=rs.Resource_ID
           ORDER BY rs.Resource_ID"""
    )


def _make_feature_rows(statuses, standards, horizon_days, weather_rainfall=None):
    rows = []
    meta = []
    for status in statuses:
        latest_date = status["Status_Date"]
        if isinstance(latest_date, str):
            latest_date = date.fromisoformat(latest_date)
        for horizon in range(1, horizon_days + 1):
            forecast_date = latest_date + timedelta(days=horizon)
            for standard in standards:
                baseline = _sphere_baseline(status, standard)
                values = {
                    "Day_Since_Onset": float(status["Day_Since_Onset"] or 0),
                    "Horizon": float(horizon),
                    "Affected_People": float(status["Affected_People"] or 0),
                    "Displaced_People": float(status["Displaced_People"] or 0),
                    "Children_Under5": float(status["Children_Under5"] or 0),
                    "Elderly_60Plus": float(status["Elderly_60Plus"] or 0),
                    "Pregnant_Women": float(status["Pregnant_Women"] or 0),
                    "Severity_Score": float(status["Severity_Score"] or 0),
                    "Rainfall_mm": float((weather_rainfall or {}).get((str(status["Zone_ID"]), forecast_date.isoformat()), status["Rainfall_mm"]) or 0),
                    "River_Level_m": float(status["River_Level_m"] or 0),
                    "Road_Access_Score": float(status["Road_Access_Score"] or 0),
                    "Zone_Population": float(status["Zone_Population"] or 0),
                    "Shelter_Capacity": float(status["Shelter_Capacity"] or 0),
                    "Displaced_Yesterday": float(status["Displaced_Yesterday"] or 0),
                    "River_Change_3d": float(status["River_Change_3d"] or 0),
                    "Feature_Baseline_Qty": baseline,
                    "Disaster_Type": str(status["Disaster_Type"] or "Unknown"),
                    "Resource_ID": str(standard["Resource_ID"]),
                }
                rows.append(values)
                meta.append({
                    "Zone_ID": status["Zone_ID"],
                    "Zone_Name": status["Zone_Name"],
                    "Disaster_ID": status["Disaster_ID"],
                    "Resource_ID": standard["Resource_ID"],
                    "Resource_Name": standard["Resource_Name"],
                    "Unit": standard["Unit"],
                    "Forecast_Date": forecast_date,
                    "Baseline_Qty": baseline,
                })
    return pd.DataFrame(rows, columns=FEATURES), meta


def _weather_rainfall(statuses, horizon_days):
    """Fetch daily Open-Meteo precipitation by zone/date; return usable values and zone count."""
    rainfall = {}
    successful = 0
    for status in statuses:
        if status.get("Latitude") is None or status.get("Longitude") is None:
            continue
        params = urlencode({"latitude": float(status["Latitude"]), "longitude": float(status["Longitude"]),
                            "daily": "precipitation_sum", "forecast_days": min(7, horizon_days), "timezone": "auto"})
        try:
            req = Request("https://api.open-meteo.com/v1/forecast?" + params, headers={"User-Agent": "ReliefManager/1.0"})
            with urlopen(req, timeout=6) as response:
                data = json.loads(response.read().decode("utf-8"))
            daily = data.get("daily", {})
            for day, mm in zip(daily.get("time", []), daily.get("precipitation_sum", [])):
                if mm is not None:
                    rainfall[(str(status["Zone_ID"]), str(day))] = float(mm)
            if daily.get("time"):
                successful += 1
        except Exception:
            continue
    return rainfall, successful


def generate_forecast(disaster_id: str, horizon_days: int, division_scope: str | None = None, use_weather: bool = False):
    bundle = load_model()
    statuses = _latest_status(disaster_id, division_scope)
    if not statuses:
        raise ValueError("No daily status records found for this disaster and division.")
    standards = _resource_standards()
    if not standards:
        raise ValueError("No resource standards are configured.")

    weather_rainfall, weather_zones = _weather_rainfall(statuses, horizon_days) if use_weather else ({}, 0)
    if use_weather and not weather_rainfall:
        raise ValueError("Weather data could not be retrieved for the selected zones. Retry without weather integration.")
    X, meta = _make_feature_rows(statuses, standards, horizon_days, weather_rainfall)
    baseline = np.array([m["Baseline_Qty"] for m in meta], dtype=float)

    ratio = np.maximum(0, bundle["model"].predict(X))
    lower_ratio = np.maximum(0, bundle["lower_model"].predict(X))
    upper_ratio = np.maximum(0, bundle["upper_model"].predict(X))
    lower_ratio, upper_ratio = np.minimum(lower_ratio, upper_ratio), np.maximum(lower_ratio, upper_ratio)

    predictions = []
    for i, item in enumerate(meta):
        base = float(baseline[i])
        # A zero Sphere baseline means there is no standardised need to scale.
        pred = base * float(ratio[i]) if base > 0 else 0.0
        low = base * float(lower_ratio[i]) if base > 0 else 0.0
        high = base * float(upper_ratio[i]) if base > 0 else 0.0
        predictions.append({
            **item,
            "Predicted_Qty": round(max(0.0, pred), 2),
            "Lower_Bound": round(max(0.0, min(low, high)), 2),
            "Upper_Bound": round(max(0.0, max(low, high)), 2),
            "Model_Version": bundle["version"],
        })

    # The dump has no unique key on (Zone_ID, Disaster_ID, Resource_ID, Forecast_Date).
    # Update matching seeded rows by Forecast_ID; insert only when the combination is absent.
    start_date = min(p["Forecast_Date"] for p in predictions)
    end_date = max(p["Forecast_Date"] for p in predictions)
    existing = query(
        """SELECT Forecast_ID, Zone_ID, Resource_ID, Forecast_Date
           FROM demand_forecast
           WHERE Disaster_ID=%s AND Forecast_Date BETWEEN %s AND %s""",
        (disaster_id, start_date, end_date),
    )
    existing_map = {
        (r["Zone_ID"], r["Resource_ID"], str(r["Forecast_Date"])): r["Forecast_ID"]
        for r in existing
    }

    updates, inserts = [], []
    for p in predictions:
        key = (p["Zone_ID"], p["Resource_ID"], p["Forecast_Date"].isoformat())
        if key in existing_map:
            updates.append((
                p["Baseline_Qty"], p["Predicted_Qty"], p["Lower_Bound"],
                p["Upper_Bound"], p["Model_Version"], existing_map[key],
            ))
        else:
            inserts.append((
                p["Zone_ID"], p["Disaster_ID"], p["Resource_ID"], p["Forecast_Date"],
                p["Baseline_Qty"], p["Predicted_Qty"], p["Lower_Bound"],
                p["Upper_Bound"], p["Model_Version"],
            ))

    if updates:
        execute_many(
            """UPDATE demand_forecast
               SET Generated_At=NOW(), Baseline_Qty=%s, Predicted_Qty=%s,
                   Lower_Bound=%s, Upper_Bound=%s, Model_Version=%s
               WHERE Forecast_ID=%s""",
            updates,
        )
    if inserts:
        execute_many(
            """INSERT INTO demand_forecast
               (Zone_ID, Disaster_ID, Resource_ID, Forecast_Date, Generated_At,
                Baseline_Qty, Predicted_Qty, Lower_Bound, Upper_Bound, Model_Version)
               VALUES (%s, %s, %s, %s, NOW(), %s, %s, %s, %s, %s)""",
            inserts,
        )

    # Raise one open alert per zone/resource when 3 consecutive forecast days
    # remain above 130% of the Sphere baseline.
    grouped = {}
    for p in predictions:
        grouped.setdefault((p["Zone_ID"], p["Resource_ID"]), []).append(p)
    alerts_created = 0
    for (zone_id, resource_id), items in grouped.items():
        items.sort(key=lambda item: item["Forecast_Date"])
        spike = False
        for i in range(len(items) - 2):
            window = items[i:i + 3]
            consecutive = (window[2]["Forecast_Date"] - window[0]["Forecast_Date"]).days == 2
            above = all(
                item["Baseline_Qty"] > 0
                and item["Predicted_Qty"] > 1.30 * item["Baseline_Qty"]
                for item in window
            )
            if consecutive and above:
                spike = True
                break
        if not spike:
            continue
        zone_name = next((p["Zone_Name"] for p in items), zone_id)
        resource_name = next((p["Resource_Name"] for p in items), resource_id)
        message = (
            f"Forecast spike [{resource_id}]: {resource_name} demand in {zone_name} "
            "is above 130% of the Sphere baseline for at least 3 consecutive days."
        )
        duplicate = query(
            """SELECT Alert_ID FROM alert
               WHERE Zone_ID=%s AND Disaster_ID=%s AND Alert_Type='FORECAST_SPIKE'
                 AND Status <> 'Resolved' AND Message LIKE %s LIMIT 1""",
            (zone_id, disaster_id, f"%[{resource_id}]%"),
        )
        if not duplicate:
            execute(
                """INSERT INTO alert (Zone_ID, Disaster_ID, Alert_Type, Severity, Message)
                   VALUES (%s, %s, 'FORECAST_SPIKE', 'Warning', %s)""",
                (zone_id, disaster_id, message[:255]),
            )
            alerts_created += 1

    return {
        "disaster_id": disaster_id,
        "model_version": bundle["version"],
        "model": bundle["model_name"],
        "horizon_days": horizon_days,
        "zones": len(statuses),
        "forecast_rows": len(predictions),
        "updated_rows": len(updates),
        "inserted_rows": len(inserts),
        "spike_alerts_created": alerts_created,
        "weather_integrated": bool(use_weather and weather_rainfall),
        "weather_zones": weather_zones,
    }
