"""
资料向量库 — 移植自根目录 kb.py（chromadb PersistentClient，每项目独立目录）。

upsert 以 source_id 为键构建稳定 ID，保证幂等；delete_by_source 按 source_id 删除。
"""
import gc
import hashlib
import ipaddress
import logging
import shutil
import threading
import time
from pathlib import Path

from ..config import settings

_logger = logging.getLogger(__name__)
_CACHE_LOCK = threading.RLock()


def _require_chromadb():
    """按需导入 chromadb，允许轻量 MCP 环境在未安装 [rag] 扩展时正常启动。"""
    try:
        import chromadb
    except ImportError as exc:
        raise ImportError(
            "本地底稿向量入库需要可选依赖 [rag]（chromadb + fastembed）。"
            '请执行 `pip install -i https://pypi.tuna.tsinghua.edu.cn/simple "fairyreport-mcp[rag]"`，'
            "或直接使用 Windows 绿色便携包内置的 `fairyreport-engine.exe --mcp`。"
        ) from exc
    return chromadb


def _is_ipv4_literal(name: str) -> bool:
    try:
        ipaddress.IPv4Address(name)
        return True
    except ValueError:
        return False


def _sanitize_collection_name(name: str) -> str:
    """ChromaDB collection 名规则：3-512 字符、[a-zA-Z0-9._-]、首尾字母数字、禁止 '..' 与 IPv4。

    不符合规则的名称统一哈希为 proj_<sha256[:16]>（恒满足规则）。
    """
    if (
        name.isascii()
        and 3 <= len(name) <= 512
        and all(c.isalnum() or c in "._-" for c in name)
        and name[0].isalnum()
        and name[-1].isalnum()
        and ".." not in name
        and not _is_ipv4_literal(name)
    ):
        return name
    return f"proj_{hashlib.sha256(name.encode('utf-8')).hexdigest()[:16]}"


class ProjectVectorStore:
    """单个项目的向量库（线程安全单例缓存，按 (project_name, resolved_vector_dir) 隔离）。"""

    _cache: dict[tuple[str, str], "ProjectVectorStore"] = {}

    @classmethod
    def get(cls, project_name: str, vector_dir) -> "ProjectVectorStore":
        """获取或创建某项目的向量库实例。"""
        norm_dir = str(Path(vector_dir).resolve())
        key = (project_name, norm_dir)
        with _CACHE_LOCK:
            if key in cls._cache:
                return cls._cache[key]
            inst = cls(project_name, norm_dir)
            cls._cache[key] = inst
            return inst

    def __init__(self, project_name: str, vector_dir: str) -> None:
        self.project_name = project_name
        self.vector_dir = vector_dir
        chromadb = _require_chromadb()
        self.client = chromadb.PersistentClient(path=vector_dir)
        self.collection = self.client.get_or_create_collection(
            _sanitize_collection_name(project_name)
        )

    def upsert(
        self,
        chunks: list[dict],
        embeddings: list[list[float]],
        embed_mode: str | None = None,
    ) -> None:
        """upsert 幂等写入（source_id 为键构建稳定 ID）。

        chunks: [{"text", "source", "source_id", "doc_id", "index"}, ...]
        embeddings: 与 chunks 等长的向量列表。
        embed_mode: 可选的向量空间标识（如 "fastembed" / "lexical_hash"），用于检索期对齐。
        """
        if not chunks:
            return

        texts = [c["text"] for c in chunks]
        ids = []
        metadatas = []
        for i, c in enumerate(chunks):
            sid = c.get("source_id", c.get("source", "unknown"))
            ids.append(f"{sid}_{i}")
            meta = {
                "source": c.get("source", ""),
                "source_id": sid,
                "doc_id": c.get("doc_id", -1),
                "index": i,
            }
            if embed_mode:
                meta["embed_mode"] = str(embed_mode)
            if "mtime_ns" in c and c["mtime_ns"] is not None:
                meta["mtime_ns"] = int(c["mtime_ns"])
            metadatas.append(meta)

        self.collection.upsert(
            embeddings=embeddings,
            documents=texts,
            metadatas=metadatas,
            ids=ids,
        )

    def delete_by_source(self, source_id: str) -> None:
        """按 source_id 删除该项目所有向量。"""
        res = self.collection.get(where={"source_id": source_id})
        ids_to_delete = res.get("ids", [])
        if ids_to_delete:
            self.collection.delete(ids=ids_to_delete)

    def delete_obsolete_chunks(self, source_id: str, keep_ids: set[str]) -> None:
        """原子更新辅助：仅删除同一 source_id 下不在 keep_ids 中的旧切片。"""
        res = self.collection.get(where={"source_id": source_id})
        obsolete = [cid for cid in res.get("ids", []) if cid not in keep_ids]
        if obsolete:
            self.collection.delete(ids=obsolete)

    def count(self) -> int:
        try:
            return self.collection.count()
        except Exception:
            return 0

    def close(self) -> None:
        """关闭客户端释放文件句柄与 Windows SQLite/Chroma 锁。"""
        if hasattr(self, "client") and self.client is not None:
            try:
                if hasattr(self.client, "close"):
                    self.client.close()
            except Exception:
                pass
            try:
                if hasattr(self.client, "_system") and self.client._system is not None:
                    self.client._system.stop()
            except Exception:
                pass
        if hasattr(self, "collection") and self.collection is not None:
            try:
                del self.collection
            except Exception:
                pass
            self.collection = None
        if hasattr(self, "client") and self.client is not None:
            try:
                del self.client
            except Exception:
                pass
            self.client = None

    @classmethod
    def close_project(cls, project_name: str) -> None:
        """关闭并清理某项目（所有数据目录下）的缓存实例，释放文件锁。"""
        with _CACHE_LOCK:
            keys = [k for k in list(cls._cache.keys()) if (k[0] == project_name if isinstance(k, tuple) else k == project_name)]
            for k in keys:
                inst = cls._cache.pop(k, None)
                if inst is not None:
                    inst.close()
            if keys:
                gc.collect()

    @classmethod
    def close_all(cls) -> None:
        """关闭并清空全部缓存向量库实例。"""
        with _CACHE_LOCK:
            for inst in list(cls._cache.values()):
                inst.close()
            cls._cache.clear()
            gc.collect()


def safe_rmtree(path, ignore_errors: bool = True) -> None:
    """Windows 下 chroma 可能短暂持锁，检查路径存在性并重试 5 次退避删除。"""
    if path is None:
        return
    p = Path(path) if not isinstance(path, Path) else path
    if not p.exists():
        return
    for attempt in range(5):
        try:
            shutil.rmtree(p)
            return
        except Exception:
            if attempt == 4 and not ignore_errors:
                raise
            gc.collect()
            time.sleep(0.1)
    if ignore_errors:
        try:
            shutil.rmtree(p, ignore_errors=True)
        except Exception:
            pass


def remove_project_data(project_name: str) -> None:
    """删除项目的全部数据目录（files + vector）。"""
    ProjectVectorStore.close_project(project_name)
    pdir = settings.project_dir(project_name)
    safe_rmtree(pdir, ignore_errors=True)
