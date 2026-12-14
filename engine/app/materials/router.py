"""
资料路由 — 摄取/列出/按来源删除资料。

摄取：按本地文件路径解析-分块-向量化入库（重复摄取 upsert 覆盖）。
"""
import base64
import logging
import os
import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import db as db_module
from .. import models
from ..config import reject_unc_or_device_path, sanitize_upload_filename, settings
from ..embedding import get_embedder
from ..projects.router import get_project_or_404
from .chunking import ALLOWED_EXTS, chunk_text
from .converters import to_markdown
from .vectorstore import ProjectVectorStore

_logger = logging.getLogger(__name__)
router = APIRouter(prefix="/projects/{name}/materials", tags=["materials"])

MAX_MATERIAL_FILE_BYTES = 50 * 1024 * 1024
MAX_BATCH_FILES = 50


class IngestRequest(BaseModel):
    file_paths: list[str] = Field(..., min_length=1)


class FileUploadItem(BaseModel):
    filename: str
    content_base64: str


class FileUploadBatchRequest(BaseModel):
    files: list[FileUploadItem] = Field(..., min_length=1)


class IngestResult(BaseModel):
    source_id: str
    filename: str
    ext: str
    chunk_count: int
    size_bytes: int
    status: str
    error: str | None = None


class MaterialOut(BaseModel):
    id: int
    source_id: str
    filename: str
    ext: str
    chunk_count: int
    size_bytes: int
    created_at: str

    @classmethod
    def from_model(cls, m: "models.Material") -> "MaterialOut":
        return cls(
            id=m.id,
            source_id=m.source_id,
            filename=m.filename,
            ext=m.ext,
            chunk_count=m.chunk_count,
            size_bytes=m.size_bytes,
            created_at=m.created_at.isoformat(),
        )


def _format_ingest_error(exc: Exception) -> str:
    """将底层原生动态库初始化崩溃转译为可操作的中文排障指引；常规错误保持原格式。"""
    raw = str(exc)
    low = raw.lower()
    dll_init_markers = (
        "onnxruntime_pybind11_state",
        "dll load failed",
        "winerror 1114",
        "动态链接库(dll)初始化例程失败",
        "initialization routine failed",
    )
    if any(m in low for m in dll_init_markers):
        return (
            "摄取失败: 本地向量运行库初始化失败（系统缺少或加载了过旧的微软 VC++ 运行库，"
            "或终端安全软件拦截了临时扩展）。请下载安装微软官方最新 64 位 VC++ 2015-2022 运行库"
            "（https://aka.ms/vs/17/release/vc_redist.x64.exe）并重启电脑后重试。"
            f"（底层详情: {raw}）"
        )
    return f"摄取失败: {raw}"


def _get_collection_embed_mode(store: ProjectVectorStore) -> str | None:
    """探测已有向量库的 embed_mode，避免不同向量空间混入同一集合导致检索失效。"""
    try:
        if store.count() <= 0:
            return None
        sample = store.collection.peek(limit=1)
        metas = sample.get("metadatas") or []
        if metas and isinstance(metas[0], dict):
            mode = metas[0].get("embed_mode")
            return str(mode) if mode else None
    except Exception:
        return None
    return None


def _process_file(
    session: Session,
    proj: models.Project,
    store: ProjectVectorStore,
    embedder,
    fpath: str,
    copy_dest_dir: str | None = None,
) -> IngestResult:
    """解析、分块、向量化并入库单个文件。"""
    filename = os.path.basename(fpath)
    ext = os.path.splitext(filename)[1].lower()
    st = os.stat(fpath) if os.path.exists(fpath) else None
    size_bytes = st.st_size if st else 0
    mtime_ns = st.st_mtime_ns if st else None

    try:
        # 解析 → Markdown
        md_text = to_markdown(fpath)
        if not md_text or not md_text.strip():
            err_msg = "未检测到可提取文字（纯图片扫描件，需先经 OCR 识别转文字）" if ext == ".pdf" else "转换后内容为空"
            return IngestResult(
                source_id=filename,
                filename=filename,
                ext=ext,
                chunk_count=0,
                size_bytes=size_bytes,
                status="error",
                error=err_msg,
            )

        # 分块
        chunks = chunk_text(md_text, source_name=filename, source_id=filename)
        if not chunks:
            return IngestResult(
                source_id=filename,
                filename=filename,
                ext=ext,
                chunk_count=0,
                size_bytes=size_bytes,
                status="error",
                error="切片后无内容",
            )
        if mtime_ns is not None:
            for c in chunks:
                c["mtime_ns"] = mtime_ns

        # 向量化（注意在 encode 之后读取 embed_mode，以准确反映首次懒加载时是否发生无损降级）
        embeddings = embedder.encode([c["text"] for c in chunks])
        embed_mode = getattr(embedder, "embed_mode", None)

        # 检查是否与已有项目向量库空间冲突（fastembed vs lexical_hash 不可混存）
        existing_mode = _get_collection_embed_mode(store)
        if (
            existing_mode in ("fastembed", "lexical_hash")
            and embed_mode in ("fastembed", "lexical_hash")
            and existing_mode != embed_mode
        ):
            raise RuntimeError(
                f"当前向量引擎模式（{embed_mode}）与该项目已有底稿索引模式（{existing_mode}）不一致，"
                "混入不同向量空间会导致语义检索失效；请先修复运行库后重建索引或清空底稿后重新入库。"
            )

        # 原子幂等写入：先 upsert 新切片，成功后再精准清理同源多余旧切片，防止失败时丢失既有索引
        keep_ids = {f"{filename}_{i}" for i in range(len(chunks))}
        store.upsert(chunks, embeddings, embed_mode=embed_mode)
        store.delete_obsolete_chunks(filename, keep_ids)

        # 拷贝文件到 files 目录（若需要且路径不同）
        if copy_dest_dir:
            dest_path = os.path.join(copy_dest_dir, filename)
            if os.path.abspath(fpath) != os.path.abspath(dest_path):
                shutil.copy2(fpath, dest_path)

        # upsert 资料记录
        existing = session.execute(
            select(models.Material).where(
                models.Material.project_id == proj.id,
                models.Material.source_id == filename,
            )
        ).scalars().first()
        if existing:
            existing.filename = filename
            existing.ext = ext
            existing.chunk_count = len(chunks)
            existing.size_bytes = size_bytes
        else:
            session.add(
                models.Material(
                    project_id=proj.id,
                    source_id=filename,
                    filename=filename,
                    ext=ext,
                    chunk_count=len(chunks),
                    size_bytes=size_bytes,
                )
            )
        session.commit()

        return IngestResult(
            source_id=filename,
            filename=filename,
            ext=ext,
            chunk_count=len(chunks),
            size_bytes=size_bytes,
            status="ok",
            error=None,
        )
    except Exception as e:
        session.rollback()
        return IngestResult(
            source_id=filename,
            filename=filename,
            ext=ext,
            chunk_count=0,
            size_bytes=size_bytes,
            status="error",
            error=_format_ingest_error(e),
        )


@router.post("/ingest", response_model=list[IngestResult])
def ingest_materials(
    name: str,
    body: IngestRequest,
    session: Session = Depends(db_module.get_db),
):
    """按本地文件路径摄取资料（docx/xlsx/csv/pdf/md/txt）。"""
    proj = get_project_or_404(session, name)
    files_dir = settings.files_dir(name)
    files_dir.mkdir(parents=True, exist_ok=True)
    vector_dir = settings.vector_dir(name)
    vector_dir.mkdir(parents=True, exist_ok=True)

    store = ProjectVectorStore.get(name, vector_dir)
    embedder = get_embedder()

    if len(body.file_paths) > MAX_BATCH_FILES:
        raise HTTPException(status_code=400, detail=f"单次最多摄取 {MAX_BATCH_FILES} 个文件")

    # 预校验全部路径（先拒 UNC 与非法扩展名，再检查文件存在性与大小，防止存在性探测与 NTLM 泄露）
    validated_paths: list[str] = []
    for raw_path in body.file_paths:
        try:
            fpath = reject_unc_or_device_path(raw_path)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        filename = os.path.basename(fpath)
        ext = os.path.splitext(filename)[1].lower()
        if ext not in ALLOWED_EXTS:
            raise HTTPException(
                status_code=415, detail=f"不支持的扩展名：{ext}（仅支持 docx/xlsx/csv/pdf/md/txt）"
            )
        if not os.path.isfile(fpath) or os.path.islink(fpath):
            raise HTTPException(status_code=400, detail=f"文件不存在或不可访问：{filename}")
        if os.path.getsize(fpath) > MAX_MATERIAL_FILE_BYTES:
            raise HTTPException(status_code=413, detail=f"文件超过 50 MB 上限：{filename}")
        validated_paths.append(fpath)

    results: list[IngestResult] = []
    for fpath in validated_paths:
        res = _process_file(session, proj, store, embedder, fpath, copy_dest_dir=str(files_dir))
        results.append(res)

    return results


@router.post("/upload", response_model=list[IngestResult])
def upload_materials(
    name: str,
    body: FileUploadBatchRequest,
    session: Session = Depends(db_module.get_db),
):
    """通过文件流导入工程底稿至本地项目目录并自动分块入库（适配拖拽或文件选择器上传）。"""
    proj = get_project_or_404(session, name)
    files_dir = settings.files_dir(name)
    files_dir.mkdir(parents=True, exist_ok=True)
    vector_dir = settings.vector_dir(name)
    vector_dir.mkdir(parents=True, exist_ok=True)

    store = ProjectVectorStore.get(name, vector_dir)
    embedder = get_embedder()

    if len(body.files) > MAX_BATCH_FILES:
        raise HTTPException(status_code=400, detail=f"单次最多上传 {MAX_BATCH_FILES} 个文件")

    # 预校验全部上传项：清洗文件名（禁 NTFS ADS 冒号/保留名）、校验扩展名、严格 Base64 与体积上限
    staged_items: list[tuple[str, bytes]] = []
    for item in body.files:
        try:
            filename = sanitize_upload_filename(item.filename)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        ext = os.path.splitext(filename)[1].lower()
        if ext not in ALLOWED_EXTS:
            raise HTTPException(
                status_code=415, detail=f"不支持的扩展名：{ext}（仅支持 docx/xlsx/csv/pdf/md/txt）"
            )
        if len(item.content_base64) > int(MAX_MATERIAL_FILE_BYTES * 1.4):
            raise HTTPException(status_code=413, detail=f"文件超过 50 MB 上限：{filename}")
        try:
            content_bytes = base64.b64decode(item.content_base64, validate=True)
        except Exception:
            raise HTTPException(status_code=400, detail=f"Base64 解码失败：{filename}")
        if len(content_bytes) > MAX_MATERIAL_FILE_BYTES:
            raise HTTPException(status_code=413, detail=f"文件超过 50 MB 上限：{filename}")
        staged_items.append((filename, content_bytes))

    results: list[IngestResult] = []
    for filename, content_bytes in staged_items:
        fd, tmp_path = tempfile.mkstemp(
            prefix=".upload_",
            suffix=os.path.splitext(filename)[1].lower(),
            dir=str(files_dir),
        )
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(content_bytes)
            dest_path = str((files_dir / filename).resolve())
            if not Path(dest_path).is_relative_to(files_dir.resolve()):
                raise HTTPException(status_code=400, detail="上传目标路径越界")
            os.replace(tmp_path, dest_path)
            res = _process_file(session, proj, store, embedder, dest_path, copy_dest_dir=None)
            if res.status == "error":
                try:
                    os.remove(dest_path)
                except OSError:
                    pass
            results.append(res)
        except HTTPException:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise
        except Exception:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise

    return results


@router.post("/scan", response_model=list[IngestResult])
def scan_materials(
    name: str,
    session: Session = Depends(db_module.get_db),
):
    """扫描项目 files 目录下的所有资料文件并自动分块向量化入库。"""
    proj = get_project_or_404(session, name)
    files_dir = settings.files_dir(name)
    files_dir.mkdir(parents=True, exist_ok=True)
    vector_dir = settings.vector_dir(name)
    vector_dir.mkdir(parents=True, exist_ok=True)

    store = ProjectVectorStore.get(name, vector_dir)
    embedder = get_embedder()

    existing_by_source = {
        row.source_id: row
        for row in session.execute(
            select(models.Material).where(models.Material.project_id == proj.id)
        ).scalars().all()
    }

    results: list[IngestResult] = []
    for entry in sorted(os.listdir(files_dir)):
        # 跳过隐藏文件、暂存文件及 Office 锁文件（~$xxx.docx）
        if entry.startswith(".") or entry.startswith("~$"):
            continue
        fpath = os.path.join(files_dir, entry)
        if not os.path.isfile(fpath) or os.path.islink(fpath):
            continue
        ext = os.path.splitext(entry)[1].lower()
        if ext not in ALLOWED_EXTS:
            continue

        # 增量扫描：已入库且大小与 mtime 均未变化且向量仍在库时直接复用，避免反复全量重算
        existing = existing_by_source.get(entry)
        if existing is not None and existing.chunk_count > 0:
            try:
                st = os.stat(fpath)
                if existing.size_bytes == st.st_size:
                    vec_check = store.collection.get(
                        where={"source_id": entry}, limit=1, include=["metadatas"]
                    )
                    vec_metas = vec_check.get("metadatas") or []
                    if vec_metas and vec_metas[0].get("mtime_ns") == st.st_mtime_ns:
                        results.append(
                            IngestResult(
                                source_id=entry,
                                filename=entry,
                                ext=ext,
                                chunk_count=existing.chunk_count,
                                size_bytes=existing.size_bytes,
                                status="ok",
                                error=None,
                            )
                        )
                        continue
            except Exception:
                pass

        res = _process_file(session, proj, store, embedder, fpath, copy_dest_dir=None)
        results.append(res)

    return results


@router.get("", response_model=list[MaterialOut])
def list_materials(name: str, session: Session = Depends(db_module.get_db)):
    """列出项目下所有资料。"""
    proj = get_project_or_404(session, name)
    rows = session.execute(
        select(models.Material)
        .where(models.Material.project_id == proj.id)
        .order_by(models.Material.id)
    ).scalars().all()
    return [MaterialOut.from_model(r) for r in rows]


@router.delete("/{source_id}", status_code=204)
def delete_material(name: str, source_id: str, session: Session = Depends(db_module.get_db)):
    """按来源删除资料（文件 + 向量同步删除）。"""
    proj = get_project_or_404(session, name)
    mat = session.execute(
        select(models.Material).where(
            models.Material.project_id == proj.id,
            models.Material.source_id == source_id,
        )
    ).scalars().first()
    if not mat:
        raise HTTPException(status_code=404, detail=f"资料不存在：{source_id}")

    # 删拷贝文件（先删磁盘文件，若被外部进程锁定则明确报错，防止 DB 与磁盘漂移）
    fpath = os.path.join(settings.files_dir(name), source_id)
    if os.path.exists(fpath):
        try:
            os.remove(fpath)
        except OSError as exc:
            _logger.warning("删除资料文件失败: %s (%s)", fpath, exc)
            raise HTTPException(
                status_code=409,
                detail=f"无法删除磁盘文件（可能正被 Word/Excel 等程序占用）：{source_id}",
            ) from exc

    # 删向量
    store = ProjectVectorStore.get(name, settings.vector_dir(name))
    store.delete_by_source(source_id)

    # 删 DB 记录
    session.delete(mat)
    session.commit()
    return None
