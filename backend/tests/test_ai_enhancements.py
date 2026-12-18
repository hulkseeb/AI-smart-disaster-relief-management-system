from datetime import date
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.routers import ai_enhancements as ai


ADMIN = {"User_ID": 1, "Role": "Admin"}


class FakeModel:
    def predict(self, frame):
        # Return one prediction ratio for each generated feature row.
        return np.ones(len(frame), dtype=float)


def fake_status():
    return [{
        "Zone_ID": "Z1",
        "Zone_Name": "Test Zone",
        "Status_Date": date(2026, 12, 1),
        "Affected_People": 100,
        "Displaced_People": 50,
        "Rainfall_mm": 20,
    }]


def fake_features(statuses, standards, horizon_days):
    rows = [{"feature": 1}] * horizon_days
    meta = [{
        "Zone_ID": "Z1",
        "Zone_Name": "Test Zone",
        "Resource_ID": "R1",
        "Resource_Name": "Water",
        "Forecast_Date": date(2026, 12, 1 + i),
        "Baseline_Qty": 10.0,
    } for i in range(horizon_days)]
    return rows, meta


def test_what_if_returns_baseline_and_scenario(monkeypatch):
    monkeypatch.setattr(ai, "division_scope", lambda user: None)
    monkeypatch.setattr(ai, "query", lambda *args: [{"Disaster_ID": "D1"}])
    monkeypatch.setattr(ai, "load_model", lambda: {
        "model": FakeModel(), "version": "test-version"
    })
    monkeypatch.setattr(ai, "_latest_status", lambda disaster_id, scope: fake_status())
    monkeypatch.setattr(ai, "_resource_standards", lambda: [{"Resource_ID": "R1"}])
    monkeypatch.setattr(ai, "_make_feature_rows", fake_features)

    result = ai.what_if(
        ai.WhatIfRequest(disaster_id="D1", horizon_days=2, affected_change_pct=10),
        user=ADMIN,
    )

    assert result["model_version"] == "test-version"
    assert len(result["rows"]) == 2
    assert result["rows"][0]["Baseline_Predicted_Qty"] == 10.0
    assert result["rows"][0]["What_If_Predicted_Qty"] == 10.0
    assert "does not write to the database" in result["warning"]


def test_what_if_rejects_unknown_disaster(monkeypatch):
    monkeypatch.setattr(ai, "division_scope", lambda user: None)
    monkeypatch.setattr(ai, "query", lambda *args: [])

    with pytest.raises(HTTPException) as exc:
        ai.what_if(ai.WhatIfRequest(disaster_id="D404"), user=ADMIN)

    assert exc.value.status_code == 404


@pytest.mark.parametrize("payload", [
    {"disaster_id": "", "horizon_days": 7},
    {"disaster_id": "D1", "horizon_days": 0},
    {"disaster_id": "D1", "horizon_days": 8},
    {"disaster_id": "D1", "affected_change_pct": -91},
    {"disaster_id": "D1", "displaced_change_pct": 301},
    {"disaster_id": "D1", "rainfall_change_mm": 1001},
])
def test_what_if_rejects_invalid_input(payload):
    with pytest.raises(ValidationError):
        ai.WhatIfRequest(**payload)


def test_what_if_rejects_when_no_daily_status(monkeypatch):
    monkeypatch.setattr(ai, "division_scope", lambda user: None)
    monkeypatch.setattr(ai, "query", lambda *args: [{"Disaster_ID": "D1"}])
    monkeypatch.setattr(ai, "_latest_status", lambda *args: [])

    with pytest.raises(HTTPException) as exc:
        ai.what_if(ai.WhatIfRequest(disaster_id="D1"), user=ADMIN)

    assert exc.value.status_code == 409


def test_explainability_reports_model_features(monkeypatch):
    class FeatureTransformer:
        def get_feature_names_out(self):
            return np.array(["numeric__rainfall", "numeric__severity"])

    class ExplainableModel:
        feature_importances_ = np.array([0.2, 0.8])

    pipeline = SimpleNamespace(
        named_steps={"model": ExplainableModel(), "features": FeatureTransformer()}
    )
    monkeypatch.setattr(ai, "load_model", lambda: {
        "model": pipeline, "version": "v-test", "model_name": "test-model"
    })

    result = ai.explainability(user=ADMIN)

    assert result["version"] == "v-test"
    assert result["features"][0]["feature"] == "severity"
    assert result["features"][0]["importance"] == pytest.approx(0.8)
