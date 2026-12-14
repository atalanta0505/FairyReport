"""
项目路由 — 创建/列出/删除项目。
"""
import logging
import os
import subprocess
import sys

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import db as db_module
from .. import models
from ..config import settings, validate_project_name
from ..materials.vectorstore import remove_project_data

_logger = logging.getLogger(__name__)
router = APIRouter(prefix="/projects", tags=["projects"])


def get_project_or_404(session: Session, name: str) -> models.Project:
    try:
        safe_name = validate_project_name(name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    proj = session.execute(
        select(models.Project).where(models.Project.name == safe_name)
    ).scalars().first()
    if not proj:
        raise HTTPException(status_code=404, detail=f"项目不存在：{safe_name}")
    return proj


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def _safe_name(cls, v: str) -> str:
        return validate_project_name(v)


class ProjectOut(BaseModel):
    id: int
    name: str
    created_at: str

    @classmethod
    def from_model(cls, p: "models.Project") -> "ProjectOut":
        return cls(id=p.id, name=p.name, created_at=p.created_at.isoformat())


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(body: ProjectCreate, session: Session = Depends(db_module.get_db)):
    """创建项目（含 files 与 vector 目录；大小写不敏感判重防 Windows 别名覆盖）。"""
    exists = session.execute(
        select(models.Project).where(func.lower(models.Project.name) == body.name.lower())
    ).scalars().first()
    if exists:
        raise HTTPException(status_code=409, detail=f"项目已存在（不区分大小写）：{exists.name}")

    # 先清理无对应 DB 记录的孤立同名残留，再建目录，最后落库（避免建目录失败留下毒数据行）
    remove_project_data(body.name)
    try:
        settings.files_dir(body.name).mkdir(parents=True, exist_ok=True)
        settings.vector_dir(body.name).mkdir(parents=True, exist_ok=True)
    except OSError as e:
        _logger.exception("创建项目目录失败: %s", body.name)
        raise HTTPException(status_code=400, detail="无法创建项目目录，请检查项目名称是否合法") from e

    proj = models.Project(name=body.name)
    session.add(proj)
    try:
        session.commit()
    except IntegrityError as e:
        session.rollback()
        raise HTTPException(status_code=409, detail=f"项目已存在：{body.name}") from e
    session.refresh(proj)

    return ProjectOut.from_model(proj)


@router.get("", response_model=list[ProjectOut])
def list_projects(session: Session = Depends(db_module.get_db)):
    rows = session.execute(select(models.Project).order_by(models.Project.id)).scalars().all()
    return [ProjectOut.from_model(r) for r in rows]


@router.post("/{name}/open-folder")
def open_project_folder(name: str, session: Session = Depends(db_module.get_db)):
    """在系统资源管理器中打开项目 files 目录。"""
    proj = get_project_or_404(session, name)
    fdir = settings.files_dir(proj.name)
    fdir.mkdir(parents=True, exist_ok=True)
    fpath = str(fdir.resolve())
    if os.environ.get("ENGCONSULT_NO_SHELL_OPEN"):
        return {"path": fpath, "skipped": True}
    try:
        if os.name == "nt":
            os.startfile(fpath)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", fpath])
        else:
            subprocess.Popen(["xdg-open", fpath])
    except Exception as e:
        _logger.exception("打开项目文件夹失败: %s", proj.name)
        raise HTTPException(status_code=500, detail="打开项目文件夹失败") from e
    return {"path": fpath}


@router.delete("/{name}", status_code=204)
def delete_project(name: str, session: Session = Depends(db_module.get_db)):
    """删除项目（连同 files 与 vector 目录）。"""
    proj = get_project_or_404(session, name)

    # 显式清理 materials 表中的资料记录（双保险）
    session.execute(delete(models.Material).where(models.Material.project_id == proj.id))
    session.delete(proj)
    session.commit()

    # 先关闭向量库缓存释放锁，再删目录
    remove_project_data(proj.name)
    return None
