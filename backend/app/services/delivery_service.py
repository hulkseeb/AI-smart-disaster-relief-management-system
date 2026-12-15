"""Verified delivery tracking (Feature 4, steps 4-7 and 12)."""
from __future__ import annotations

import pymysql

from ..db import CFG, query
from . import access, ledger_service, receipt_service


class Conflict(Exception):
    """Request is valid but the delivery is in the wrong state (HTTP 409)."""


class Invalid(Exception):
    """Request data is not acceptable (HTTP 422)."""


BASE_SELECT = """SELECT d.Dis_ID,d.Receipt_Code,d.Dis_Status,d.Quantity,d.Dis_Date,d.Delivered_At,d.Disaster_ID,
                        d.Zone_ID,z.Zone_Name,z.Division,d.Resource_ID,r.Resource_Name,r.Unit,
                        d.Organization_ID,o.Organization_Name,d.Volunteer_ID,d.Plan_Line_ID,
                        d.Confirmed_By,d.Confirmed_At,d.Confirmation_Method,d.Recipient_Reference
                 FROM relief_distribution d
                 LEFT JOIN zone z ON z.Zone_ID=d.Zone_ID
                 LEFT JOIN resource r ON r.Resource_ID=d.Resource_ID
                 LEFT JOIN organization o ON o.Organization_ID=d.Organization_ID
                 WHERE 1=1"""


def _decorate(row, user):
    allowed, reason = access.confirmation_permission(user, row)
    status = row["Dis_Status"]
    if status == "In Transit":
        state = "ready"
    elif status == "Delivered":
        state, reason = "already_delivered", None
        allowed = False
    elif status == "Cancelled":
        state, allowed, reason = "cancelled", False, "This shipment was cancelled and cannot be confirmed."
    else:
        state, allowed, reason = "not_dispatched", False, f"This shipment is '{status}', not In Transit yet."
    row["state"] = state
    row["can_confirm"] = bool(allowed)
    row["cannot_confirm_reason"] = None if allowed else reason
    row["Receipt_Display"] = receipt_service.display(row["Receipt_Code"]) if row.get("Receipt_Code") else None
    return row


def _hide_code_from_receivers(row, user):
    """Receiving representatives (volunteers) must get the code from the courier (QR or slip), not from a list."""
    if user["Role"] == "Volunteer":
        row["Receipt_Code"] = None
        row["Receipt_Display"] = None
    return row


def list_deliveries(user, status=None, zone_id=None, search=None, limit=100):
    frag, params = access.delivery_visibility(user)
    counts = query(f"SELECT d.Dis_Status AS s, COUNT(*) AS n FROM relief_distribution d LEFT JOIN zone z ON z.Zone_ID=d.Zone_ID WHERE 1=1{frag} GROUP BY d.Dis_Status", tuple(params))
    by = {c["s"]: int(c["n"]) for c in counts}
    summary = {"total": sum(by.values()), "delivered": by.get("Delivered", 0),
               "in_transit": by.get("In Transit", 0), "pending": by.get("Pending", 0)}
    sql, p = BASE_SELECT + frag, list(params)
    if status:
        sql += " AND d.Dis_Status=%s"; p.append(status)
    if zone_id:
        sql += " AND d.Zone_ID=%s"; p.append(zone_id)
    if search:
        sql += " AND (d.Dis_ID LIKE %s OR d.Receipt_Code LIKE %s OR z.Zone_Name LIKE %s OR r.Resource_Name LIKE %s)"
        p += [f"%{search}%"] * 4
    # In Transit first (they are waiting for someone), then newest
    sql += " ORDER BY (d.Dis_Status='In Transit') DESC, d.Delivered_At DESC, d.Dis_ID DESC LIMIT %s"
    p.append(max(1, min(int(limit), 500)))
    rows = [_hide_code_from_receivers(_decorate(r, user), user) for r in query(sql, tuple(p))]
    return {"summary": summary, "deliveries": rows}


def _one(where_sql, value, user):
    frag, params = access.delivery_visibility(user)
    rows = query(BASE_SELECT + frag + where_sql, tuple(params + [value]))
    return _decorate(rows[0], user) if rows else None


def get_delivery(dis_id, user):
    row = _one(" AND d.Dis_ID=%s", dis_id, user)
    if not row:
        raise LookupError("Delivery not found.")
    conf = query("SELECT * FROM delivery_confirmation WHERE Dis_ID=%s", (dis_id,))
    led = query("SELECT Ledger_ID,Prev_Hash,Record_Hash,Created_At FROM delivery_ledger WHERE Dis_ID=%s", (dis_id,))
    row["confirmation"] = conf[0] if conf else None
    if user["Role"] == "Volunteer":
        row["Receipt_Code"] = row["Receipt_Display"] = None
    row["ledger_entry"] = led[0] if led else None
    return row


def verify_receipt(raw_code, user):
    """Look a receipt up. Unknown codes and codes the user may not see give the same answer."""
    code = receipt_service.normalize(raw_code)
    row = _one(" AND d.Receipt_Code=%s", code, user) if code else None
    if not row:
        raise LookupError("Receipt code not recognised. Check the code and try again.")
    return row


def confirm_delivery(raw_code, user, receiver_name, recipient_reference=None, method="MANUAL"):
    receiver_name = (receiver_name or "").strip()
    recipient_reference = (recipient_reference or "").strip() or None
    if len(receiver_name) < 2:
        raise Invalid("Enter the name of the person receiving the delivery.")
    if len(receiver_name) > 100 or (recipient_reference and len(recipient_reference) > 100):
        raise Invalid("Name and reference must be at most 100 characters.")
    if method not in ("QR", "MANUAL"):
        raise Invalid("Method must be QR or MANUAL.")
    code = receipt_service.normalize(raw_code)
    if not code:
        raise LookupError("Receipt code not recognised. Check the code and try again.")

    last_error = None
    for _ in range(3):  # a rare race on the chain head is retried
        try:
            result = _confirm_once(code, user, receiver_name, recipient_reference, method)
            break
        except pymysql.err.IntegrityError as exc:
            if exc.args[0] != 1062 or "uq_conf_prev" not in str(exc):
                raise Conflict("This delivery has already been confirmed.") if "uq_conf_dis" in str(exc) else exc
            last_error = exc
    else:
        raise Conflict("The ledger was busy. Please try again.") from last_error

    # Step 12: a confirmed delivery changes the zone's coverage. A failure here must not undo the confirmation.
    try:
        from . import coverage_service
        cov = coverage_service.recalculate(result["Disaster_ID"], user_id=user["User_ID"], zone_ids=[result["Zone_ID"]], scope=None, source="delivery")
        result["coverage"] = next(iter(cov["zones"]), None)
    except Exception as exc:  # noqa: BLE001
        result["coverage"] = None
        result["coverage_error"] = f"Delivery confirmed, but coverage could not be refreshed: {exc}"
    return result


def _confirm_once(code, user, receiver_name, reference, method):
    conn = pymysql.connect(**{**CFG, "autocommit": False})
    try:
        with conn.cursor() as cur:
            cur.execute("""SELECT d.*, z.Division FROM relief_distribution d
                           LEFT JOIN zone z ON z.Zone_ID=d.Zone_ID WHERE d.Receipt_Code=%s FOR UPDATE""", (code,))
            d = cur.fetchone()
            if not d:
                raise LookupError("Receipt code not recognised. Check the code and try again.")
            allowed, reason = access.confirmation_permission(user, d)
            if not allowed:
                # users who may not even see this shipment get the generic 'not recognised'
                frag, params = access.delivery_visibility(user)
                cur.execute("SELECT 1 FROM relief_distribution d LEFT JOIN zone z ON z.Zone_ID=d.Zone_ID WHERE d.Dis_ID=%s" + frag, [d["Dis_ID"]] + params)
                if not cur.fetchone():
                    raise LookupError("Receipt code not recognised. Check the code and try again.")
                raise PermissionError(reason)
            if d["Dis_Status"] == "Delivered":
                raise Conflict(f"Already confirmed on {d['Confirmed_At']} by {d['Confirmed_By'] or 'an earlier confirmation'}. Duplicate confirmation rejected.")
            if d["Dis_Status"] == "Cancelled":
                raise Conflict("This shipment was cancelled and cannot be confirmed.")
            if d["Dis_Status"] != "In Transit":
                raise Conflict(f"This shipment is '{d['Dis_Status']}', not In Transit, so it cannot be confirmed yet.")

            cur.execute("SELECT Record_Hash FROM delivery_ledger WHERE Dis_ID=%s", (d["Dis_ID"],))
            disp = cur.fetchone()
            if not disp:
                raise Conflict("This shipment has no dispatch ledger entry, so it cannot be confirmed. Contact an administrator.")
            cur.execute("SELECT NOW() AS now")
            now = cur.fetchone()["now"].replace(microsecond=0)

            record = {"Dis_ID": d["Dis_ID"], "Receipt_Code": d["Receipt_Code"], "Dispatch_Hash": disp["Record_Hash"],
                      "Quantity": int(d["Quantity"]), "Confirmed_By_User_ID": user["User_ID"], "Receiver_Name": receiver_name,
                      "Recipient_Reference": reference, "Method": method, "Confirmed_At": now}
            prev = ledger_service.last_confirmation_hash(cur)
            record_hash = ledger_service.confirmation_hash(prev, record)
            cur.execute("""INSERT INTO delivery_confirmation
                           (Dis_ID,Receipt_Code,Confirmed_By_User_ID,Receiver_Name,Recipient_Reference,Method,Confirmed_At,
                            Quantity,Dispatch_Hash,Prev_Hash,Record_Hash)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (record["Dis_ID"], record["Receipt_Code"], user["User_ID"], receiver_name, reference, method, now,
                         record["Quantity"], disp["Record_Hash"], prev, record_hash))
            # Delivered_At is part of the dispatch hash, so it is NOT touched; Confirmed_At carries the real time.
            cur.execute("""UPDATE relief_distribution SET Dis_Status='Delivered', Confirmed_By=%s, Confirmed_At=%s,
                           Confirmation_Method=%s, Recipient_Reference=%s WHERE Dis_ID=%s AND Dis_Status='In Transit'""",
                        (receiver_name, now, method, reference, d["Dis_ID"]))
            if cur.rowcount != 1:
                raise Conflict("This delivery was confirmed by someone else a moment ago.")
            plan_done = False
            if d.get("Plan_Line_ID"):
                cur.execute("UPDATE allocation_line SET Status='Delivered' WHERE Line_ID=%s", (d["Plan_Line_ID"],))
                cur.execute("SELECT Plan_ID FROM allocation_line WHERE Line_ID=%s", (d["Plan_Line_ID"],))
                plan_id = cur.fetchone()["Plan_ID"]
                cur.execute("SELECT COUNT(*) AS n FROM allocation_line WHERE Plan_ID=%s AND Status IN ('Proposed','Dispatched')", (plan_id,))
                if int(cur.fetchone()["n"]) == 0:
                    cur.execute("UPDATE allocation_plan SET Status='Executed' WHERE Plan_ID=%s AND Status='Approved'", (plan_id,))
                    plan_done = cur.rowcount == 1
        conn.commit()
        return {"Dis_ID": d["Dis_ID"], "Status": "Delivered", "Confirmed_At": str(now), "Confirmed_By": receiver_name,
                "Method": method, "Zone_ID": d["Zone_ID"], "Disaster_ID": d["Disaster_ID"],
                "Ledger_Hash": record_hash, "Previous_Hash": prev, "Plan_Executed": plan_done,
                "Message": "Delivery confirmed and added to the tamper-evident ledger."}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
