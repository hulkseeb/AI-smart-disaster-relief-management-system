"""Tamper-evident delivery ledger (Feature 4, steps 8-11).

TWO hash chains, both append-only:

1. Dispatch chain  (table delivery_ledger, already in the database)
   The database trigger writes one entry for every relief_distribution row at dispatch time:
       H_i = SHA-256( H_(i-1) | Dis_ID | Disaster | Zone | Resource | Organization | Quantity | Delivered_At )
   Changing the quantity, zone, resource, organization or time of a delivery afterwards changes the
   recomputed hash, so it no longer matches the stored one.

2. Confirmation chain  (table delivery_confirmation, added by Phase 3/4)
   One entry per confirmed delivery, written by the application when the receiver confirms:
       H_i = SHA-256( H_(i-1) | canonical JSON of the confirmation )
   Each entry also stores the dispatch hash of the same delivery, which welds the two chains together.

The first entry of each chain links to GENESIS (64 zeros).
A third safety net, ledger_checkpoint, stores the head of each chain from time to time. It exposes the
one thing a chain cannot show by itself: deletion of the NEWEST entries.

All checking logic below is pure (no database) so it can be unit tested. The database functions at the
bottom load the rows and call it.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime

from ..db import execute, query

GENESIS = "0" * 64
BASELINE_NOTE = "baseline"


# ---------------------------------------------------------------- hashing (pure)
def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fmt_dt(value) -> str:
    """Datetime text exactly as MySQL prints it inside CONCAT (YYYY-MM-DD HH:MM:SS)."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def dispatch_hash(prev_hash: str, d: dict) -> str:
    """Recompute a dispatch-ledger hash. Mirrors trigger trg_dist_after_insert and v_ledger_verification."""
    parts = [
        prev_hash,
        str(d["Dis_ID"]),
        d.get("Disaster_ID") or "",
        d.get("Zone_ID") or "",
        d.get("Resource_ID") or "",
        d.get("Organization_ID") or "",
        "" if d.get("Quantity") is None else str(int(d["Quantity"])),
        fmt_dt(d.get("Delivered_At")),
    ]
    return _sha256("|".join(parts))


CONFIRMATION_FIELDS = ("Dis_ID", "Receipt_Code", "Dispatch_Hash", "Quantity", "Confirmed_By_User_ID",
                       "Receiver_Name", "Recipient_Reference", "Method", "Confirmed_At")


def canonical_confirmation(rec: dict) -> str:
    """One fixed text form of a confirmation record, so the same record always gives the same hash."""
    data = {k: rec.get(k) for k in CONFIRMATION_FIELDS}
    data["Confirmed_At"] = fmt_dt(data["Confirmed_At"])
    data["Quantity"] = None if data["Quantity"] is None else int(data["Quantity"])
    data["Confirmed_By_User_ID"] = None if data["Confirmed_By_User_ID"] is None else int(data["Confirmed_By_User_ID"])
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def confirmation_hash(prev_hash: str, rec: dict) -> str:
    return _sha256(prev_hash + "|" + canonical_confirmation(rec))


def checkpoint_hash(prev_checkpoint_hash: str, chain: str, latest_id: int, count: int, head_hash: str) -> str:
    """Mirrors the SQL used for the baseline checkpoint in apply_phase3_4_migration.py."""
    return _sha256("|".join([prev_checkpoint_hash, chain, str(int(latest_id)), str(int(count)), head_hash]))


# ---------------------------------------------------------------- verification (pure)
def _problem(chain, status, detail, entry=None, dis_id=None, zone_id=None):
    return {"chain": chain, "status": status, "detail": detail,
            "entry_id": entry, "dis_id": dis_id, "zone_id": zone_id}


def verify_dispatch_chain(entries, distributions):
    """entries: dicts sorted by Ledger_ID. distributions: {Dis_ID: relief_distribution row}.
    Returns (status_by_ledger_id, problems)."""
    status, problems, prev = {}, [], GENESIS
    seen = set()
    for e in entries:
        lid, dis_id = e["Ledger_ID"], e["Dis_ID"]
        seen.add(dis_id)
        d = distributions.get(dis_id)
        zone = d.get("Zone_ID") if d else None
        if d is None:
            s, detail = "DELETED", "The delivery record this ledger entry points to no longer exists."
        elif dispatch_hash(e["Prev_Hash"], d) != e["Record_Hash"]:
            s, detail = "TAMPERED", ("The delivery record (quantity, zone, resource, organization or time) "
                                     "was changed after it was written to the ledger.")
        elif e["Prev_Hash"] != prev:
            s, detail = "CHAIN_BROKEN", ("This entry does not link to the entry before it: an entry was "
                                         "deleted, inserted or reordered.")
        else:
            s, detail = "OK", None
        status[lid] = s
        if s != "OK":
            problems.append(_problem("dispatch", s, detail, lid, dis_id, zone))
        prev = e["Record_Hash"]
    for dis_id, d in distributions.items():
        if dis_id not in seen:
            problems.append(_problem("dispatch", "MISSING_LEDGER_ENTRY",
                                     "This delivery exists but has no ledger entry (the entry was deleted).",
                                     None, dis_id, d.get("Zone_ID")))
    return status, problems


def verify_confirmation_chain(entries, distributions, dispatch_by_dis, baseline_ledger_id=0):
    """entries: delivery_confirmation rows sorted by Confirmation_ID.
    dispatch_by_dis: {Dis_ID: delivery_ledger row}. Returns (status_by_confirmation_id, problems, legacy_count)."""
    status, problems, prev = {}, [], GENESIS
    confirmed = set()
    for e in entries:
        cid, dis_id = e["Confirmation_ID"], e["Dis_ID"]
        confirmed.add(dis_id)
        d = distributions.get(dis_id)
        disp = dispatch_by_dis.get(dis_id)
        zone = d.get("Zone_ID") if d else None
        s, detail = "OK", None
        if d is None:
            s, detail = "DELETED", "The delivery this confirmation belongs to no longer exists."
        elif confirmation_hash(e["Prev_Hash"], e) != e["Record_Hash"]:
            s, detail = "TAMPERED", "The confirmation record was changed after it was written."
        elif e["Prev_Hash"] != prev:
            s, detail = "CHAIN_BROKEN", "A confirmation was deleted, inserted or reordered before this one."
        else:
            mismatches = []
            if d.get("Dis_Status") != "Delivered":
                mismatches.append(f"status is '{d.get('Dis_Status')}' but a confirmation exists")
            if d.get("Quantity") is None or int(d["Quantity"]) != int(e["Quantity"]):
                mismatches.append("delivery quantity differs from the confirmed quantity")
            if d.get("Receipt_Code") != e["Receipt_Code"]:
                mismatches.append("receipt code differs")
            if fmt_dt(d.get("Confirmed_At")) != fmt_dt(e["Confirmed_At"]):
                mismatches.append("confirmation time differs")
            if disp is None or disp["Record_Hash"] != e["Dispatch_Hash"]:
                mismatches.append("dispatch hash does not match the dispatch ledger")
            if mismatches:
                s, detail = "MISMATCH", "Confirmation no longer agrees with the delivery record: " + "; ".join(mismatches) + "."
        status[cid] = s
        if s != "OK":
            problems.append(_problem("confirmation", s, detail, cid, dis_id, zone))
        prev = e["Record_Hash"]

    legacy = 0
    for dis_id, d in distributions.items():
        if d.get("Dis_Status") != "Delivered" or dis_id in confirmed:
            continue
        lid = (dispatch_by_dis.get(dis_id) or {}).get("Ledger_ID")
        if lid is None:
            continue  # no ledger entry at all: already reported as MISSING_LEDGER_ENTRY
        if lid <= baseline_ledger_id:
            legacy += 1  # delivered before Phase 4 existed: no receipt confirmation to expect
        else:
            problems.append(_problem(
                "confirmation", "UNRECORDED_CONFIRMATION",
                "Marked Delivered but there is no confirmation record (status was changed outside the app).",
                None, dis_id, d.get("Zone_ID")))
    return status, problems, legacy


def verify_checkpoints(checkpoints, dispatch_entries, confirmation_entries):
    """checkpoints: ledger_checkpoint rows sorted by Checkpoint_ID."""
    chains = {"dispatch": (dispatch_entries, "Ledger_ID"), "confirmation": (confirmation_entries, "Confirmation_ID")}
    problems, last_hash = [], {"dispatch": GENESIS, "confirmation": GENESIS}
    for cp in checkpoints:
        chain = cp["Chain"]
        entries, key = chains[chain]
        label = f"Checkpoint #{cp['Checkpoint_ID']} ({chain} chain)"
        expected = checkpoint_hash(cp["Prev_Checkpoint_Hash"], chain, cp["Latest_Entry_ID"], cp["Entry_Count"], cp["Head_Hash"])
        if expected != cp["Checkpoint_Hash"]:
            problems.append(_problem("checkpoint", "CHECKPOINT_TAMPERED", f"{label} was changed after it was written.", cp["Checkpoint_ID"]))
        elif cp["Prev_Checkpoint_Hash"] != last_hash[chain]:
            problems.append(_problem("checkpoint", "CHECKPOINT_CHAIN_BROKEN", f"{label} does not link to the checkpoint before it.", cp["Checkpoint_ID"]))
        last_hash[chain] = cp["Checkpoint_Hash"]

        index = next((i for i, e in enumerate(entries) if e[key] == cp["Latest_Entry_ID"]), None)
        if index is None:
            problems.append(_problem("checkpoint", "MISSING_HEAD",
                                     f"{label} was taken at entry {cp['Latest_Entry_ID']}, which no longer exists: "
                                     f"the newest entries were deleted.", cp["Checkpoint_ID"]))
        elif entries[index]["Record_Hash"] != cp["Head_Hash"]:
            problems.append(_problem("checkpoint", "HEAD_CHANGED",
                                     f"{label}: entry {cp['Latest_Entry_ID']} has a different hash than when the checkpoint was taken.", cp["Checkpoint_ID"]))
        elif index + 1 != cp["Entry_Count"]:
            problems.append(_problem("checkpoint", "COUNT_MISMATCH",
                                     f"{label} recorded {cp['Entry_Count']} entries up to that point but {index + 1} exist now: "
                                     f"older entries were removed.", cp["Checkpoint_ID"]))
    return problems


def verify_all(dispatch_entries, confirmations, distributions, checkpoints, baseline_ledger_id=0):
    """Run every check. Pure function: the unit tests call this directly."""
    dispatch_entries = sorted(dispatch_entries, key=lambda e: e["Ledger_ID"])
    confirmations = sorted(confirmations, key=lambda e: e["Confirmation_ID"])
    checkpoints = sorted(checkpoints, key=lambda c: c["Checkpoint_ID"])
    dispatch_by_dis = {e["Dis_ID"]: e for e in dispatch_entries}

    d_status, d_problems = verify_dispatch_chain(dispatch_entries, distributions)
    c_status, c_problems, legacy = verify_confirmation_chain(confirmations, distributions, dispatch_by_dis, baseline_ledger_id)
    cp_problems = verify_checkpoints(checkpoints, dispatch_entries, confirmations)
    problems = d_problems + c_problems + cp_problems
    return {
        "valid": not problems,
        "dispatch_status": d_status,
        "confirmation_status": c_status,
        "problems": problems,
        "counts": {"dispatch_entries": len(dispatch_entries), "confirmation_entries": len(confirmations),
                   "checkpoints": len(checkpoints), "legacy_delivered_without_confirmation": legacy},
    }


# ---------------------------------------------------------------- database layer
def load_state():
    dispatch = query("SELECT Ledger_ID,Dis_ID,Prev_Hash,Record_Hash,Created_At FROM delivery_ledger ORDER BY Ledger_ID")
    confirmations = query("SELECT * FROM delivery_confirmation ORDER BY Confirmation_ID")
    checkpoints = query("SELECT * FROM ledger_checkpoint ORDER BY Checkpoint_ID")
    rows = query("""SELECT d.Dis_ID,d.Disaster_ID,d.Zone_ID,d.Resource_ID,d.Organization_ID,d.Quantity,d.Delivered_At,
                           d.Dis_Status,d.Receipt_Code,d.Confirmed_By,d.Confirmed_At
                    FROM relief_distribution d""")
    distributions = {r["Dis_ID"]: r for r in rows}
    first = next((c for c in checkpoints if c["Chain"] == "dispatch"), None)
    baseline = int(first["Latest_Entry_ID"]) if first else 0
    return dispatch, confirmations, checkpoints, distributions, baseline


def verify(user_id=None, record=True):
    """Verify everything and (by default) write the run to ledger_verification_log.
    Raises an open LEDGER_TAMPER alert when something is wrong and resolves it when the ledger is clean again."""
    dispatch, confirmations, checkpoints, distributions, baseline = load_state()
    result = verify_all(dispatch, confirmations, distributions, checkpoints, baseline)
    n = len(result["problems"])
    summary = ("All ledger entries verified." if result["valid"]
               else f"{n} integrity problem(s) found: " + ", ".join(sorted({p['status'] for p in result['problems']})))
    result["summary"] = summary
    result["verified_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if record:
        execute("""INSERT INTO ledger_verification_log (Run_By,Is_Valid,Dispatch_Entries,Confirmation_Entries,Problem_Count,Summary)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (user_id, 1 if result["valid"] else 0, result["counts"]["dispatch_entries"],
                 result["counts"]["confirmation_entries"], n, summary[:255]))
        _sync_tamper_alert(result["valid"], n, summary)
    return result


def _sync_tamper_alert(valid, problem_count, summary):
    active = query("SELECT Alert_ID FROM alert WHERE Alert_Type='LEDGER_TAMPER' AND Status IN ('Open','Acknowledged') ORDER BY Alert_ID DESC")
    if valid:
        if active:
            execute("UPDATE alert SET Status='Resolved' WHERE Alert_Type='LEDGER_TAMPER' AND Status IN ('Open','Acknowledged')")
        return
    message = f"Delivery ledger verification failed: {summary}"[:255]
    if active:
        execute("UPDATE alert SET Message=%s WHERE Alert_ID=%s", (message, active[0]["Alert_ID"]))
    else:
        execute("INSERT INTO alert (Alert_Type,Severity,Message,Status) VALUES ('LEDGER_TAMPER','Critical',%s,'Open')", (message,))


def last_verification():
    rows = query("SELECT * FROM ledger_verification_log ORDER BY Run_ID DESC LIMIT 1")
    ok = query("SELECT Run_At FROM ledger_verification_log WHERE Is_Valid=1 ORDER BY Run_ID DESC LIMIT 1")
    return {"last_run": rows[0] if rows else None, "last_success_at": ok[0]["Run_At"] if ok else None}


def create_checkpoint(user_id, note=None):
    """Anchor the current head of each chain. Refused while the ledger fails verification, so a
    checkpoint can never cement a tampered state."""
    result = verify(user_id)
    if not result["valid"]:
        raise ValueError("The ledger does not pass verification, so a checkpoint was not created. "
                         "Resolve the integrity problems first.")
    dispatch, confirmations, checkpoints, _, _ = load_state()
    created = []
    for chain, entries, key in (("dispatch", dispatch, "Ledger_ID"), ("confirmation", confirmations, "Confirmation_ID")):
        if not entries:
            continue
        head = entries[-1]
        prev_cp = next((c for c in reversed(checkpoints) if c["Chain"] == chain), None)
        if prev_cp and prev_cp["Latest_Entry_ID"] == head[key] and prev_cp["Entry_Count"] == len(entries):
            continue  # nothing new since the last checkpoint of this chain
        prev_hash = prev_cp["Checkpoint_Hash"] if prev_cp else GENESIS
        cp_hash = checkpoint_hash(prev_hash, chain, head[key], len(entries), head["Record_Hash"])
        execute("""INSERT INTO ledger_checkpoint (Chain,Latest_Entry_ID,Entry_Count,Head_Hash,Prev_Checkpoint_Hash,Checkpoint_Hash,Created_By,Note)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (chain, head[key], len(entries), head["Record_Hash"], prev_hash, cp_hash, user_id, note))
        created.append({"chain": chain, "latest_entry_id": head[key], "entry_count": len(entries), "checkpoint_hash": cp_hash})
    return created


def last_confirmation_hash(cur):
    """Used inside the confirmation transaction. Returns the hash the next confirmation must link to."""
    cur.execute("SELECT Record_Hash FROM delivery_confirmation ORDER BY Confirmation_ID DESC LIMIT 1 FOR UPDATE")
    row = cur.fetchone()
    return row["Record_Hash"] if row else GENESIS


def entries_view(result, scope=None, org_id=None, status_filter=None, search=None, limit=100, offset=0):
    """Ledger history rows (newest first) joined with delivery details and their verification status."""
    sql = """SELECT l.Ledger_ID,l.Dis_ID,l.Prev_Hash,l.Record_Hash,l.Created_At,
                    d.Receipt_Code,d.Dis_Status,d.Quantity,d.Zone_ID,z.Zone_Name,z.Division,d.Resource_ID,r.Resource_Name,
                    d.Organization_ID,d.Disaster_ID,d.Confirmed_By,d.Confirmed_At,
                    c.Confirmation_ID,c.Record_Hash AS Confirmation_Hash,c.Prev_Hash AS Confirmation_Prev_Hash
             FROM delivery_ledger l
             LEFT JOIN relief_distribution d ON d.Dis_ID=l.Dis_ID
             LEFT JOIN zone z ON z.Zone_ID=d.Zone_ID
             LEFT JOIN resource r ON r.Resource_ID=d.Resource_ID
             LEFT JOIN delivery_confirmation c ON c.Dis_ID=l.Dis_ID
             WHERE 1=1"""
    params = []
    if scope:
        sql += " AND FIND_IN_SET(z.Division,%s)"
        params.append(scope)
    if org_id:
        sql += " AND d.Organization_ID=%s"
        params.append(org_id)
    if search:
        sql += " AND (l.Dis_ID LIKE %s OR d.Receipt_Code LIKE %s OR z.Zone_Name LIKE %s)"
        params += [f"%{search}%"] * 3
    rows = query(sql + " ORDER BY l.Ledger_ID DESC", tuple(params))
    for row in rows:
        row["Verification_Status"] = result["dispatch_status"].get(row["Ledger_ID"], "UNKNOWN")
        if row["Confirmation_ID"] is not None:
            row["Confirmation_Status"] = result["confirmation_status"].get(row["Confirmation_ID"], "UNKNOWN")
        else:
            row["Confirmation_Status"] = None
    if status_filter == "problems":
        rows = [r for r in rows if r["Verification_Status"] != "OK" or r["Confirmation_Status"] not in (None, "OK")]
    total = len(rows)
    return total, rows[offset:offset + limit]
