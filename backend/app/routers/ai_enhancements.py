"""Phase 4 endpoints: model explainability, forecast what-if and weather context."""
from datetime import date, timedelta
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from ..auth import division_scope, writer
from ..db import query
from ..services.forecaster import load_model, _latest_status, _resource_standards, _make_feature_rows
import numpy as np

router = APIRouter(prefix="/api/ai", tags=["AI Enhancements"])

class WhatIfRequest(BaseModel):
    disaster_id: str = Field(min_length=1, max_length=10)
    horizon_days: int = Field(default=7, ge=1, le=7)
    affected_change_pct: float = Field(default=0, ge=-90, le=300)
    displaced_change_pct: float = Field(default=0, ge=-90, le=300)
    rainfall_change_mm: float = Field(default=0, ge=-500, le=1000)

@router.get('/explainability')
def explainability(user=Depends(writer)):
    try:
        bundle = load_model()
        pipeline = bundle['model']
        model = pipeline.named_steps['model']
        importances = getattr(model, 'feature_importances_', None)
        if importances is None:
            return {"version": bundle['version'], "features": [], "message": "This model does not expose tree feature importances."}
        names = pipeline.named_steps['features'].get_feature_names_out()
        rows = [{"feature": str(n).replace('numeric__','').replace('categorical__',''), "importance": float(v)} for n,v in zip(names, importances)]
        rows.sort(key=lambda x: x['importance'], reverse=True)
        return {"version": bundle['version'], "model": bundle.get('model_name'), "features": rows[:15],
                "method": "Tree impurity-based feature importance; indicates model reliance, not causation."}
    except (RuntimeError, FileNotFoundError) as exc:
        raise HTTPException(409, str(exc))

@router.post('/what-if')
def what_if(body: WhatIfRequest, user=Depends(writer)):
    scope = division_scope(user)
    visible = query("SELECT Disaster_ID FROM disaster WHERE Disaster_ID=%s", (body.disaster_id,))
    if not visible:
        raise HTTPException(404, 'Disaster not found.')
    try:
        bundle = load_model()
        statuses = _latest_status(body.disaster_id, scope)
        if not statuses:
            raise ValueError('No daily status records found for this disaster and division.')
        base_x, meta = _make_feature_rows(statuses, _resource_standards(), body.horizon_days)
        base_qty = np.maximum(0, bundle['model'].predict(base_x)) * np.array([m['Baseline_Qty'] for m in meta])
        changed = []
        for s in statuses:
            row = dict(s)
            row['Affected_People'] = max(0, float(row['Affected_People'] or 0) * (1 + body.affected_change_pct/100))
            row['Displaced_People'] = max(0, float(row['Displaced_People'] or 0) * (1 + body.displaced_change_pct/100))
            row['Rainfall_mm'] = max(0, float(row['Rainfall_mm'] or 0) + body.rainfall_change_mm)
            changed.append(row)
        what_x, what_meta = _make_feature_rows(changed, _resource_standards(), body.horizon_days)
        what_qty = np.maximum(0, bundle['model'].predict(what_x)) * np.array([m['Baseline_Qty'] for m in what_meta])
        results = []
        for i,m in enumerate(what_meta):
            results.append({"Zone_ID":m['Zone_ID'],"Zone_Name":m['Zone_Name'],"Resource_ID":m['Resource_ID'],
                "Resource_Name":m['Resource_Name'],"Forecast_Date":m['Forecast_Date'].isoformat(),
                "Baseline_Predicted_Qty":round(float(base_qty[i]),2),"What_If_Predicted_Qty":round(float(what_qty[i]),2),
                "Change_Qty":round(float(what_qty[i]-base_qty[i]),2)})
        return {"model_version":bundle['version'],"changes":{"affected_pct":body.affected_change_pct,
            "displaced_pct":body.displaced_change_pct,"rainfall_mm":body.rainfall_change_mm},"rows":results,
            "warning":"This is a model sensitivity scenario, not an operational forecast. It does not write to the database."}
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(409, str(exc))

@router.get('/weather')
def weather(disaster_id: str, user=Depends(writer)):
    scope = division_scope(user)
    statuses = _latest_status(disaster_id, scope)
    if not statuses:
        raise HTTPException(404, 'No zone locations or daily status found.')
    results=[]
    for s in statuses:
        lat, lon = s.get('Latitude'), s.get('Longitude')
        if lat is None or lon is None:
            continue
        params=urlencode({"latitude":float(lat),"longitude":float(lon),"daily":"precipitation_sum,temperature_2m_max,temperature_2m_min",
                          "forecast_days":7,"timezone":"auto"})
        try:
            req=Request('https://api.open-meteo.com/v1/forecast?'+params,headers={"User-Agent":"ReliefManager/1.0"})
            with urlopen(req,timeout=8) as response: data=json.loads(response.read().decode('utf-8'))
            daily=data.get('daily',{})
            results.append({"zone_id":s['Zone_ID'],"zone_name":s['Zone_Name'],"dates":daily.get('time',[]),
                "precipitation_mm":daily.get('precipitation_sum',[]),"temperature_max_c":daily.get('temperature_2m_max',[]),
                "temperature_min_c":daily.get('temperature_2m_min',[])})
        except Exception as exc:
            results.append({"zone_id":s['Zone_ID'],"zone_name":s['Zone_Name'],"error":str(exc)[:180]})
    return {"provider":"Open-Meteo","zones":results,"note":"Weather is external forecast context, not a measured river level or guaranteed observation."}

@router.get('/alerts')
def ai_alerts(user=Depends(writer)):
    scope=division_scope(user)
    sql="""SELECT a.Alert_ID,a.Zone_ID,z.Zone_Name,a.Disaster_ID,a.Alert_Type,a.Severity,a.Message,a.Status,a.Created_At
        FROM alert a LEFT JOIN zone z ON z.Zone_ID=a.Zone_ID WHERE a.Status='Open' AND a.Alert_Type='FORECAST_SPIKE'"""
    params=[]
    if scope: sql += " AND FIND_IN_SET(z.Division,%s)"; params.append(scope)
    sql += " ORDER BY a.Created_At DESC LIMIT 100"
    return {"alerts":query(sql,tuple(params))}
