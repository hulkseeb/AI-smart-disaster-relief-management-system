"""Ledger history, integrity verification, checkpoints and audit export (Feature 4)."""
import csv
import io
import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from ..auth import current_user, division_scope
from ..db import query
from ..services import ledger_service as ledger
from ..services.access import admin_only, ledger_user, user_org

router = APIRouter(prefix="/api/ledger", tags=["Delivery Ledger"])


def _scope(user):
    return division_scope(user) if user["Role"] == "Coordinator" else None


def _filter_problems(result, scope):
    """A coordinator sees problems for their own divisions (plus ledger-wide ones). The verdict itself is global,
    because a broken chain cannot be limited to one division."""
    if not scope:
        return result["problems"], 0
    zones = {r["Zone_ID"] for r in query("SELECT Zone_ID FROM zone WHERE FIND_IN_SET(Division,%s)", (scope,))}
    shown = [p for p in result["problems"] if p["zone_id"] is None or p["zone_id"] in zones]
    return shown, len(result["problems"]) - len(shown)


def _overview(user, record):
    result = ledger.verify(user["User_ID"], record=record)
    problems, hidden = _filter_problems(result, _scope(user))
    return result, {"valid": result["valid"], "summary": result["summary"], "verified_at": result["verified_at"],
                    "counts": result["counts"], "problems": problems, "problems_in_other_divisions": hidden}


@router.get("")
def ledger_history(status: str | None = None, q: str | None = None, limit: int = 100, offset: int = 0, user=Depends(ledger_user)):
    result, overview = _overview(user, record=False)
    total, entries = ledger.entries_view(result, _scope(user), None, status, q, max(1, min(limit, 500)), max(0, offset))
    conf = query("""SELECT c.Confirmation_ID,c.Dis_ID,c.Receipt_Code,c.Receiver_Name,c.Method,c.Confirmed_At,c.Prev_Hash,c.Record_Hash,
                           u.Full_Name AS Confirmed_By_User, z.Zone_Name
                    FROM delivery_confirmation c JOIN relief_distribution d ON d.Dis_ID=c.Dis_ID
                    LEFT JOIN zone z ON z.Zone_ID=d.Zone_ID LEFT JOIN app_user u ON u.User_ID=c.Confirmed_By_User_ID
                    WHERE 1=1""" + (" AND FIND_IN_SET(z.Division,%s)" if _scope(user) else "") + " ORDER BY c.Confirmation_ID DESC LIMIT 50",
                 (_scope(user),) if _scope(user) else ())
    for c in conf:
        c["Verification_Status"] = result["confirmation_status"].get(c["Confirmation_ID"], "UNKNOWN")
    cps = query("SELECT * FROM ledger_checkpoint ORDER BY Checkpoint_ID DESC LIMIT 20")
    return {"integrity": overview, "last_verification": ledger.last_verification(),
            "total": total, "entries": entries, "confirmations": conf, "checkpoints": cps}


@router.get("/verify")
def verify_ledger(user=Depends(ledger_user)):
    """Recomputes every hash and checks every link. Each run is itself logged as an audit event."""
    return _overview(user, record=True)[1]


@router.post("/checkpoint")
def checkpoint(user=Depends(admin_only)):
    try:
        created = ledger.create_checkpoint(user["User_ID"], "Created from the ledger page")
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"created": created, "message": "Checkpoint saved." if created else "Nothing new since the last checkpoint."}


@router.get("/export")
def export(format: str = "json", user=Depends(ledger_user)):
    result, overview = _overview(user, record=False)
    _, entries = ledger.entries_view(result, _scope(user), None, None, None, 100000, 0)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if format == "csv":
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["Ledger_ID", "Dis_ID", "Receipt_Code", "Zone", "Resource", "Quantity", "Status", "Dispatch_Prev_Hash",
                    "Dispatch_Hash", "Dispatch_Verification", "Confirmed_By", "Confirmed_At", "Confirmation_Hash", "Confirmation_Verification"])
        for e in entries:
            w.writerow([e["Ledger_ID"], e["Dis_ID"], e["Receipt_Code"], e["Zone_Name"], e["Resource_Name"], e["Quantity"], e["Dis_Status"],
                        e["Prev_Hash"], e["Record_Hash"], e["Verification_Status"], e["Confirmed_By"], e["Confirmed_At"],
                        e["Confirmation_Hash"], e["Confirmation_Status"]])
        return Response(out.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="delivery-ledger-{stamp}.csv"'})
    if format != "json":
        raise HTTPException(422, "format must be json or csv")
    report = {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "generated_by": user["Full_Name"],
              "integrity": overview, "checkpoints": query("SELECT * FROM ledger_checkpoint ORDER BY Checkpoint_ID"),
              "entries": entries}
    return Response(json.dumps(report, default=str, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="delivery-ledger-audit-{stamp}.json"'})


@router.get("/{dis_id}")
def ledger_entry(dis_id: str, user=Depends(current_user)):
    if user["Role"] not in ("Admin", "Coordinator", "NGO_Officer"):
        raise HTTPException(403, "Your role cannot view ledger entries.")
    result = ledger.verify(record=False)
    org = user_org(user) if user["Role"] == "NGO_Officer" else None
    if user["Role"] == "NGO_Officer" and not org:
        raise HTTPException(403, "No organization is assigned to your account.")
    total, rows = ledger.entries_view(result, _scope(user), org, None, dis_id, 50, 0)
    row = next((r for r in rows if r["Dis_ID"] == dis_id), None)
    if not row:
        raise HTTPException(404, "No ledger entry for this delivery in your scope.")
    return row
