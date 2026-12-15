"""Feature 3: pure scoring and alert-decision tests (no database needed)."""
import copy

from app.services import coverage_service as cs
from app.services.escalation_service import decide

CFG = cs.load_config()


def zone(res, hours=0, reports=0, urgent=0, risk="Low"):
    return {"Resources": res, "Hours_Since_Last_Delivery": hours, "Open_Reports": reports, "Urgent_Reports": urgent, "Risk_Level": risk}


def r(rid, demand, delivered, transit=0):
    return {"Resource_ID": rid, "Demand": demand, "Delivered": delivered, "In_Transit": transit}


def test_fully_served_recent_zone_is_ok():                      # UZ-01
    s = cs.score_zone(zone([r("R001", 100, 100), r("R002", 50, 80)], hours=2, risk="Low"), CFG)
    assert s["Coverage_Ratio"] == 1.0 and s["Alert_Level"] == "OK" and s["Gap_Score"] < 30


def test_zone_with_no_delivery_is_critical():                   # UZ-02
    s = cs.score_zone(zone([r("R001", 100, 0), r("R002", 50, 0)], hours=90, reports=6, risk="High"), CFG)
    assert s["Coverage_Ratio"] == 0 and s["Alert_Level"] == "Critical"


def test_formula_matches_the_plan():
    s = cs.score_zone(zone([r("R001", 100, 0)], hours=36, reports=5, risk="High"), CFG)   # D=1 T=.5 E=.5 R=.8
    assert s["Gap_Score"] == round(100 * (0.5 * 1 + 0.25 * 0.5 + 0.15 * 0.5 + 0.10 * 0.8), 2)


def test_oversupply_of_one_resource_cannot_hide_a_shortage():
    s = cs.score_zone(zone([r("R001", 100, 10000), r("R002", 100, 0)]), CFG)
    assert s["Coverage_Ratio"] < 0.6 and s["Shortage"] > 0.4


def test_in_transit_is_not_counted_as_covered():
    assert cs.shortage([r("R001", 100, 0, transit=100)], CFG)[1] == 0


def test_no_forecast_gives_no_shortage_and_no_ratio():
    s = cs.score_zone(zone([], hours=0), CFG)
    assert s["Coverage_Ratio"] is None and s["Shortage"] == 0


def test_thresholds_and_config_validation():
    assert cs.classify(29.9, CFG) == "OK" and cs.classify(30, CFG) == "Watch" and cs.classify(60, CFG) == "Critical"
    bad = copy.deepcopy(CFG); bad["weights"]["risk"] = 0.5
    try:
        cs.validate_config(bad)
        assert False
    except ValueError:
        pass


def test_urgent_reports_escalate_a_low_score_zone():
    s = cs.score_zone(zone([r("R001", 100, 95)], hours=1, reports=3, urgent=3), CFG)
    assert s["Gap_Score"] < 60 and s["Alert_Level"] == "Critical" and s["Escalated"] and "urgency" in s["Escalation_Reason"]


def test_long_silence_with_unmet_demand_escalates():
    s = cs.score_zone(zone([r("R001", 100, 90)], hours=100), CFG)
    assert s["Escalated"] and s["Alert_Level"] == "Critical"


# ---- alert decisions (UZ-03 .. UZ-06)
def test_new_critical_zone_creates_alert():
    assert decide(None, {"score": 80, "level": "Critical"}, None, 15)["action"] == "create"


def test_repeat_run_does_not_duplicate_and_keeps_acknowledged_status():
    d = decide({"score": 80, "level": "Critical"}, {"score": 81, "level": "Critical"}, {"Severity": "Critical", "Status": "Acknowledged"}, 15)
    assert d["action"] == "update" and not d["reopen"]


def test_worsening_reopens_an_acknowledged_alert():
    d = decide({"score": 62, "level": "Critical"}, {"score": 85, "level": "Critical"}, {"Severity": "Critical", "Status": "Acknowledged"}, 15)
    assert d["reopen"]


def test_watch_zone_alerts_only_on_a_big_jump():
    assert decide({"score": 31, "level": "Watch"}, {"score": 35, "level": "Watch"}, None, 15)["action"] is None
    assert decide({"score": 31, "level": "Watch"}, {"score": 50, "level": "Watch"}, None, 15)["action"] == "create"


def test_recovered_zone_resolves_alert():                       # UZ-06
    assert decide({"score": 80, "level": "Critical"}, {"score": 10, "level": "OK"}, {"Severity": "Critical", "Status": "Open"}, 15)["action"] == "resolve"
