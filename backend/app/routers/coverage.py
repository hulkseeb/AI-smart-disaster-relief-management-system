"""Zone coverage and unreached-zone monitoring APIs (Feature 3)."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..auth import division_scope, writer
from ..db import query
from ..services import coverage_service
from ..services.access import monitor_scope, monitor_user

router = APIRouter(prefix="/api/coverage", tags=["Zone Coverage"])

COLORS = {"OK": "#16a34a", "Watch": "#f59e0b", "Critical": "#ef4444"}


class RecalculateRequest(BaseModel):
    disaster_id: str | None = Field(default=None, max_length=10)
    as_of: str | None = Field(default=None, description="Evaluate as of this time, e.g. 2026-11-10 11:00. Default: now.")


def _parse_time(text):
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(text.strip(), fmt)
        except ValueError:
            pass
    raise HTTPException(422, "as_of must look like 2026-11-10 11:00")


def _visible_disasters(scope):
    sql = """SELECT d.Disaster_ID,d.Disaster_Name,d.Status,d.Start_Time FROM disaster d
             WHERE EXISTS (SELECT 1 FROM disaster_zone dz JOIN zone z ON z.Zone_ID=dz.Zone_ID WHERE dz.Disaster_ID=d.Disaster_ID"""
    p = []
    if scope:
        sql += " AND FIND_IN_SET(z.Division,%s)"; p.append(scope)
    return query(sql + ") ORDER BY (d.Status='Ongoing') DESC, d.Start_Time DESC", tuple(p))


def _pick_disaster(disaster_id, scope):
    visible = _visible_disasters(scope)
    if disaster_id:
        if not any(d["Disaster_ID"] == disaster_id for d in visible):
            raise HTTPException(404, "Disaster not found in your scope.")
        return disaster_id
    if not visible:
        raise HTTPException(404, "No disaster with affected zones is available to you.")
    return visible[0]["Disaster_ID"]


@router.get("/disasters")
def disasters(user=Depends(monitor_user)):
    return {"disasters": _visible_disasters(monitor_scope(user))}


@router.post("/recalculate")
def recalculate(body: RecalculateRequest, user=Depends(writer)):
    scope = division_scope(user)
    disaster_id = _pick_disaster(body.disaster_id, scope)
    as_of = _parse_time(body.as_of)
    try:
        return coverage_service.recalculate(disaster_id, user_id=user["User_ID"], scope=scope, as_of=as_of, source="manual")
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.get("")
def coverage(disaster_id: str | None = None, user=Depends(monitor_user)):
    scope = monitor_scope(user)
    did = _pick_disaster(disaster_id, scope)
    zones = coverage_service.latest(did, scope)
    summary = {lvl: sum(1 for z in zones if z["Alert_Level"] == lvl) for lvl in ("OK", "Watch", "Critical")}
    return {"disaster_id": did, "zones": zones, "summary": summary,
            "computed_at": max((z["Computed_At"] for z in zones), default=None),
            "latest_activity": coverage_service.latest_activity(did),
            "can_recalculate": user["Role"] in ("Admin", "Coordinator")}


@router.get("/map")
def coverage_map(disaster_id: str | None = None, user=Depends(monitor_user)):
    scope = monitor_scope(user)
    did = _pick_disaster(disaster_id, scope)
    points = []
    for z in coverage_service.latest(did, scope):
        if z["Latitude"] is None or z["Longitude"] is None:
            continue
        points.append({"Zone_ID": z["Zone_ID"], "Zone_Name": z["Zone_Name"], "Latitude": z["Latitude"], "Longitude": z["Longitude"],
                       "Gap_Score": z["Gap_Score"], "Alert_Level": z["Alert_Level"], "Color": COLORS[z["Alert_Level"]],
                       "Coverage_Pct": None if z["Coverage_Ratio"] is None else round(z["Coverage_Ratio"] * 100, 1),
                       "Open_Reports": z["Open_Reports"], "Hours_Since_Last_Delivery": z["Hours_Since_Last_Delivery"],
                       "Escalated": z["Escalated"]})
    return {"disaster_id": did, "zones": points}


@router.get("/{zone_id}")
def zone_coverage(zone_id: str, disaster_id: str | None = None, user=Depends(monitor_user)):
    scope = monitor_scope(user)
    did = _pick_disaster(disaster_id, scope)
    try:
        return coverage_service.zone_detail(zone_id, did, scope)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
