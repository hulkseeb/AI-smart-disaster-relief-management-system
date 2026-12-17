"""Feature 5: scoring and matching rules (no database needed)."""
from datetime import datetime, timedelta

from app.services import matching_service as m


def task(tid=1, skill="Medical Support", urgency=3, need=1, lat=24.9, lon=91.8, due_h=24):
    return {"Task_ID": tid, "Required_Skill": skill, "Urgency": urgency, "Slots_Open": need, "Latitude": lat, "Longitude": lon,
            "Due_At": datetime(2026, 11, 1) + timedelta(hours=due_h), "Created_At": datetime(2026, 11, 1), "Title": f"T{tid}"}


def vol(vid="V1", skill="Medical Support", lat=24.9, lon=91.8, avail="Available", vehicle="None"):
    return {"Volunteer_ID": vid, "Full_Name": vid, "Skill": skill, "Latitude": lat, "Longitude": lon, "Availability": avail, "Has_Vehicle": vehicle}


def km_north(km):
    return 24.9 + km / 111.19


def test_distance_points_follow_the_seed_formula():
    assert m.score_candidate(task(), vol(lat=24.9))["Components"]["distance"] == 30.0
    assert m.score_candidate(task(), vol(lat=km_north(30)))["Components"]["distance"] == 15.0
    assert m.score_candidate(task(), vol(lat=km_north(60)))["Components"]["distance"] == 0.0
    # seed example: 9.6 km -> 25.2 points
    assert m.score_candidate(task(), vol(lat=km_north(9.6)))["Components"]["distance"] == 25.2


def test_exact_skill_beats_related_beats_none():
    t = task(skill="Medical Support")
    exact, related, none = (m.score_candidate(t, vol(skill=s)) for s in ("Medical Support", "First Aid", "Translation"))
    assert exact["Components"]["skill"] == 40 and related["Components"]["skill"] == 20 and none["Components"]["skill"] == 0
    assert exact["Match_Score"] > related["Match_Score"] > none["Match_Score"]
    assert not none["Eligible"] and none["Ineligible_Reason"] == "no matching skill"


def test_busy_and_far_volunteers_are_not_offered():
    assert m.score_candidate(task(), vol(avail="Busy"))["Ineligible_Reason"] == "volunteer is busy"
    assert m.score_candidate(task(), vol(lat=km_north(150)))["Ineligible_Reason"] == "too far away"
    assert m.rank_candidates(task(), [vol("A", avail="Busy"), vol("B", skill="Translation"), vol("C")])[0]["Volunteer_ID"] == "C"


def test_vehicle_points():
    assert m.vehicle_points("Truck", "Logistics") == 10 and m.vehicle_points("Motorbike", "Logistics") == 5
    assert m.vehicle_points("Boat", "Boat Operation") == 10 and m.vehicle_points("Truck", "Boat Operation") == 0
    assert m.vehicle_points("None", "Logistics") == 0


def test_score_detail_text_matches_the_database_format():
    c = m.score_candidate(task(), vol(lat=km_north(9.6), vehicle="Motorbike"))
    assert c["Score_Detail"] == "skill 40 + distance 25.2 + availability 20 + vehicle 5" and c["Match_Score"] == 90.2


def test_ranking_prefers_higher_score_then_closer():
    ranked = m.rank_candidates(task(), [vol("far", lat=km_north(40)), vol("near", lat=km_north(5)), vol("related", skill="First Aid", lat=km_north(1))])
    assert [c["Volunteer_ID"] for c in ranked] == ["near", "far", "related"]


def test_most_urgent_task_picks_first_and_nobody_is_offered_twice():
    urgent, calm = task(1, urgency=5), task(2, urgency=2)
    best, second = vol("best", lat=km_north(1)), vol("second", lat=km_north(20))
    res = m.smart_match([calm, urgent], [second, best], {1: 1, 2: 1})
    assert res[1][0]["Volunteer_ID"] == "best" and res[2][0]["Volunteer_ID"] == "second"
    ids = [c["Volunteer_ID"] for picks in res.values() for c in picks]
    assert len(ids) == len(set(ids))


def test_task_gets_at_most_the_slots_it_needs_and_unfilled_when_no_skill():
    res = m.smart_match([task(1, need=2), task(2, skill="Translation", need=1)], [vol("a"), vol("b"), vol("c")], {1: 2, 2: 1})
    assert len(res[1]) == 2 and res[2] == []


def test_equal_urgency_is_decided_by_deadline():
    early, late = task(1, urgency=4, due_h=2), task(2, urgency=4, due_h=48)
    assert [t["Task_ID"] for t in sorted([late, early], key=m.task_priority)] == [1, 2]


def test_smart_matching_beats_nearest_baseline_on_skill():
    tasks = [task(1, skill="Boat Operation"), task(2, skill="Medical Support", lat=km_north(3))]
    vols = [vol("nearest_wrong", skill="Translation", lat=24.9), vol("boat", skill="Boat Operation", lat=km_north(10), vehicle="Boat"),
            vol("medic", skill="Medical Support", lat=km_north(8))]
    need = {1: 1, 2: 1}
    smart, base = m.summarize(m.smart_match(tasks, vols, need), need), m.summarize(m.nearest_baseline(tasks, vols, need), need)
    assert smart["skill_match_rate"] == 100.0 and base["skill_match_rate"] < 100.0 and smart["avg_score"] > base["avg_score"]


def test_explanation_is_plain_language():
    t = task(); c = m.score_candidate(t, vol(lat=km_north(4), vehicle="Motorbike"))
    text = m.explain(t, c)
    assert "exact skill" in text and "km from the task" in text and "available now" in text and "motorbike" in text


def test_overview_of_a_disaster_with_no_tasks_does_not_crash(monkeypatch):
    """The database layer returns an empty TUPLE for no rows; this used to crash with 'tuple has no attribute sort'."""
    monkeypatch.setattr(m, "query", lambda *a, **k: ())
    o = m.overview("D-NONE")
    assert o["tasks"] == [] and o["stats"]["open_tasks"] == 0 and o["stats"]["volunteers_total"] == 0
