"""
建设工程前期咨询智能分析与报告编制系统 — 行业标准规程离线知识包本地管理与检索。

支持从本地离线知识包（.zip）执行 SHA-256 完整性校验与原子解压安装，安装后供本地检索调用。
"""
from __future__ import annotations

import gc
import hashlib
import io
import json
import os
import re
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from ..config import reject_unc_or_device_path, settings
from ..embedding import get_embedder
from ..materials.vectorstore import safe_rmtree

GENERIC_COLLECTION = "generic_kb"
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MAX_PACK_ZIP_BYTES = 500 * 1024 * 1024
_MAX_PACK_UNCOMPRESSED_BYTES = 800 * 1024 * 1024
_MAX_PACK_ENTRIES = 5000
_MAX_COMPRESSION_RATIO = 60.0
_STORE_LOCK = threading.RLock()


def _validate_pack_version(version: str) -> str:
    clean = (version or "").strip()
    if (
        not clean
        or clean.endswith(".")
        or ".." in clean
        or not _SAFE_VERSION_RE.match(clean)
    ):
        raise GenericTamperError("知识包版本号格式非法")
    return clean


def _validate_zip_members(zf: zipfile.ZipFile, verified_sha256: bool) -> None:
    infos = zf.infolist()
    if not infos or len(infos) > _MAX_PACK_ENTRIES:
        raise GenericTamperError("知识包条目数异常或为空")

    total_uncompressed = 0
    has_vector_db = False
    for info in infos:
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or ".." in Path(name).parts or ":" in name:
            raise GenericTamperError(f"知识包含非法成员路径：{info.filename}")
        if info.file_size < 0:
            raise GenericTamperError("知识包含非法文件大小")
        total_uncompressed += info.file_size
        if total_uncompressed > _MAX_PACK_UNCOMPRESSED_BYTES:
            raise GenericTamperError("知识包解压体积超出安全上限")
        if (
            info.file_size > 10 * 1024 * 1024
            and info.compress_size > 0
            and (info.file_size / info.compress_size) > _MAX_COMPRESSION_RATIO
        ):
            raise GenericTamperError("知识包压缩比异常（疑似压缩炸弹）")
        if name.lower().endswith(".pickle") and not verified_sha256:
            raise GenericTamperError("知识包含反序列化文件，必须提供并校验 expected_sha256")
        if name == "vector_db" or name.startswith("vector_db/"):
            has_vector_db = True

    if not has_vector_db:
        raise GenericTamperError("知识包缺少 vector_db/ 向量目录")


class GenericError(Exception):
    """行业标准通用知识模块基类异常。"""


class GenericNotInstalled(GenericError):
    """未安装离线标准知识包时发起检索。"""


class GenericTamperError(GenericError):
    """离线知识包 SHA-256 校验失败或文件损坏。"""


class GenericPackageNotFoundError(GenericError):
    """指定的本地离线知识包文件不存在。"""


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class GenericStore:
    """行业标准通用知识包本地存储与检索（模块级单例，零外部网络请求）。"""

    _collection = None
    _client = None
    _loaded_version: str | None = None

    @staticmethod
    def _generic_dir() -> Path:
        return Path(settings.engine_data_dir) / "generic"

    @staticmethod
    def _versions_dir() -> Path:
        return GenericStore._generic_dir() / "versions"

    @staticmethod
    def _state_path() -> Path:
        return GenericStore._generic_dir() / "state.json"

    @staticmethod
    def _version_dir(version: str) -> Path:
        return GenericStore._versions_dir() / version

    @staticmethod
    def _vector_dir(version: str) -> Path:
        return GenericStore._version_dir(version) / "vector_db"

    @staticmethod
    def _read_state() -> dict | None:
        p = GenericStore._state_path()
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    @staticmethod
    def _write_state(state: dict) -> None:
        p = GenericStore._state_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".state_", suffix=".tmp", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, p)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    @classmethod
    def _install_from_zip_bytes(cls, zip_bytes: bytes, version: str, verified_sha256: bool = True) -> dict:
        """从本地 zip 字节流校验、解压并原子安装行业标准知识包。"""
        with _STORE_LOCK:
            cls.close()
            with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
                _validate_zip_members(zf, verified_sha256=verified_sha256)
                versions_dir = cls._versions_dir()
                versions_dir.mkdir(parents=True, exist_ok=True)
                vroot = versions_dir.resolve()
                final_dir = (vroot / version).resolve()
                if final_dir == vroot or not final_dir.is_relative_to(vroot) or final_dir.parent != vroot:
                    raise GenericTamperError("知识包目标目录越界")
                tmp_dir = Path(tempfile.mkdtemp(prefix=f"{version}.tmp_", dir=str(vroot)))
                try:
                    zf.extractall(tmp_dir)
                    if final_dir.exists():
                        safe_rmtree(final_dir, ignore_errors=True)
                    for attempt in range(5):
                        try:
                            os.replace(tmp_dir, final_dir)
                            break
                        except PermissionError:
                            if attempt == 4:
                                raise
                            gc.collect()
                            time.sleep(0.1)
                    for child in versions_dir.iterdir():
                        if child.is_dir() and child.resolve() != final_dir and ".tmp_" not in child.name:
                            safe_rmtree(child, ignore_errors=True)
                    cls._write_state({"version": version, "installed_at": _utcnow_iso()})
                except Exception:
                    safe_rmtree(tmp_dir, ignore_errors=True)
                    raise
            return {"status": "installed", "version": version}

    @classmethod
    def status(cls) -> dict:
        """查询本地离线知识包安装状态；未安装时返回 installed: False。"""
        state = cls._read_state()
        if not state:
            return {"installed": False}
        return {
            "installed": True,
            "version": state.get("version"),
            "installed_at": state.get("installed_at"),
        }

    @classmethod
    def close(cls) -> None:
        """释放已加载的本地向量集合句柄与 Windows ChromaDB 文件锁。"""
        with _STORE_LOCK:
            if cls._collection is not None:
                try:
                    del cls._collection
                except Exception:
                    pass
                cls._collection = None
            if cls._client is not None:
                try:
                    if hasattr(cls._client, "close"):
                        cls._client.close()
                except Exception:
                    pass
                try:
                    if hasattr(cls._client, "_system") and cls._client._system is not None:
                        cls._client._system.stop()
                except Exception:
                    pass
                try:
                    del cls._client
                except Exception:
                    pass
                cls._client = None
            cls._loaded_version = None
            gc.collect()

    @classmethod
    def _get_collection(cls):
        """按需加载并返回本地 generic_kb 集合；未安装时返回 None。"""
        state = cls._read_state()
        if not state:
            return None
        version = state.get("version")
        vdir = cls._vector_dir(version)
        if not vdir.exists():
            return None
        if cls._collection is not None and cls._loaded_version == version:
            return cls._collection
        cls.close()
        try:
            import chromadb
        except ImportError:
            return None
        client = chromadb.PersistentClient(path=str(vdir))
        cls._client = client
        cls._collection = client.get_or_create_collection(GENERIC_COLLECTION)
        cls._loaded_version = version
        return cls._collection

    @classmethod
    def query(cls, text: str, n: int = 5) -> list[dict]:
        """对本地已安装的行业标准知识库执行语义检索，返回匹配条款段落列表。"""
        col = cls._get_collection()
        if col is None:
            raise GenericNotInstalled("行业标准离线知识包未安装")
        embedder = get_embedder()
        emb = embedder.encode([text])[0]
        if getattr(embedder, "is_degraded", False):
            return []
        res = col.query(query_embeddings=[emb], n_results=max(1, n))
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        out: list[dict] = []
        for doc, meta in zip(docs, metas):
            meta = meta or {}
            out.append(
                {
                    "text": doc,
                    "source": meta.get("source", ""),
                    "source_id": meta.get("source_id", ""),
                }
            )
        return out

    @classmethod
    def install_local(
        cls,
        pack_path: str,
        version: str,
        expected_sha256: str | None = None,
    ) -> dict:
        """从本机磁盘离线导入知识包（强制版本号安全、禁 UNC、SHA-256 校验、防压缩炸弹与原子切换）。"""
        with _STORE_LOCK:
            cls.close()
            clean_ver = _validate_pack_version(version)

            try:
                clean_path = reject_unc_or_device_path(pack_path)
            except ValueError as e:
                raise GenericTamperError(str(e)) from e

            state = cls._read_state()
            if state and state.get("version") == clean_ver and cls._version_dir(clean_ver).exists():
                return {"status": "already_installed", "version": clean_ver}

            p = Path(clean_path)
            if not p.is_file():
                raise GenericPackageNotFoundError("本地离线知识包文件不存在")

            if p.stat().st_size > _MAX_PACK_ZIP_BYTES:
                raise GenericTamperError("知识包体积超过 500 MB 安全上限")

            exp = (expected_sha256 or "").strip().lower()
            if not exp:
                raise GenericTamperError("必须提供 expected_sha256 完整性校验码")

            zip_bytes = p.read_bytes()
            actual = hashlib.sha256(zip_bytes).hexdigest()
            if actual != exp:
                raise GenericTamperError(
                    f"sha256 校验失败：期望 {exp[:16]}… 实际 {actual[:16]}…"
                )
            try:
                return cls._install_from_zip_bytes(zip_bytes, version=clean_ver, verified_sha256=True)
            except zipfile.BadZipFile as e:
                raise GenericTamperError(f"知识包压缩文件损坏：{e}") from e
