"""
导出路由 — 合并章节 markdown 导出 docx。

POST /export/docx {project, title, chapters{seq: md}, include_refs 默认 true}
→ 按 seq 合并 → 全局参考文献表（复用 writing.refs）→ 生成 docx 到 ENGINE_DATA_DIR/exports/
→ 返回 {path, size_bytes, filename}；chapters 空/非法 → 422。
"""
import logging
import os
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..config import reject_unc_or_device_path, settings, validate_project_name
from ..writing.context_verifier import ContextVerifyResponse, run_full_context_verification
from .docx_builder import build_merged_md, md_to_docx

_logger = logging.getLogger(__name__)
router = APIRouter(prefix="/export", tags=["export"])

_MAX_EXPORT_CHAPTERS = 200
_MAX_EXPORT_TOTAL_CHARS = 5_000_000
_SAFE_DOWNLOAD_RE = re.compile(r"^[\w.\-]+\.(?:docx|md)$", re.IGNORECASE)
_DOWNLOAD_MIME = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown; charset=utf-8",
}


class VerifyContextRequest(BaseModel):
    project: str = ""
    report_type: str = ""
    chapters: dict = Field(default_factory=dict)


def _validate_chapters_map(chapters: dict) -> None:
    """校验导出/核验接口传入的 chapters 映射非空、各章为字符串且不超体积上限。"""
    if not chapters or not isinstance(chapters, dict):
        raise HTTPException(status_code=422, detail="chapters 不能为空")
    if len(chapters) > _MAX_EXPORT_CHAPTERS:
        raise HTTPException(status_code=422, detail=f"章节数量超过上限（{_MAX_EXPORT_CHAPTERS}）")
    total_chars = 0
    for k, v in chapters.items():
        if not isinstance(v, str):
            raise HTTPException(status_code=422, detail=f"chapter {k} 内容必须为字符串")
        total_chars += len(v)
        if total_chars > _MAX_EXPORT_TOTAL_CHARS:
            raise HTTPException(status_code=413, detail="报告总字符数超过安全上限（500 万字）")


def _validate_optional_project(project: str) -> str:
    cleaned = (project or "").strip()
    if not cleaned:
        return ""
    try:
        return validate_project_name(cleaned)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/verify-context", response_model=ContextVerifyResponse)
def verify_context_endpoint(req: VerifyContextRequest):
    """导出前全文与修改上下文自洽性核验：跨章节数据比对、出处溯源完整性与逻辑呼应。"""
    _validate_chapters_map(req.chapters)
    safe_project = _validate_optional_project(req.project)

    project_materials: list[str] | None = None
    if safe_project:
        try:
            fdir = settings.files_dir(safe_project)
            if fdir.is_dir():
                project_materials = sorted(
                    entry.name for entry in fdir.iterdir() if entry.is_file()
                )
        except Exception:
            project_materials = None

    res = run_full_context_verification(
        chapters=req.chapters,
        project=safe_project,
        report_type=req.report_type,
        project_materials=project_materials,
    )
    return res



class ExportDocxRequest(BaseModel):
    project: str = ""
    title: str = ""
    subtitle: str = "（ 初 稿 ）"
    report_type: str = ""
    chapters: dict = Field(default_factory=dict)
    include_refs: bool = True
    author_org: str = ""
    qualification: str = ""
    date_str: str = ""
    include_cover: bool = True
    include_toc: bool = True


def _safe_filename(name: str) -> str:
    """文件名安全化：保留字母数字下划线连字符并截断长度防 Windows MAX_PATH 溢出。"""
    cleaned = re.sub(r"[^\w\-]", "_", name or "report")
    cleaned = cleaned.strip("_") or "report"
    return cleaned[:48]


def _exports_dir() -> str:
    d = os.path.join(settings.engine_data_dir, "exports")
    os.makedirs(d, exist_ok=True)
    return d


def _unique_export_filename(project: str, ext: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    suffix = uuid.uuid4().hex[:8]
    return f"{_safe_filename(project)}_{stamp}_{suffix}.{ext}"


@router.post("/docx")
def export_docx(req: ExportDocxRequest):
    """合并章节 markdown 导出 docx；chapters 空/非法 → 422。"""
    _validate_chapters_map(req.chapters)
    safe_project = _validate_optional_project(req.project)

    # 按 seq 合并 + 全局参考文献表
    try:
        final_md = build_merged_md(req.chapters, include_refs=req.include_refs, project=safe_project)
    except Exception as e:
        _logger.exception("导出 docx 合并失败")
        raise HTTPException(status_code=422, detail="章节合并失败，请检查内容格式") from e

    if not final_md.strip():
        raise HTTPException(status_code=422, detail="合并后内容为空")

    # 原子写入 docx，避免并发/同名碰撞损坏压缩包
    exports_root = _exports_dir()
    fname = _unique_export_filename(safe_project, "docx")
    out_path = os.path.join(exports_root, fname)
    fd, tmp_path = tempfile.mkstemp(prefix=".docx_", suffix=".tmp", dir=exports_root)
    os.close(fd)

    try:
        md_to_docx(
            final_md,
            tmp_path,
            title=req.title,
            subtitle=req.subtitle,
            project=safe_project,
            report_type=req.report_type,
            author_org=req.author_org,
            qualification=req.qualification,
            date_str=req.date_str,
            include_cover=req.include_cover,
            include_toc=req.include_toc,
        )
        os.replace(tmp_path, out_path)
    except Exception as e:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        _logger.exception("docx 生成失败")
        raise HTTPException(status_code=500, detail="Word 报告生成失败，请查看引擎日志") from e

    size = os.path.getsize(out_path)
    return {"path": out_path, "size_bytes": size, "filename": fname}


class ExportMdRequest(BaseModel):
    project: str = ""
    title: str = ""
    chapters: dict = Field(default_factory=dict)
    include_refs: bool = True


@router.post("/md")
def export_md(req: ExportMdRequest):
    """合并章节 markdown 导出 .md 成果文件；chapters 空/非法 → 422。"""
    _validate_chapters_map(req.chapters)
    safe_project = _validate_optional_project(req.project)

    try:
        final_md = build_merged_md(req.chapters, include_refs=req.include_refs, project=safe_project)
    except Exception as e:
        _logger.exception("导出 md 合并失败")
        raise HTTPException(status_code=422, detail="章节合并失败，请检查内容格式") from e

    if not final_md.strip():
        raise HTTPException(status_code=422, detail="合并后内容为空")

    exports_root = _exports_dir()
    fname = _unique_export_filename(safe_project, "md")
    out_path = os.path.join(exports_root, fname)
    fd, tmp_path = tempfile.mkstemp(prefix=".md_", suffix=".tmp", dir=exports_root)

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            if req.title:
                f.write(f"# {req.title}\n\n")
            f.write(final_md)
        os.replace(tmp_path, out_path)
    except Exception as e:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        _logger.exception("md 导出失败")
        raise HTTPException(status_code=500, detail="Markdown 导出失败") from e

    size = os.path.getsize(out_path)
    return {"path": out_path, "size_bytes": size, "content": final_md, "filename": fname}


@router.get("/download/{filename}")
def download_export(filename: str):
    """读取并返回本地已导出的报告成果文件流（严格限定 exports 目录内 docx/md）。"""
    raw = (filename or "").strip()
    cleaned = os.path.basename(raw)
    if (
        not cleaned
        or cleaned != raw
        or ":" in cleaned
        or ".." in cleaned
        or not _SAFE_DOWNLOAD_RE.match(cleaned)
    ):
        raise HTTPException(status_code=400, detail="非法的成果文件名")

    exports_root = Path(_exports_dir()).resolve()
    target = (exports_root / cleaned).resolve()
    if not target.is_relative_to(exports_root) or target.parent != exports_root:
        raise HTTPException(status_code=403, detail="拒绝访问导出目录外的文件")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"成果文件不存在：{cleaned}")

    ext = target.suffix.lower()
    return FileResponse(
        str(target),
        filename=cleaned,
        media_type=_DOWNLOAD_MIME.get(ext, "application/octet-stream"),
        headers={"X-Content-Type-Options": "nosniff"},
    )


class OpenExportFolderRequest(BaseModel):
    path: str = ""
    filename: str = ""
    project: str = ""


@router.post("/open-folder")
def open_export_folder_endpoint(req: OpenExportFolderRequest = None):
    """在系统资源管理器中打开导出成果文件夹（仅允许定位 exports 目录内的合法成果文件）。"""
    exports_root = Path(_exports_dir()).resolve()
    exports_dir = str(exports_root)

    # 先校验请求目标是否试图越出 exports 目录（即使在 pytest 下也能验证越界拒绝）
    raw_target = ""
    if req:
        raw_target = (req.filename or req.path or "").strip()

    resolved_target: Path | None = None
    if raw_target:
        try:
            reject_unc_or_device_path(raw_target)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        candidate = Path(raw_target)
        if not candidate.is_absolute():
            candidate = exports_root / os.path.basename(raw_target)
        resolved = candidate.resolve()
        if not resolved.is_relative_to(exports_root):
            raise HTTPException(status_code=403, detail="禁止打开导出目录以外的路径")
        if resolved.is_file():
            resolved_target = resolved

    # 无头与批处理运行防护：防止无人值守环境意外唤起系统资源管理器窗口
    if (
        os.environ.get("PYTEST_CURRENT_TEST")
        or os.environ.get("FAIRYREPORT_NO_SHELL_OPEN")
        or os.environ.get("ENGCONSULT_NO_SHELL_OPEN")
    ):
        return {"path": str(resolved_target or exports_root), "skipped": True}

    if resolved_target is not None:
        norm_p = str(resolved_target)
        try:
            if os.name == "nt":
                subprocess.Popen(["explorer.exe", f"/select,{norm_p}"])
                return {"path": norm_p}
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", norm_p])
                return {"path": norm_p}
            else:
                subprocess.Popen(["xdg-open", str(resolved_target.parent)])
                return {"path": norm_p}
        except Exception:
            _logger.exception("定位导出文件失败")

    # fallback: 直接打开 exports 目录
    try:
        if os.name == "nt":
            os.startfile(exports_dir)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", exports_dir])
        else:
            subprocess.Popen(["xdg-open", exports_dir])
    except Exception as e:
        _logger.exception("打开导出文件夹失败")
        raise HTTPException(status_code=500, detail="打开导出文件夹失败") from e
    return {"path": exports_dir}
