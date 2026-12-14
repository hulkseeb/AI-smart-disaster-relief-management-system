from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ..auth import division_scope, writer
from ..db import query
from ..services.forecaster import generate_forecast

router = APIRouter(prefix="/api/forecast", tags=["Demand Forecast"])


class ForecastRunRequest(BaseModel):
    disaster_id: str = Field(min_length=1, max_length=10)
    horizon_days: int = Field(default=7, ge=1, le=7)
    use_weather: bool = False


def _visible_disasters(scope):
    sql = """
    SELECT DISTINCT d.Disaster_ID, d.Disaster_Name, d.Status, d.Start_Time
    FROM disaster d
    JOIN demand_forecast f ON f.Disaster_ID=d.Disaster_ID
    """
    params = []
    if scope:
        sql += """ WHERE EXISTS (
            SELECT 1 FROM zone z
            WHERE z.Zone_ID=f.Zone_ID AND FIND_IN_SET(z.Division, %s)
        )"""
        params.append(scope)
    sql += " ORDER BY (d.Status='Ongoing') DESC, d.Start_Time DESC, d.Disaster_ID DESC"
    return query(sql, tuple(params))


@router.get("")
def get_forecasts(
    disaster_id: str | None = None,
    zone_id: str | None = None,
    resource_id: str | None = None,
    user=Depends(writer),
):
    scope = division_scope(user)
    disasters = _visible_disasters(scope)
    if not disasters:
        return {"disasters": [], "zones": [], "resources": [], "forecasts": [], "runs": [], "selected_disaster": None}

    available_ids = {d["Disaster_ID"] for d in disasters}
    selected_disaster = disaster_id if disaster_id in available_ids else disasters[0]["Disaster_ID"]

    zone_sql = """
        SELECT DISTINCT z.Zone_ID, z.Zone_Name
        FROM zone z
        JOIN demand_forecast f ON f.Zone_ID=z.Zone_ID
        WHERE f.Disaster_ID=%s
    """
    zone_params = [selected_disaster]
    if scope:
        zone_sql += " AND FIND_IN_SET(z.Division, %s)"
        zone_params.append(scope)
    zone_sql += " ORDER BY z.Zone_Name"
    zones = query(zone_sql, tuple(zone_params))

    if zone_id and any(z["Zone_ID"] == zone_id for z in zones):
        selected_zone = zone_id
    else:
        selected_zone = zones[0]["Zone_ID"] if zones else None

    resources = query("SELECT Resource_ID, Resource_Name, Unit FROM resource ORDER BY Resource_ID")
    selected_resource = resource_id if any(r["Resource_ID"] == resource_id for r in resources) else (
        resources[0]["Resource_ID"] if resources else None
    )

    forecasts = []
    if selected_zone and selected_resource:
        forecasts = query(
            """SELECT f.Forecast_ID, f.Zone_ID, z.Zone_Name, f.Disaster_ID,
                      d.Disaster_Name, f.Resource_ID, r.Resource_Name, r.Unit,
                      f.Forecast_Date, f.Generated_At, f.Baseline_Qty,
                      f.Predicted_Qty, f.Lower_Bound, f.Upper_Bound,
                      f.Actual_Qty, f.Model_Version
               FROM demand_forecast f
               JOIN zone z ON z.Zone_ID=f.Zone_ID
               JOIN disaster d ON d.Disaster_ID=f.Disaster_ID
               JOIN resource r ON r.Resource_ID=f.Resource_ID
               WHERE f.Disaster_ID=%s AND f.Zone_ID=%s AND f.Resource_ID=%s
               ORDER BY f.Forecast_Date
               LIMIT 500""",
            (selected_disaster, selected_zone, selected_resource),
        )

    runs = query(
        """SELECT Run_ID, Version, Trained_At, Train_Rows, Test_Rows,
                  MAE, RMSE, Baseline_MAE, Coverage_Pct, Notes
           FROM ml_model_run
           WHERE Model_Name='forecaster'
           ORDER BY Trained_At DESC LIMIT 10"""
    )
    return {
        "disasters": disasters,
        "zones": zones,
        "resources": resources,
        "forecasts": forecasts,
        "runs": runs,
        "selected_disaster": selected_disaster,
        "selected_zone": selected_zone,
        "selected_resource": selected_resource,
    }


@router.post("/run")
def run_forecast(body: ForecastRunRequest, user=Depends(writer)):
    scope = division_scope(user)
    visible = _visible_disasters(scope)
    if body.disaster_id not in {d["Disaster_ID"] for d in visible}:
        raise HTTPException(404, "Disaster not found in your division scope.")
    try:
        return generate_forecast(body.disaster_id, body.horizon_days, scope, body.use_weather)
    except FileNotFoundError as exc:
        raise HTTPException(409, str(exc))
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
