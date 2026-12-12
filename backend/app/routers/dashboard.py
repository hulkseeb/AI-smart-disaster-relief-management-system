from fastapi import APIRouter, Depends

from ..auth import division_scope, staff
from ..db import query

router = APIRouter(prefix="/api")


def num(v):
    return float(v or 0)


def in_scope(column):
    """SQL limiting a Zone_ID column to the zones of a Coordinator's divisions (one %s = the division list)."""
    return f"{column} IN (SELECT Zone_ID FROM zone WHERE FIND_IN_SET(Division, %s))"


def delivery_progress(scope):
    """Delivered / on the way / remaining for the latest ongoing disaster, measured by value (BDT)."""
    d = query("SELECT Disaster_ID, Disaster_Name FROM disaster WHERE Status='Ongoing' ORDER BY Start_Time DESC LIMIT 1")
    if not d:
        return None
    did = d[0]["Disaster_ID"]

    need_sql = ("SELECT SUM(f.Predicted_Qty * r.Unit_Cost) AS v FROM demand_forecast f "
                "JOIN resource r ON r.Resource_ID = f.Resource_ID WHERE f.Disaster_ID=%s")
    sent_sql = ("SELECT rd.Dis_Status AS s, SUM(rd.Quantity * r.Unit_Cost) AS v FROM relief_distribution rd "
                "JOIN resource r ON r.Resource_ID = rd.Resource_ID WHERE rd.Disaster_ID=%s")
    params = [did]
    if scope:
        need_sql += " AND " + in_scope("f.Zone_ID")
        sent_sql += " AND " + in_scope("rd.Zone_ID")
        params.append(scope)

    need = num(query(need_sql, tuple(params))[0]["v"])
    by_status = {row["s"]: num(row["v"]) for row in query(sent_sql + " GROUP BY rd.Dis_Status", tuple(params))}

    delivered = by_status.get("Delivered", 0)
    in_transit = by_status.get("In Transit", 0)
    remaining = max(need - delivered - in_transit, 0)  # Pending items are part of "remaining"
    return {
        "disaster": d[0]["Disaster_Name"],
        "delivered": delivered,
        "in_transit": in_transit,
        "remaining": remaining,
    }


@router.get("/dashboard")
def dashboard(user=Depends(staff)):
    scope = division_scope(user)  # None = see everything; a Coordinator sees only their divisions

    zones_sql = ("SELECT Zone_ID,Zone_Name,Latitude,Longitude,Shelter_Capacity,Shelter_Occupancy,"
                 "Open_Reports,Gap_Score,Alert_Level FROM v_zone_dashboard WHERE Latitude IS NOT NULL")
    alerts_sql = ("SELECT Alert_Type,Severity,Message,Created_At FROM alert WHERE Status='Open'")
    stock_join = "LEFT JOIN inventory i ON i.Resource_ID = r.Resource_ID"
    p = ()
    if scope:
        zones_sql += " AND " + in_scope("Zone_ID")
        alerts_sql += " AND " + in_scope("Zone_ID")
        stock_join += " AND " + in_scope("i.Zone_ID")
        p = (scope,)

    zones = query(zones_sql, p)
    for z in zones:
        for k in ("Latitude", "Longitude", "Shelter_Capacity", "Shelter_Occupancy", "Open_Reports", "Gap_Score"):
            z[k] = float(z[k] or 0)
        z["Alert_Level"] = z["Alert_Level"] or "OK"

    alerts = query(alerts_sql + " ORDER BY Created_At DESC LIMIT 20", p)

    stock = query(
        "SELECT r.Resource_ID, r.Resource_Name, r.Unit, "
        "COALESCE(SUM(i.Quantity),0) AS Quantity, "
        "COALESCE(SUM(i.Quantity * r.Unit_Cost),0) AS Value, "
        "COALESCE(SUM(i.Quantity <= i.Low_Stock_Threshold),0) AS Low_Count, "
        "COUNT(i.Inventory_ID) AS Stores "
        f"FROM resource r {stock_join} "
        "GROUP BY r.Resource_ID, r.Resource_Name, r.Unit, r.Unit_Cost ORDER BY r.Resource_ID", p
    )
    for s in stock:
        for k in ("Quantity", "Value", "Low_Count", "Stores"):
            s[k] = num(s[k])

    return {"zones": zones, "alerts": alerts, "stock": stock, "delivery": delivery_progress(scope)}
