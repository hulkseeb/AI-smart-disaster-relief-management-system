import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .db import execute, query

router = APIRouter(prefix="/api/auth")

DEFAULT_VICTIM_PASSWORD = "admin123"


class Login(BaseModel):
    username: str
    password: str


class ChangePassword(BaseModel):
    current_password: str
    new_password: str


class RegisterVictim(BaseModel):
    nid: str
    phone: str
    password: str


def verify(password, stored):
    # PHP-style $2y$ hashes are compatible once the prefix is changed to $2b$
    try:
        return bcrypt.checkpw(password.encode(), stored.replace("$2y$", "$2b$", 1).encode())
    except ValueError:
        return False


def hash_password(password):
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(10)).decode()


def check_new_password(pw):
    if len(pw) < 8:
        raise HTTPException(422, "Password must be at least 8 characters")
    if len(pw.encode()) > 72:
        raise HTTPException(422, "Password is too long (maximum 72 characters)")


def first_login_victim(username, password):
    """Every victim already in the victim table can sign in with
    username = Victim ID and the starting password admin123.
    Their account is created on the first login and they can change the password afterwards."""
    if password != DEFAULT_VICTIM_PASSWORD:
        return None
    if query("SELECT 1 FROM app_user WHERE Username=%s OR Victim_ID=%s", (username, username)):
        return None  # account already exists, so the normal password check applies
    rows = query("SELECT Victim_ID, Full_Name FROM victim WHERE Victim_ID=%s", (username,))
    if not rows:
        return None
    v = rows[0]
    execute(
        "INSERT INTO app_user (Username, Password_Hash, Full_Name, Role, Victim_ID) VALUES (%s, %s, %s, 'Victim', %s)",
        (v["Victim_ID"], hash_password(password), v["Full_Name"], v["Victim_ID"]),
    )
    return query("SELECT * FROM app_user WHERE Username=%s", (v["Victim_ID"],))[0]


@router.post("/login")
def login(body: Login, request: Request):
    username = body.username.strip()
    rows = query("SELECT * FROM app_user WHERE Username=%s AND Is_Active=1", (username,))
    u = rows[0] if rows else first_login_victim(username, body.password)
    if not u or not verify(body.password, u["Password_Hash"]):
        raise HTTPException(401, "Invalid username or password")
    execute("UPDATE app_user SET Last_Login=NOW() WHERE User_ID=%s", (u["User_ID"],))
    user = {"User_ID": u["User_ID"], "Full_Name": u["Full_Name"], "Role": u["Role"],
            "Victim_ID": u.get("Victim_ID"), "Divisions": u.get("Divisions")}
    request.session["user"] = user
    return {"user": user}


@router.post("/register-victim")
def register_victim(body: RegisterVictim, request: Request):
    nid, phone = body.nid.strip(), body.phone.strip()
    if not (nid.isdigit() and phone.isdigit()):
        raise HTTPException(422, "NID and phone number must contain digits only")
    check_new_password(body.password)
    rows = query("SELECT Victim_ID, Full_Name FROM victim WHERE NID=%s AND Contact_No=%s", (nid, phone))
    if not rows:
        raise HTTPException(404, "No victim record matches that NID and phone number. "
                                 "Please ask a relief coordinator to register you first.")
    v = rows[0]
    if query("SELECT 1 FROM app_user WHERE Victim_ID=%s OR Username=%s", (v["Victim_ID"], v["Victim_ID"])):
        raise HTTPException(409, f"An account already exists for {v['Victim_ID']}. Please sign in.")
    execute(
        "INSERT INTO app_user (Username, Password_Hash, Full_Name, Role, Victim_ID) VALUES (%s, %s, %s, 'Victim', %s)",
        (v["Victim_ID"], hash_password(body.password), v["Full_Name"], v["Victim_ID"]),
    )
    created = query("SELECT User_ID FROM app_user WHERE Username=%s", (v["Victim_ID"],))[0]
    user = {"User_ID": created["User_ID"], "Full_Name": v["Full_Name"], "Role": "Victim", "Victim_ID": v["Victim_ID"]}
    request.session["user"] = user
    return {"user": user, "username": v["Victim_ID"]}


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


def current_user(request: Request):
    user = request.session.get("user")
    if not user:
        raise HTTPException(401, "Not logged in")
    return user


def staff(user=Depends(current_user)):
    if user["Role"] == "Victim":
        raise HTTPException(403, "Not available for victim accounts")
    return user


def writer(user=Depends(current_user)):
    if user["Role"] not in ("Admin", "Coordinator"):
        raise HTTPException(403, "Your role cannot change data")
    return user


def division_scope(user):
    """Which divisions this user may manage, as text like 'Sylhet' or 'Dhaka,Mymensingh'.
    None means no limit (Admin, NGO officer, volunteer). A Coordinator gets the divisions saved on
    their account, read fresh from the database so an Admin's change applies immediately."""
    if user["Role"] != "Coordinator":
        return None
    rows = query("SELECT Divisions FROM app_user WHERE User_ID=%s AND Is_Active=1", (user["User_ID"],))
    raw = (rows[0]["Divisions"] if rows else "") or ""
    divs = ",".join(p.strip() for p in raw.split(",") if p.strip())
    if not divs:
        raise HTTPException(403, "No division is assigned to your account. Please contact the Admin.")
    return divs


def victim_only(user=Depends(current_user)):
    if user["Role"] != "Victim" or not user.get("Victim_ID"):
        raise HTTPException(403, "This page is for victims only")
    return user


@router.post("/change-password")
def change_password(body: ChangePassword, user=Depends(current_user)):
    rows = query("SELECT Password_Hash FROM app_user WHERE User_ID=%s AND Is_Active=1", (user["User_ID"],))
    if not rows or not verify(body.current_password, rows[0]["Password_Hash"]):
        raise HTTPException(400, "Current password is incorrect")
    check_new_password(body.new_password)
    if body.new_password == body.current_password:
        raise HTTPException(422, "New password must be different from the current one")
    execute("UPDATE app_user SET Password_Hash=%s WHERE User_ID=%s", (hash_password(body.new_password), user["User_ID"]))
    return {"ok": True}