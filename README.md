# AI Smart Disaster Relief Management System

Flood relief planning, tracking and transparency for Bangladesh.

CSE 327: Software Engineering, Fall 2026, Section 8.

The system divides Bangladesh into zones and keeps NGOs, volunteers, victims, shelters and relief stock in one database. On top of those records it adds an intelligence and accountability layer, so it does not only store data. It helps decide **what is needed**, **where to send it**, and **whether it actually reached people**.

It supports four UN Sustainable Development Goals: SDG 11 (Target 11.5), SDG 13 (Target 13.1), SDG 1 (Target 1.5) and SDG 16 (Target 16.6).

> **About the data.** Real relief-delivery records are not public. The project uses real zone boundaries, populations and weather context together with a documented synthetic scenario generator based on Sphere humanitarian standards. All people, deliveries and shelters in the demo database are simulated. See [Limitations](#limitations).

---

## Contents

1. [Features](#features)
2. [Technology](#technology)
3. [Project structure](#project-structure)
4. [Getting started](#getting-started)
5. [Demo accounts](#demo-accounts)
6. [A five-minute tour](#a-five-minute-tour)
7. [How the main algorithms work](#how-the-main-algorithms-work)
8. [Roles and access](#roles-and-access)
9. [API overview](#api-overview)
10. [Tests](#tests)
11. [Troubleshooting](#troubleshooting)
12. [Limitations](#limitations)
13. [Team](#team)

---

## Features

| # | Feature | What it does | Where to find it |
|---|---------|--------------|------------------|
| 1 | **Resource demand forecaster** (machine learning) | Predicts food, water, medicine and shelter needs of each zone for the next 3 to 7 days. A Gradient Boosting / Random Forest model is compared against a plain Sphere-standard formula on unseen scenarios (MAE, RMSE). | Pages: *Forecast*, *Evaluation* |
| 2 | **Smart allocation optimizer** (linear programming) | Turns forecast demand, NGO stock and zone distances into a distribution plan that maximizes weighted coverage, keeps transport cost low and guarantees a minimum share for critical zones. The coordinator reviews and approves it. Compared with greedy, equal-split and nearest-first baselines. | Page: *Allocation Plans* |
| 3 | **Unreached-zone detection and escalation** | Scores every zone with a gap score from forecast shortage, hours since the last confirmed delivery, open emergency reports and zone risk. Risky zones are shown on a live map and raise alerts for coordinators and NGOs. The score also raises the zone's priority in the next optimizer run. | Page: *Unreached Zones* |
| 4 | **Verified delivery tracking with a tamper-evident ledger** | Every dispatched shipment gets a random receipt code and QR code. The receiving side confirms it. Records are stored in two hash chains, so a later edit or deletion is detected by a verification function. | Pages: *Deliveries*, *Ledger* |
| 5 | **Skill and distance-based volunteer matching** | Scores volunteers for tasks (medical, boat operation, distribution, translation and more) by skill, distance, availability and vehicle. The most urgent task picks first and nobody is offered twice. Compared with a nearest-volunteer baseline. | Page: *Volunteer Matching* |
| 6 | **Real-time situation dashboard** | Live map, zone status, stock levels, delivery progress and an event timeline. The server pushes updates with Server-Sent Events, so the page changes by itself. | Page: *Dashboard* |

The system also includes full create, read, update and delete pages for the core tables, a victim portal where affected people request help and see shelters, and extra forecast tools (explainability, what-if analysis and Open-Meteo weather context).

---

## Technology

| Layer | Used |
|-------|------|
| Backend | Python 3, FastAPI, Uvicorn |
| Database | MySQL / MariaDB (XAMPP), accessed with PyMySQL |
| Machine learning | scikit-learn (Gradient Boosting, Random Forest), pandas, NumPy, joblib |
| Optimization | PuLP with the CBC solver |
| Security | bcrypt password hashing, signed session cookies (itsdangerous), role checks on every endpoint |
| QR codes | segno (SVG output, no image library needed) |
| Frontend | Plain HTML, CSS and JavaScript (no build step), Leaflet maps, Chart.js |
| Real time | Server-Sent Events |
| Testing | pytest, httpx |

The FastAPI server also serves the frontend, so there is only one program to start.

---

## Project structure

```
AI-smart-disaster-relief-management-system/
├── backend/
│   ├── app/
│   │   ├── main.py                  # app setup, router registration, static frontend
│   │   ├── auth.py                  # login, sessions, roles, division scope
│   │   ├── db.py                    # database connection helpers
│   │   ├── routers/                 # HTTP endpoints (one file per area)
│   │   ├── services/                # business logic
│   │   │   ├── forecaster.py, optimizer.py, allocation_service.py      # Features 1 and 2
│   │   │   ├── coverage_service.py, escalation_service.py              # Feature 3
│   │   │   ├── receipt_service.py, delivery_service.py, ledger_service.py   # Feature 4
│   │   │   ├── matching_service.py                                     # Feature 5
│   │   │   ├── live_service.py                                         # Feature 6
│   │   │   └── access.py            # who may see or confirm what
│   │   └── ml/
│   │       ├── train.py             # model training and evaluation
│   │       └── models/              # trained model file
│   ├── apply_phase3_4_migration.py  # optional Python version of the SQL migration
│   ├── reset_passwords.py           # sets every demo account password
│   ├── requirements.txt
│   └── tests/
├── database/
│   ├── disaster_relief.sql          # full schema and demo data
│   └── phase3_4_migration.sql       # adds the tables for Features 3 and 4
└── frontend/
    ├── pages/                       # one HTML page per screen
    ├── js/                          # one script per page, plus shared api.js, auth.js, layout.js, sse.js
    └── css/main.css                 # one stylesheet, light and dark theme
```

---

## Getting started

### What you need

- Python 3.10 or newer
- MySQL or MariaDB. The easiest way is [XAMPP](https://www.apachefriends.org/) (start **MySQL** from its control panel)
- Git

### 1. Get the code

```bash
git clone <your-repository-url>
cd AI-smart-disaster-relief-management-system
```

### 2. Create the database

1. Start MySQL in XAMPP.
2. Open phpMyAdmin at http://localhost/phpmyadmin and create an empty database named `disaster_relief`.
3. Select it, open the **Import** tab, and import these two files **in this order**:
   1. `database/disaster_relief.sql` (this takes a little while, it holds thousands of demo rows)
   2. `database/phase3_4_migration.sql`

The second file only adds objects, it never changes existing data, and it is safe to import more than once.

### 3. Install the Python packages

```bash
cd backend
python3 -m pip install -r requirements.txt
```

On Windows use `python` and `pip` instead of `python3`. If your system refuses with "externally-managed-environment", create a virtual environment first:

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 4. Start the app

From inside the `backend` folder:

```bash
python3 -m uvicorn app.main:app --reload
```

Open **http://localhost:8000**. It redirects to the login page. Press `Ctrl+C` to stop the server.

### Database settings

The defaults match XAMPP (host `localhost`, user `root`, no password, database `disaster_relief`). If yours differ, set environment variables before starting the server:

```bash
export DB_HOST=localhost DB_USER=root DB_PASS=yourpassword DB_NAME=disaster_relief
```

(On Windows use `set` instead of `export`.)

### Optional: retrain the forecast model

A trained model is included. To train a new one from the database:

```bash
cd backend
python3 -m app.ml.train
```

Training uses scenarios marked `train`, evaluates on held-out `test` scenarios and never touches the `demo` scenario.

---

## Demo accounts

Every demo account uses the password **`admin123`**. If you ever need to reset them, run `python3 reset_passwords.py` from the `backend` folder.

| Username | Role | Sees |
|----------|------|------|
| `admin` | Admin | Everything |
| `coord_dhaka`, `coord_sylhet`, `coord_chattogram`, `coord_khulna`, `coord_rajshahi`, `coord_rangpur`, `coord_barishal`, `coord_mymensingh` | Coordinator | Only the zones of their own division |
| `ngo_brac`, `ngo_redcrescent`, `ngo_haor`, `ngo_sylhet`, `ngo_kurigram` | NGO officer | Their own organization's shipments and stock |
| `volunteer1`, `volunteer2`, `volunteer3` | Volunteer | Their own tasks and deliveries to their own zone |
| `V00006` (and other victim IDs) | Victim | The victim portal only |

Change these passwords before using the system anywhere outside a classroom.

---

## A five-minute tour

Log in as `admin`. The demo disaster is the **Haor flash flood** (D012). The demo data is frozen in November 2026, so a few steps ask you to set a time.

1. **Dashboard.** Check the green **Live** badge. Keep the page open, add a row to the `alert` table in phpMyAdmin, and watch the dashboard and timeline update by themselves.
2. **Forecast.** Run the forecast for D012. Then open **Evaluation** to compare the model with the baseline.
3. **Allocation Plans.** Generate plans. Compare the LP plan with the three baselines, then approve one. Every approved shipment now has a random receipt code.
4. **Unreached Zones.** Type `2026-11-10 11:30` in *Evaluate as of* and press **Recalculate coverage**. Zones turn green, amber or red on the map and alerts appear. Click a zone for its score breakdown.
5. **Deliveries.** Press **Confirm** on an *In Transit* shipment and enter the receiver's name. The zone's gap score drops. Confirming the same shipment again is rejected.
6. **Ledger.** Press **Verify ledger** (it says *Ledger intact*). Then change a delivery quantity in phpMyAdmin:
   ```sql
   UPDATE relief_distribution SET Quantity = Quantity + 5 WHERE Dis_ID = 'RD00010';
   ```
   Verify again: the page turns red and names the changed delivery. Undo the change and it turns green.
7. **Volunteer Matching.** Press **Match all open tasks**, read the comparison with the nearest-volunteer baseline, click a task and **Assign** a volunteer.
8. **Roles.** Log in as `coord_sylhet` (only Sylhet is visible) and as `volunteer1` (only their own tasks).

---

## How the main algorithms work

### Demand forecaster (Feature 1)

Inputs per zone and resource: days since onset, forecast horizon, affected and displaced people, children under five, elderly, pregnant women, severity, rainfall, river level and change, road access, zone population, shelter capacity and the Sphere-standard baseline quantity. A Gradient Boosting or Random Forest model predicts quantity. Quality is reported as MAE, RMSE and WAPE against the baseline on scenarios the model never saw.

### Allocation optimizer (Feature 2)

A linear program chooses how much of each NGO's stock goes to each zone. It maximizes demand coverage weighted by resource importance and zone gap score, subtracts a transport-distance cost, and enforces stock limits and a minimum coverage share for critical zones. Each line comes with a plain-language explanation. Greedy, equal-split and nearest-first plans are generated beside it for comparison.

### Gap score for unreached zones (Feature 3)

```
G = 100 x ( 0.50 D + 0.25 T + 0.15 E + 0.10 R )

D  demand shortage      1 minus weighted coverage (delivered / forecast, capped at 1 per resource)
T  delivery inactivity  hours since the last confirmed delivery / 72, capped at 1
E  emergency pressure   open emergency reports / 10, capped at 1
R  zone risk            Low 0.2, Medium 0.5, High 0.8, Critical 1.0
```

`G` under 30 is **OK**, 30 to 59 is **Watch**, 60 or more is **Critical**. Urgent reports or a long silence with unmet demand can escalate a zone to Critical even if its score is lower. Only **confirmed** deliveries count as covered, so shipments still in transit do not hide a gap. Weights and thresholds are configurable in `coverage_service.py` or through the `COVERAGE_CONFIG` environment variable.

Alert rules: a zone that becomes Critical raises one alert, a repeated calculation never creates duplicates, a zone that gets worse re-opens an acknowledged alert, and a recovered zone resolves its alert.

### Receipts and the tamper-evident ledger (Feature 4)

- A receipt code is a random 16-character token (80 bits) that cannot be guessed. The QR code contains only a link holding that token, never personal data.
- The **sending** NGO cannot confirm its own shipment. Only the receiving side can: an administrator, a coordinator of the destination division, or a volunteer of the destination zone. Volunteers never see receipt codes in lists.
- **Two hash chains** record each delivery: the dispatch chain (written by a database trigger when a shipment is created) and the confirmation chain (written by the app when it is received). Each entry stores the hash of the one before it, so changing a record afterwards changes its hash and breaks the chain. The confirmation chain also stores the dispatch hash of its delivery, which links the two chains.
- **Checkpoints** store the newest entry of each chain from time to time. They expose deletion of the newest records, which a chain cannot show by itself.
- Ledger tables are append-only: the database refuses edits and deletes. Someone with full database rights can still remove the triggers, so the guarantee is that tampering is **detected**, not that it is impossible. A failed verification raises a critical alert.

### Volunteer matching (Feature 5)

```
score (max 100) = skill 40 + distance 30 + availability 20 + vehicle up to 10

skill         40 exact match, 20 related skill (for example First Aid for a Medical Support task)
distance      30 x max(0, 1 - km / 60)
availability  20 if available (busy volunteers are never offered)
vehicle       10 truck or boat, 5 motorbike, 0 none
```

Urgency decides the **order** in which tasks are served. When all open tasks are matched at once, the most urgent task picks first, each task takes only the volunteers it needs, and nobody is offered to two tasks in one run. A volunteer must have a usable skill and be within 100 km. Assigning a volunteer marks them busy, and completing the task frees them again. The page compares the result with a nearest-volunteer baseline. Smart matching picks a skilled volunteer far more often, but may fill fewer slots because it never sends an unskilled person just to fill one.

### Real-time dashboard (Feature 6)

A shared change detector checks a handful of cheap queries about once every 1.5 seconds, no matter how many browsers are open. It watches the database itself, so changes from anywhere are noticed, including phpMyAdmin. When something changes, the server pushes a tiny message over Server-Sent Events, for example `{"reasons": ["alerts", "deliveries"]}`. **The message contains no data.** The browser then re-fetches through the normal login and division checks, so a coordinator can never receive another division's data through the stream. The connection reconnects by itself, and the page falls back to refreshing every 30 seconds if live push is unavailable.

---

## Roles and access

| Page | Admin | Coordinator | NGO officer | Volunteer | Victim |
|------|:-----:|:-----------:|:-----------:|:---------:|:------:|
| Dashboard | yes | own division | yes | no | no |
| Data management (zones, shelters, victims, volunteers, organizations) | yes | own division | no | no | no |
| Demand Forecast | yes | own division | no | no | no |
| AI Evaluation | yes | own division | read only | no | no |
| Allocation Plans | generate and approve | own division | read only | no | no |
| Unreached Zones | yes | own division | read only, divisions where they hold stock | no | no |
| Deliveries | yes | own division | own shipments (cannot confirm them) | own zone (can confirm) | no |
| Ledger | yes | own division | no | no | no |
| Volunteer Matching | yes | own division | read only | own tasks only | no |
| Victim portal | no | no | no | no | yes |

---

## API overview

Interactive documentation (Swagger) is available at **http://localhost:8000/docs** while the server runs.

| Area | Endpoints |
|------|-----------|
| Auth | `POST /api/auth/login`, `/logout`, `/register-victim` |
| Data | `GET/POST/PUT/DELETE /api/{table}` |
| Forecast | `GET /api/forecast`, `POST /api/forecast/run`, `/api/ai/explainability`, `/api/ai/what-if`, `/api/ai/weather` |
| Allocation | `POST /api/allocation/generate`, `GET /api/allocation/plans`, `POST /api/allocation/plans/{id}/approve` |
| Coverage | `POST /api/coverage/recalculate`, `GET /api/coverage`, `/api/coverage/map`, `/api/coverage/{zone}` |
| Alerts | `GET /api/alerts`, `POST /api/alerts/{id}/acknowledge` |
| Delivery | `GET /api/delivery`, `GET /api/delivery/verify/{code}`, `POST /api/delivery/confirm`, `GET /api/delivery/{id}/qr.svg` |
| Ledger | `GET /api/ledger`, `GET /api/ledger/verify`, `POST /api/ledger/checkpoint`, `GET /api/ledger/export` |
| Matching | `GET /api/matching/overview`, `POST /api/matching/auto`, `GET /api/matching/tasks/{id}/candidates`, `POST /api/matching/tasks/{id}/assign`, `POST /api/matching/assignments/{id}/complete` |
| Live | `GET /api/stream` (Server-Sent Events), `GET /api/timeline` |

---

## Tests

This project uses **pytest** to test the backend functionality, including AI enhancement, resource allocation, unreached-zone detection, delivery verification, volunteer matching, live dashboard services, and authentication.

### 1. Requirements

- Python 3.10 or later
- pip
- MySQL (required only for database integration tests)

### 2. Navigate to the Backend Directory

```bash
cd backend
```

### 3. Create and Activate a Virtual Environment

```bash
python3 -m venv venv
source venv/bin/activate
```

### 4. Install Dependencies

```bash
pip install -r requirements.txt
```

### 5. Run All Tests

Run the complete test suite:

```bash
python3 -m pytest -v
```

For a shorter test summary:

```bash
python3 -m pytest -q
```

### 6. Run Individual Test Modules

The following commands run tests for individual features. Execute them from the `backend` directory.

| Test Area | Command |
|---|---|
| AI Enhancement (Feature 1) | `python3 -m pytest tests/test_ai_enhancements.py -v` |
| Smart Allocation Optimizer (Feature 2) | `python3 -m pytest tests/test_optimizer.py -v` |
| Unreached-Zone Detection (Feature 3) | `python3 -m pytest tests/test_coverage_scoring.py -v` |
| Verified Delivery Ledger (Feature 4) | `python3 -m pytest tests/test_ledger_chain.py -v` |
| Delivery Database (Feature 4) | `python3 -m pytest tests/test_delivery_db.py -v` |
| Volunteer Matching (Feature 5) | `python3 -m pytest tests/test_matching_scoring.py -v` |
| Live Dashboard Service (Feature 6) | `python3 -m pytest tests/test_live_service.py -v` |
| Database Integration (Features 5 and 6) | `python3 -m pytest tests/test_features_5_6_db.py -v` |
| Authentication and Security | `python3 -m pytest tests/test_auth.py -v` |

### 7. Database Integration Testing

Database integration tests require a separate test database.

1. Create a MySQL database named `disaster_relief_test`.
2. Import `database/disaster_relief.sql`.
3. Import `database/phase3_4_migration.sql`.
4. Run the database-enabled test suite:

```bash
RELIEF_TEST_DB=disaster_relief_test python3 -m pytest -v
```

**Important:** Always use a separate test database. Do not run integration tests against your production or regular development database.

Database-dependent tests are skipped when `RELIEF_TEST_DB` is not configured.

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `ModuleNotFoundError: No module named 'app'` | Start the server from inside the `backend` folder. |
| "Database connection failed" | MySQL is not running in XAMPP, or your password differs. Set `DB_PASS`. |
| Menu is missing a link or a page looks old | Hard refresh the browser (Command+Shift+R on Mac, Ctrl+Shift+R on Windows). |
| `pip` says "externally-managed-environment" | Create a virtual environment, see step 3 above. |
| Forecast fails to load the model | The model was saved with a different scikit-learn version. Run `python3 -m app.ml.train` to train a new one. |
| Unreached Zones shows every zone as Critical | The demo data is frozen in November 2026. Type `2026-11-10 11:30` in *Evaluate as of* before recalculating. |
| Ctrl+C is slow to stop the server | An open dashboard tab keeps its live connection. Press Ctrl+C again or close the tab. |
| Maps or charts are empty | They load from the internet. Check your connection. |
| Camera QR scanning does not start | Browsers allow the camera only on HTTPS or `localhost`. Typing the receipt code always works. |

---

## Limitations

- **Synthetic data.** All victims, deliveries and shelters are simulated from Sphere standards and real zone populations. Results show how the system behaves, not how an actual relief operation performed.
- **Project defaults.** The 72-hour inactivity limit, the escalation limits, the gap-score weights and the matching points are project choices, not humanitarian standards. They are configurable.
- **Tamper evidence, not prevention.** A person with full database rights can bypass the ledger triggers. The ledger is designed to make such changes visible.
- **Not built:** SMS or email delivery of alerts (alerts appear on screen and in the `alert` table), partial-quantity confirmation of a delivery, an OTP check of the receiver, and automatic checkpoints on a schedule.
- **Security.** Demo accounts share one password. Use real passwords, HTTPS and a separate database user before any real deployment.

---

## Team

| Name | 
|------|
| Zesun Thakur |
| Ahidul Hasan Dipu |
| Abid Khan |

CSE 327: Software Engineering, Section 8, Fall 2026.
