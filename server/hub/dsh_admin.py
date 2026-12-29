from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from hub.database import get_db
from hub.dependencies import get_admin
from hub.models import User
from hub.schemas import DshInstanceInfo
from hub.supervisor import DshSupervisorError, get_supervisor

router = APIRouter(prefix="/api/v1/admin/dsh", tags=["admin-dsh"])


def _require_instance(user_id: str) -> None:
    if get_supervisor().snapshot(user_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace instance not found")


@router.get("/instances", response_model=list[DshInstanceInfo])
def list_dsh_instances(_admin: User = Depends(get_admin)) -> list[dict]:
    return get_supervisor().snapshot_all()


@router.post("/instances/{user_id}/start", response_model=DshInstanceInfo)
def start_dsh_instance(user_id: str, _admin: User = Depends(get_admin)) -> dict:
    _require_instance(user_id)
    try:
        return get_supervisor().start_instance(user_id, manual=True)
    except DshSupervisorError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.post("/instances/{user_id}/stop", response_model=DshInstanceInfo)
def stop_dsh_instance(user_id: str, _admin: User = Depends(get_admin)) -> dict:
    _require_instance(user_id)
    result = get_supervisor().stop_instance(user_id)
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace instance not found")
    return result


@router.post("/instances/{user_id}/restart", response_model=DshInstanceInfo)
def restart_dsh_instance(user_id: str, _admin: User = Depends(get_admin)) -> dict:
    _require_instance(user_id)
    try:
        return get_supervisor().restart_instance(user_id, manual=True)
    except DshSupervisorError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.post("/rollout/resume", response_model=list[DshInstanceInfo])
def resume_dsh_rollout(_admin: User = Depends(get_admin)) -> list[dict]:
    return get_supervisor().resume_rollout()
