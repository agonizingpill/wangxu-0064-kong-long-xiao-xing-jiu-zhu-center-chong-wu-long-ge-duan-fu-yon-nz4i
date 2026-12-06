"""Clip patrol intake and the idempotent clip teardown appointment for a signed tag."""
from fastapi import APIRouter, Depends, Response

from core.access import allow
from core.db import transaction
from domain import clip_service
from domain.contracts import ClipPatrolInput

router = APIRouter(tags=["夹件巡查与拆检预约"])


@router.post("/reuse-tags/{code}/clip-patrols", status_code=201)
def add_patrol(code: str, body: ClipPatrolInput, actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return clip_service.add_patrol(conn, code, body, actor["username"])


@router.get("/reuse-tags/{code}/clip-patrols")
def list_patrols(code: str, _actor=Depends(allow())):
    with transaction() as conn:
        return {"tag": code, "patrols": clip_service.list_patrols(conn, code)}


@router.post("/reuse-tags/{code}/clip-service")
def plan(code: str, response: Response, actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        created, row = clip_service.plan_appointment(conn, code, actor["username"])
    response.status_code = 201 if created else 200
    return clip_service.serialize(row)


@router.get("/reuse-tags/{code}/clip-service")
def read(code: str, _actor=Depends(allow())):
    with transaction() as conn:
        return clip_service.serialize(clip_service.get_appointment(conn, code))
