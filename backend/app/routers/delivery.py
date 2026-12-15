"""Delivery tracking and confirmation APIs (Feature 4)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..services import delivery_service as svc
from ..services import receipt_service
from ..services.access import delivery_user

router = APIRouter(prefix="/api/delivery", tags=["Delivery Tracking"])


class ConfirmRequest(BaseModel):
    receipt_code: str = Field(min_length=3, max_length=200)
    receiver_name: str = Field(min_length=1, max_length=100)
    recipient_reference: str | None = Field(default=None, max_length=100)
    method: str = Field(default="MANUAL", pattern="^(QR|MANUAL)$")


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except svc.Conflict as exc:
        raise HTTPException(409, str(exc))
    except svc.Invalid as exc:
        raise HTTPException(422, str(exc))


@router.get("")
def list_deliveries(status: str | None = None, zone_id: str | None = None, q: str | None = None, limit: int = 100,
                    user=Depends(delivery_user)):
    return svc.list_deliveries(user, status, zone_id, q, limit)


# fixed paths first, so "verify" is never read as a distribution id
@router.get("/verify/{receipt_code:path}")
def verify_receipt(receipt_code: str, user=Depends(delivery_user)):
    return _call(svc.verify_receipt, receipt_code, user)


@router.post("/confirm")
def confirm(body: ConfirmRequest, user=Depends(delivery_user)):
    return _call(svc.confirm_delivery, body.receipt_code, user, body.receiver_name, body.recipient_reference, body.method)


@router.get("/{dis_id}/qr.svg")
def receipt_qr(dis_id: str, request: Request, user=Depends(delivery_user)):
    if user["Role"] == "Volunteer":
        raise HTTPException(403, "Receiving representatives get the QR code from the courier.")
    row = _call(svc.get_delivery, dis_id, user)
    svg = receipt_service.qr_svg(row["Receipt_Code"], str(request.base_url))
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@router.get("/{dis_id}")
def delivery_detail(dis_id: str, user=Depends(delivery_user)):
    return _call(svc.get_delivery, dis_id, user)
