"""Phase 3: evaluation endpoints for model quality and allocation strategies."""
from fastapi import APIRouter, Depends, Query
from ..auth import division_scope, staff
from ..db import query

router = APIRouter(prefix="/api/evaluation", tags=["Evaluation"])

@router.get("")
def evaluation(disaster_id: str | None = None, user=Depends(staff)):
    scope = division_scope(user)
    disasters_sql = "SELECT DISTINCT d.Disaster_ID,d.Disaster_Name FROM disaster d JOIN demand_forecast f ON f.Disaster_ID=d.Disaster_ID"
    params = []
    if scope:
        disasters_sql += " JOIN zone z ON z.Zone_ID=f.Zone_ID WHERE FIND_IN_SET(z.Division,%s)"
        params.append(scope)
    disasters_sql += " ORDER BY d.Disaster_ID DESC"
    disasters = query(disasters_sql, tuple(params))
    allowed = {str(d['Disaster_ID']) for d in disasters}
    selected = disaster_id if disaster_id in allowed else (disasters[0]['Disaster_ID'] if disasters else None)
    forecast_sql = """SELECT r.Resource_ID,r.Resource_Name,r.Unit,COUNT(*) AS Samples,
       AVG(ABS(f.Predicted_Qty-f.Actual_Qty)) AS MAE,
       SQRT(AVG(POW(f.Predicted_Qty-f.Actual_Qty,2))) AS RMSE,
       SUM(ABS(f.Predicted_Qty-f.Actual_Qty))/NULLIF(SUM(ABS(f.Actual_Qty)),0)*100 AS WAPE_Pct,
       AVG(ABS(f.Baseline_Qty-f.Actual_Qty)) AS Baseline_MAE
       FROM demand_forecast f JOIN resource r ON r.Resource_ID=f.Resource_ID
       JOIN zone z ON z.Zone_ID=f.Zone_ID
       WHERE f.Actual_Qty IS NOT NULL AND f.Predicted_Qty IS NOT NULL AND f.Disaster_ID=%s"""
    fparams = [selected]
    if scope:
        forecast_sql += " AND FIND_IN_SET(z.Division,%s)"; fparams.append(scope)
    forecast_sql += " GROUP BY r.Resource_ID,r.Resource_Name,r.Unit ORDER BY r.Resource_ID"
    forecast = query(forecast_sql, tuple(fparams)) if selected else []
    runs = query("""SELECT Run_ID,Model_Name,Version,Trained_At,Train_Rows,Test_Rows,MAE,RMSE,
        Baseline_MAE,Coverage_Pct,Baseline_Coverage_Pct,Notes FROM ml_model_run
        ORDER BY Trained_At DESC LIMIT 30""")
    alloc_sql = """SELECT p.Plan_ID,p.Method,p.Status,p.Created_At,p.Coverage_Pct,p.Total_Cost,
        COALESCE(SUM(l.Quantity*l.Distance_Km),0) AS Transport_Unit_Km,
        COUNT(l.Line_ID) AS Shipment_Lines
        FROM allocation_plan p LEFT JOIN allocation_line l ON l.Plan_ID=p.Plan_ID
        LEFT JOIN zone z ON z.Zone_ID=l.To_Zone_ID WHERE p.Disaster_ID=%s"""
    aparams = [selected]
    if scope:
        alloc_sql += " AND (l.Line_ID IS NULL OR FIND_IN_SET(z.Division,%s))"; aparams.append(scope)
    alloc_sql += " GROUP BY p.Plan_ID,p.Method,p.Status,p.Created_At,p.Coverage_Pct,p.Total_Cost ORDER BY p.Created_At DESC LIMIT 100"
    allocations = query(alloc_sql, tuple(aparams)) if selected else []
    return {"disasters": disasters, "selected_disaster": selected, "forecast_metrics": forecast,
            "model_runs": runs, "allocation_plans": allocations}
