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
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from ..config import settings
from ..embedding import get_embedder
from ..materials.vectorstore import safe_rmtree

GENERIC_COLLECTION = "generic_kb"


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
        p.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def _install_from_zip_bytes(cls, zip_bytes: bytes, version: str) -> dict:
        """从本地 zip 字节流解压并原子安装行业标准知识包。"""
        cls.close()
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            versions_dir = cls._versions_dir()
            versions_dir.mkdir(parents=True, exist_ok=True)
            final_dir = cls._version_dir(version)
            tmp_dir = cls._versions_dir() / f"{version}.tmp"
            safe_rmtree(tmp_dir, ignore_errors=True)
            tmp_dir.mkdir(parents=True, exist_ok=True)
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
                    if child.is_dir() and child != final_dir and not child.name.endswith(".tmp"):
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
        """释放已加载的本地向量集合句柄与数据库文件锁。"""
        if cls._collection is not None:
            try:
                del cls._collection
            except Exception:
                pass
            cls._collection = None
        if cls._client is not None:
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
        """从本机磁盘离线导入知识包（支持 SHA-256 完整性校验、同版本幂等与原子切换）。"""
        cls.close()
        clean_ver = (version or "").strip()
        if not clean_ver or "/" in clean_ver or "\\" in clean_ver or ".." in clean_ver:
            raise GenericTamperError("知识包版本号格式非法")

        state = cls._read_state()
        if state and state.get("version") == clean_ver and cls._version_dir(clean_ver).exists():
            return {"status": "already_installed", "version": clean_ver}

        p = Path(pack_path)
        if not p.is_file():
            raise GenericPackageNotFoundError(f"本地离线知识包文件不存在：{pack_path}")

        zip_bytes = p.read_bytes()
        if expected_sha256:
            actual = hashlib.sha256(zip_bytes).hexdigest()
            exp = expected_sha256.strip().lower()
            if actual != exp:
                raise GenericTamperError(
                    f"sha256 校验失败：期望 {exp[:16]}… 实际 {actual[:16]}…"
                )
        try:
            return cls._install_from_zip_bytes(zip_bytes, version=clean_ver)
        except zipfile.BadZipFile as e:
            raise GenericTamperError(f"知识包压缩文件损坏：{e}") from e

    @classmethod
    def reset(cls) -> None:
        """清空本地通用知识库缓存状态与目录。"""
        cls.close()
        safe_rmtree(cls._generic_dir(), ignore_errors=True)
