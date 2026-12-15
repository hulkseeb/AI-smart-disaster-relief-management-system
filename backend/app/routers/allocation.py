from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..auth import division_scope, staff, writer
from ..db import query
from ..services.allocation_service import generate_plans, get_plans, approve_plan, reject_plan
from ..services import coverage_service

router = APIRouter(prefix="/api/allocation", tags=["Allocation Optimizer"])


class GenerateRequest(BaseModel):
    disaster_id: str = Field(min_length=1, max_length=10)
    min_critical_coverage: float = Field(default=0.60, ge=0.10, le=1.0)
    refresh_coverage: bool = False  # Feature 3: recalculate zone gap scores first so the plan uses fresh priorities


def _visible_disaster(disaster_id, scope):
    sql = "SELECT Disaster_ID,Disaster_Name,Status,Start_Time FROM disaster WHERE Disaster_ID=%s"
    rows = query(sql, (disaster_id,))
    if not rows:
        raise HTTPException(404, "Disaster not found.")
    if scope and not query(
        "SELECT 1 FROM demand_forecast f JOIN zone z ON z.Zone_ID=f.Zone_ID "
        "WHERE f.Disaster_ID=%s AND FIND_IN_SET(z.Division,%s) LIMIT 1", (disaster_id, scope)
    ):
        raise HTTPException(404, "Disaster not found in your division scope.")
    return rows[0]


@router.get("")
def allocation_overview(user=Depends(staff)):
    scope = division_scope(user)
    sql = "SELECT DISTINCT d.Disaster_ID,d.Disaster_Name,d.Status,d.Start_Time FROM disaster d JOIN demand_forecast f ON f.Disaster_ID=d.Disaster_ID"
    params = []
    if scope:
        sql += " JOIN zone z ON z.Zone_ID=f.Zone_ID WHERE FIND_IN_SET(z.Division,%s)"
        params.append(scope)
    sql += " ORDER BY (d.Status='Ongoing') DESC,d.Start_Time DESC"
    disasters = query(sql, tuple(params))
    return {"disasters": disasters}


@router.post("/generate")
def generate(body: GenerateRequest, user=Depends(writer)):
    scope = division_scope(user)
    _visible_disaster(body.disaster_id, scope)
    try:
        refreshed = None
        if body.refresh_coverage:
            cov = coverage_service.recalculate(body.disaster_id, user_id=user["User_ID"], scope=scope, source="allocation")
            refreshed = {"as_of": cov["as_of"], "summary": cov["summary"]}
        result = generate_plans(body.disaster_id, user["User_ID"], scope, body.min_critical_coverage)
        result["coverage_refreshed"] = refreshed
        return result
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))


@router.get("/plans")
def list_plans(disaster_id: str | None = None, user=Depends(staff)):
    scope = division_scope(user)
    if disaster_id:
        _visible_disaster(disaster_id, scope)
    return {"plans": get_plans(disaster_id, scope)}


@router.get("/plans/{plan_id}")
def plan_detail(plan_id: int, user=Depends(staff)):
    plans = get_plans(None, division_scope(user))
    plan = next((p for p in plans if int(p["Plan_ID"]) == plan_id), None)
    if not plan:
        raise HTTPException(404, "Allocation plan not found.")
    return plan


@router.post("/plans/{plan_id}/approve")
def approve(plan_id: int, user=Depends(writer)):
    try:
        return approve_plan(plan_id, user["User_ID"], division_scope(user))
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.post("/plans/{plan_id}/reject")
def reject(plan_id: int, user=Depends(writer)):
    try:
        return reject_plan(plan_id, user["User_ID"], division_scope(user))
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))
