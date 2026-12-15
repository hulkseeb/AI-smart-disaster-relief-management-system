"""Feature 4: receipt codes and hash-chain tamper detection (no database needed)."""
import copy
from datetime import datetime

from app.services import ledger_service as L
from app.services import receipt_service as rs


def build(n=5):
    dist, entries, prev = {}, [], L.GENESIS
    for i in range(1, n + 1):
        d = {"Dis_ID": f"RD{i:05d}", "Disaster_ID": "D1", "Zone_ID": "Z1", "Resource_ID": "R001", "Organization_ID": "O1",
             "Quantity": 100 * i, "Delivered_At": datetime(2026, 11, 1, 10, i), "Dis_Status": "In Transit", "Receipt_Code": rs.generate_code(),
             "Confirmed_At": None, "Confirmed_By": None}
        h = L.dispatch_hash(prev, d)
        entries.append({"Ledger_ID": i, "Dis_ID": d["Dis_ID"], "Prev_Hash": prev, "Record_Hash": h})
        dist[d["Dis_ID"]] = d
        prev = h
    return entries, dist


def check(entries, dist, confs=(), cps=()):
    return L.verify_all(entries, list(confs), dist, list(cps), 0)


def test_receipt_codes_are_unique_and_well_formed():           # VD-01
    codes = {rs.generate_code() for _ in range(2000)}
    assert len(codes) == 2000 and all(len(c) == 19 and rs.normalize(c) == c for c in codes)


def test_receipt_normalisation():
    assert rs.normalize("rc-7kq2 m9xt-ab4d whne") == "RC-7KQ2M9XTAB4DWHNE"
    assert rs.normalize("https://h/frontend/pages/delivery-tracking.html?receipt=RC-3E0F1BDF") == "RC-3E0F1BDF"
    assert rs.normalize("nonsense") is None and rs.normalize("RC-12") is None and rs.normalize("") is None


def test_qr_is_svg_and_holds_only_the_token():
    assert b"<svg" in rs.qr_svg("RC-3E0F1BDF", "http://x")


def test_clean_chain_is_valid():
    e, d = build(); assert check(e, d)["valid"]


def test_modified_quantity_is_detected():                       # VD-07
    e, d = build(); d["RD00003"]["Quantity"] += 1
    p = check(e, d)["problems"]; assert [(x["status"], x["dis_id"]) for x in p] == [("TAMPERED", "RD00003")]


def test_deleted_middle_entry_is_detected():                    # VD-08
    e, d = build(); e = [x for x in e if x["Ledger_ID"] != 3]
    assert {"CHAIN_BROKEN", "MISSING_LEDGER_ENTRY"} <= {x["status"] for x in check(e, d)["problems"]}


def test_reordered_entries_are_detected():
    e, d = build(); e[1]["Ledger_ID"], e[2]["Ledger_ID"] = e[2]["Ledger_ID"], e[1]["Ledger_ID"]
    assert "CHAIN_BROKEN" in {x["status"] for x in check(e, d)["problems"]}


def test_deleted_newest_entry_is_caught_by_checkpoint():
    e, d = build(); head = e[-1]
    cp = {"Checkpoint_ID": 1, "Chain": "dispatch", "Latest_Entry_ID": head["Ledger_ID"], "Entry_Count": len(e), "Head_Hash": head["Record_Hash"],
          "Prev_Checkpoint_Hash": L.GENESIS}
    cp["Checkpoint_Hash"] = L.checkpoint_hash(L.GENESIS, "dispatch", cp["Latest_Entry_ID"], cp["Entry_Count"], cp["Head_Hash"])
    assert check(e, d, cps=[cp])["valid"]
    e2 = e[:-1]; d2 = {k: v for k, v in d.items() if k != head["Dis_ID"]}
    assert "MISSING_HEAD" in {x["status"] for x in check(e2, d2, cps=[cp])["problems"]}


def confirmation(prev, d, dispatch_hash, cid=1):
    rec = {"Confirmation_ID": cid, "Dis_ID": d["Dis_ID"], "Receipt_Code": d["Receipt_Code"], "Dispatch_Hash": dispatch_hash, "Quantity": d["Quantity"],
           "Confirmed_By_User_ID": 7, "Receiver_Name": "Rahim", "Recipient_Reference": None, "Method": "QR", "Confirmed_At": datetime(2026, 11, 2, 9, 0), "Prev_Hash": prev}
    rec["Record_Hash"] = L.confirmation_hash(prev, rec)
    return rec


def confirmed_fixture():
    e, d = build(); x = d["RD00002"]
    x.update(Dis_Status="Delivered", Confirmed_At=datetime(2026, 11, 2, 9, 0), Confirmed_By="Rahim")
    return e, d, confirmation(L.GENESIS, x, e[1]["Record_Hash"])


def test_valid_confirmation_chain():
    e, d, c = confirmed_fixture(); assert check(e, d, [c])["valid"]


def test_edited_confirmation_is_detected():
    e, d, c = confirmed_fixture(); c["Receiver_Name"] = "Someone else"
    assert "TAMPERED" in {x["status"] for x in check(e, d, [c])["problems"]}


def test_status_flipped_outside_the_app_is_detected():
    e, d = build(); d["RD00004"]["Dis_Status"] = "Delivered"
    assert "UNRECORDED_CONFIRMATION" in {x["status"] for x in check(e, d)["problems"]}


def test_confirmed_delivery_with_changed_quantity_is_detected():
    e, d, c = confirmed_fixture(); d["RD00002"]["Quantity"] = 5
    assert {"TAMPERED"} <= {x["status"] for x in check(e, d, [c])["problems"]}
