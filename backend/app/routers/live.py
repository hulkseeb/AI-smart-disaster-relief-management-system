"""Server-Sent Events stream and event timeline for the live dashboard (Feature 6)."""
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from ..auth import division_scope, staff
from ..services import live_service

router = APIRouter(prefix="/api", tags=["Live Dashboard"])


@router.get("/stream")
async def stream(request: Request, user=Depends(staff)):
    """Open with EventSource('/api/stream'). The server pushes 'change' events when anything in the system changes."""
    return StreamingResponse(
        live_service.event_stream(request.is_disconnected), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "Connection": "keep-alive", "X-Accel-Buffering": "no"})


@router.get("/timeline")
def timeline(limit: int = Query(40, ge=10, le=100), user=Depends(staff)):
    scope = division_scope(user)
    return {"events": live_service.timeline(scope, limit, include_ledger=user["Role"] == "Admin"),
            "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
