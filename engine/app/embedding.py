"""
建设工程前期咨询智能分析与报告编制系统 — 本地嵌入封装（可注入/可打桩/受限环境无损降级）。

默认实现走 fastembed（sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2，dim=384）。
当目标 Windows 终端存在旧版 VC++ 运行库抢占、终端杀软拦截临时扩展或老旧 CPU/云桌面缺少 AVX2 指令集
导致 onnxruntime 原生动态库初始化失败（如 WinError 1114）时，自动无损降级为纯 Python 零 DLL 的
384 维中英文 N-gram 特征哈希嵌入器（LexicalHashEmbedder），确保底稿摄取与检索写作全链路不中断。
测试通过 set_embedder() 注入确定性假向量，不下载模型、不联网。
"""
from __future__ import annotations

import hashlib
import importlib.util
import logging
import math
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Protocol

_logger = logging.getLogger(__name__)

# 持久持有 os.add_dll_directory 返回的句柄，防止被垃圾回收后目录注册失效
_DLL_DIR_COOKIES: list[object] = []
_PRELOAD_DONE: bool = False

_VC_RUNTIME_DLLS = (
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_atomic_wait.dll",
)
_ORT_CORE_DLLS = (
    "onnxruntime_providers_shared.dll",
    "onnxruntime.dll",
)

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")


def preload_windows_ort_dlls(*, force: bool = False) -> list[str]:
    """Windows 下静默预加载内置新版 VC++ 与 ONNX Runtime 动态库（零 stdout 输出，兼容 MCP STDIO）。

    在 PyInstaller 冻结态或常规 Windows Python 环境中提前按拓扑依赖顺序加载运行库，
    降低因第三方进程注入钩子或 PATH 旧版 msvcp140.dll (< 14.40) 引发 WinError 1114 的概率。
    """
    global _PRELOAD_DONE
    if _PRELOAD_DONE and not force:
        return []
    _PRELOAD_DONE = True

    if sys.platform != "win32":
        return []

    import ctypes

    candidate_dirs: list[Path] = []
    is_frozen = bool(getattr(sys, "frozen", False))
    if is_frozen:
        bundle_dir = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        exe_dir = Path(sys.executable).resolve().parent
        for d in (
            bundle_dir / "onnxruntime" / "capi",
            bundle_dir,
            exe_dir / "onnxruntime" / "capi",
            exe_dir,
        ):
            if d.is_dir() and d not in candidate_dirs:
                candidate_dirs.append(d)
    else:
        try:
            spec = importlib.util.find_spec("onnxruntime")
            if spec and spec.submodule_search_locations:
                for loc in spec.submodule_search_locations:
                    capi_dir = Path(loc) / "capi"
                    if capi_dir.is_dir() and capi_dir not in candidate_dirs:
                        candidate_dirs.append(capi_dir)
        except Exception:
            pass

    if hasattr(os, "add_dll_directory"):
        for d in candidate_dirs:
            try:
                cookie = os.add_dll_directory(str(d))
                _DLL_DIR_COOKIES.append(cookie)
            except OSError:
                continue

    loaded: list[str] = []

    # 1. 按依赖顺序优先从内置目录加载 VC++ 运行库；非冻结模式下允许按系统默认路径兜底预热
    for dll_name in _VC_RUNTIME_DLLS:
        loaded_this = False
        for d in candidate_dirs:
            candidate = d / dll_name
            if candidate.is_file():
                try:
                    ctypes.WinDLL(str(candidate))
                    loaded.append(str(candidate))
                    loaded_this = True
                    break
                except OSError:
                    continue
        if not loaded_this and not is_frozen:
            try:
                # 仅从 System32 搜索系统 VC++ 运行库，避免当前工作目录 DLL 劫持
                ctypes.WinDLL(dll_name, winmode=0x00000800)
                loaded.append(dll_name)
            except OSError:
                continue

    # 2. 预加载 onnxruntime/capi 核心共享动态库
    for dll_name in _ORT_CORE_DLLS:
        for d in candidate_dirs:
            candidate = d / dll_name
            if candidate.is_file():
                try:
                    ctypes.WinDLL(str(candidate))
                    loaded.append(str(candidate))
                    break
                except OSError:
                    continue

    return loaded


def _is_missing_fastembed_package(exc: BaseException) -> bool:
    """判断是否为轻量安装未装 fastembed 包本身（需保留 [rag] 安装引导，不触发 DLL 降级）。"""
    if isinstance(exc, ModuleNotFoundError):
        missing_root = (getattr(exc, "name", "") or "").split(".")[0]
        if missing_root == "fastembed":
            return True
    return False


_ORT_WINERRORS = frozenset({126, 127, 193, 1114})
_NON_ORT_ERROR_NAMES = frozenset(
    {"RequestException", "HTTPError", "URLError", "SSLError", "ConnectTimeout", "ReadTimeout"}
)


def _is_ort_native_load_failure(exc: BaseException) -> bool:
    """判断是否为 onnxruntime 原生动态库初始化/指令集/Session 启动故障（不吞网络或文件系统错误）。"""
    if _is_missing_fastembed_package(exc):
        return False

    # 明确排除网络与常规文件系统权限/目录/超时故障，避免静默降级掩盖可恢复问题
    if isinstance(
        exc,
        (
            ConnectionError,
            TimeoutError,
            PermissionError,
            IsADirectoryError,
            NotADirectoryError,
            FileExistsError,
        ),
    ):
        return False
    if any(cls.__name__ in _NON_ORT_ERROR_NAMES for cls in type(exc).__mro__):
        return False

    winerror = getattr(exc, "winerror", None)
    if winerror in _ORT_WINERRORS:
        return True

    msg = str(exc).lower()
    keywords = (
        "onnxruntime",
        "libonnxruntime",
        "dll load failed",
        "winerror 1114",
        "winerror 126",
        "winerror 127",
        "winerror 193",
        "初始化例程失败",
        "initialization routine failed",
        "providers_shared",
        "illegal instruction",
    )
    if any(k in msg for k in keywords):
        return True

    if isinstance(exc, ModuleNotFoundError):
        missing_root = (getattr(exc, "name", "") or "").split(".")[0]
        if missing_root == "onnxruntime":
            return True
    return False


class Embedder(Protocol):
    """嵌入器协议。"""

    dim: int

    def encode(self, texts: list[str]) -> list[list[float]]:
        """返回与 texts 等长的向量列表（每向量 dim 维）。"""
        ...


class LexicalHashEmbedder:
    """纯 Python 零 DLL 384 维中英文多粒度特征哈希嵌入器（受限 Windows 环境无损降级兜底）。

    采用中文字符 1/2/3-gram + 英文数字工程词元 + Weinberger 带符号特征哈希（Signed Feature Hashing）
    + 子线性词频权重（1 + ln(tf)）+ L2 单位向量归一化。
    输出的单位向量在 ChromaDB 默认平方欧氏距离下与余弦相似度严格单调等价。
    """

    dim = 384
    embed_mode = "lexical_hash"
    is_degraded = True

    def _extract_features(self, text: str) -> dict[str, float]:
        norm = unicodedata.normalize("NFKC", text or "").lower()
        counts: dict[str, int] = {}
        weights: dict[str, float] = {}

        for tok in _TOKEN_RE.findall(norm):
            key = f"w:{tok}"
            counts[key] = counts.get(key, 0) + 1
            weights[key] = 1.30

        for run in _CJK_RUN_RE.findall(norm):
            n = len(run)
            for i in range(n):
                k1 = f"c1:{run[i]}"
                counts[k1] = counts.get(k1, 0) + 1
                weights[k1] = 0.35
                if i + 2 <= n:
                    k2 = f"c2:{run[i:i + 2]}"
                    counts[k2] = counts.get(k2, 0) + 1
                    weights[k2] = 1.25
                if i + 3 <= n:
                    k3 = f"c3:{run[i:i + 3]}"
                    counts[k3] = counts.get(k3, 0) + 1
                    weights[k3] = 1.50

        return {
            feat: weights[feat] * (1.0 + math.log(tf))
            for feat, tf in counts.items()
        }

    def _encode_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        features = self._extract_features(text)
        for feat, val in features.items():
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * val

        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 1e-12:
            inv = 1.0 / norm
            return [v * inv for v in vec]

        # 极端空串/纯符号串：返回确定性单位基向量，避免向量库拒绝全零向量
        vec[0] = 1.0
        return vec

    def encode(self, texts: list[str]) -> list[list[float]]:
        return [self._encode_one(t) for t in texts]


class FastEmbedEmbedder:
    """fastembed 真实嵌入器（懒加载；当底层 onnxruntime DLL 不可用时支持自动无损降级）。"""

    dim = 384

    def __init__(
        self,
        model_name: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        *,
        allow_fallback: bool | None = None,
    ) -> None:
        self._model_name = model_name
        self._model = None
        self._fallback_model: LexicalHashEmbedder | None = None
        self._degraded_reason: str | None = None
        if allow_fallback is None:
            disable_env = os.environ.get("FAIRYREPORT_DISABLE_EMBED_FALLBACK", "").strip().lower()
            self._allow_fallback = disable_env not in ("1", "true", "yes")
        else:
            self._allow_fallback = allow_fallback

    @property
    def is_degraded(self) -> bool:
        return self._fallback_model is not None

    @property
    def degraded_reason(self) -> str | None:
        return self._degraded_reason

    @property
    def embed_mode(self) -> str:
        return "lexical_hash" if self._fallback_model is not None else "fastembed"

    def _activate_fallback(self, exc: BaseException) -> None:
        self._fallback_model = LexicalHashEmbedder()
        self._degraded_reason = str(exc)
        _logger.warning(
            "本地 ONNX 语义向量运行库初始化失败（%s），已自动切换至纯 Python 384 维词汇特征哈希降级模式，"
            "底稿解析入库与检索可继续正常使用。如需恢复深度神经网络向量模型，请安装微软官方最新 64 位 "
            "VC++ 2015-2022 运行库（https://aka.ms/vs/17/release/vc_redist.x64.exe）并重启电脑。",
            exc,
        )

    def _ensure_model(self):
        if self._model is not None or self._fallback_model is not None:
            return
        with _EMBEDDER_LOCK:
            if self._model is not None or self._fallback_model is not None:
                return
            self._ensure_model_locked()

    def _ensure_model_locked(self):
        preload_windows_ort_dlls()

        try:
            from fastembed import TextEmbedding
        except ImportError as exc:
            if _is_missing_fastembed_package(exc):
                raise ImportError(
                    "本地语义向量化需要可选依赖 [rag]（fastembed + chromadb）。"
                    '请执行 `pip install -i https://pypi.tuna.tsinghua.edu.cn/simple "fairyreport-mcp[rag]"`，'
                    "或直接使用 Windows 绿色便携包内置的 `fairyreport-engine.exe --mcp`。"
                ) from exc
            if self._allow_fallback and _is_ort_native_load_failure(exc):
                self._activate_fallback(exc)
                return
            raise

        from .config import settings

        specific_path = None

        # 0. 优先检测 PyInstaller 打包内置目录或同级目录
        if getattr(sys, "frozen", False):
            bundle_dir = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
            candidates = [
                bundle_dir / "fastembed_models",
                bundle_dir / "data" / "fastembed_models",
                Path(sys.executable).parent / "data" / "fastembed_models",
                Path(sys.executable).parent / "fastembed_models",
            ]
            for candidate in candidates:
                if candidate.exists() and (candidate / "model_optimized.onnx").exists():
                    specific_path = str(candidate)
                    break

        # 1. 优先使用仓库内预置或下载好的模型（100% 离线，毫秒级就绪）
        if not specific_path:
            repo_model_dir = Path(__file__).resolve().parent.parent.parent / "data" / "fastembed_models"
            data_model_dir = Path(settings.engine_data_dir) / "models" / "fastembed"

            if repo_model_dir.exists() and (repo_model_dir / "model_optimized.onnx").exists():
                specific_path = str(repo_model_dir)
            elif data_model_dir.exists() and (data_model_dir / "model_optimized.onnx").exists():
                specific_path = str(data_model_dir)

        try:
            if specific_path:
                self._model = TextEmbedding(model_name=self._model_name, specific_model_path=specific_path)
            else:
                # 仅在需要在线下载模型且用户未自定义 HF_ENDPOINT 时提供国内镜像回退
                if (
                    "HF_ENDPOINT" not in os.environ
                    and os.environ.get("FAIRYREPORT_HF_MIRROR", "1").strip().lower() not in ("0", "false", "no")
                ):
                    os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
                cache_dir = str(Path(settings.engine_data_dir) / "models")
                self._model = TextEmbedding(model_name=self._model_name, cache_dir=cache_dir)
        except Exception as exc:
            if self._allow_fallback and _is_ort_native_load_failure(exc):
                self._activate_fallback(exc)
                return
            raise

    def encode(self, texts: list[str]) -> list[list[float]]:
        self._ensure_model()
        fb = self._fallback_model
        if fb is not None:
            return fb.encode(texts)
        model = self._model
        if model is None:
            self._ensure_model()
            if self._fallback_model is not None:
                return self._fallback_model.encode(texts)
            model = self._model
        try:
            return [list(map(float, e)) for e in model.embed(texts)]
        except Exception as exc:
            if self._allow_fallback and _is_ort_native_load_failure(exc):
                with _EMBEDDER_LOCK:
                    self._model = None
                    if self._fallback_model is None:
                        self._activate_fallback(exc)
                    return self._fallback_model.encode(texts)
            raise


class DeterministicStubEmbedder:
    """确定性假嵌入器：基于文本 SHA-256 生成固定 384 维向量，不联网（测试用）。"""

    dim = 384
    embed_mode = "stub"
    is_degraded = False

    def encode(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for t in texts:
            h = hashlib.sha256(t.encode("utf-8")).digest()  # 32 bytes
            base = [(b - 128) / 128.0 for b in h]  # 32 values in [-1, 1]
            vec = (base * (self.dim // 32 + 1))[: self.dim]  # 扩展到 384 维
            out.append(vec)
        return out


# ── 默认嵌入器（懒加载，线程安全），可被测试替换 ──
import threading as _threading

_EMBEDDER_LOCK = _threading.RLock()
_embedder: Embedder | None = None


def get_embedder() -> Embedder:
    """获取当前嵌入器（默认 FastEmbed，测试可替换）。"""
    global _embedder
    if _embedder is None:
        with _EMBEDDER_LOCK:
            if _embedder is None:
                _embedder = FastEmbedEmbedder()
    return _embedder


def set_embedder(embedder: Embedder | None) -> None:
    """注入/重置嵌入器（测试用）。传 None 恢复懒加载默认。"""
    global _embedder
    with _EMBEDDER_LOCK:
        _embedder = embedder
