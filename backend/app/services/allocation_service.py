"""Database integration for allocation plans; preserves existing inventory/ledger triggers."""
from __future__ import annotations

import json
import secrets
from collections import defaultdict
from datetime import date, timedelta

import pymysql

from ..db import CFG, query
from .optimizer import MAX_DISTANCE_KM, baseline, solve
from .receipt_service import generate_code


def _distance_km(a_lat, a_lon, b_lat, b_lon):
    from math import asin, cos, radians, sin, sqrt
    if None in (a_lat, a_lon, b_lat, b_lon):
        return None
    lat1, lon1, lat2, lon2 = map(radians, map(float, (a_lat, a_lon, b_lat, b_lon)))
    h = sin((lat2-lat1)/2)**2 + cos(lat1)*cos(lat2)*sin((lon2-lon1)/2)**2
    return round(1.3 * 6371 * 2 * asin(min(1, sqrt(h))), 2)


def load_problem(disaster_id, division_scope=None):
    latest = query(
        """SELECT MAX(Forecast_Date) AS Last_Date FROM demand_forecast
           WHERE Disaster_ID=%s AND Model_Version <> 'baseline-v0'""", (disaster_id,)
    )[0]["Last_Date"]
    if not latest:
        raise ValueError("No trained-model forecasts found. Generate the seven-day forecast first.")
    if isinstance(latest, str):
        latest = date.fromisoformat(latest)
    start = latest - timedelta(days=6)
    date_rows = query(
        """SELECT DISTINCT Forecast_Date FROM demand_forecast
           WHERE Disaster_ID=%s AND Model_Version <> 'baseline-v0'
             AND Forecast_Date BETWEEN %s AND %s ORDER BY Forecast_Date""",
        (disaster_id, start, latest),
    )
    if len(date_rows) != 7:
        raise ValueError(f"A complete seven-day forecast is required; found {len(date_rows)} forecast dates. Run Phase 1 for 7 days.")
    first_date = date_rows[0]["Forecast_Date"]
    if isinstance(first_date, str):
        first_date = date.fromisoformat(first_date)
    scope_sql = ""
    params = [disaster_id, start, latest]
    if division_scope:
        scope_sql = " AND FIND_IN_SET(z.Division, %s)"
        params.append(division_scope)
    forecast_rows = query(
        """SELECT f.Zone_ID, z.Zone_Name, f.Resource_ID, r.Resource_Name, r.Unit,
                  r.Unit_Cost, SUM(f.Predicted_Qty) AS Forecast_Qty,
                  SUM(COALESCE(f.Upper_Bound, f.Predicted_Qty)) AS Upper_Qty
           FROM demand_forecast f
           JOIN zone z ON z.Zone_ID=f.Zone_ID
           JOIN resource r ON r.Resource_ID=f.Resource_ID
           WHERE f.Disaster_ID=%s AND f.Model_Version <> 'baseline-v0'
             AND f.Forecast_Date BETWEEN %s AND %s""" + scope_sql +
        " GROUP BY f.Zone_ID,z.Zone_Name,f.Resource_ID,r.Resource_Name,r.Unit,r.Unit_Cost",
        tuple(params),
    )
    if not forecast_rows:
        raise ValueError("No forecast rows are available in your division scope.")

    # Subtract confirmed and in-transit distributions in this seven-day forecast window.
    outstanding = query(
        """SELECT Zone_ID, Resource_ID, SUM(Quantity) AS Qty
           FROM relief_distribution
           WHERE Disaster_ID=%s
             AND (Dis_Status='In Transit' OR (Dis_Status='Delivered' AND Dis_Date BETWEEN %s AND %s))
           GROUP BY Zone_ID, Resource_ID""", (disaster_id, start, latest)
    )
    used = {(str(r["Zone_ID"]), str(r["Resource_ID"])): int(r["Qty"] or 0) for r in outstanding}

    # Latest gap snapshot for this disaster; Alert_Level drives the critical guarantee.
    gaps = query(
        """SELECT c.Zone_ID,c.Gap_Score,c.Alert_Level FROM zone_coverage c
           JOIN (SELECT Zone_ID,MAX(Computed_At) AS Latest FROM zone_coverage
                 WHERE Disaster_ID=%s GROUP BY Zone_ID) x
             ON x.Zone_ID=c.Zone_ID AND x.Latest=c.Computed_At
           WHERE c.Disaster_ID=%s""", (disaster_id, disaster_id)
    )
    gap_map = {str(g["Zone_ID"]): g for g in gaps}

    demand = []
    for row in forecast_rows:
        key = (str(row["Zone_ID"]), str(row["Resource_ID"]))
        gap = gap_map.get(key[0], {})
        # Conservative planning: use upper bound for Critical zones, expected forecast elsewhere.
        gross = float(row["Upper_Qty"] if gap.get("Alert_Level") == "Critical" else row["Forecast_Qty"] or 0)
        need = max(0, int(round(gross)) - used.get(key, 0))
        demand.append({
            "Zone_ID": key[0], "Zone_Name": row["Zone_Name"], "Resource_ID": key[1],
            "Resource_Name": row["Resource_Name"], "Unit": row["Unit"],
            "Unit_Cost": float(row["Unit_Cost"] or 0), "Need": need,
            "Critical": gap.get("Alert_Level") == "Critical",
            "Alert_Level": gap.get("Alert_Level") or "OK",
            "Gap_Score": float(gap.get("Gap_Score") or 0),
        })
    demand = [d for d in demand if d["Need"] > 0]

    stock_rows = query(
        """SELECT i.Inventory_ID,i.Resource_ID,i.Organization_ID,i.Zone_ID,
                  GREATEST(COALESCE(i.Quantity,0),0) AS Available_Qty,
                  o.Organization_Name,o.Latitude AS Org_Lat,o.Longitude AS Org_Lon,
                  z.Zone_Name AS Store_Zone_Name,z.Latitude AS Zone_Lat,z.Longitude AS Zone_Lon
           FROM inventory i
           LEFT JOIN organization o ON o.Organization_ID=i.Organization_ID
           LEFT JOIN zone z ON z.Zone_ID=i.Zone_ID
           WHERE COALESCE(i.Quantity,0)>0"""
    )
    if not stock_rows:
        raise ValueError("No positive inventory quantities are available.")
    dest_ids = sorted({d["Zone_ID"] for d in demand})
    dest_rows = query(
        "SELECT Zone_ID,Latitude,Longitude FROM zone WHERE Zone_ID IN (" + ",".join(["%s"]*len(dest_ids)) + ")",
        tuple(dest_ids),
    ) if dest_ids else []
    dest_coords = {str(z["Zone_ID"]): (z["Latitude"], z["Longitude"]) for z in dest_rows}
    source_zone_ids = sorted({str(s["Zone_ID"]) for s in stock_rows if s.get("Zone_ID")})
    distance_map = {}
    if source_zone_ids and dest_ids:
        drows = query(
            "SELECT From_Zone_ID,To_Zone_ID,Distance_Km FROM v_zone_distance_km WHERE From_Zone_ID IN (" +
            ",".join(["%s"]*len(source_zone_ids)) + ") AND To_Zone_ID IN (" +
            ",".join(["%s"]*len(dest_ids)) + ")", tuple(source_zone_ids + dest_ids)
        )
        distance_map = {(str(x["From_Zone_ID"]), str(x["To_Zone_ID"])): float(x["Distance_Km"]) for x in drows}
    stock = []
    for s in stock_rows:
        item = dict(s)
        item["Available_Qty"] = int(s["Available_Qty"])
        item["Distances"] = {}
        for zone_id in dest_ids:
            dist = distance_map.get((str(s.get("Zone_ID") or ""), zone_id))
            if dist is None:
                lat, lon = dest_coords.get(zone_id, (None, None))
                dist = _distance_km(s.get("Zone_Lat") or s.get("Org_Lat"),
                                    s.get("Zone_Lon") or s.get("Org_Lon"), lat, lon)
            if dist is not None and dist <= MAX_DISTANCE_KM:
                item["Distances"][zone_id] = dist
                if s.get("Zone_ID"):
                    distance_map[(str(s["Zone_ID"]), zone_id)] = dist
        stock.append(item)
    # A source without a source-zone ID still needs a route distance; pure solver uses store Distances.
    weights = {d["Zone_ID"]: 1.0 + min(100.0, max(0.0, d["Gap_Score"])) / 100.0 for d in demand}
    return {"demand": demand, "stock": stock, "distances": distance_map,
            "weights": weights, "start_date": start, "end_date": latest}


def generate_plans(disaster_id, created_by, division_scope=None, min_share=0.60):
    if not 0.10 <= float(min_share) <= 1.0:
        raise ValueError("Minimum critical-zone coverage must be between 10% and 100%.")
    data = load_problem(disaster_id, division_scope)
    methods = [
        ("lp", solve(data["demand"], data["stock"], data["distances"], data["weights"], min_share)),
        ("greedy", baseline("greedy", data["demand"], data["stock"], data["distances"], data["weights"])),
        ("equal_split", baseline("equal_split", data["demand"], data["stock"], data["distances"], data["weights"])),
        ("nearest_first", baseline("nearest_first", data["demand"], data["stock"], data["distances"], data["weights"])),
    ]
    conn = pymysql.connect(**{**CFG, "autocommit": False})
    created = []
    try:
        with conn.cursor() as cur:
            for method, result in methods:
                m = result["metrics"]
                notes_text = (f"Seven-day forecast: {data['start_date']} to {data['end_date']}. "
                              f"Critical-zone minimum coverage: {min_share:.0%}. "
                              f"Critical zones use forecast upper bounds; other zones use expected demand. "
                              f"Critical minimum shortfall: {m.get('Critical_Shortfall', 0):.2f} units. "
                              f"Distance cutoff: {MAX_DISTANCE_KM:.0f} km.")
                notes = notes_text + "\n[OPTIMIZER_METRICS]" + json.dumps(m, separators=(",", ":"))
                cur.execute(
                    """INSERT INTO allocation_plan
                       (Disaster_ID,Method,Status,Created_By,Objective_Value,Coverage_Pct,Total_Cost,Notes)
                       VALUES (%s,%s,'Draft',%s,%s,%s,%s,%s)""",
                    (disaster_id, method, created_by, m.get("Objective_Value", 0),
                     m.get("Coverage_Pct", 0), m.get("Total_Cost", 0), notes),
                )
                plan_id = cur.lastrowid
                for line in result["lines"]:
                    cur.execute(
                        """INSERT INTO allocation_line
                           (Plan_ID,From_Inventory_ID,From_Organization_ID,From_Zone_ID,To_Zone_ID,
                            Resource_ID,Quantity,Distance_Km,Priority_Weight,Explanation,Status)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'Proposed')""",
                        (plan_id, line.get("Inventory_ID"), line.get("Organization_ID"),
                         line.get("From_Zone_ID"), line["To_Zone_ID"], line["Resource_ID"],
                         line["Quantity"], line["Distance_Km"], line["Priority_Weight"], line["Explanation"]),
                    )
                created.append({"Plan_ID": plan_id, "Method": method, **m})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"disaster_id": disaster_id, "forecast_start": str(data["start_date"]),
            "forecast_end": str(data["end_date"]), "min_critical_coverage": float(min_share),
            "plans": created}


def _next_distribution_id(cur):
    # Existing IDs use the RD prefix. A random 8-hex suffix fits the VARCHAR(10)
    # primary key and avoids a MAX(id) race when two plans are approved concurrently.
    for _ in range(8):
        candidate = "RD" + secrets.token_hex(4).upper()
        cur.execute("SELECT 1 FROM relief_distribution WHERE Dis_ID=%s", (candidate,))
        if not cur.fetchone():
            return candidate
    raise RuntimeError("Could not reserve a unique delivery ID. Please retry.")


def approve_plan(plan_id, user_id, division_scope=None):
    conn = pymysql.connect(**{**CFG, "autocommit": False})
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM allocation_plan WHERE Plan_ID=%s FOR UPDATE", (plan_id,))
            plan = cur.fetchone()
            if not plan:
                raise LookupError("Allocation plan not found.")
            if plan["Status"] != "Draft":
                raise ValueError("Only Draft plans can be approved.")
            if plan["Method"] != "lp":
                raise ValueError("Only the LP optimizer plan can be dispatched. Baseline plans are for comparison.")
            if division_scope:
                cur.execute(
                    "SELECT COUNT(*) AS n FROM allocation_line l JOIN zone z ON z.Zone_ID=l.To_Zone_ID "
                    "WHERE l.Plan_ID=%s AND NOT FIND_IN_SET(z.Division,%s)", (plan_id, division_scope)
                )
                if int(cur.fetchone()["n"] or 0):
                    raise PermissionError("This plan contains destination zones outside your division scope.")
            cur.execute(
                """SELECT l.*,i.Quantity AS Current_Stock FROM allocation_line l
                   JOIN inventory i ON i.Inventory_ID=l.From_Inventory_ID
                   WHERE l.Plan_ID=%s AND l.Status='Proposed' ORDER BY l.Line_ID FOR UPDATE""", (plan_id,)
            )
            lines = cur.fetchall()
            if not lines:
                raise ValueError("This plan has no proposed allocation lines.")
            requested_by_inventory = defaultdict(int)
            current_by_inventory = {}
            for line in lines:
                inventory_id = str(line["From_Inventory_ID"])
                requested_by_inventory[inventory_id] += int(line["Quantity"])
                current_by_inventory[inventory_id] = int(line["Current_Stock"] or 0)
            for inventory_id, requested in requested_by_inventory.items():
                if current_by_inventory[inventory_id] < requested:
                    raise ValueError(f"Insufficient current stock at inventory {inventory_id}. Regenerate the plan.")
            for line in lines:
                dis_id = _next_distribution_id(cur)
                cur.execute(
                    """INSERT INTO relief_distribution
                       (Dis_ID,Zone_ID,Organization_ID,Resource_ID,Quantity,Dis_Date,Dis_Status,
                        Disaster_ID,Source_Inventory_ID,Plan_Line_ID,Receipt_Code)
                       VALUES (%s,%s,%s,%s,%s,CURDATE(),'In Transit',%s,%s,%s,%s)""",
                    (dis_id, line["To_Zone_ID"], line["From_Organization_ID"], line["Resource_ID"],
                     line["Quantity"], plan["Disaster_ID"], line["From_Inventory_ID"], line["Line_ID"],
                     generate_code()),  # Feature 4: random, non-guessable receipt code issued at dispatch
                )
                # Existing database triggers decrement inventory and append the delivery-ledger hash.
                cur.execute("UPDATE allocation_line SET Status='Dispatched' WHERE Line_ID=%s", (line["Line_ID"],))
            cur.execute(
                "UPDATE allocation_plan SET Status='Approved',Approved_By=%s,Approved_At=NOW() WHERE Plan_ID=%s",
                (user_id, plan_id),
            )
        conn.commit()
        return {"Plan_ID": plan_id, "Status": "Approved", "Dispatched_Lines": len(lines),
                "Message": "Allocations entered In Transit; inventory and delivery ledger were updated by database triggers."}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def reject_plan(plan_id, user_id, division_scope=None):
    conn = pymysql.connect(**{**CFG, "autocommit": False})
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT Status FROM allocation_plan WHERE Plan_ID=%s FOR UPDATE", (plan_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("Allocation plan not found.")
            if row["Status"] != "Draft":
                raise ValueError("Only Draft plans can be rejected.")
            if division_scope:
                cur.execute("SELECT COUNT(*) AS n FROM allocation_line l JOIN zone z ON z.Zone_ID=l.To_Zone_ID WHERE l.Plan_ID=%s AND NOT FIND_IN_SET(z.Division,%s)", (plan_id, division_scope))
                if int(cur.fetchone()["n"] or 0):
                    raise PermissionError("This plan contains destination zones outside your division scope.")
            cur.execute("UPDATE allocation_plan SET Status='Rejected' WHERE Plan_ID=%s", (plan_id,))
            cur.execute("UPDATE allocation_line SET Status='Cancelled' WHERE Plan_ID=%s AND Status='Proposed'", (plan_id,))
        conn.commit()
        return {"Plan_ID": plan_id, "Status": "Rejected"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_plans(disaster_id=None, division_scope=None):
    sql = "SELECT p.*,d.Disaster_Name FROM allocation_plan p JOIN disaster d ON d.Disaster_ID=p.Disaster_ID"
    params = []
    where = []
    if disaster_id:
        where.append("p.Disaster_ID=%s"); params.append(disaster_id)
    if division_scope:
        where.append("EXISTS (SELECT 1 FROM allocation_line l JOIN zone z ON z.Zone_ID=l.To_Zone_ID WHERE l.Plan_ID=p.Plan_ID AND FIND_IN_SET(z.Division,%s))")
        params.append(division_scope)
    if where: sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY p.Created_At DESC,p.Plan_ID DESC LIMIT 100"
    plans = query(sql, tuple(params))
    for p in plans:
        notes = p.get("Notes") or ""
        marker = "\n[OPTIMIZER_METRICS]"
        if marker in notes:
            human_notes, raw_metrics = notes.split(marker, 1)
            p["Notes"] = human_notes
            try:
                p.update(json.loads(raw_metrics))
            except (ValueError, TypeError):
                pass
        line_sql = """SELECT l.*,z.Zone_Name,r.Resource_Name,r.Unit,o.Organization_Name
                     FROM allocation_line l JOIN zone z ON z.Zone_ID=l.To_Zone_ID
                     JOIN resource r ON r.Resource_ID=l.Resource_ID
                     LEFT JOIN organization o ON o.Organization_ID=l.From_Organization_ID
                     WHERE l.Plan_ID=%s"""
        line_params = [p["Plan_ID"]]
        if division_scope:
            line_sql += " AND FIND_IN_SET(z.Division,%s)"
            line_params.append(division_scope)
        p["Lines"] = query(line_sql + " ORDER BY l.Line_ID", tuple(line_params))
        for line in p["Lines"]:
            for k in ("Quantity",): line[k] = int(line[k] or 0)
            for k in ("Distance_Km", "Priority_Weight"): line[k] = float(line[k] or 0)
        p.setdefault("Line_Count", len(p["Lines"]))
        p.setdefault("Allocated_Units", sum(line["Quantity"] for line in p["Lines"]))
        p.setdefault("Transport_Unit_Km", round(sum(line["Quantity"] * line["Distance_Km"] for line in p["Lines"]), 2))
    return plans
