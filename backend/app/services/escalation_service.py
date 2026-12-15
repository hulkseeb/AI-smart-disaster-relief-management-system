"""Alert generation and escalation for unreached zones (Feature 3, step 9).

Rules (one UNREACHED_ZONE alert per zone and disaster at a time):
  * zone becomes Critical and has no active alert ........ create a Critical alert
  * zone is Watch but its gap rose by >= alert_jump ....... create a Warning alert
  * an active alert exists and the zone gets worse ........ raise severity and re-open it
    (worse = now Critical but the alert was only a Warning, or the gap rose by >= alert_jump)
  * an active alert exists and nothing big changed ........ refresh its text only; an acknowledged
    alert stays acknowledged, so coordinators are not nagged about a zone they already handle
  * zone is back to OK ................................... resolve the active alert
"""
from __future__ import annotations

from ..db import execute, query

ACTIVE = ("Open", "Acknowledged")


def decide(prev, new, existing, alert_jump):
    """Pure decision. prev: {'score','level'} or None. new: {'score','level'}. existing: alert row or None.
    Returns {'action': 'create'|'update'|'resolve'|None, 'severity': str|None, 'reopen': bool}."""
    level = new["level"]
    if level == "OK":
        return {"action": "resolve" if existing else None, "severity": None, "reopen": False}
    severity = "Critical" if level == "Critical" else "Warning"
    jump = prev is not None and (new["score"] - prev["score"]) >= alert_jump
    if existing is None:
        if level == "Critical" or jump:
            return {"action": "create", "severity": severity, "reopen": False}
        return {"action": None, "severity": None, "reopen": False}
    reopen = (severity == "Critical" and existing["Severity"] != "Critical") or jump
    return {"action": "update", "severity": severity, "reopen": reopen}


def build_message(z):
    hours = z["Hours_Since_Last_Delivery"]
    cov = "n/a" if z["Coverage_Ratio"] is None else f"{round(z['Coverage_Ratio'] * 100)}%"
    text = (f"{z['Zone_Name']}: {round(hours)} h since last confirmed delivery, coverage {cov}, "
            f"gap score {round(z['Gap_Score'])}.")
    if z["Open_Reports"]:
        text += f" {z['Open_Reports']} open emergency report(s)."
    if z.get("Escalated") and z.get("Escalation_Reason"):
        text += f" Escalated: {z['Escalation_Reason']}."
    return text[:255]


def process(disaster_id, results, previous, alert_jump):
    """results: scored zone dicts. previous: {zone_id: {'score','level'}} from before this run.
    Writes to the alert table and returns counters (and sets z['Alert_Action'] on each zone)."""
    zone_ids = [z["Zone_ID"] for z in results]
    counts = {"created": 0, "updated": 0, "resolved": 0}
    if not zone_ids:
        return counts
    marks = ",".join(["%s"] * len(zone_ids))
    rows = query(f"""SELECT Alert_ID,Zone_ID,Severity,Status FROM alert
                     WHERE Disaster_ID=%s AND Alert_Type='UNREACHED_ZONE' AND Status IN ('Open','Acknowledged')
                       AND Zone_ID IN ({marks}) ORDER BY Alert_ID DESC""", (disaster_id, *zone_ids))
    active = {}
    for r in rows:
        active.setdefault(r["Zone_ID"], r)  # newest first, keep the newest
    for z in results:
        existing = active.get(z["Zone_ID"])
        d = decide(previous.get(z["Zone_ID"]), {"score": z["Gap_Score"], "level": z["Alert_Level"]}, existing, alert_jump)
        z["Alert_Action"] = d["action"]
        if d["action"] == "create":
            execute("""INSERT INTO alert (Zone_ID,Disaster_ID,Alert_Type,Severity,Message,Status)
                       VALUES (%s,%s,'UNREACHED_ZONE',%s,%s,'Open')""",
                    (z["Zone_ID"], disaster_id, d["severity"], build_message(z)))
            counts["created"] += 1
        elif d["action"] == "update":
            if d["reopen"]:
                execute("""UPDATE alert SET Severity=%s,Message=%s,Status='Open',Acknowledged_By=NULL,Acknowledged_At=NULL
                           WHERE Alert_ID=%s""", (d["severity"], build_message(z), existing["Alert_ID"]))
            else:
                execute("UPDATE alert SET Severity=%s,Message=%s WHERE Alert_ID=%s",
                        (d["severity"], build_message(z), existing["Alert_ID"]))
            counts["updated"] += 1
        elif d["action"] == "resolve":
            execute(f"""UPDATE alert SET Status='Resolved' WHERE Disaster_ID=%s AND Alert_Type='UNREACHED_ZONE'
                        AND Zone_ID=%s AND Status IN ('Open','Acknowledged')""", (disaster_id, z["Zone_ID"]))
            counts["resolved"] += 1
    return counts
