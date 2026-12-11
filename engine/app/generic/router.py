"""
建设工程前期咨询智能分析与报告编制系统 — 行业标准离线知识包本地管理路由。

- GET /generic/status — 查询本地离线知识包安装状态与版本
- POST /generic/install — 从本机离线 .zip 文件校验并原子安装标准知识包
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .store import (
    GenericPackageNotFoundError,
    GenericStore,
    GenericTamperError,
)

router = APIRouter(prefix="/generic", tags=["generic"])


class LocalInstallRequest(BaseModel):
    pack_path: str = Field(..., min_length=1)
    version: str = Field(..., min_length=1)
    expected_sha256: str | None = None


@router.get("/status")
def status():
    """查询本地行业标准知识包安装状态。"""
    return GenericStore.status()


@router.post("/install")
def install(body: LocalInstallRequest):
    """从本机磁盘离线安装行业标准知识包（SHA-256 校验、原子切换、幂等）。"""
    try:
        return GenericStore.install_local(
            pack_path=body.pack_path,
            version=body.version,
            expected_sha256=body.expected_sha256,
        )
    except GenericPackageNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except GenericTamperError as e:
        raise HTTPException(status_code=422, detail=str(e))
