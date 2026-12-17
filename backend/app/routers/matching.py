"""Volunteer matching APIs (Feature 5)."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..auth import current_user, division_scope, writer
from ..db import query
from ..services import matching_service as svc
from ..services.access import user_volunteer

router = APIRouter(prefix="/api/matching", tags=["Volunteer Matching"])


class AutoRequest(BaseModel):
    disaster_id: str | None = Field(default=None, max_length=10)


class TaskRequest(BaseModel):
    zone_id: str = Field(max_length=10)
    title: str = Field(min_length=3, max_length=150)
    required_skill: str
    urgency: int = Field(ge=1, le=5)
    people_needed: int = Field(ge=1, le=50)
    disaster_id: str | None = Field(default=None, max_length=10)


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except svc.Conflict as exc:
        raise HTTPException(409, str(exc))
    except svc.Invalid as exc:
        raise HTTPException(422, str(exc))


def _disaster(disaster_id):
    if disaster_id:
        if not query("SELECT 1 FROM disaster WHERE Disaster_ID=%s", (disaster_id,)):
            raise HTTPException(404, "Disaster not found.")
        return disaster_id
    rows = query("SELECT Disaster_ID FROM disaster WHERE Status='Ongoing' ORDER BY Start_Time DESC LIMIT 1")
    if not rows:
        raise HTTPException(404, "There is no ongoing disaster.")
    return rows[0]["Disaster_ID"]


def _reader(user=Depends(current_user)):
    if user["Role"] not in ("Admin", "Coordinator", "NGO_Officer"):
        raise HTTPException(403, "Your role cannot view volunteer matching.")
    return user


def _volunteer_user(user=Depends(current_user)):
    if user["Role"] != "Volunteer":
        raise HTTPException(403, "Only volunteers have a task list.")
    vid, _ = user_volunteer(user)
    if not vid:
        raise HTTPException(403, "No volunteer profile is linked to your account.")
    return vid


@router.get("/meta")
def meta(user=Depends(current_user)):
    if user["Role"] == "Victim":
        raise HTTPException(403, "Not available for victim accounts")
    disasters = query("SELECT Disaster_ID,Disaster_Name,Status FROM disaster WHERE Disaster_ID IN (SELECT DISTINCT Disaster_ID FROM volunteer_task WHERE Disaster_ID IS NOT NULL) "
                      "ORDER BY (Status='Ongoing') DESC, Start_Time DESC")
    zones = query("SELECT Zone_ID,Zone_Name,Division FROM zone ORDER BY Zone_Name")
    scope = division_scope(user)
    if scope:
        zones = [z for z in zones if z["Division"] in scope.split(",")]
    return {"skills": svc.SKILLS, "disasters": disasters, "zones": zones}


@router.get("/overview")
def overview(disaster_id: str | None = None, user=Depends(_reader)):
    return _call(svc.overview, _disaster(disaster_id), division_scope(user))


@router.post("/auto")
def auto(body: AutoRequest, user=Depends(writer)):
    return _call(svc.auto_match, _disaster(body.disaster_id), division_scope(user))


@router.post("/tasks")
def create_task(body: TaskRequest, user=Depends(writer)):
    return _call(svc.create_task, user["User_ID"], body.zone_id, body.title, body.required_skill, body.urgency,
                 body.people_needed, body.disaster_id or _disaster(None), None, division_scope(user))


# fixed paths before /{id} paths
@router.get("/my-tasks")
def my_tasks(volunteer_id: str = Depends(_volunteer_user)):
    return {"volunteer_id": volunteer_id, "tasks": svc.my_tasks(volunteer_id)}


@router.post("/my-tasks/{assignment_id}/complete")
def complete_mine(assignment_id: int, volunteer_id: str = Depends(_volunteer_user)):
    return _call(svc.complete, assignment_id, None, volunteer_id)


@router.get("/tasks/{task_id}/candidates")
def candidates(task_id: int, limit: int = 10, user=Depends(_reader)):
    return _call(svc.candidates, task_id, division_scope(user), limit)


@router.get("/tasks/{task_id}/assignments")
def assignments(task_id: int, user=Depends(_reader)):
    return {"assignments": _call(svc.assignments_for, task_id, division_scope(user))}


@router.post("/tasks/{task_id}/suggest")
def suggest(task_id: int, user=Depends(writer)):
    return _call(svc.suggest_for_task, task_id, division_scope(user))


class AssignRequest(BaseModel):
    volunteer_id: str = Field(min_length=1, max_length=10)


@router.post("/tasks/{task_id}/assign")
def assign(task_id: int, body: AssignRequest, user=Depends(writer)):
    return _call(svc.assign_volunteer, task_id, body.volunteer_id, division_scope(user))


@router.post("/assignments/{assignment_id}/accept")
def accept(assignment_id: int, user=Depends(writer)):
    return _call(svc.accept, assignment_id, division_scope(user))


@router.post("/assignments/{assignment_id}/decline")
def decline(assignment_id: int, user=Depends(writer)):
    return _call(svc.decline, assignment_id, division_scope(user))


@router.post("/assignments/{assignment_id}/complete")
def complete(assignment_id: int, user=Depends(writer)):
    return _call(svc.complete, assignment_id, division_scope(user))
