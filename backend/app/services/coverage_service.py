"""Coverage gap scoring for unreached zones (Feature 3, steps 1-8 and 11).

For every affected zone z:
    D = demand shortage      = 1 - weighted coverage, where coverage of one resource = min(delivered / forecast, 1)
    T = delivery inactivity  = min(hours since last confirmed delivery / 72, 1)
    E = emergency pressure   = min(open emergency reports / 10, 1)
    R = zone risk            = Low 0.2, Medium 0.5, High 0.8, Critical 1.0
    Gap score G = 100 * (0.50 D + 0.25 T + 0.15 E + 0.10 R)
    G < 30 OK   |   30 <= G < 60 Watch   |   G >= 60 Critical

All weights and thresholds live in DEFAULT_CONFIG and can be overridden with the environment variable
COVERAGE_CONFIG (JSON), for example:  COVERAGE_CONFIG={"thresholds":{"watch":25,"critical":55}}

Double counting: only CONFIRMED deliveries count as covered. Shipments still In Transit are shown
separately and reduce the "remaining demand" the optimizer plans for, but they do not lower the gap score
until the receiving side confirms them (Feature 4).
"""
from __future__ import annotations

import copy
import json
import os
from datetime import datetime, timedelta

from ..db import execute_many, query
from . import escalation_service

try:  # reuse the Phase 2 resource importance so both phases agree
    from .optimizer import RESOURCE_WEIGHTS as _PHASE2_WEIGHTS
except Exception:  # noqa: BLE001
    _PHASE2_WEIGHTS = {}

DEFAULT_CONFIG = {
    "weights": {"shortage": 0.50, "inactivity": 0.25, "reports": 0.15, "risk": 0.10},
    "inactivity_hours": 72,      # proposed project default, not a humanitarian standard
    "reports_cap": 10,
    "thresholds": {"watch": 30, "critical": 60},
    "risk_scores": {"low": 0.2, "medium": 0.5, "high": 0.8, "critical": 1.0, "default": 0.5},
    "emergency": {"urgent_min_urgency": 4, "urgent_reports": 3, "no_aid_hours": 96},
    "alert_jump": 15,
    "resource_weights": dict(_PHASE2_WEIGHTS),
}


def _merge(base, extra):
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def validate_config(cfg):
    w = cfg["weights"]
    if abs(sum(w.values()) - 1.0) > 1e-6:
        raise ValueError("Coverage weights must add up to 1.")
    t = cfg["thresholds"]
    if not 0 < t["watch"] < t["critical"] <= 100:
        raise ValueError("Thresholds must satisfy 0 < watch < critical <= 100.")
    return cfg


def load_config():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    raw = os.getenv("COVERAGE_CONFIG")
    if raw:
        _merge(cfg, json.loads(raw))
    return validate_config(cfg)


# ------------------------------------------------------------------ pure scoring
def risk_score(level, cfg):
    scores = cfg["risk_scores"]
    return scores.get(str(level or "").strip().lower(), scores["default"])


def classify(score, cfg):
    t = cfg["thresholds"]
    return "Critical" if score >= t["critical"] else "Watch" if score >= t["watch"] else "OK"


def shortage(resources, cfg):
    """resources: [{'Resource_ID','Demand','Delivered','In_Transit'}]. Returns (D, coverage_ratio|None).
    Coverage is calculated per resource and capped at 1, so an oversupply of rice cannot hide a water shortage."""
    weights = cfg["resource_weights"]
    total_w = covered = 0.0
    for r in resources:
        if r["Demand"] <= 0:
            continue
        w = float(weights.get(r["Resource_ID"], 1.0))
        total_w += w
        covered += w * min(r["Delivered"] / r["Demand"], 1.0)
    if total_w == 0:
        return 0.0, None
    ratio = covered / total_w
    return 1.0 - ratio, ratio


def score_zone(inp, cfg):
    """inp: Resources, Hours_Since_Last_Delivery, Open_Reports, Urgent_Reports, Risk_Level. Returns the scored fields."""
    d, ratio = shortage(inp["Resources"], cfg)
    hours = max(0.0, float(inp["Hours_Since_Last_Delivery"]))
    t = min(hours / cfg["inactivity_hours"], 1.0)
    e = min(inp["Open_Reports"] / cfg["reports_cap"], 1.0)
    r = risk_score(inp["Risk_Level"], cfg)
    w = cfg["weights"]
    score = round(100 * (w["shortage"] * d + w["inactivity"] * t + w["reports"] * e + w["risk"] * r), 2)
    level = classify(score, cfg)

    em, reason = cfg["emergency"], None
    if inp["Urgent_Reports"] >= em["urgent_reports"]:
        reason = f"{inp['Urgent_Reports']} open reports with urgency {em['urgent_min_urgency']} or higher"
    elif hours >= em["no_aid_hours"] and d > 0:
        reason = f"no confirmed delivery for {round(hours)} h while demand is unmet"
    escalated = reason is not None and level != "Critical"
    if escalated:
        level = "Critical"  # emergency condition: escalate even though the score is below the threshold
    return {"Shortage": round(d, 4), "Inactivity": round(t, 4), "Reports": round(e, 4), "Risk": r,
            "Coverage_Ratio": None if ratio is None else round(ratio, 4), "Hours_Since_Last_Delivery": round(hours, 2),
            "Gap_Score": score, "Alert_Level": level, "Escalated": escalated,
            "Escalation_Reason": reason if escalated else None}


# ------------------------------------------------------------------ data loading
def _f(v):
    return float(v) if v is not None else 0.0


def forecast_window(disaster_id):
    """Same seven-day window the Phase 2 optimizer plans over. Falls back to the baseline forecast if no model forecast exists."""
    row = query("""SELECT MAX(Forecast_Date) AS d, MAX(Model_Version) AS v FROM demand_forecast
                   WHERE Disaster_ID=%s AND Model_Version <> 'baseline-v0'""", (disaster_id,))[0]
    if row["d"]:
        return row["d"] - timedelta(days=6), row["d"], "Model_Version <> 'baseline-v0'", f"trained model ({row['v']})"
    row = query("SELECT MAX(Forecast_Date) AS d FROM demand_forecast WHERE Disaster_ID=%s", (disaster_id,))[0]
    if not row["d"]:
        raise ValueError("No forecast exists for this disaster. Generate the demand forecast first.")
    return row["d"] - timedelta(days=6), row["d"], "1=1", "baseline forecast (Sphere standard); generate the model forecast for better accuracy"


def _in(ids):
    return ",".join(["%s"] * len(ids))


def load_inputs(disaster_id, as_of, scope=None, zone_ids=None, urgent_min=4):
    dis = query("SELECT Disaster_ID,Disaster_Name,Start_Time FROM disaster WHERE Disaster_ID=%s", (disaster_id,))
    if not dis:
        raise LookupError("Disaster not found.")
    started = dis[0]["Start_Time"]
    started_at = datetime.combine(started, datetime.min.time()) if started else None
    start, end, model_filter, source = forecast_window(disaster_id)

    zsql = """SELECT z.Zone_ID,z.Zone_Name,z.Division,z.Population,z.Risk_Level,z.Latitude,z.Longitude FROM zone z
              WHERE (z.Zone_ID IN (SELECT Zone_ID FROM disaster_zone WHERE Disaster_ID=%s)
                  OR z.Zone_ID IN (SELECT Zone_ID FROM demand_forecast WHERE Disaster_ID=%s))"""
    zp = [disaster_id, disaster_id]
    if scope:
        zsql += " AND FIND_IN_SET(z.Division,%s)"; zp.append(scope)
    if zone_ids:
        zsql += f" AND z.Zone_ID IN ({_in(zone_ids)})"; zp += list(zone_ids)
    zones = query(zsql + " ORDER BY z.Zone_ID", tuple(zp))
    if not zones:
        return {"zones": [], "window": (start, end), "source": source, "disaster": dis[0]}
    ids = [z["Zone_ID"] for z in zones]
    m = _in(ids)

    resources = {r["Resource_ID"]: r for r in query("SELECT Resource_ID,Resource_Name,Unit,Unit_Cost FROM resource")}
    demand = query(f"""SELECT Zone_ID,Resource_ID,SUM(Predicted_Qty) AS q FROM demand_forecast
                       WHERE Disaster_ID=%s AND Forecast_Date BETWEEN %s AND %s AND {model_filter} AND Zone_ID IN ({m})
                       GROUP BY Zone_ID,Resource_ID""", (disaster_id, start, end, *ids))
    delivered = query(f"""SELECT Zone_ID,Resource_ID,SUM(Quantity) AS q FROM relief_distribution
                          WHERE Disaster_ID=%s AND Dis_Status='Delivered' AND Dis_Date BETWEEN %s AND %s
                            AND COALESCE(Confirmed_At,Delivered_At) <= %s AND Zone_ID IN ({m})
                          GROUP BY Zone_ID,Resource_ID""", (disaster_id, start, end, as_of, *ids))
    transit = query(f"""SELECT Zone_ID,Resource_ID,SUM(Quantity) AS q FROM relief_distribution
                        WHERE Disaster_ID=%s AND Dis_Status='In Transit' AND Dis_Date <= %s AND Zone_ID IN ({m})
                        GROUP BY Zone_ID,Resource_ID""", (disaster_id, as_of.date(), *ids))
    last = query(f"""SELECT Zone_ID,MAX(COALESCE(Confirmed_At,Delivered_At)) AS t FROM relief_distribution
                     WHERE Disaster_ID=%s AND Dis_Status='Delivered' AND COALESCE(Confirmed_At,Delivered_At) <= %s
                       AND Zone_ID IN ({m}) GROUP BY Zone_ID""", (disaster_id, as_of, *ids))
    reports = query(f"""SELECT Zone_ID,COUNT(*) AS n, SUM(Urgency >= %s) AS urgent FROM emergency_report
                        WHERE Disaster_ID=%s AND Created_At <= %s
                          AND (Status <> 'Resolved' OR (Resolved_At IS NOT NULL AND Resolved_At > %s))
                          AND Zone_ID IN ({m}) GROUP BY Zone_ID""",
                    (urgent_min, disaster_id, as_of, as_of, *ids))
    prev = query(f"""SELECT c.Zone_ID,c.Gap_Score,c.Alert_Level FROM zone_coverage c
                     WHERE c.Disaster_ID=%s AND c.Zone_ID IN ({m}) AND c.Coverage_ID =
                       (SELECT MAX(c2.Coverage_ID) FROM zone_coverage c2 WHERE c2.Zone_ID=c.Zone_ID AND c2.Disaster_ID=c.Disaster_ID)""",
                 (disaster_id, *ids))
    return {"zones": zones, "window": (start, end), "source": source, "disaster": dis[0], "started_at": started_at,
            "resources": resources, "demand": demand, "delivered": delivered, "transit": transit,
            "last": {r["Zone_ID"]: r["t"] for r in last},
            "reports": {r["Zone_ID"]: (int(r["n"]), int(r["urgent"] or 0)) for r in reports},
            "previous": {p["Zone_ID"]: {"score": _f(p["Gap_Score"]), "level": p["Alert_Level"]} for p in prev}}


def build_zone_inputs(data, as_of):
    table = {}
    for key, rows in (("Demand", data["demand"]), ("Delivered", data["delivered"]), ("In_Transit", data["transit"])):
        for r in rows:
            table.setdefault(r["Zone_ID"], {}).setdefault(r["Resource_ID"], {"Demand": 0.0, "Delivered": 0.0, "In_Transit": 0.0})[key] = _f(r["q"])
    out = []
    for z in data["zones"]:
        per = table.get(z["Zone_ID"], {})
        res = []
        for rid, v in sorted(per.items()):
            info = data["resources"].get(rid, {})
            cost = _f(info.get("Unit_Cost"))
            res.append({"Resource_ID": rid, "Resource_Name": info.get("Resource_Name", rid), "Unit": info.get("Unit"),
                        "Demand": round(v["Demand"], 2), "Delivered": round(v["Delivered"], 2), "In_Transit": round(v["In_Transit"], 2),
                        "Remaining": round(max(0.0, v["Demand"] - v["Delivered"] - v["In_Transit"]), 2), "Unit_Cost": cost})
        last = data["last"].get(z["Zone_ID"])
        if last is not None:
            hours, never = (as_of - last).total_seconds() / 3600, False
        else:  # never received a confirmed delivery: count the time since the disaster began
            hours = (as_of - data["started_at"]).total_seconds() / 3600 if data["started_at"] else DEFAULT_CONFIG["inactivity_hours"]
            never = True
        n, urgent = data["reports"].get(z["Zone_ID"], (0, 0))
        out.append({**z, "Resources": res, "Hours_Since_Last_Delivery": min(max(hours, 0.0), 99999.0), "Never_Delivered": never,
                    "Last_Delivery_At": last, "Open_Reports": n, "Urgent_Reports": urgent})
    return out


# ------------------------------------------------------------------ public API
def recalculate(disaster_id, user_id=None, scope=None, as_of=None, zone_ids=None, source="manual", write=True, cfg=None):
    """Score every affected zone, store a snapshot in zone_coverage, and raise/resolve alerts."""
    cfg = cfg or load_config()
    as_of = as_of or query("SELECT NOW() AS n")[0]["n"].replace(microsecond=0)
    data = load_inputs(disaster_id, as_of, scope, zone_ids, cfg["emergency"]["urgent_min_urgency"])
    inputs = build_zone_inputs(data, as_of)
    results = []
    for z in inputs:
        s = score_zone(z, cfg)
        demand_v = sum(r["Demand"] * r["Unit_Cost"] for r in z["Resources"])
        deliv_v = sum(min(r["Delivered"], r["Demand"]) * r["Unit_Cost"] for r in z["Resources"])
        transit_v = sum(r["In_Transit"] * r["Unit_Cost"] for r in z["Resources"])
        remain_v = sum(r["Remaining"] * r["Unit_Cost"] for r in z["Resources"])
        prev = data["previous"].get(z["Zone_ID"])
        results.append({
            "Zone_ID": z["Zone_ID"], "Zone_Name": z["Zone_Name"], "Division": z["Division"], "Risk_Level": z["Risk_Level"],
            "Latitude": _f(z["Latitude"]) if z["Latitude"] is not None else None,
            "Longitude": _f(z["Longitude"]) if z["Longitude"] is not None else None,
            **s, "Open_Reports": z["Open_Reports"], "Urgent_Reports": z["Urgent_Reports"],
            "Never_Delivered": z["Never_Delivered"],
            "Last_Delivery_At": z["Last_Delivery_At"].strftime("%Y-%m-%d %H:%M:%S") if z["Last_Delivery_At"] else None,
            "Demand_Value": round(demand_v, 2), "Delivered_Value": round(deliv_v, 2),
            "In_Transit_Value": round(transit_v, 2), "Remaining_Value": round(remain_v, 2),
            "Resources": z["Resources"], "Previous_Gap_Score": prev["score"] if prev else None,
            "Previous_Level": prev["level"] if prev else None, "Alert_Action": None})
    counts = {"created": 0, "updated": 0, "resolved": 0}
    if write and results:
        counts = escalation_service.process(disaster_id, results, data["previous"], cfg["alert_jump"])
        stamp = {"as_of": as_of.strftime("%Y-%m-%d %H:%M:%S"), "source": source, "forecast": data["source"],
                 "window": [str(data["window"][0]), str(data["window"][1])], "weights": cfg["weights"],
                 "components": None}
        rows = []
        for r in results:
            details = {**stamp, "components": {"D": r["Shortage"], "T": r["Inactivity"], "E": r["Reports"], "R": r["Risk"]},
                       "never_delivered": r["Never_Delivered"], "last_delivery_at": r["Last_Delivery_At"],
                       "urgent_reports": r["Urgent_Reports"], "demand_value": r["Demand_Value"],
                       "delivered_value": r["Delivered_Value"], "in_transit_value": r["In_Transit_Value"],
                       "remaining_value": r["Remaining_Value"], "resources": r["Resources"]}
            rows.append((r["Zone_ID"], disaster_id, r["Coverage_Ratio"], r["Hours_Since_Last_Delivery"], r["Open_Reports"],
                         r["Gap_Score"], r["Alert_Level"], r["Escalation_Reason"], json.dumps(details, default=str)))
        execute_many("""INSERT INTO zone_coverage (Zone_ID,Disaster_ID,Coverage_Ratio,Hours_Since_Last_Delivery,Open_Reports,
                        Gap_Score,Alert_Level,Escalation_Reason,Details) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", rows)
    summary = {lvl: sum(1 for r in results if r["Alert_Level"] == lvl) for lvl in ("OK", "Watch", "Critical")}
    return {"disaster_id": disaster_id, "disaster_name": data["disaster"]["Disaster_Name"], "as_of": as_of.strftime("%Y-%m-%d %H:%M:%S"),
            "forecast_source": data["source"], "forecast_window": [str(data["window"][0]), str(data["window"][1])],
            "summary": summary, "alerts": counts, "zones": results, "saved": bool(write and results), "trigger": source}


def _decode(row):
    for k in ("Coverage_Ratio", "Hours_Since_Last_Delivery", "Gap_Score", "Latitude", "Longitude"):
        if row.get(k) is not None:
            row[k] = float(row[k])
    det = row.pop("Details", None)
    try:
        row["Details"] = json.loads(det) if det else None
    except ValueError:
        row["Details"] = None
    d = row["Details"] or {}
    for k in ("demand_value", "delivered_value", "in_transit_value", "remaining_value"):
        row[k.title()] = d.get(k)
    row["Resources"] = d.get("resources", [])
    row["Last_Delivery_At"] = d.get("last_delivery_at")
    row["As_Of"] = d.get("as_of")
    row["Forecast_Source"] = d.get("forecast")
    row["Components"] = d.get("components")
    row["Escalated"] = bool(row.get("Escalation_Reason"))
    return row


LATEST_SQL = """SELECT c.Coverage_ID,c.Zone_ID,z.Zone_Name,z.Division,z.Risk_Level,z.Population,z.Latitude,z.Longitude,
                       c.Disaster_ID,c.Computed_At,c.Coverage_Ratio,c.Hours_Since_Last_Delivery,c.Open_Reports,c.Gap_Score,
                       c.Alert_Level,c.Escalation_Reason,c.Details
                FROM zone_coverage c JOIN zone z ON z.Zone_ID=c.Zone_ID
                WHERE c.Disaster_ID=%s AND c.Coverage_ID =
                  (SELECT MAX(c2.Coverage_ID) FROM zone_coverage c2 WHERE c2.Zone_ID=c.Zone_ID AND c2.Disaster_ID=c.Disaster_ID)"""


def latest(disaster_id, scope=None):
    sql, p = LATEST_SQL, [disaster_id]
    if scope:
        sql += " AND FIND_IN_SET(z.Division,%s)"; p.append(scope)
    rows = [_decode(r) for r in query(sql + " ORDER BY c.Gap_Score DESC, z.Zone_Name", tuple(p))]
    return rows


def zone_detail(zone_id, disaster_id, scope=None):
    sql, p = LATEST_SQL + " AND c.Zone_ID=%s", [disaster_id, zone_id]
    if scope:
        sql += " AND FIND_IN_SET(z.Division,%s)"; p.append(scope)
    rows = query(sql, tuple(p))
    if not rows:
        raise LookupError("No coverage record for this zone. Recalculate coverage first.")
    detail = _decode(rows[0])
    detail["History"] = [{**h, "Gap_Score": float(h["Gap_Score"]), "Coverage_Ratio": None if h["Coverage_Ratio"] is None else float(h["Coverage_Ratio"])}
                         for h in query("""SELECT Coverage_ID,Computed_At,Gap_Score,Coverage_Ratio,Alert_Level,Open_Reports FROM zone_coverage
                                           WHERE Zone_ID=%s AND Disaster_ID=%s ORDER BY Coverage_ID DESC LIMIT 40""", (zone_id, disaster_id))][::-1]
    detail["Alerts"] = query("""SELECT Alert_ID,Severity,Message,Status,Created_At,Acknowledged_At FROM alert
                                WHERE Zone_ID=%s AND Disaster_ID=%s AND Alert_Type='UNREACHED_ZONE' ORDER BY Alert_ID DESC LIMIT 10""", (zone_id, disaster_id))
    detail["Shipments"] = query("""SELECT d.Dis_ID,d.Dis_Status,d.Quantity,r.Resource_Name,d.Delivered_At,d.Confirmed_At
                                   FROM relief_distribution d JOIN resource r ON r.Resource_ID=d.Resource_ID
                                   WHERE d.Zone_ID=%s AND d.Disaster_ID=%s ORDER BY d.Delivered_At DESC LIMIT 15""", (zone_id, disaster_id))
    return detail


def latest_activity(disaster_id):
    """Time of the newest delivery or report for this disaster (used by the 'use data time' button)."""
    a = query("SELECT MAX(COALESCE(Confirmed_At,Delivered_At)) AS t FROM relief_distribution WHERE Disaster_ID=%s", (disaster_id,))[0]["t"]
    b = query("SELECT MAX(Created_At) AS t FROM emergency_report WHERE Disaster_ID=%s", (disaster_id,))[0]["t"]
    times = [t for t in (a, b) if t is not None]
    return max(times).strftime("%Y-%m-%d %H:%M:%S") if times else None
