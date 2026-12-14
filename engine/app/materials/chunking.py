"""
建设工程前期咨询智能分析与报告编制系统 — 工程底稿文本与表格重叠分块处理器。

优先按 Markdown 标题边界分段，再按固定窗口与重叠步长切分并执行前进边界保护。
"""
import re

from ..config import settings

# ── 支持的扩展名 ──
SUPPORTED_EXTENSIONS = {
    ".docx": "word",
    ".xlsx": "excel",
    ".csv": "csv",
    ".md": "markdown",
    ".txt": "text",
    ".pdf": "pdf",
}

ALLOWED_EXTS = frozenset(SUPPORTED_EXTENSIONS.keys())


def _find_markdown_headings(text: str) -> list[int]:
    """查找不在围栏代码块（``` 或 ~~~）内的 Markdown 标题起始字符偏移。"""
    offsets: list[int] = []
    pos = 0
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in text.splitlines(keepends=True):
        stripped = line.lstrip(" ")
        leading_spaces = len(line) - len(stripped)
        if leading_spaces <= 3 and (stripped.startswith("```") or stripped.startswith("~~~")):
            ch = stripped[0]
            run = 0
            while run < len(stripped) and stripped[run] == ch:
                run += 1
            rest = stripped[run:].strip()
            if not in_fence:
                in_fence = True
                fence_char = ch
                fence_len = run
            elif ch == fence_char and run >= fence_len and not rest:
                in_fence = False
                fence_char = ""
                fence_len = 0
        elif not in_fence and re.match(r"^#{1,6}\s+", line):
            offsets.append(pos)
        pos += len(line)

    return offsets


def _is_md_table_row(line: str) -> bool:
    s = line.strip()
    return s.startswith("|") and s.count("|") >= 2


def _is_md_table_sep(line: str) -> bool:
    s = line.strip()
    if not _is_md_table_row(s):
        return False
    inner = s.strip("|").replace(" ", "").replace("\t", "")
    return bool(inner) and all(c in "-:|" for c in inner) and "-" in inner


def _active_table_header(prefix_text: str) -> str:
    """若 prefix_text 末尾位于 Markdown 表格内部，返回该表的表头+分隔两行，否则返回空串。"""
    lines = prefix_text.splitlines()
    if not lines or not _is_md_table_row(lines[-1]):
        return ""
    # 向上追溯连续表格行
    i = len(lines) - 1
    while i >= 0 and _is_md_table_row(lines[i]):
        i -= 1
    table_start = i + 1
    if table_start + 1 < len(lines) and _is_md_table_sep(lines[table_start + 1]):
        return lines[table_start] + "\n" + lines[table_start + 1] + "\n"
    return ""


def chunk_text(
    text: str,
    source_name: str,
    size: int = None,
    overlap: int = None,
    doc_id: int = None,
    source_id: str = None,
) -> list[dict]:
    """按重叠分块（优先尊重段落/标题边界，跳过代码块内 `#`，保留首标题前序文，跨块保留表头）。

    每个 chunk：text / source / source_id / doc_id。
    """
    if size is None:
        size = settings.chunk_size
    if overlap is None:
        overlap = settings.chunk_overlap
    if size <= 0:
        raise ValueError(f"chunk size must be > 0, got {size}")

    chunks: list[dict] = []
    text = text.strip()
    if not text:
        return chunks

    # 按围栏代码块外的 Markdown 标题边界分段（保留标题为块首，同时保留首个标题前的导语/元信息）
    heading_offsets = _find_markdown_headings(text)

    if heading_offsets and (len(heading_offsets) > 1 or heading_offsets[0] > 0):
        segments: list[str] = []
        if heading_offsets[0] > 0:
            preamble = text[: heading_offsets[0]].strip()
            if preamble:
                segments.append(preamble)
        for i, start in enumerate(heading_offsets):
            end = heading_offsets[i + 1] if i + 1 < len(heading_offsets) else len(text)
            seg = text[start:end].strip()
            if seg:
                segments.append(seg)

        for seg in segments:
            if len(seg) <= size:
                chunks.append(_mk_chunk(seg, source_name, doc_id, source_id))
            else:
                chunks.extend(_chunk_segment(seg, source_name, size, overlap, doc_id, source_id))
    else:
        chunks.extend(_chunk_segment(text, source_name, size, overlap, doc_id, source_id))

    return chunks


def _mk_chunk(text: str, source_name: str, doc_id: int | None, source_id: str | None) -> dict:
    ch = {"text": text, "source": source_name}
    if doc_id is not None:
        ch["doc_id"] = doc_id
    if source_id is not None:
        ch["source_id"] = source_id
    return ch


def _chunk_segment(
    text: str,
    source_name: str,
    size: int,
    overlap: int,
    doc_id: int = None,
    source_id: str = None,
) -> list[dict]:
    """按固定大小分块，尽量在句/行边界断开，并在表格跨块截断时续接表头。

    安全：overlap 被钳制在 <= size // 2，确保游标恒定大步前进不会触发 1 字符步长爆炸。
    """
    if size <= 0:
        raise ValueError(f"chunk size must be > 0, got {size}")
    if overlap < 0:
        overlap = 0
    max_overlap = size // 2
    if overlap > max_overlap:
        overlap = max_overlap

    chunks: list[dict] = []
    start = 0
    pending_table_header = ""
    while start < len(text):
        header_prefix = ""
        if pending_table_header:
            first_line = text[start:].split("\n", 1)[0]
            if _is_md_table_row(first_line) and not text[start:].startswith(pending_table_header):
                if len(pending_table_header) <= max(1, size // 2):
                    header_prefix = pending_table_header
        pending_table_header = ""

        avail = max(1, size - len(header_prefix))
        end = start + avail
        if end >= len(text):
            chunks.append(_mk_chunk(header_prefix + text[start:], source_name, doc_id, source_id))
            break

        chunk_body = text[start:end]
        last_nl = chunk_body.rfind("\n")
        if last_nl > avail * 0.5:
            end = start + last_nl + 1

        emitted = text[start:end]
        chunks.append(_mk_chunk(header_prefix + emitted, source_name, doc_id, source_id))

        # 若切分点恰好落在表格行间，记录当前表头以便下一块续接
        next_start = end - overlap
        min_advance = max(1, avail - overlap)
        if next_start <= start:
            next_start = start + min_advance

        # 当处于表格中段时，将续块起点对齐至整行边界，避免撕裂表格行并续接表头
        active_hdr = _active_table_header(text[:end])
        if active_hdr:
            nl_after = text.find("\n", next_start)
            if next_start > start and text[next_start - 1] != "\n" and nl_after != -1 and nl_after < end:
                next_start = nl_after + 1
            pending_table_header = active_hdr

        start = next_start

    return chunks
