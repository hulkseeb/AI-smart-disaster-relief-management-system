from fastapi import APIRouter, Depends

from ..auth import staff
from ..db import query

router = APIRouter(prefix="/api")


def num(v):
    return float(v or 0)


def delivery_progress():
    """Delivered / on the way / remaining for the latest ongoing disaster, measured by value (BDT)."""
    d = query("SELECT Disaster_ID, Disaster_Name FROM disaster WHERE Status='Ongoing' ORDER BY Start_Time DESC LIMIT 1")
    if not d:
        return None
    did = d[0]["Disaster_ID"]

    need = num(query(
        "SELECT SUM(f.Predicted_Qty * r.Unit_Cost) AS v FROM demand_forecast f "
        "JOIN resource r ON r.Resource_ID = f.Resource_ID WHERE f.Disaster_ID=%s", (did,))[0]["v"])

    by_status = {row["s"]: num(row["v"]) for row in query(
        "SELECT rd.Dis_Status AS s, SUM(rd.Quantity * r.Unit_Cost) AS v FROM relief_distribution rd "
        "JOIN resource r ON r.Resource_ID = rd.Resource_ID WHERE rd.Disaster_ID=%s GROUP BY rd.Dis_Status", (did,))}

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
    zones = query(
        "SELECT Zone_ID,Zone_Name,Latitude,Longitude,Shelter_Capacity,Shelter_Occupancy,"
        "Open_Reports,Gap_Score,Alert_Level FROM v_zone_dashboard WHERE Latitude IS NOT NULL"
    )
    for z in zones:
        for k in ("Latitude", "Longitude", "Shelter_Capacity", "Shelter_Occupancy", "Open_Reports", "Gap_Score"):
            z[k] = float(z[k] or 0)
        z["Alert_Level"] = z["Alert_Level"] or "OK"

    alerts = query(
        "SELECT Alert_Type,Severity,Message,Created_At FROM alert "
        "WHERE Status='Open' ORDER BY Created_At DESC LIMIT 20"
    )

    stock = query(
        "SELECT r.Resource_ID, r.Resource_Name, r.Unit, "
        "COALESCE(SUM(i.Quantity),0) AS Quantity, "
        "COALESCE(SUM(i.Quantity * r.Unit_Cost),0) AS Value, "
        "COALESCE(SUM(i.Quantity <= i.Low_Stock_Threshold),0) AS Low_Count, "
        "COUNT(i.Inventory_ID) AS Stores "
        "FROM resource r LEFT JOIN inventory i ON i.Resource_ID = r.Resource_ID "
        "GROUP BY r.Resource_ID, r.Resource_Name, r.Unit, r.Unit_Cost ORDER BY r.Resource_ID"
    )
    for s in stock:
        for k in ("Quantity", "Value", "Low_Count", "Stores"):
            s[k] = num(s[k])

    return {"zones": zones, "alerts": alerts, "stock": stock, "delivery": delivery_progress()}