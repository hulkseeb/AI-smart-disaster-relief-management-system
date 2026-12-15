"""Feature 4 + 3 integration tests against a REAL test database.

They are skipped unless you set RELIEF_TEST_DB to a database that holds disaster_relief.sql plus
apply_phase3_4_migration.py. NEVER point this at your real data: the tests confirm deliveries,
and ledger rows can not be deleted.   Windows:  set RELIEF_TEST_DB=disaster_relief_test
"""
import os
import uuid

import pytest

DB = os.getenv("RELIEF_TEST_DB")
pytestmark = pytest.mark.skipif(not DB, reason="set RELIEF_TEST_DB to run database tests")

if DB:
    from app.db import CFG
    CFG["database"] = DB
    from fastapi.testclient import TestClient
    from app.db import execute, query
    from app.main import app
    from app.services import receipt_service as rs


def login(name):
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": name, "password": "admin123"}).status_code == 200
    return c


def new_shipment(zone="Z018"):
    """Insert a fresh In Transit shipment (the database trigger writes its dispatch ledger entry)."""
    inv = query("SELECT Inventory_ID,Organization_ID,Resource_ID FROM inventory WHERE Quantity>5 LIMIT 1")[0]
    dis_id, code = "RT" + uuid.uuid4().hex[:8].upper(), rs.generate_code()
    execute("""INSERT INTO relief_distribution (Dis_ID,Zone_ID,Organization_ID,Resource_ID,Quantity,Dis_Date,Dis_Status,Disaster_ID,Source_Inventory_ID,Receipt_Code)
               VALUES (%s,%s,%s,%s,1,CURDATE(),'In Transit','D012',%s,%s)""", (dis_id, zone, inv["Organization_ID"], inv["Resource_ID"], inv["Inventory_ID"], code))
    return dis_id, code


def test_confirm_updates_ledger_and_rejects_duplicates():       # VD-04, VD-05, VD-10
    admin, (dis, code) = login("admin"), new_shipment()
    r = admin.post("/api/delivery/confirm", json={"receipt_code": code.lower(), "receiver_name": "Test Receiver", "method": "MANUAL"})
    assert r.status_code == 200 and r.json()["Status"] == "Delivered"
    assert admin.post("/api/delivery/confirm", json={"receipt_code": code, "receiver_name": "Again"}).status_code == 409
    assert admin.get("/api/ledger/verify").json()["valid"] is True


def test_invalid_and_unauthorized_confirmations_are_rejected():  # VD-03, VD-09
    _, code = new_shipment()
    assert login("admin").get("/api/delivery/verify/RC-NOPE0000").status_code == 404
    assert login("ngo_haor").post("/api/delivery/confirm", json={"receipt_code": code, "receiver_name": "X Y"}).status_code in (403, 404)
    assert TestClient(app).post("/api/delivery/confirm", json={"receipt_code": code, "receiver_name": "X Y"}).status_code == 401
    assert login("coord_dhaka").post("/api/delivery/confirm", json={"receipt_code": code, "receiver_name": "X Y"}).status_code in (403, 404)


def test_sender_organization_cannot_confirm_its_own_shipment():
    dis, code = new_shipment()
    org = query("SELECT Organization_ID FROM relief_distribution WHERE Dis_ID=%s", (dis,))[0]["Organization_ID"]
    user = query("SELECT Username FROM app_user WHERE Role='NGO_Officer' AND Organization_ID=%s LIMIT 1", (org,))
    if not user:
        pytest.skip("no NGO user for that organization")
    assert login(user[0]["Username"]).post("/api/delivery/confirm", json={"receipt_code": code, "receiver_name": "X Y"}).status_code == 403


def test_volunteer_only_confirms_for_own_zone():
    _, code = new_shipment("Z018")                                # volunteer1 works in Z018
    assert login("volunteer1").post("/api/delivery/confirm", json={"receipt_code": code, "receiver_name": "Local Rep", "method": "QR"}).status_code == 200
    _, other = new_shipment("Z013")
    assert login("volunteer1").post("/api/delivery/confirm", json={"receipt_code": other, "receiver_name": "Local Rep"}).status_code in (403, 404)


def test_editing_a_delivery_after_the_fact_is_detected_and_restored():   # VD-07
    admin = login("admin")
    old = query("SELECT Quantity FROM relief_distribution WHERE Dis_ID='RD00010'")[0]["Quantity"]
    execute("UPDATE relief_distribution SET Quantity=Quantity+9 WHERE Dis_ID='RD00010'")
    try:
        v = admin.get("/api/ledger/verify").json()
        assert not v["valid"] and any(p["status"] == "TAMPERED" and p["dis_id"] == "RD00010" for p in v["problems"])
    finally:
        execute("UPDATE relief_distribution SET Quantity=%s WHERE Dis_ID='RD00010'", (old,))
    assert admin.get("/api/ledger/verify").json()["valid"] is True


def test_recalculation_is_idempotent_and_creates_no_duplicate_alerts():  # UZ-03/04
    admin = login("admin")
    body = {"disaster_id": "D012", "as_of": "2026-11-10 11:30"}
    admin.post("/api/coverage/recalculate", json=body)
    second = admin.post("/api/coverage/recalculate", json=body).json()
    assert second["alerts"]["created"] == 0
    dupes = query("""SELECT Zone_ID,COUNT(*) n FROM alert WHERE Alert_Type='UNREACHED_ZONE' AND Status IN ('Open','Acknowledged')
                     GROUP BY Zone_ID HAVING n>1""")
    assert not dupes


def test_coordinator_scope_on_coverage():
    z = login("coord_sylhet").get("/api/coverage?disaster_id=D012").json()["zones"]
    assert z and {x["Division"] for x in z} == {"Sylhet"}
