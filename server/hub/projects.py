import base64
import binascii
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from hub.config import get_settings
from hub.database import get_db
from hub.dependencies import get_active_user
from hub.models import Project, Role, RoleProjectBinding, RoleSession, Task, User, new_id
from hub.privacy import audit_admin_content_denied
from hub.project_storage import (
    ArchiveError,
    ProjectStorageError,
    prepare_project_directory,
    remove_project_directory,
)
from hub.schemas import (
    ProjectArchiveCreate,
    ProjectCreate,
    TaskOut,
    ProjectOut,
    ProjectRoleBindingCreate,
    ProjectRoleBindingOut,
    ProjectUpdate,
    RoleSessionCreate,
    RoleSessionOut,
)

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


def owned_project(db: Session, user: User, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    if project.owner_id != user.id:
        audit_admin_content_denied(
            db, user, resource="project", resource_id=project.id, operation="access"
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    return project


def owned_role(db: Session, user: User, role_id: str) -> Role:
    role = db.get(Role, role_id)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role not found")
    if role.owner_id != user.id:
        audit_admin_content_denied(
            db, user, resource="role", resource_id=role.id, operation="access"
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role not found")
    return role


def binding_out(binding: RoleProjectBinding, role: Role) -> ProjectRoleBindingOut:
    return ProjectRoleBindingOut(
        id=binding.id,
        role_id=binding.role_id,
        role_name=role.name,
        project_id=binding.project_id,
        access=binding.access,
        is_default=binding.is_default,
    )


def _decode_archive_base64(value: str) -> bytes:
    text = value.strip()
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "压缩包内容不是有效的 base64"
        ) from exc


def _create_project_record(
    db: Session,
    user: User,
    *,
    name: str,
    description: str,
    archive_bytes: bytes | None = None,
    archive_name: str | None = None,
) -> Project:
    settings = get_settings()
    project_id = new_id()
    try:
        directory = prepare_project_directory(
            settings,
            user,
            project_id,
            name,
            description,
            archive_bytes=archive_bytes,
            archive_name=archive_name,
        )
    except ArchiveError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "无法创建项目目录"
        ) from exc
    except ProjectStorageError as exc:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, str(exc)
        ) from exc
    project = Project(
        id=project_id,
        owner_id=user.id,
        name=name,
        description=description,
        workspace_path=str(directory),
    )
    db.add(project)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        remove_project_directory(directory)
        raise HTTPException(status.HTTP_409_CONFLICT, "Project name already exists") from exc
    db.refresh(project)
    return project


@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(
    body: ProjectCreate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Project:
    """Create an empty project; the hub allocates and initialises its directory."""
    return _create_project_record(
        db, user, name=body.name, description=body.description
    )


@router.post("/import", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def import_project(
    body: ProjectArchiveCreate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Project:
    """Create a project seeded from an uploaded zip/tar archive."""
    raw = _decode_archive_base64(body.archive_base64)
    return _create_project_record(
        db,
        user,
        name=body.name,
        description=body.description,
        archive_bytes=raw,
        archive_name=body.archive_name,
    )


@router.get("", response_model=list[ProjectOut])
def list_projects(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> list[Project]:
    return list(
        db.scalars(
            select(Project).where(Project.owner_id == user.id).order_by(Project.created_at)
        )
    )


@router.get("/{project_id}", response_model=ProjectOut)
def get_project(
    project_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Project:
    return owned_project(db, user, project_id)


@router.patch("/{project_id}", response_model=ProjectOut)
def update_project(
    project_id: str,
    body: ProjectUpdate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Project:
    project = owned_project(db, user, project_id)
    if body.workspace_path is not None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "项目工作目录由中枢自动分配，不能手动修改",
        )
    for field in ("name", "description"):
        value = getattr(body, field)
        if value is not None:
            setattr(project, field, value)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Project name already exists") from exc
    db.refresh(project)
    return project


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> None:
    db.delete(owned_project(db, user, project_id))
    db.commit()


@router.get("/{project_id}/roles", response_model=list[ProjectRoleBindingOut])
def list_project_roles(
    project_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> list[ProjectRoleBindingOut]:
    owned_project(db, user, project_id)
    rows = db.execute(
        select(RoleProjectBinding, Role)
        .join(Role, Role.id == RoleProjectBinding.role_id)
        .where(RoleProjectBinding.project_id == project_id, Role.owner_id == user.id)
        .order_by(RoleProjectBinding.created_at)
    ).all()
    return [binding_out(binding, role) for binding, role in rows]


@router.post("/{project_id}/roles", response_model=ProjectRoleBindingOut)
def bind_role(
    project_id: str,
    body: ProjectRoleBindingCreate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> ProjectRoleBindingOut:
    project = owned_project(db, user, project_id)
    role = owned_role(db, user, body.role_id)
    if body.is_default:
        for other in db.scalars(
            select(RoleProjectBinding).where(RoleProjectBinding.role_id == role.id)
        ):
            other.is_default = False
    binding = db.scalar(
        select(RoleProjectBinding).where(
            RoleProjectBinding.role_id == role.id,
            RoleProjectBinding.project_id == project.id,
        )
    )
    if binding is None:
        binding = RoleProjectBinding(
            role_id=role.id,
            project_id=project.id,
            access=body.access,
            is_default=body.is_default,
        )
        db.add(binding)
    else:
        binding.access = body.access
        binding.is_default = body.is_default
    db.commit()
    db.refresh(binding)
    return binding_out(binding, role)


@router.delete("/{project_id}/roles/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
def unbind_role(
    project_id: str,
    role_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> None:
    owned_project(db, user, project_id)
    owned_role(db, user, role_id)
    binding = db.scalar(
        select(RoleProjectBinding).where(
            RoleProjectBinding.project_id == project_id,
            RoleProjectBinding.role_id == role_id,
        )
    )
    if binding is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Binding not found")
    db.delete(binding)
    db.commit()


@router.post("/{project_id}/sessions", response_model=RoleSessionOut, status_code=status.HTTP_201_CREATED)
def create_role_session(
    project_id: str,
    body: RoleSessionCreate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> RoleSession:
    project = owned_project(db, user, project_id)
    role = owned_role(db, user, body.role_id)
    binding = db.scalar(
        select(RoleProjectBinding).where(
            RoleProjectBinding.project_id == project.id,
            RoleProjectBinding.role_id == role.id,
        )
    )
    if binding is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Role is not bound to this project")
    session = RoleSession(
        owner_id=user.id,
        role_id=role.id,
        project_id=project.id,
        session_id=body.session_id,
        title=body.title,
    )
    db.add(session)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Session already registered") from exc
    db.refresh(session)
    return session


@router.get("/{project_id}/sessions", response_model=list[RoleSessionOut])
def list_role_sessions(
    project_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> list[RoleSession]:
    owned_project(db, user, project_id)
    return list(
        db.scalars(
            select(RoleSession)
            .where(RoleSession.project_id == project_id, RoleSession.owner_id == user.id)
            .order_by(RoleSession.last_active_at.desc())
        )
    )


@router.get("/{project_id}/tasks", response_model=list[TaskOut])
def list_project_tasks(
    project_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> list[Task]:
    owned_project(db, user, project_id)
    return list(
        db.scalars(
            select(Task)
            .where(Task.project_id == project_id, Task.owner_id == user.id)
            .order_by(Task.created_at.desc())
            .limit(100)
        )
    )
