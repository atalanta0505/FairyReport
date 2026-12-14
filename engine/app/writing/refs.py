"""
引用管理 — 项目底稿【源:...】+ 规程标准【标:...】+ 权威联网【网:...】标准化引用体系。

每章正文末尾内嵌 📎 参考资料段，格式：
  【源:filename】/【标:standard_name】/【网:title】
编号在导出时按首次出现顺序统一分配 [N]。
"""
from __future__ import annotations

import re

_REF_SECTION_MARKER = "\n\n---\n\n## 📎 本章参考资料"


_ANY_LABEL_RE = re.compile(r"【(源|标|网)[:：]([^】]+)】")
_ISOLATED_Z_RE = re.compile(r"\[Z(?:-[^\]]+)?\]")


def _canon_label(kind: str, body: str) -> str:
    return f"【{kind}:{body.strip()}】"


def strip_fabricated_labels(chapter_text: str, rag_context: str) -> str:
    """剥离 LLM 编造的来源标签：只保留 rag_context 中实际出现的标签，兼容半角/全角冒号并清理孤立 [Z]。"""
    if not chapter_text:
        return ""
    if not rag_context:
        cleaned = _ANY_LABEL_RE.sub("", chapter_text)
        return _ISOLATED_Z_RE.sub("", cleaned)

    valid_labels: set[str] = set()
    for m in _ANY_LABEL_RE.finditer(rag_context):
        valid_labels.add(_canon_label(m.group(1), m.group(2)))

    def _clean(m: re.Match) -> str:
        canon = _canon_label(m.group(1), m.group(2))
        return canon if canon in valid_labels else ""

    cleaned = _ANY_LABEL_RE.sub(_clean, chapter_text)
    return _ISOLATED_Z_RE.sub("", cleaned)


def _titles_match_safely(query_simp: str, cand_simp: str) -> bool:
    """精确或防劫持子串匹配（短标题 < 4 字必须完全相等，避免被泛词误抢 URL）。"""
    if not query_simp or not cand_simp:
        return False
    if query_simp == cand_simp:
        return True
    if min(len(query_simp), len(cand_simp)) < 4:
        return False
    return query_simp in cand_simp or cand_simp in query_simp


def _extract_url_for_label(label: str, rag_context: str = "", project_name: str = "") -> str:
    """从 rag_context 或项目 web_refs 中提取网页标签对应的真实完整 URL。"""
    title_match = re.match(r"【网[:：](.+?)】", label)
    if not title_match:
        return ""
    raw_query = title_match.group(1).strip()
    from .web_search import to_simplified_chinese, get_project_web_refs
    query_simp = to_simplified_chinese(raw_query)

    # 1. 优先从 rag_context 提取
    if rag_context:
        # 匹配标准 【网:标题】\n URL 结构（仅限同条紧邻行）
        items = re.findall(r"【网[:：](.+?)】[^\n]*\n?[ \t]*(https?://[^\s\)\>\]\"]+)", rag_context)
        for t, u in items:
            t_simp = to_simplified_chinese(t.strip())
            if _titles_match_safely(query_simp, t_simp):
                return u.strip()

        # 匹配 markdown link [标题](URL)
        links = re.findall(r"\[(.+?)\]\((https?://[^\s\)\>\]\"]+)\)", rag_context)
        for t, u in links:
            t_simp = to_simplified_chinese(t.strip())
            if _titles_match_safely(query_simp, t_simp):
                return u.strip()

        # 宽松单条正则匹配（严格限制最多跨 1 行，禁止 \s+ 跨段落误吸其他条目 URL）
        if len(raw_query) >= 4:
            escaped = re.escape(raw_query[:12]) if len(raw_query) > 12 else re.escape(raw_query)
            m = re.search(rf"{escaped}[^\n]*\n?[ \t]+(https?://[^\s\)\>\]\"]+)", rag_context)
            if m:
                return m.group(1).strip()

    # 2. 从项目持久化 web_refs 映射查找
    if project_name:
        web_map = get_project_web_refs(project_name)
        if raw_query in web_map:
            return web_map[raw_query]
        if query_simp in web_map:
            return web_map[query_simp]
        for t, u in web_map.items():
            t_simp = to_simplified_chinese(t)
            if _titles_match_safely(query_simp, t_simp):
                return u

    return ""


def extract_chapter_refs(body: str, rag_context: str = "", project_name: str = "") -> list:
    """提取正文中所有引用标签及其来源信息（兼容半角与全角冒号）。

    返回 [{"label", "name", "source", "type"}, ...]；同标签去重，按「项目资料 → 规程标准 → 网页链接 → [Z]」分组且组内按首次出现排序。
    """
    if not body:
        return []

    refs = []
    seen_labels = set()

    for m in re.finditer(r"【源[:：](.+?)】", body):
        name = m.group(1).strip()
        label = f"【源:{name}】"
        if name and label not in seen_labels:
            seen_labels.add(label)
            refs.append({
                "label": label,
                "name": name,
                "source": name,
                "type": "项目资料",
            })

    for m in re.finditer(r"【标[:：](.+?)】", body):
        name = m.group(1).strip()
        label = f"【标:{name}】"
        if name and label not in seen_labels:
            seen_labels.add(label)
            refs.append({
                "label": label,
                "name": name,
                "source": name,
                "type": "规程标准",
            })

    for m in re.finditer(r"【网[:：](.+?)】", body):
        name = m.group(1).strip()
        label = f"【网:{name}】"
        if name and label not in seen_labels:
            seen_labels.add(label)
            source = _extract_url_for_label(label, rag_context=rag_context, project_name=project_name) or name
            refs.append({
                "label": label,
                "name": name,
                "source": source,
                "type": "网页链接",
            })

    if "[Z]" in body and "[Z]" not in seen_labels:
        refs.append({
            "label": "[Z]",
            "name": "[Z]",
            "source": "通用领域行业标准与规程",
            "type": "规程标准",
        })

    return refs


def build_chapter_ref_section(refs: list) -> str:
    """根据引用列表生成「📎 本章参考资料」Markdown 段。按类型分组；无引用返回空串。"""
    if not refs:
        return ""

    project_items = [r for r in refs if r["type"] == "项目资料"]
    standard_items = [r for r in refs if r["type"] == "规程标准"]
    web_items = [r for r in refs if r["type"] == "网页链接"]
    ai_items = [r for r in refs if r["type"] == "AI自有知识"]

    lines = ["---", "", "## 📎 本章参考资料", ""]

    if project_items:
        lines.append("### 项目资料")
        for r in project_items:
            name = r["name"]
            source = r.get("source", "")
            if source and source != name:
                lines.append(f"- {name} — {source}")
            else:
                lines.append(f"- {name}")
        lines.append("")

    if standard_items:
        lines.append("### 规程标准")
        for r in standard_items:
            name = r["name"]
            source = r.get("source", "")
            if source and source != name:
                lines.append(f"- {name} — {source}")
            else:
                lines.append(f"- {name}")
        lines.append("")

    if web_items:
        lines.append("### 网页链接")
        for r in web_items:
            name = r["name"]
            source = r.get("source", "")
            if source and source.startswith("http"):
                lines.append(f"- [{name}]({source})")
            elif source and source != name:
                lines.append(f"- {name} — {source}")
            else:
                lines.append(f"- {name}")
        lines.append("")

    if ai_items:
        lines.append("### AI自有知识")
        lines.append("- [Z] — 通用领域知识补充")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _strip_ref_section(text: str) -> str:
    """剥离章末 📎 参考资料段，返回正文。"""
    idx = text.find(_REF_SECTION_MARKER)
    if idx != -1:
        return text[:idx]
    return text


def _parse_ref_section(text: str) -> list:
    """从章文本解析 📎 参考资料段。返回引用列表；无段返回空列表。"""
    idx = text.find(_REF_SECTION_MARKER)
    if idx == -1:
        return []

    section = text[idx + len(_REF_SECTION_MARKER):]
    refs = []
    current_type = None

    for line in section.split("\n"):
        line = line.strip()
        if not line:
            continue
        if line.startswith("### 项目资料"):
            current_type = "项目资料"
        elif line.startswith("### 规程标准"):
            current_type = "规程标准"
        elif line.startswith("### 网页链接"):
            current_type = "网页链接"
        elif line.startswith("### AI自有知识"):
            current_type = "AI自有知识"
        elif line.startswith("- ") and current_type:
            item = line[2:].strip()
            link_m = re.match(r'^\[(.*?)\]\((https?://.*?)\)$', item)
            if link_m:
                name = link_m.group(1).strip()
                source = link_m.group(2).strip()
            elif " — " in item:
                name, source = item.split(" — ", 1)
            else:
                name = item
                source = item

            if name.startswith("[Z]"):
                label = "[Z]"
            elif current_type == "项目资料":
                label = f"【源:{name}】"
            elif current_type == "规程标准":
                label = f"【标:{name}】"
            elif current_type == "网页链接":
                label = f"【网:{name}】"
            else:
                label = name

            refs.append({
                "label": label,
                "name": name,
                "source": source,
                "type": current_type,
            })

    return refs


def merge_global_refs(chapters: dict, project_name: str = "") -> list:
    """合并所有章引用列表，去重（同名+同类型保留首次出现章）。按章序扫描。"""
    seen = set()
    merged = []

    for ch_key in sorted(
        chapters.keys(),
        key=lambda k: int(k) if str(k).lstrip("-").isdigit() else 0,
    ):
        ch_text = chapters.get(ch_key, "")
        refs = _parse_ref_section(ch_text)
        if not refs:
            refs = extract_chapter_refs(ch_text, project_name=project_name)
        else:
            for r in refs:
                if r.get("type") == "网页链接" and (not r.get("source") or not str(r.get("source")).startswith("http")):
                    u = _extract_url_for_label(r.get("label", ""), project_name=project_name)
                    if u:
                        r["source"] = u

        for ref in refs:
            key = (ref["name"], ref["type"])
            if key not in seen:
                seen.add(key)
                merged.append(ref)

    return merged


def global_assign_ref_numbers(full_body: str) -> tuple:
    """对全文一次性编号：扫描所有【源:xxx】/【标:xxx】/【网:xxx】标签，按首次出现分配 [N]。

    两阶段占位替换避免编号冲突：
      阶段1：标签 → \\x00REF_N\\x00（空字节哨兵，正文不可能出现）
      阶段2：\\x00REF_N\\x00 → [N]
    返回 (numbered_body, numbering_dict)。
    """
    label_pat = re.compile(r"【(?:源|标|网)[:：].+?】")
    seen = []
    seen_set = set()

    for m in label_pat.finditer(full_body):
        raw_label = m.group(0)
        canon = re.sub(r"^(【(?:源|标|网))：", r"\1:", raw_label)
        if canon not in seen_set:
            seen_set.add(canon)
            seen.append(canon)

    numbering = {label: i + 1 for i, label in enumerate(seen)}

    def _to_sentinel(m: re.Match) -> str:
        canon = re.sub(r"^(【(?:源|标|网))：", r"\1:", m.group(0))
        num = numbering[canon]
        return f"\x00REF_{num}\x00"

    text = label_pat.sub(_to_sentinel, full_body)

    for num in range(1, len(seen) + 1):
        text = text.replace(f"\x00REF_{num}\x00", f"[{num}]")

    # 防御性清洗：消除编号替换后可能留存的重复句号与标点（如 [1]。。 / [1]、、 等）
    text = re.sub(r'(\[\d+\])\s*([。！？；!?,，、]){2,}', r'\1\2', text)
    text = re.sub(r'([。，、；])\1+', r'\1', text)

    return text, numbering
