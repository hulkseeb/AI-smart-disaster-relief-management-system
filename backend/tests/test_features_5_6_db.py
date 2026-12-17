"""Feature 5 + 6 integration tests against a REAL test database (see test_delivery_db.py for the setup).
Skipped unless RELIEF_TEST_DB is set."""
import os

import pytest

DB = os.getenv("RELIEF_TEST_DB")
pytestmark = pytest.mark.skipif(not DB, reason="set RELIEF_TEST_DB to run database tests")

if DB:
    from app.db import CFG
    CFG["database"] = DB
    from fastapi.testclient import TestClient
    from app.db import execute, query
    from app.main import app


def login(name):
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": name, "password": "admin123"}).status_code == 200
    return c


def fresh_task(admin, skill="Translation", people=1, zone="Z018"):
    r = admin.post("/api/matching/tasks", json={"zone_id": zone, "title": "Test task " + skill, "required_skill": skill,
                                                "urgency": 5, "people_needed": people, "disaster_id": "D012"})
    assert r.status_code == 200
    return r.json()["Task_ID"]


def test_assign_makes_volunteer_busy_and_complete_frees_them():
    admin = login("admin"); tid = fresh_task(admin, "Medical Support")
    best = admin.get(f"/api/matching/tasks/{tid}/candidates").json()["candidates"][0]
    r = admin.post(f"/api/matching/tasks/{tid}/assign", json={"volunteer_id": best["Volunteer_ID"]})
    assert r.status_code == 200 and r.json()["Task_Status"] == "Assigned"
    assert query("SELECT Availability FROM volunteer WHERE Volunteer_ID=%s", (best["Volunteer_ID"],))[0]["Availability"] == "Busy"
    assert admin.post(f"/api/matching/tasks/{tid}/assign", json={"volunteer_id": best["Volunteer_ID"]}).status_code == 409
    aid = r.json()["Assignment_ID"]
    assert admin.post(f"/api/matching/assignments/{aid}/complete").json()["Task_Status"] == "Done"
    assert query("SELECT Availability FROM volunteer WHERE Volunteer_ID=%s", (best["Volunteer_ID"],))[0]["Availability"] == "Available"


def test_busy_volunteer_is_never_offered_and_task_cannot_be_overstaffed():
    admin = login("admin"); tid = fresh_task(admin, "Medical Support", people=1)
    top = admin.get(f"/api/matching/tasks/{tid}/candidates").json()["candidates"]
    assert admin.post(f"/api/matching/tasks/{tid}/assign", json={"volunteer_id": top[0]["Volunteer_ID"]}).status_code == 200
    assert admin.post(f"/api/matching/tasks/{tid}/assign", json={"volunteer_id": top[1]["Volunteer_ID"]}).status_code == 409
    again = {c["Volunteer_ID"] for c in admin.get(f"/api/matching/tasks/{fresh_task(admin, 'Medical Support')}/candidates?limit=30").json()["candidates"]}
    assert top[0]["Volunteer_ID"] not in again
    aid = query("SELECT Assignment_ID FROM task_assignment WHERE Task_ID=%s AND Status='Accepted'", (tid,))[0]["Assignment_ID"]
    admin.post(f"/api/matching/assignments/{aid}/complete")


def test_volunteer_can_only_complete_own_assignment():
    admin = login("admin"); tid = fresh_task(admin, "Food Distribution", zone="Z018")
    vid = query("SELECT Volunteer_ID FROM app_user WHERE Username='volunteer1'")[0]["Volunteer_ID"]
    execute("UPDATE volunteer SET Availability='Available',Skill='Food Distribution' WHERE Volunteer_ID=%s", (vid,))
    r = admin.post(f"/api/matching/tasks/{tid}/assign", json={"volunteer_id": vid}); assert r.status_code == 200
    aid = r.json()["Assignment_ID"]
    me = login("volunteer1")
    assert any(t["Assignment_ID"] == aid for t in me.get("/api/matching/my-tasks").json()["tasks"])
    assert me.post("/api/matching/auto", json={}).status_code == 403
    assert me.post(f"/api/matching/my-tasks/{aid}/complete").status_code == 200


def test_auto_match_never_offers_a_volunteer_twice_and_reports_baseline():
    admin = login("admin")
    r = admin.post("/api/matching/auto", json={"disaster_id": "D012"}).json()
    assert r["smart"]["skill_match_rate"] == 100.0 and r["smart"]["avg_score"] >= r["baseline"]["avg_score"]
    assert not query("SELECT Volunteer_ID FROM task_assignment WHERE Status='Suggested' GROUP BY Volunteer_ID HAVING COUNT(*)>1")


def test_coordinator_sees_only_own_division_tasks():
    tasks = login("coord_sylhet").get("/api/matching/overview").json()["tasks"]
    assert tasks and {t["Division"] for t in tasks} == {"Sylhet"}
    other = query("SELECT t.Task_ID FROM volunteer_task t JOIN zone z USING(Zone_ID) WHERE z.Division<>'Sylhet' LIMIT 1")
    if other:
        assert login("coord_sylhet").get(f"/api/matching/tasks/{other[0]['Task_ID']}/candidates").status_code == 404


def test_timeline_is_scoped_and_newest_first_and_stream_needs_login():
    sy = login("coord_sylhet").get("/api/timeline").json()["events"]
    assert sy and all(e["zone"] is None or e["zone"] in {z["Zone_Name"] for z in query("SELECT Zone_Name FROM zone WHERE Division='Sylhet'")} for e in sy)
    times = [e["time"] for e in sy]; assert times == sorted(times, reverse=True)
    assert TestClient(app).get("/api/stream").status_code == 401
    assert TestClient(app).get("/api/timeline").status_code == 401


def test_timeline_shows_a_new_alert_immediately():
    admin = login("admin")
    # SHELTER_FULL on purpose: an UNREACHED_ZONE alert would disturb the Feature 3 duplicate-alert test
    execute("INSERT INTO alert (Zone_ID,Disaster_ID,Alert_Type,Severity,Message,Status) VALUES ('Z021','D012','SHELTER_FULL','Warning','pytest live alert','Resolved')")
    assert admin.get("/api/timeline").json()["events"][0]["detail"] == "pytest live alert"


def test_every_disaster_in_the_dropdown_loads_even_without_open_tasks():
    admin = login("admin")
    for d in admin.get("/api/matching/meta").json()["disasters"]:
        assert admin.get(f"/api/matching/overview?disaster_id={d['Disaster_ID']}").status_code == 200


def test_matching_a_disaster_without_open_tasks_is_a_clear_409_not_a_crash():
    admin = login("admin")
    empty = query("SELECT Disaster_ID FROM disaster WHERE Disaster_ID NOT IN (SELECT DISTINCT Disaster_ID FROM volunteer_task WHERE Disaster_ID IS NOT NULL AND Status IN ('Open','Assigned')) LIMIT 1")
    if not empty:
        pytest.skip("every disaster has open tasks")
    r = admin.post("/api/matching/auto", json={"disaster_id": empty[0]["Disaster_ID"]})
    assert r.status_code == 409 and "no open tasks" in r.json()["detail"]
