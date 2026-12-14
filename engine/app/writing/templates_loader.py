"""
模板加载 — 优先从已安装通用知识包目录读模板 JSON，未安装时自动回退至本地内置 generic_knowledge/templates/。

既无已安装通用包也无本地内置模板 → 抛 TemplatesNotInstalled，调用方映射 409。
模板缓存挂在当前版本标识上，版本变化自动失效。
"""
from __future__ import annotations

import json
import logging
import sys
import threading
from pathlib import Path

from ..generic.store import GenericStore
from .prompts import TEMPLATE_MAP

_logger = logging.getLogger(__name__)
_CACHE_LOCK = threading.RLock()


_REPO_ROOT = Path(__file__).resolve().parents[3]


class TemplatesNotInstalled(Exception):
    """通用知识包与内置模板均不可用，无法读取模板。"""


def _find_builtin_templates_dir() -> Path | None:
    """查找本地内置的 generic_knowledge/templates 目录（兼容源码开发、PyInstaller 冻结与便携包）。"""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).parent / "generic_knowledge" / "templates")
        if hasattr(sys, "_MEIPASS"):
            candidates.append(Path(sys._MEIPASS) / "generic_knowledge" / "templates")
    candidates.append(_REPO_ROOT / "generic_knowledge" / "templates")
    for d in candidates:
        if d.is_dir() and any(d.glob("*.json")):
            return d
    return None


def _templates_dir() -> Path:
    """返回可用的 templates 目录（优先已安装知识包，若包缺失 templates 则回退至本地内置目录）；均不存在则抛异常。"""
    state = GenericStore._read_state()
    if state and state.get("version"):
        vdir = GenericStore._version_dir(state["version"])
        tdir = vdir / "templates"
        if tdir.is_dir() and any(tdir.glob("*.json")):
            return tdir
        _logger.warning("已安装通用知识包 %s 缺少有效 templates 目录，自动回退至内置模板库", state["version"])

    builtin = _find_builtin_templates_dir()
    if builtin is not None:
        return builtin

    raise TemplatesNotInstalled("本地内置工程报告模板库未安装，请检查 templates 资源目录")


# ── 模板缓存（按版本隔离，版本变化失效）──
_cache: dict[str, dict | None] = {}
_cache_version: str | None = None


def _current_version() -> str | None:
    state = GenericStore._read_state()
    if state and state.get("version"):
        return state.get("version")
    if _find_builtin_templates_dir() is not None:
        return "builtin"
    return None


def _ensure_cache_fresh() -> None:
    """版本变化时清缓存（调用方需持有 _CACHE_LOCK）。"""
    v = _current_version()
    if v != _cache_version:
        _cache.clear()
        _cache_version_set(v)


def _cache_version_set(v: str | None) -> None:
    global _cache_version
    _cache_version = v


def load_template(report_type: str) -> dict | None:
    """加载指定报告类型的模板 JSON；未装或文件损坏返回 None 由调用方判定。

    注：未装时静默返回 None（与现版 _load_template 一致），由调用方决定是否报 409。
    """
    with _CACHE_LOCK:
        try:
            _ensure_cache_fresh()
        except Exception:
            return None

        if report_type in _cache:
            return _cache[report_type]

        filename = TEMPLATE_MAP.get(report_type)
        if not filename:
            _cache[report_type] = None
            return None

        try:
            tdir = _templates_dir()
        except TemplatesNotInstalled:
            _cache[report_type] = None
            return None

        tpath = tdir / filename
        if not tpath.exists():
            _cache[report_type] = None
            return None
        try:
            with open(tpath, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("template root must be a JSON object")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            _logger.warning("读取模板文件损坏或失败 %s: %s", tpath, exc)
            return None
        _cache[report_type] = data
        return data


def get_word_limit(report_type: str) -> int:
    tmpl = load_template(report_type)
    if tmpl and tmpl.get("total_words_max"):
        return tmpl["total_words_max"]
    return 0


def get_chapter_word_limit(report_type: str) -> int:
    tmpl = load_template(report_type)
    if tmpl and tmpl.get("per_chapter_max"):
        return tmpl["per_chapter_max"]
    return 0


def is_summary_chapter(report_type: str, chapter_seq: int) -> bool:
    tmpl = load_template(report_type)
    if not tmpl or "chapters" not in tmpl:
        return False
    for ch in tmpl["chapters"]:
        if ch.get("seq") == chapter_seq:
            return ch.get("is_summary", False)
    return False


def get_template_notes(report_type: str) -> str:
    tmpl = load_template(report_type)
    if not tmpl:
        return ""
    return tmpl.get("notes", "")


def get_template_outline_md(report_type: str) -> str:
    tmpl = load_template(report_type)
    if not tmpl:
        return ""
    return tmpl.get("outline_md", "")


def get_chapter_template_prompt(report_type: str) -> str:
    tmpl = load_template(report_type)
    if not tmpl or "chapters" not in tmpl:
        return ""
    chapters = tmpl["chapters"]
    lines = [f"**{report_type}必须严格遵循以下{len(chapters)}章结构：**\n"]
    for ch in chapters:
        title = ch["title"]
        desc = ch.get("description", "")
        if desc:
            lines.append(f"{title}（{desc}）")
        else:
            lines.append(f"{title}")
    lines.append("\n章标题可微调以适应具体项目，但章数和顺序须与以上模板一致。")
    return "\n".join(lines)


def get_chapter_word_budget(report_type: str, chapter_seq: int) -> int:
    tmpl = load_template(report_type)
    if tmpl and "chapters" in tmpl:
        for ch in tmpl["chapters"]:
            if ch.get("seq") == chapter_seq:
                return ch.get("word_budget", 0)
    return 0


def get_writing_order(report_type: str, total_chapters: int = 0) -> list[int]:
    """返回推荐章节写作顺序。优先取模板显式配置，其次按 is_summary 拓扑推导。"""
    tmpl = load_template(report_type)
    if tmpl and tmpl.get("writing_order"):
        return list(tmpl["writing_order"])

    if tmpl and "chapters" in tmpl and tmpl["chapters"]:
        chs = tmpl["chapters"]
        max_s = max(c.get("seq", 0) for c in chs)

        # 1. 提取首部综述章（如 seq == 1 且 is_summary）
        first_summary = [c["seq"] for c in chs if c.get("seq") == 1 and c.get("is_summary", False)]
        non_first = [c["seq"] for c in chs if c.get("seq") == 1 and not c.get("is_summary", False)]

        # 2. 提取尾部综述章（如 seq == max_s 且 is_summary）
        last_summary = [c["seq"] for c in chs if c.get("seq") == max_s and c.get("is_summary", False)]
        non_last = [c["seq"] for c in chs if c.get("seq") == max_s and not c.get("is_summary", False)]

        # 3. 中间主体章节（2 <= seq < max_s）
        body = [c["seq"] for c in chs if 1 < c.get("seq", 0) < max_s]

        # 保序去重，防止单章模板（max_s == 1）重复返回 [1, 1]
        seen_seq: set[int] = set()
        order: list[int] = []
        for s in non_first + body + non_last + first_summary + last_summary:
            if s not in seen_seq:
                seen_seq.add(s)
                order.append(s)
        if order:
            return order

    if total_chapters > 0:
        return list(range(1, total_chapters + 1))
    return []


def get_writing_order_reason(report_type: str) -> str:
    """返回推荐写作顺序的逻辑说明。"""
    tmpl = load_template(report_type)
    if tmpl and tmpl.get("writing_order_reason"):
        return tmpl["writing_order_reason"]
    order = get_writing_order(report_type)
    if order and len(order) > 1 and order[0] != 1:
        return (
            "先完成背景、需求、选址、工程方案及投资等主体论证章节，"
            "再汇总提炼第一章概述与综合结论，确保全书数据逻辑自洽与高效推演。"
        )
    return "按照报告标准章节结构依次推进编写，确保各章节逻辑严密衔接。"


def require_installed() -> None:
    """显式要求模板可用（已安装知识包或存在本地内置 templates）；不可用则抛 TemplatesNotInstalled。"""
    _templates_dir()
