import os
from pathlib import Path

import pymysql
from fastapi import FastAPI
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .auth import router as auth_router
from .routers.crud import router as crud_router
from .routers.dashboard import router as dashboard_router
from .routers.victim_portal import router as victim_router
from .routers.forecast import router as forecast_router
from .routers.allocation import router as allocation_router
from .routers.evaluation import router as evaluation_router
from .routers.ai_enhancements import router as ai_enhancements_router
from .routers.coverage import router as coverage_router
from .routers.alerts import router as alerts_router
from .routers.delivery import router as delivery_router
from .routers.ledger import router as ledger_router
from .routers.matching import router as matching_router
from .routers.live import router as live_router

app = FastAPI(title="Relief Manager")
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SECRET_KEY", "change-me-in-production"),
    same_site="lax",
    max_age=8 * 3600,
)


class NoCacheStatic(StaticFiles):
    """Serve the frontend with 'no-store' so the browser never shows an old CSS or JS file."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store"
        return response


@app.exception_handler(pymysql.err.OperationalError)
async def db_down(request, exc):
    return JSONResponse({"detail": "Database connection failed. Is MySQL running?"}, status_code=500)


# Order matters: specific routes first, the generic /api/{table} last
app.include_router(auth_router)
app.include_router(dashboard_router)
app.include_router(victim_router)
app.include_router(forecast_router)
app.include_router(allocation_router)
app.include_router(evaluation_router)
app.include_router(ai_enhancements_router)
app.include_router(coverage_router)   # Feature 3
app.include_router(alerts_router)     # Feature 3
app.include_router(delivery_router)   # Feature 4
app.include_router(ledger_router)     # Feature 4
app.include_router(matching_router)   # Feature 5
app.include_router(live_router)       # Feature 6
app.include_router(crud_router)

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


@app.get("/")
def root():
    return RedirectResponse("/frontend/pages/login.html")


app.mount("/frontend", NoCacheStatic(directory=FRONTEND), name="frontend")