from fastapi import APIRouter, Body, Depends, HTTPException

from ..auth import victim_only
from ..db import execute, query

router = APIRouter(prefix="/api/me")

CATEGORIES = ("Food", "Water", "Medical", "Shelter", "Other")

# straight-line distance (haversine) from the victim to each shelter, in km
NEAREST_SQL = (
    "SELECT s.Shelter_ID, s.Address, s.Contact_No, s.Latitude, s.Longitude, s.Capacity, "
    "COALESCE(s.Current_Occupancy, 0) AS Occupied, "
    "s.Capacity - COALESCE(s.Current_Occupancy, 0) AS Free_Spaces, z.Zone_Name, "
    "6371 * 2 * ASIN(SQRT(POWER(SIN(RADIANS(s.Latitude - %s) / 2), 2) + "
    "COS(RADIANS(%s)) * COS(RADIANS(s.Latitude)) * POWER(SIN(RADIANS(s.Longitude - %s) / 2), 2))) AS Distance_Km "
    "FROM shelter s LEFT JOIN zone z ON z.Zone_ID = s.Zone_ID "
    "WHERE s.Status = 'Active' AND s.Latitude IS NOT NULL AND s.Longitude IS NOT NULL "
    "AND s.Capacity > COALESCE(s.Current_Occupancy, 0) "
    "ORDER BY Distance_Km LIMIT 5"
)


def my_profile(user):
    rows = query(
        "SELECT v.Victim_ID, v.Full_Name, v.Family_Size, v.Contact_No, v.Zone_ID, v.Shelter_ID, v.Disaster_ID, "
        "z.Zone_Name, z.Latitude, z.Longitude, s.Address AS Shelter_Address "
        "FROM victim v LEFT JOIN zone z ON z.Zone_ID = v.Zone_ID LEFT JOIN shelter s ON s.Shelter_ID = v.Shelter_ID "
        "WHERE v.Victim_ID=%s", (user["Victim_ID"],))
    if not rows:
        raise HTTPException(404, "Your victim record was not found. Please contact a relief coordinator.")
    r = rows[0]
    for k in ("Latitude", "Longitude"):
        r[k] = float(r[k]) if r[k] is not None else None
    return r


def coord(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@router.get("/profile")
def profile(user=Depends(victim_only)):
    return my_profile(user)


@router.get("/shelters")
def nearest_shelters(lat: float | None = None, lng: float | None = None, user=Depends(victim_only)):
    me = my_profile(user)
    source = "gps"
    if lat is None or lng is None:
        lat, lng, source = me["Latitude"], me["Longitude"], "zone"
    if lat is None or lng is None:
        raise HTTPException(422, "No location available. Please allow location access.")
    if not (20 <= lat <= 27 and 87 <= lng <= 93):
        raise HTTPException(422, "That location is outside Bangladesh")

    shelters = query(NEAREST_SQL, (lat, lat, lng))
    family = me["Family_Size"] or 1
    for s in shelters:
        for k in ("Latitude", "Longitude", "Distance_Km"):
            s[k] = float(s[k] or 0)
        s["Fits_Family"] = s["Free_Spaces"] >= family
    return {"origin": {"lat": lat, "lng": lng, "source": source}, "family_size": family, "shelters": shelters}


@router.get("/requests")
def my_requests(user=Depends(victim_only)):
    return query(
        "SELECT Report_ID, Category, Report_Text, Urgency, People_Affected, Status, Created_At, Resolved_At "
        "FROM emergency_report WHERE Victim_ID=%s ORDER BY Created_At DESC LIMIT 50", (user["Victim_ID"],))


@router.post("/requests", status_code=201)
def create_request(data: dict = Body(...), user=Depends(victim_only)):
    me = my_profile(user)
    if not me["Zone_ID"]:
        raise HTTPException(409, "Your record has no zone yet. Please contact a relief coordinator.")

    category = data.get("category")
    if category not in CATEGORIES:
        raise HTTPException(422, "Please choose what you need")
    details = (data.get("details") or "").strip()
    if len(details) < 5:
        raise HTTPException(422, "Please describe what you need (at least 5 characters)")
    if len(details) > 500:
        raise HTTPException(422, "Description is too long (maximum 500 characters)")
    try:
        urgency = int(data.get("urgency", 3))
        people = int(data.get("people") or me["Family_Size"] or 1)
    except (TypeError, ValueError):
        raise HTTPException(422, "Urgency and number of people must be numbers")
    if not (1 <= urgency <= 5) or not (1 <= people <= 1000):
        raise HTTPException(422, "Urgency must be 1-5 and people between 1 and 1000")

    open_count = query("SELECT COUNT(*) AS n FROM emergency_report WHERE Victim_ID=%s AND Status <> 'Resolved'",
                       (me["Victim_ID"],))[0]["n"]
    if open_count >= 5:
        raise HTTPException(409, "You already have 5 open requests. Please wait until some are fulfilled.")

    lat, lng = coord(data.get("lat")), coord(data.get("lng"))
    if lat is None or lng is None or not (20 <= lat <= 27 and 87 <= lng <= 93):
        lat, lng = me["Latitude"], me["Longitude"]

    live = query("SELECT Disaster_ID FROM disaster WHERE Status='Ongoing' ORDER BY Start_Time DESC LIMIT 1")
    disaster_id = live[0]["Disaster_ID"] if live else me["Disaster_ID"]

    execute(
        "INSERT INTO emergency_report (Zone_ID, Disaster_ID, Victim_ID, Reporter_Name, Contact_No, Report_Text, "
        "Category, Urgency, People_Affected, Latitude, Longitude, Source, Status) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'web', 'Open')",
        (me["Zone_ID"], disaster_id, me["Victim_ID"], me["Full_Name"], me["Contact_No"], details,
         category, urgency, people, lat, lng))
    return {"ok": True}