"""Skill and distance-based volunteer matching (Feature 5).

Match score for one volunteer and one task (maximum 100). The breakdown is stored in
task_assignment.Score_Detail in the same text format as the seed data:
    skill 40 + distance 25.2 + availability 20 + vehicle 5

    skill         40 exact skill match, 20 related skill (e.g. First Aid for a Medical Support task), 0 otherwise
    distance      30 x max(0, 1 - km / 60), straight-line km from the volunteer to the task location
    availability  20 when the volunteer is Available (Busy volunteers are not offered at all)
    vehicle       10 truck, 10 boat for boat tasks, 10 boat/truck for transport tasks, 5 motorbike, 0 none

Urgency is not part of the 0-100 score. It decides the ORDER in which tasks are served: when the system
matches every open task at once, the most urgent task picks its volunteers first, and a volunteer is never
offered to two tasks in the same run. Volunteers more than 100 km away or without any usable skill are not
eligible.

The scoring and matching functions are pure (no database) so they can be unit tested. The database layer
below loads the rows, stores the suggestions and runs the assignment workflow:
    Suggested  ->  Accepted (coordinator assigns; volunteer becomes Busy)  ->  Completed (volunteer free again)
                \->  Declined
"""
from __future__ import annotations

import math
from contextlib import contextmanager
from datetime import datetime, timedelta

import pymysql

from ..db import CFG, query

# ---------------------------------------------------------------- scoring constants
SKILL_EXACT, SKILL_RELATED = 40, 20
DISTANCE_POINTS, DISTANCE_RADIUS_KM = 30.0, 60.0
AVAILABLE_POINTS = 20
MAX_ELIGIBLE_KM = 100.0
RELATED_SKILLS = {
    "First Aid": {"Medical Support"}, "Medical Support": {"First Aid"},
    "Rescue": {"Boat Operation", "Fire Rescue"}, "Boat Operation": {"Rescue"}, "Fire Rescue": {"Rescue"},
    "Food Distribution": {"Logistics"}, "Logistics": {"Food Distribution", "Shelter Management"},
    "Shelter Management": {"Logistics"},
}
BOAT_TASKS = {"Boat Operation", "Rescue"}
SKILLS = ["Boat Operation", "Rescue", "Fire Rescue", "First Aid", "Medical Support", "Food Distribution",
          "Logistics", "Shelter Management", "Translation"]


class Conflict(Exception):
    """Valid request, wrong state (HTTP 409)."""


class Invalid(Exception):
    """Bad input (HTTP 422)."""


# ---------------------------------------------------------------- pure scoring
def haversine_km(lat1, lon1, lat2, lon2):
    if None in (lat1, lon1, lat2, lon2):
        return None
    p = math.pi / 180
    a = math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(a))


def skill_match(required, skill):
    if not required or not skill:
        return "none"
    if required == skill:
        return "exact"
    return "related" if skill in RELATED_SKILLS.get(required, ()) else "none"


def vehicle_points(vehicle, required):
    v = (vehicle or "None").strip().lower()
    if v == "boat":
        return 10
    if v == "truck":
        return 10 if required not in BOAT_TASKS else 0
    if v == "motorbike":
        return 5 if required not in BOAT_TASKS else 0
    return 0


def score_candidate(task, vol):
    """Score one volunteer for one task. task/vol need lat/lon, Required_Skill / Skill, Availability, Has_Vehicle."""
    km = haversine_km(_f(vol.get("Latitude")), _f(vol.get("Longitude")), _f(task.get("Latitude")), _f(task.get("Longitude")))
    match = skill_match(task.get("Required_Skill"), vol.get("Skill"))
    skill = SKILL_EXACT if match == "exact" else SKILL_RELATED if match == "related" else 0
    distance = 0.0 if km is None else round(DISTANCE_POINTS * max(0.0, 1 - km / DISTANCE_RADIUS_KM), 1)
    available = AVAILABLE_POINTS if vol.get("Availability") == "Available" else 0
    vehicle = vehicle_points(vol.get("Has_Vehicle"), task.get("Required_Skill"))
    total = round(skill + distance + available + vehicle, 1)
    reason = None
    if vol.get("Availability") != "Available":
        reason = "volunteer is busy"
    elif match == "none":
        reason = "no matching skill"
    elif km is None or km > MAX_ELIGIBLE_KM:
        reason = "too far away" if km is not None else "no location known"
    return {"Volunteer_ID": vol["Volunteer_ID"], "Full_Name": vol.get("Full_Name"), "Skill": vol.get("Skill"),
            "Has_Vehicle": vol.get("Has_Vehicle"), "Zone_ID": vol.get("Zone_ID"), "Phone": vol.get("Phone"),
            "Latitude": _f(vol.get("Latitude")), "Longitude": _f(vol.get("Longitude")),
            "Match_Score": total, "Skill_Match": match, "Distance_Km": None if km is None else round(km, 1),
            "Components": {"skill": skill, "distance": distance, "availability": available, "vehicle": vehicle},
            "Score_Detail": f"skill {skill} + distance {distance} + availability {available} + vehicle {vehicle}",
            "Eligible": reason is None, "Ineligible_Reason": reason}


def explain(task, c):
    """One plain-language sentence for the coordinator."""
    parts = []
    parts.append({"exact": f"Has the exact skill ({c['Skill']})", "related": f"Has a related skill ({c['Skill']}) for {task.get('Required_Skill')}",
                  "none": "No matching skill"}[c["Skill_Match"]] + f" (+{c['Components']['skill']})")
    if c["Distance_Km"] is not None:
        parts.append(f"{c['Distance_Km']} km from the task (+{c['Components']['distance']})")
    parts.append(f"available now (+{c['Components']['availability']})" if c["Components"]["availability"] else "currently busy")
    if c["Components"]["vehicle"]:
        parts.append(f"has a {str(c['Has_Vehicle']).lower()} (+{c['Components']['vehicle']})")
    return ", ".join(parts) + "."


def rank_candidates(task, volunteers, limit=10, exclude=()):
    scored = [score_candidate(task, v) for v in volunteers if v["Volunteer_ID"] not in exclude]
    eligible = [c for c in scored if c["Eligible"]]
    eligible.sort(key=lambda c: (-c["Match_Score"], c["Distance_Km"] if c["Distance_Km"] is not None else 1e9, c["Volunteer_ID"]))
    return eligible[:limit]


def task_priority(t):
    """Most urgent first, then the earliest deadline, then the oldest task."""
    return (-int(t.get("Urgency") or 3), t.get("Due_At") or datetime.max, t.get("Created_At") or datetime.max, t["Task_ID"])


def smart_match(tasks, volunteers, needed):
    """Serve tasks in priority order. Each task takes its best still-free volunteers. needed: {task_id: slots}.
    Returns {task_id: [candidate, ...]}."""
    taken, result = set(), {}
    for task in sorted(tasks, key=task_priority):
        slots = needed.get(task["Task_ID"], 0)
        if slots <= 0:
            continue
        picks = rank_candidates(task, volunteers, limit=slots, exclude=taken)
        taken.update(p["Volunteer_ID"] for p in picks)
        result[task["Task_ID"]] = picks
    return result


def nearest_baseline(tasks, volunteers, needed):
    """Baseline for the evaluation: same task order, but simply the nearest free volunteer (skills ignored)."""
    taken, result = set(), {}
    for task in sorted(tasks, key=task_priority):
        slots = needed.get(task["Task_ID"], 0)
        if slots <= 0:
            continue
        free = [score_candidate(task, v) for v in volunteers if v["Volunteer_ID"] not in taken and v.get("Availability") == "Available"]
        free = [c for c in free if c["Distance_Km"] is not None and c["Distance_Km"] <= MAX_ELIGIBLE_KM]
        free.sort(key=lambda c: (c["Distance_Km"], c["Volunteer_ID"]))
        picks = free[:slots]
        taken.update(p["Volunteer_ID"] for p in picks)
        result[task["Task_ID"]] = picks
    return result


def summarize(result, needed):
    picks = [c for v in result.values() for c in v]
    wanted = sum(needed.get(t, 0) for t in result)
    n = len(picks)
    return {"slots_wanted": wanted, "slots_filled": n,
            "fill_rate": round(n / wanted * 100, 1) if wanted else 0.0,
            "avg_score": round(sum(c["Match_Score"] for c in picks) / n, 1) if n else 0.0,
            "avg_distance_km": round(sum(c["Distance_Km"] for c in picks if c["Distance_Km"] is not None) / n, 1) if n else 0.0,
            "skill_match_rate": round(sum(1 for c in picks if c["Skill_Match"] != "none") / n * 100, 1) if n else 0.0,
            "exact_skill_rate": round(sum(1 for c in picks if c["Skill_Match"] == "exact") / n * 100, 1) if n else 0.0}


def _f(v):
    return None if v is None else float(v)


# ---------------------------------------------------------------- database layer
@contextmanager
def _tx():
    conn = pymysql.connect(**{**CFG, "autocommit": False})
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


TASK_SQL = """SELECT t.Task_ID,t.Zone_ID,z.Zone_Name,z.Division,t.Disaster_ID,t.Title,t.Required_Skill,t.Urgency,t.People_Needed,
                     COALESCE(t.Latitude,z.Latitude) AS Latitude, COALESCE(t.Longitude,z.Longitude) AS Longitude,
                     t.Status,t.Created_At,t.Due_At,
                     (SELECT COUNT(*) FROM task_assignment a WHERE a.Task_ID=t.Task_ID AND a.Status='Accepted')  AS Accepted,
                     (SELECT COUNT(*) FROM task_assignment a WHERE a.Task_ID=t.Task_ID AND a.Status='Completed') AS Completed,
                     (SELECT COUNT(*) FROM task_assignment a WHERE a.Task_ID=t.Task_ID AND a.Status='Suggested') AS Suggested
              FROM volunteer_task t JOIN zone z ON z.Zone_ID=t.Zone_ID WHERE 1=1"""


def _tasks(where="", params=(), scope=None):
    sql, p = TASK_SQL + where, list(params)
    if scope:
        sql += " AND FIND_IN_SET(z.Division,%s)"
        p.append(scope)
    rows = list(query(sql, tuple(p)))     # query() returns an empty TUPLE when nothing matches; callers sort the result
    for r in rows:
        r["Latitude"], r["Longitude"] = _f(r["Latitude"]), _f(r["Longitude"])
        r["Staffed"] = int(r["Accepted"]) + int(r["Completed"])
        r["Slots_Open"] = max(0, int(r["People_Needed"]) - r["Staffed"])
    return rows


def _volunteers(available_only=True):
    sql = "SELECT Volunteer_ID,Full_Name,Phone,Zone_ID,Skill,Availability,Has_Vehicle,Latitude,Longitude FROM volunteer"
    if available_only:
        sql += " WHERE Availability='Available'"
    return query(sql)


def _one_task(task_id, scope=None):
    rows = _tasks(" AND t.Task_ID=%s", (task_id,), scope)
    if not rows:
        raise LookupError("Task not found.")
    return rows[0]


def overview(disaster_id, scope=None):
    tasks = _tasks(" AND t.Disaster_ID=%s AND t.Status IN ('Open','Assigned','InProgress')", (disaster_id,), scope)
    tasks.sort(key=task_priority)
    vols = _volunteers(False)
    available = sum(1 for v in vols if v["Availability"] == "Available")
    top = {r["Task_ID"]: r for r in query("""SELECT a.Task_ID,a.Volunteer_ID,v.Full_Name,a.Match_Score FROM task_assignment a
                                             JOIN volunteer v ON v.Volunteer_ID=a.Volunteer_ID WHERE a.Status='Suggested'
                                               AND a.Match_Score=(SELECT MAX(b.Match_Score) FROM task_assignment b WHERE b.Task_ID=a.Task_ID AND b.Status='Suggested')""")}
    for t in tasks:
        best = top.get(t["Task_ID"])
        t["Top_Suggestion"] = {"Volunteer_ID": best["Volunteer_ID"], "Full_Name": best["Full_Name"], "Match_Score": float(best["Match_Score"])} if best else None
    open_tasks = [t for t in tasks if t["Slots_Open"] > 0]
    return {"disaster_id": disaster_id, "tasks": tasks,
            "stats": {"open_tasks": len(open_tasks), "open_slots": sum(t["Slots_Open"] for t in open_tasks),
                      "urgent_open": sum(1 for t in open_tasks if int(t["Urgency"]) >= 4),
                      "assigned_tasks": sum(1 for t in tasks if t["Slots_Open"] == 0),
                      "volunteers_total": len(vols), "volunteers_available": available}}


def candidates(task_id, scope=None, limit=10):
    task = _one_task(task_id, scope)
    handled = {r["Volunteer_ID"] for r in query("SELECT Volunteer_ID FROM task_assignment WHERE Task_ID=%s AND Status IN ('Accepted','Completed','Declined')", (task_id,))}
    suggested = {r["Volunteer_ID"]: r["Assignment_ID"] for r in query("SELECT Assignment_ID,Volunteer_ID FROM task_assignment WHERE Task_ID=%s AND Status='Suggested'", (task_id,))}
    vols = _volunteers(True)
    ranked = rank_candidates(task, vols, limit=max(1, min(limit, 30)), exclude=handled)
    for c in ranked:
        c["Explanation"] = explain(task, c)
        c["Assignment_ID"] = suggested.get(c["Volunteer_ID"])
    all_scored = [score_candidate(task, v) for v in vols if v["Volunteer_ID"] not in handled]
    return {"task": task, "candidates": ranked,
            "excluded": {"busy": len(_volunteers(False)) - len(vols),
                         "no_skill": sum(1 for c in all_scored if c["Ineligible_Reason"] == "no matching skill"),
                         "too_far": sum(1 for c in all_scored if c["Ineligible_Reason"] == "too far away")}}


def assignments_for(task_id, scope=None):
    _one_task(task_id, scope)
    rows = query("""SELECT a.Assignment_ID,a.Task_ID,a.Volunteer_ID,v.Full_Name,v.Phone,v.Skill,a.Match_Score,a.Score_Detail,a.Status,a.Assigned_At
                    FROM task_assignment a JOIN volunteer v ON v.Volunteer_ID=a.Volunteer_ID WHERE a.Task_ID=%s
                    ORDER BY FIELD(a.Status,'Accepted','Suggested','Completed','Declined'), a.Match_Score DESC""", (task_id,))
    for r in rows:
        r["Match_Score"] = None if r["Match_Score"] is None else float(r["Match_Score"])
    return rows


def _store(cur, task_id, picks):
    for c in picks:
        cur.execute("""INSERT INTO task_assignment (Task_ID,Volunteer_ID,Match_Score,Score_Detail,Status)
                       VALUES (%s,%s,%s,%s,'Suggested')
                       ON DUPLICATE KEY UPDATE Match_Score=VALUES(Match_Score),Score_Detail=VALUES(Score_Detail),Assigned_At=NOW()""",
                    (task_id, c["Volunteer_ID"], c["Match_Score"], c["Score_Detail"]))


def suggest_for_task(task_id, scope=None, alternates=2):
    """Store the best candidates for ONE task as Suggested rows (the slots it still needs, plus alternates)."""
    task = _one_task(task_id, scope)
    if task["Status"] in ("Done",) or task["Slots_Open"] == 0:
        raise Conflict("This task is already fully staffed.")
    handled = {r["Volunteer_ID"] for r in query("SELECT Volunteer_ID FROM task_assignment WHERE Task_ID=%s AND Status IN ('Accepted','Completed','Declined')", (task_id,))}
    picks = rank_candidates(task, _volunteers(True), limit=task["Slots_Open"] + alternates, exclude=handled)
    with _tx() as cur:
        cur.execute("DELETE FROM task_assignment WHERE Task_ID=%s AND Status='Suggested'", (task_id,))
        _store(cur, task_id, picks)
    return {"task_id": task_id, "suggested": len(picks), "slots_open": task["Slots_Open"]}


def assign_volunteer(task_id, volunteer_id, scope=None):
    """Coordinator picks any volunteer from the ranked list: score them, store the offer, then accept it."""
    task = _one_task(task_id, scope)
    vol = next((v for v in _volunteers(False) if v["Volunteer_ID"] == volunteer_id), None)
    if not vol:
        raise LookupError("Volunteer not found.")
    c = score_candidate(task, vol)
    if not c["Eligible"]:
        raise Conflict(f"This volunteer can not be assigned: {c['Ineligible_Reason']}.")
    prior = query("SELECT Status FROM task_assignment WHERE Task_ID=%s AND Volunteer_ID=%s", (task_id, volunteer_id))
    if prior and prior[0]["Status"] in ("Accepted", "Completed"):
        raise Conflict("This volunteer is already assigned to this task.")
    with _tx() as cur:
        cur.execute("""INSERT INTO task_assignment (Task_ID,Volunteer_ID,Match_Score,Score_Detail,Status) VALUES (%s,%s,%s,%s,'Suggested')
                       ON DUPLICATE KEY UPDATE Match_Score=VALUES(Match_Score),Score_Detail=VALUES(Score_Detail),Status='Suggested'""",
                    (task_id, volunteer_id, c["Match_Score"], c["Score_Detail"]))
        cur.execute("SELECT Assignment_ID FROM task_assignment WHERE Task_ID=%s AND Volunteer_ID=%s", (task_id, volunteer_id))
        assignment_id = cur.fetchone()["Assignment_ID"]
    return accept(assignment_id, scope)


def auto_match(disaster_id, scope=None):
    """Match every open task at once (most urgent first, nobody offered twice) and compare with the nearest-volunteer baseline."""
    every = _tasks(" AND t.Disaster_ID=%s AND t.Status IN ('Open','Assigned','InProgress')", (disaster_id,), scope)
    tasks = [t for t in every if t["Slots_Open"] > 0]
    staffed = [t["Task_ID"] for t in every if t["Slots_Open"] == 0]
    if not tasks:
        raise Conflict("There are no open tasks to match for this disaster.")
    needed = {t["Task_ID"]: t["Slots_Open"] for t in tasks}
    vols = _volunteers(True)
    smart = smart_match(tasks, vols, needed)
    base = nearest_baseline(tasks, vols, needed)
    with _tx() as cur:
        for task_id in staffed:   # old offers on tasks that are already fully staffed are stale
            cur.execute("DELETE FROM task_assignment WHERE Task_ID=%s AND Status='Suggested'", (task_id,))
        for t in tasks:
            cur.execute("DELETE FROM task_assignment WHERE Task_ID=%s AND Status='Suggested'", (t["Task_ID"],))
            _store(cur, t["Task_ID"], smart.get(t["Task_ID"], []))
    unfilled = [{"Task_ID": t["Task_ID"], "Title": t["Title"], "Urgency": t["Urgency"], "Missing": needed[t["Task_ID"]] - len(smart.get(t["Task_ID"], []))}
                for t in sorted(tasks, key=task_priority) if len(smart.get(t["Task_ID"], [])) < needed[t["Task_ID"]]]
    return {"disaster_id": disaster_id, "tasks_matched": len([t for t in smart.values() if t]), "tasks_total": len(tasks),
            "smart": summarize(smart, needed), "baseline": summarize(base, needed), "unfilled": unfilled}


# ---- assignment workflow
def _recompute_task(cur, task_id):
    cur.execute("""SELECT t.People_Needed, SUM(a.Status='Accepted') AS acc, SUM(a.Status='Completed') AS done
                   FROM volunteer_task t LEFT JOIN task_assignment a ON a.Task_ID=t.Task_ID WHERE t.Task_ID=%s GROUP BY t.People_Needed""", (task_id,))
    r = cur.fetchone()
    needed, acc, done = int(r["People_Needed"]), int(r["acc"] or 0), int(r["done"] or 0)
    status = "Done" if done >= needed else "Assigned" if acc + done >= needed else "Open"
    cur.execute("UPDATE volunteer_task SET Status=%s WHERE Task_ID=%s", (status, task_id))
    if status != "Open":   # fully staffed or finished: withdraw the alternate offers that are no longer needed
        cur.execute("DELETE FROM task_assignment WHERE Task_ID=%s AND Status='Suggested'", (task_id,))
    return status


def _free_if_idle(cur, volunteer_id):
    cur.execute("SELECT COUNT(*) AS n FROM task_assignment WHERE Volunteer_ID=%s AND Status='Accepted'", (volunteer_id,))
    if int(cur.fetchone()["n"]) == 0:
        cur.execute("UPDATE volunteer SET Availability='Available' WHERE Volunteer_ID=%s", (volunteer_id,))


def _lock_assignment(cur, assignment_id, scope):
    sql = """SELECT a.*,t.People_Needed,t.Status AS Task_Status,z.Division FROM task_assignment a
             JOIN volunteer_task t ON t.Task_ID=a.Task_ID JOIN zone z ON z.Zone_ID=t.Zone_ID WHERE a.Assignment_ID=%s FOR UPDATE"""
    cur.execute(sql, (assignment_id,))
    a = cur.fetchone()
    if not a or (scope and a["Division"] not in scope.split(",")):
        raise LookupError("Assignment not found.")
    return a


def accept(assignment_id, scope=None):
    """Coordinator assigns the suggested volunteer to the task."""
    with _tx() as cur:
        a = _lock_assignment(cur, assignment_id, scope)
        if a["Status"] != "Suggested":
            raise Conflict(f"This assignment is already {a['Status'].lower()}.")
        if a["Task_Status"] == "Done":
            raise Conflict("The task is already done.")
        cur.execute("SELECT Availability FROM volunteer WHERE Volunteer_ID=%s FOR UPDATE", (a["Volunteer_ID"],))
        if cur.fetchone()["Availability"] != "Available":
            raise Conflict("This volunteer is busy with another task.")
        cur.execute("SELECT COUNT(*) AS n FROM task_assignment WHERE Task_ID=%s AND Status IN ('Accepted','Completed')", (a["Task_ID"],))
        if int(cur.fetchone()["n"]) >= int(a["People_Needed"]):
            raise Conflict("This task already has all the volunteers it needs.")
        cur.execute("UPDATE task_assignment SET Status='Accepted',Assigned_At=NOW() WHERE Assignment_ID=%s", (assignment_id,))
        cur.execute("UPDATE volunteer SET Availability='Busy' WHERE Volunteer_ID=%s", (a["Volunteer_ID"],))
        # the volunteer is now taken: their other pending offers are withdrawn
        cur.execute("DELETE FROM task_assignment WHERE Volunteer_ID=%s AND Status='Suggested' AND Assignment_ID<>%s", (a["Volunteer_ID"], assignment_id))
        status = _recompute_task(cur, a["Task_ID"])
    return {"Assignment_ID": assignment_id, "Status": "Accepted", "Task_Status": status, "Volunteer_ID": a["Volunteer_ID"]}


def decline(assignment_id, scope=None):
    with _tx() as cur:
        a = _lock_assignment(cur, assignment_id, scope)
        if a["Status"] != "Suggested":
            raise Conflict(f"This assignment is already {a['Status'].lower()}.")
        cur.execute("UPDATE task_assignment SET Status='Declined' WHERE Assignment_ID=%s", (assignment_id,))
    return {"Assignment_ID": assignment_id, "Status": "Declined"}


def complete(assignment_id, scope=None, volunteer_id=None):
    """Mark the work finished (by the coordinator, or by the volunteer for their own assignment)."""
    with _tx() as cur:
        a = _lock_assignment(cur, assignment_id, scope)
        if volunteer_id is not None and a["Volunteer_ID"] != volunteer_id:
            raise LookupError("Assignment not found.")
        if a["Status"] != "Accepted":
            raise Conflict("Only an accepted assignment can be completed.")
        cur.execute("UPDATE task_assignment SET Status='Completed' WHERE Assignment_ID=%s", (assignment_id,))
        _free_if_idle(cur, a["Volunteer_ID"])
        status = _recompute_task(cur, a["Task_ID"])
    return {"Assignment_ID": assignment_id, "Status": "Completed", "Task_Status": status}


def create_task(user_id, zone_id, title, skill, urgency, people, disaster_id=None, due_hours=None, scope=None):
    title = (title or "").strip()
    if len(title) < 3 or len(title) > 150:
        raise Invalid("Give the task a title of 3 to 150 characters.")
    if skill not in SKILLS:
        raise Invalid("Choose one of the known skills.")
    if not 1 <= int(urgency) <= 5:
        raise Invalid("Urgency must be 1 (low) to 5 (critical).")
    if not 1 <= int(people) <= 50:
        raise Invalid("People needed must be between 1 and 50.")
    z = query("SELECT Zone_ID,Division,Latitude,Longitude FROM zone WHERE Zone_ID=%s", (zone_id,))
    if not z or (scope and z[0]["Division"] not in scope.split(",")):
        raise LookupError("Zone not found.")
    if disaster_id and not query("SELECT 1 FROM disaster WHERE Disaster_ID=%s", (disaster_id,)):
        raise Invalid("Unknown disaster.")
    hours = int(due_hours) if due_hours else 6 * (6 - int(urgency))   # more urgent = sooner deadline
    with _tx() as cur:
        cur.execute("""INSERT INTO volunteer_task (Zone_ID,Disaster_ID,Title,Required_Skill,Urgency,People_Needed,Latitude,Longitude,Status,Due_At)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'Open',%s)""",
                    (zone_id, disaster_id, title, skill, int(urgency), int(people), z[0]["Latitude"], z[0]["Longitude"],
                     datetime.now() + timedelta(hours=hours)))
        task_id = cur.lastrowid
    return {"Task_ID": task_id}


def my_tasks(volunteer_id):
    rows = query("""SELECT a.Assignment_ID,a.Status AS Assignment_Status,a.Match_Score,a.Assigned_At,t.Task_ID,t.Title,t.Required_Skill,t.Urgency,
                           t.Due_At,z.Zone_Name FROM task_assignment a JOIN volunteer_task t ON t.Task_ID=a.Task_ID JOIN zone z ON z.Zone_ID=t.Zone_ID
                    WHERE a.Volunteer_ID=%s AND a.Status IN ('Accepted','Completed') ORDER BY (a.Status='Accepted') DESC, a.Assigned_At DESC LIMIT 30""", (volunteer_id,))
    for r in rows:
        r["Match_Score"] = None if r["Match_Score"] is None else float(r["Match_Score"])
    return rows
