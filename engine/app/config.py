"""
建设工程前期咨询智能分析与报告编制系统 — 全局运行配置（pydantic-settings）。

优先级：系统环境变量 > .env > 默认值。ENGINE_DATA_DIR 默认 %LOCALAPPDATA%/EngConsultSystem。
"""
import os
import re
import sys
import warnings
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_RESERVED_WIN_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})
_SAFE_PROJECT_RE = re.compile(r"^[^/\\:*?\"<>|\x00-\x1f\s]+$")
_SAFE_FILENAME_RE = re.compile(r"^[^/\\:*?\"<>|\x00-\x1f]+$")


def validate_project_name(name: str) -> str:
    """统一校验项目名，防止目录穿越、Windows 保留设备名、控制字符及点号别名。"""
    cleaned = (name or "").strip()
    if not cleaned or len(cleaned) > 120:
        raise ValueError("项目名长度须在 1~120 字符之间")
    if cleaned.endswith(".") or set(cleaned) == {"."}:
        raise ValueError("项目名不能全为点号或以点号结尾")
    if not _SAFE_PROJECT_RE.match(cleaned):
        raise ValueError("项目名含非法字符（路径分隔符、控制字符或特殊符号）")
    stem = cleaned.split(".")[0].upper()
    if stem in _RESERVED_WIN_NAMES:
        raise ValueError("项目名不能使用系统保留设备名")
    return cleaned


def reject_unc_or_device_path(raw: str) -> str:
    """拒绝 Windows UNC 共享路径与设备前缀路径，防 SMB/NTLMv2 凭证外泄。"""
    s = (raw or "").strip()
    if not s or "\x00" in s:
        raise ValueError("路径不能为空或含空字节")
    if s.startswith("\\\\") or s.startswith("//") or s.startswith("\\\\?\\") or s.startswith("\\\\.\\"):
        raise ValueError("禁止访问网络共享（UNC）或设备路径")
    return s


def sanitize_upload_filename(raw: str) -> str:
    """清洗上传文件名：剥离目录、拒绝冒号（NTFS ADS）、控制字符与 Windows 保留名。"""
    cleaned = os.path.basename((raw or "").strip())
    if not cleaned or len(cleaned) > 200:
        raise ValueError("文件名长度非法")
    if cleaned.endswith(".") or cleaned.endswith(" ") or set(cleaned) == {"."}:
        raise ValueError("文件名不能全为点号或以点号/空格结尾")
    if not _SAFE_FILENAME_RE.match(cleaned):
        raise ValueError("文件名包含非法字符（路径分隔符、冒号或控制字符）")
    stem = os.path.splitext(cleaned)[0].split(".")[0].upper()
    if stem in _RESERVED_WIN_NAMES:
        raise ValueError("文件名不能使用系统保留设备名")
    return cleaned


def _default_engine_data_dir() -> str:
    """解析引擎数据根目录：
    1. 环境变量 ENGINE_DATA_DIR 优先；
    2. 便携模式：冻结运行且可执行文件同级存在 .portable 标记时，自动使用 <exe同级>/data；
    3. 系统默认：%LOCALAPPDATA%/EngConsultSystem（非 Windows 回退至 ~/EngConsultSystem）。
    """
    env = os.environ.get("ENGINE_DATA_DIR")
    if env:
        return env
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / ".portable").exists():
            return str(exe_dir / "data")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return str(Path(local) / "EngConsultSystem")
    return str(Path.home() / "EngConsultSystem")


class Settings(BaseSettings):
    """引擎运行配置；所有项均可通过系统环境变量或 .env 文件覆盖。"""

    # ── 数据目录 ──
    engine_data_dir: str = Field(default_factory=_default_engine_data_dir)

    # ── 分块参数 ──
    chunk_size: int = 800
    chunk_overlap: int = 100

    # ── 服务绑定（仅本机）──
    host: str = "127.0.0.1"
    port: int = 8001

    # ── 可选 LLM 配置（供 MCP 独立草稿工具从环境变量或 .env 读取）──
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = ""
    deepseek_api_key: str = ""
    deepseek_base_url: str = ""
    deepseek_model: str = ""
    openai_api_key: str = ""
    tavily_api_key: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def database_url(self) -> str:
        """SQLite 数据库 URL（位于数据根目录下）。"""
        p = Path(self.engine_data_dir) / "engine.db"
        p.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{p.as_posix()}"

    @property
    def projects_dir(self) -> Path:
        """项目根目录：ENGINE_DATA_DIR/projects。"""
        return Path(self.engine_data_dir) / "projects"

    def project_dir(self, name: str) -> Path:
        safe_name = validate_project_name(name)
        base = self.projects_dir.resolve()
        target = (base / safe_name).resolve()
        if target == base or not target.is_relative_to(base) or target.parent != base:
            raise ValueError("项目路径越界")
        return self.projects_dir / safe_name

    def files_dir(self, name: str) -> Path:
        return self.project_dir(name) / "files"

    def vector_dir(self, name: str) -> Path:
        return self.project_dir(name) / "vector"


settings = Settings()
if not settings.engine_data_dir:
    settings.engine_data_dir = _default_engine_data_dir()

# 确保 chunk_size > 0 且 0 <= overlap < size，防止分段切片死循环
if settings.chunk_size <= 0:
    settings.chunk_size = 800
if settings.chunk_overlap < 0:
    settings.chunk_overlap = 0
if settings.chunk_overlap >= settings.chunk_size:
    warnings.warn(
        f"CHUNK_OVERLAP ({settings.chunk_overlap}) >= CHUNK_SIZE ({settings.chunk_size}),"
        f" clamping overlap to size//4"
    )
    settings.chunk_overlap = max(0, settings.chunk_size // 4)
