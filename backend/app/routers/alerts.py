"""Alert retrieval and acknowledgement (Feature 3, step 9)."""
from fastapi import APIRouter, Depends, HTTPException

from ..auth import writer
from ..db import execute, query
from ..services.access import monitor_scope, monitor_user

router = APIRouter(prefix="/api/alerts", tags=["Alerts"])

SELECT = """SELECT a.Alert_ID,a.Zone_ID,z.Zone_Name,z.Division,a.Disaster_ID,a.Alert_Type,a.Severity,a.Message,a.Status,
                   a.Created_At,a.Acknowledged_By,u.Full_Name AS Acknowledged_By_Name,a.Acknowledged_At
            FROM alert a LEFT JOIN zone z ON z.Zone_ID=a.Zone_ID LEFT JOIN app_user u ON u.User_ID=a.Acknowledged_By WHERE 1=1"""


def _scope_sql(user, scope):
    """Zone alerts follow the division scope. Ledger-tamper alerts have no zone and go to Admin and Coordinators."""
    if not scope:
        return "", []
    extra = " OR (a.Zone_ID IS NULL AND a.Alert_Type='LEDGER_TAMPER')" if user["Role"] == "Coordinator" else ""
    return f" AND (FIND_IN_SET(z.Division,%s){extra})", [scope]


@router.get("")
def list_alerts(status: str = "active", disaster_id: str | None = None, zone_id: str | None = None,
                alert_type: str | None = None, limit: int = 100, user=Depends(monitor_user)):
    sql, params = SELECT, []
    frag, p = _scope_sql(user, monitor_scope(user))
    sql += frag; params += p
    if status == "active":
        sql += " AND a.Status IN ('Open','Acknowledged')"
    elif status in ("Open", "Acknowledged", "Resolved"):
        sql += " AND a.Status=%s"; params.append(status)
    elif status != "all":
        raise HTTPException(422, "status must be active, all, Open, Acknowledged or Resolved")
    for column, value in (("a.Disaster_ID", disaster_id), ("a.Zone_ID", zone_id), ("a.Alert_Type", alert_type)):
        if value:
            sql += f" AND {column}=%s"; params.append(value)
    sql += " ORDER BY (a.Status='Open') DESC, FIELD(a.Severity,'Critical','Warning','Info'), a.Created_At DESC LIMIT %s"
    params.append(max(1, min(limit, 500)))
    return {"alerts": query(sql, tuple(params))}


@router.post("/{alert_id}/acknowledge")
def acknowledge(alert_id: int, user=Depends(writer)):
    frag, p = _scope_sql(user, monitor_scope(user))
    rows = query(SELECT + " AND a.Alert_ID=%s" + frag, tuple([alert_id] + p))
    if not rows:
        raise HTTPException(404, "Alert not found.")
    alert = rows[0]
    if alert["Status"] == "Resolved":
        raise HTTPException(409, "This alert is already resolved.")
    if alert["Status"] == "Acknowledged":
        return {**alert, "message": "Already acknowledged."}
    execute("UPDATE alert SET Status='Acknowledged',Acknowledged_By=%s,Acknowledged_At=NOW() WHERE Alert_ID=%s AND Status='Open'",
            (user["User_ID"], alert_id))
    return query(SELECT + " AND a.Alert_ID=%s", (alert_id,))[0]
