"""Who may see or confirm what (Features 3 and 4).

Admin ........ everything
Coordinator .. only zones in their assigned divisions (same rule as the rest of the app)
NGO officer .. coverage/alerts for the divisions where their organization holds stock,
               and only their own organization's shipments
Volunteer .... only deliveries to their own zone (or deliveries assigned to them); they are the receiving representatives
Victim ....... nothing here
"""
from __future__ import annotations

from fastapi import Depends, HTTPException

from ..auth import current_user, division_scope
from ..db import query

NO_DIVISION = "__none__"  # matches no zone in FIND_IN_SET


def monitor_user(user=Depends(current_user)):
    """Read access to zone coverage and alerts."""
    if user["Role"] not in ("Admin", "Coordinator", "NGO_Officer"):
        raise HTTPException(403, "Your role cannot view zone monitoring.")
    return user


def delivery_user(user=Depends(current_user)):
    """Read access to deliveries; volunteers act as receiving representatives."""
    if user["Role"] not in ("Admin", "Coordinator", "NGO_Officer", "Volunteer"):
        raise HTTPException(403, "Your role cannot view deliveries.")
    return user


def ledger_user(user=Depends(current_user)):
    if user["Role"] not in ("Admin", "Coordinator"):
        raise HTTPException(403, "Only administrators and coordinators can view the delivery ledger.")
    return user


def admin_only(user=Depends(current_user)):
    if user["Role"] != "Admin":
        raise HTTPException(403, "Only an administrator can do this.")
    return user


def monitor_scope(user):
    """Division list (text for FIND_IN_SET) the user may monitor, or None for no limit."""
    role = user["Role"]
    if role == "Admin":
        return None
    if role == "Coordinator":
        return division_scope(user)
    if role == "NGO_Officer":
        org = user_org(user)
        rows = query("""SELECT DISTINCT z.Division FROM inventory i JOIN zone z ON z.Zone_ID=i.Zone_ID
                        WHERE i.Organization_ID=%s AND z.Division IS NOT NULL""", (org,)) if org else []
        return ",".join(r["Division"] for r in rows) or NO_DIVISION
    raise HTTPException(403, "Your role cannot view zone monitoring.")


def user_org(user):
    rows = query("SELECT Organization_ID FROM app_user WHERE User_ID=%s AND Is_Active=1", (user["User_ID"],))
    return rows[0]["Organization_ID"] if rows else None


def user_volunteer(user):
    """(Volunteer_ID, Zone_ID) of a volunteer account, read fresh from the database."""
    rows = query("""SELECT v.Volunteer_ID, v.Zone_ID FROM app_user u JOIN volunteer v ON v.Volunteer_ID=u.Volunteer_ID
                    WHERE u.User_ID=%s AND u.Is_Active=1""", (user["User_ID"],))
    return (rows[0]["Volunteer_ID"], rows[0]["Zone_ID"]) if rows else (None, None)


def delivery_visibility(user):
    """SQL fragment + params limiting relief_distribution (alias d) joined to zone (alias z) to what the user may see."""
    role = user["Role"]
    if role == "Admin":
        return "", []
    if role == "Coordinator":
        return " AND FIND_IN_SET(z.Division,%s)", [division_scope(user)]
    if role == "NGO_Officer":
        return " AND d.Organization_ID=%s", [user_org(user) or NO_DIVISION]
    if role == "Volunteer":
        vid, zone = user_volunteer(user)
        return " AND (d.Zone_ID=%s OR d.Volunteer_ID=%s)", [zone or NO_DIVISION, vid or NO_DIVISION]
    raise HTTPException(403, "Your role cannot view deliveries.")


def confirmation_permission(user, dist):
    """(allowed, reason). `dist` needs Zone_ID, Division, Volunteer_ID.
    The sender (NGO officer) can never confirm its own shipment: the receiving side confirms."""
    role = user["Role"]
    if role == "Admin":
        return True, None
    if role == "Coordinator":
        scope = division_scope(user)
        if dist.get("Division") and dist["Division"] in scope.split(","):
            return True, None
        return False, "This delivery is outside your assigned divisions."
    if role == "Volunteer":
        vid, zone = user_volunteer(user)
        if vid and (dist.get("Zone_ID") == zone or dist.get("Volunteer_ID") == vid):
            return True, None
        return False, "You are not the receiving representative for this destination."
    if role == "NGO_Officer":
        return False, "The sending organization cannot confirm its own delivery. The receiving side must confirm."
    return False, "Your role cannot confirm deliveries."
