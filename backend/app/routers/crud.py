import pymysql
from fastapi import APIRouter, Body, Depends, HTTPException

from ..auth import division_scope, writer
from ..db import execute, query

router = APIRouter(prefix="/api")

# table -> primary key (whitelist: only these tables are reachable)
TABLES = {
    "zone": "Zone_ID",
    "shelter": "Shelter_ID",
    "victim": "Victim_ID",
    "volunteer": "Volunteer_ID",
    "organization": "Organization_ID",
}

# table -> (prefix, number width) used to auto-generate IDs
ID_FORMAT = {
    "zone": ("Z", 3),
    "shelter": ("S", 4),
    "victim": ("V", 5),
    "volunteer": ("VL", 4),
    "organization": ("O", 3),
}

# How a Coordinator is limited to their own divisions. The %s receives the division list, e.g. 'Sylhet'.
ZONES_IN_SCOPE = "SELECT Zone_ID FROM zone WHERE FIND_IN_SET(Division, %s)"
SCOPE_SQL = {
    "zone": "FIND_IN_SET(`Division`, %s)",
    "shelter": f"`Zone_ID` IN ({ZONES_IN_SCOPE})",
    "victim": f"`Zone_ID` IN ({ZONES_IN_SCOPE})",
    "volunteer": f"`Zone_ID` IN ({ZONES_IN_SCOPE})",
    "organization": None,  # organizations are not tied to a division
}


def meta(table):
    if table not in TABLES:
        raise HTTPException(404, "Unknown table")
    info = query(f"SHOW COLUMNS FROM `{table}`")
    cols = [c["Field"] for c in info]
    required = {c["Field"] for c in info if c["Null"] == "NO"}  # NOT NULL columns
    return TABLES[table], cols, required


def clean(data, cols, required, for_update=False):
    out = {}
    for k, v in data.items():
        if k not in cols:
            continue
        if v == "" or v is None:
            if k in required or not for_update:
                continue  # leave out: default applies (create) or value stays unchanged (update)
            out[k] = None  # clearing an optional field while editing
        else:
            out[k] = v
    return out


def db_message(e):
    return e.args[1] if len(e.args) > 1 else str(e)


def explain(e):
    return {
        1062: "That ID already exists",
        1451: "Cannot delete: other records depend on this row",
        1452: "Invalid reference: a related ID (zone, shelter, etc.) does not exist",
    }.get(e.args[0], db_message(e))


def run(sql, params):
    try:
        return execute(sql, params)
    except pymysql.err.IntegrityError as e:
        raise HTTPException(409, explain(e))
    except pymysql.err.MySQLError as e:
        raise HTTPException(400, db_message(e))


def next_id(table, pk):
    prefix, width = ID_FORMAT[table]
    rows = query(
        f"SELECT MAX(CAST(SUBSTRING(`{pk}`, %s) AS UNSIGNED)) AS m FROM `{table}` WHERE `{pk}` REGEXP %s",
        (len(prefix) + 1, f"^{prefix}[0-9]+$"),
    )
    return f"{prefix}{(rows[0]['m'] or 0) + 1:0{width}d}"


# ---------------- division limits for Coordinators (scope is None for the Admin) ----------------
def nice(scope):
    return scope.replace(",", ", ")


def check_write_allowed(table, scope):
    if scope and table == "organization":
        raise HTTPException(403, "Only the Admin can change organizations")


def row_in_scope(table, pk, id, scope):
    cond = SCOPE_SQL[table]
    if not scope or cond is None:
        return True
    return bool(query(f"SELECT 1 FROM `{table}` WHERE `{pk}`=%s AND {cond}", (id, scope)))


def check_data_in_scope(table, d, scope, partial=False):
    """A Coordinator may only save data that belongs to their own divisions."""
    if not scope:
        return
    if table == "zone":
        if d.get("Division") is None and partial:
            return
        if d.get("Division") not in scope.split(","):
            raise HTTPException(403, f"Division must be one of: {nice(scope)}")
        return
    zone_id = d.get("Zone_ID")
    if zone_id and not query("SELECT 1 FROM zone WHERE Zone_ID=%s AND FIND_IN_SET(Division, %s)", (zone_id, scope)):
        raise HTTPException(403, f"Zone {zone_id} is outside your division(s): {nice(scope)}")
    shelter_id = d.get("Shelter_ID") if table == "victim" else None
    if shelter_id and not query(
            "SELECT 1 FROM shelter s JOIN zone z ON z.Zone_ID = s.Zone_ID WHERE s.Shelter_ID=%s AND FIND_IN_SET(z.Division, %s)",
            (shelter_id, scope)):
        raise HTTPException(403, f"Shelter {shelter_id} is outside your division(s): {nice(scope)}")


@router.get("/{table}")
def list_rows(table: str, search: str = "", user=Depends(writer)):
    pk, cols, _ = meta(table)
    scope = division_scope(user)
    concat = 'CONCAT_WS(" ",' + ",".join(f"`{c}`" for c in cols) + ")"
    sql = f"SELECT * FROM `{table}` WHERE {concat} LIKE %s"
    params = [f"%{search}%"]
    if scope and SCOPE_SQL[table]:
        sql += f" AND {SCOPE_SQL[table]}"
        params.append(scope)
    return query(sql + f" ORDER BY `{pk}` LIMIT 500", tuple(params))


# NOTE: this route must stay above /{table}/{id}, otherwise "next-id" is read as a record ID
@router.get("/{table}/next-id")
def preview_id(table: str, user=Depends(writer)):
    pk, _, _ = meta(table)
    return {"id": next_id(table, pk)}


@router.get("/{table}/{id}")
def get_row(table: str, id: str, user=Depends(writer)):
    pk, _, _ = meta(table)
    scope = division_scope(user)
    rows = query(f"SELECT * FROM `{table}` WHERE `{pk}`=%s", (id,))
    if not rows or not row_in_scope(table, pk, id, scope):
        raise HTTPException(404, "Not found")
    return rows[0]


@router.post("/{table}", status_code=201)
def create_row(table: str, data: dict = Body(...), user=Depends(writer)):
    pk, cols, required = meta(table)
    scope = division_scope(user)
    check_write_allowed(table, scope)
    d = clean(data, cols, required)
    d.pop(pk, None)

    # a Coordinator with one division does not have to choose it for a new zone
    if scope and table == "zone" and not d.get("Division") and "," not in scope:
        d["Division"] = scope

    # every column except the ID must be filled in
    missing = [c.replace("_", " ") for c in cols if c != pk and c not in d]
    if missing:
        raise HTTPException(422, "Please fill in all fields: " + ", ".join(missing))

    check_data_in_scope(table, d, scope)

    for _ in range(5):
        d[pk] = next_id(table, pk)  # always generated by the server
        names = ",".join(f"`{c}`" for c in d)
        marks = ",".join(["%s"] * len(d))
        try:
            execute(f"INSERT INTO `{table}` ({names}) VALUES ({marks})", tuple(d.values()))
            return {"ok": True, "id": d[pk]}
        except pymysql.err.IntegrityError as e:
            if e.args[0] != 1062:  # 1062 = someone else just took this ID, so try the next one
                raise HTTPException(409, explain(e))
        except pymysql.err.MySQLError as e:
            raise HTTPException(400, db_message(e))
    raise HTTPException(409, "Could not generate a unique ID, please try again")


@router.put("/{table}/{id}")
def update_row(table: str, id: str, data: dict = Body(...), user=Depends(writer)):
    pk, cols, required = meta(table)
    scope = division_scope(user)
    check_write_allowed(table, scope)
    if not row_in_scope(table, pk, id, scope):
        raise HTTPException(403, f"This record is outside your division(s): {nice(scope)}")
    d = clean(data, cols, required, for_update=True)
    d.pop(pk, None)
    if not d:
        raise HTTPException(422, "Nothing to update")
    check_data_in_scope(table, d, scope, partial=True)
    sets = ",".join(f"`{c}`=%s" for c in d)
    run(f"UPDATE `{table}` SET {sets} WHERE `{pk}`=%s", (*d.values(), id))
    return {"ok": True}


@router.delete("/{table}/{id}")
def delete_row(table: str, id: str, user=Depends(writer)):
    pk, _, _ = meta(table)
    scope = division_scope(user)
    check_write_allowed(table, scope)
    if not row_in_scope(table, pk, id, scope):
        raise HTTPException(403, f"This record is outside your division(s): {nice(scope)}")
    run(f"DELETE FROM `{table}` WHERE `{pk}`=%s", (id,))
    return {"ok": True}