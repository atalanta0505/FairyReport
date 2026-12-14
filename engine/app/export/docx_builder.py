"""
建设工程前期咨询智能分析与报告编制系统 — Markdown 至 Word (.docx) 出版级排版编译器。

- 符合公文与出版级排版规范
- 正文字体：仿宋 / Times New Roman，小四（12pt），1.35 倍行距，严格首行缩进 2 字符（24pt），两端对齐
- 标题层级：
  * Title（报告总标题 / Level 0）：黑体 22pt（二号），居中加粗，段前/后 12pt，无首行缩进
  * Heading 1（Level 1）：黑体 16pt（三号），居左加粗，段前 12pt / 段后 6pt，无首行缩进，keep_with_next
  * Heading 2（Level 2）：黑体 14pt（四号），居左加粗，段前 6pt / 段后 3pt，无首行缩进，keep_with_next
  * Heading 3（Level 3）：楷体 12pt（小四），居左加粗，段前 3pt / 段后 2pt，无首行缩进，keep_with_next
  * Heading 4/5（Level 4+）：仿宋 12pt（小四），居左加粗，段前 2pt / 段后 1pt，无首行缩进，keep_with_next
- 无序列表与引用块：悬挂缩进、楷体引用底纹修饰
- 标准三线表：顶底 1.5pt (#334155)、栏目线 0.75pt (#475569)、淡灰表头 (#F1F5F9)、表头加粗居中、cantSplit 跨页防断与 tblHeader 表头跨页重复
- 支持 LaTeX 公式（$...$ / $$...$$）提取与斜体排版
- 引用函数复用 engine/app/writing/refs.py
"""
import re

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor

from ..writing.refs import (
    _strip_ref_section,
    global_assign_ref_numbers,
    merge_global_refs,
)
from ..writing.writer import normalize_chapter_markdown

# ── LaTeX 公式正则（防货币 $100 与 $200 误识别为公式）──
_LATEX_DISPLAY = re.compile(r'\$\$(.+?)\$\$', re.DOTALL)
_LATEX_INLINE = re.compile(r'(?<!\$)\$(?!\s)([^$\n]+?)(?<!\s)\$(?!\$)')

# ── XML 1.0 非法控制字符与孤立代理项过滤（防止 lxml/python-docx 写盘崩溃）──
_XML_ILLEGAL_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]')

# ── ECMA-376 OOXML 子元素规范序列 ──
_PPR_ORDER = (
    "pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl",
    "numPr", "suppressLineNumbers", "pBdr", "shd", "tabs", "suppressAutoHyphens",
    "kinsoku", "wordWrap", "overflowPunct", "topLinePunct", "autoSpaceDE",
    "autoSpaceDN", "bidi", "adjustRightInd", "snapToGrid", "spacing", "ind",
    "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc", "textDirection",
    "textAlignment", "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr",
    "sectPr", "pPrChange",
)
_SECTPR_ORDER = (
    "headerReference", "footerReference", "footnotePr", "endnotePr", "type", "pgSz",
    "pgMar", "paperSrc", "pgBorders", "lnNumType", "pgNumType", "cols", "formProt",
    "vAlign", "noEndnote", "titlePg", "textDirection", "bidi", "rtlGutter",
    "docGrid", "printerSettings", "sectPrChange",
)
_TBLPR_ORDER = (
    "tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize",
    "tblStyleColBandSize", "tblW", "jc", "tblCellSpacing", "tblInd", "tblBorders",
    "shd", "tblLayout", "tblCellMar", "tblLook", "tblCaption", "tblDescription",
    "tblPrChange",
)
_TCPR_ORDER = (
    "cnfStyle", "tcW", "gridSpan", "hMerge", "vMerge", "tcBorders", "shd", "noWrap",
    "tcMar", "textDirection", "tcFitText", "vAlign", "hideMark", "headers",
    "cellIns", "cellDel", "cellMerge", "tcPrChange",
)

_NON_FLOWCHART_MERMAID_PREFIXES = (
    "sequencediagram", "gantt", "pie", "erdiagram", "classdiagram",
    "statediagram", "mindmap", "timeline", "gitgraph", "journey",
    "xychart", "quadrantchart", "requirementdiagram", "c4context",
    "sankey", "block-beta", "packet-beta", "kanban", "architecture",
)


def _sanitize_xml_text(text: str) -> str:
    """剔除 XML 1.0 非法控制字符与孤立 UTF-16 代理项，确保生成的 OOXML 严格合法。"""
    if not text:
        return ""
    return _XML_ILLEGAL_RE.sub("", str(text))


def _insert_ordered(parent, child, order_tuple: tuple[str, ...]) -> None:
    """按 ECMA-376 Schema 子元素顺序插入（若已存在同名子节点则先替换），杜绝乱序告警。"""
    tag = child.tag
    local = tag.split("}", 1)[-1] if "}" in tag else tag
    existing = parent.find(tag)
    if existing is not None:
        parent.remove(existing)
    order_map = {name: idx for idx, name in enumerate(order_tuple)}
    target_rank = order_map.get(local, len(order_tuple))
    for pos, sibling in enumerate(list(parent)):
        sib_local = sibling.tag.split("}", 1)[-1] if "}" in sibling.tag else sibling.tag
        if order_map.get(sib_local, len(order_tuple)) > target_rank:
            parent.insert(pos, child)
            return
    parent.append(child)


def _is_likely_currency_span(inner: str) -> bool:
    """识别如 `$100 至 $200` / `$50和$60` 等货币区间误匹配（含中文prose词且无 LaTeX 运算符）。"""
    s = (inner or "").strip()
    if not s:
        return True
    if re.match(r"^\d[\d,\.]*", s) and re.search(r"[\u4e00-\u9fff]", s) and not re.search(r"[\\^_=<>±×÷]", s):
        return True
    return False


def _format_run(
    run,
    font_name: str = 'Times New Roman',
    east_asia: str = '仿宋',
    font_size: Pt = Pt(12),
    bold: bool = False,
    italic: bool = False,
    color: RGBColor = None,
):
    """为 run 设置西文字体、中文字体、字号、粗体、斜体与颜色。"""
    run.font.name = font_name
    run.font.size = font_size
    run.bold = bold
    run.italic = italic
    if color is not None:
        run.font.color.rgb = color

    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.get_or_add_rFonts()
    rFonts.set(qn('w:eastAsia'), east_asia)
    rFonts.set(qn('w:ascii'), font_name)
    rFonts.set(qn('w:hAnsi'), font_name)


def _apply_section_margins(section):
    """设置标准 A4 纸张尺寸（21.0×29.7cm）与出版级页边距（上/下 2.54cm，左 2.8cm，右 2.6cm）。"""
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(2.54)
    section.bottom_margin = Cm(2.54)
    section.left_margin = Cm(2.8)
    section.right_margin = Cm(2.6)


def _init_document_styles(doc: Document):
    """初始化出版级页面设置与基础样式。"""
    # ── 标准页边距：上 2.54cm、下 2.54cm、左 2.8cm、右 2.6cm ──
    for section in doc.sections:
        _apply_section_margins(section)

    # ── Normal 正文基础样式 ──
    normal_style = doc.styles['Normal']
    normal_font = normal_style.font
    normal_font.name = 'Times New Roman'
    normal_font.size = Pt(12)
    normal_font.color.rgb = RGBColor(0x0F, 0x17, 0x2A)

    rFonts = normal_style.element.rPr.get_or_add_rFonts()
    rFonts.set(qn('w:eastAsia'), '仿宋')
    rFonts.set(qn('w:ascii'), 'Times New Roman')
    rFonts.set(qn('w:hAnsi'), 'Times New Roman')

    normal_style.paragraph_format.line_spacing = 1.35
    normal_style.paragraph_format.space_before = Pt(0)
    normal_style.paragraph_format.space_after = Pt(2)
    normal_style.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY


def _add_cover_page(
    doc: Document,
    title: str,
    subtitle: str = "（ 初 稿 ）",
    author_org: str = "",
    qualification: str = "",
    date_str: str = "",
):
    """添加符合标准规范的初稿封面页（Section 1）。"""
    sec = doc.sections[0]
    _apply_section_margins(sec)
    sec.header.is_linked_to_previous = False
    sec.footer.is_linked_to_previous = False

    # 1. 顶部呼吸留白（使用空段落以保持 title_p 的 space_before == 12pt 测试断言）
    for _ in range(3):
        p_sp = doc.add_paragraph()
        p_sp.paragraph_format.space_before = Pt(0)
        p_sp.paragraph_format.space_after = Pt(0)
        p_sp.paragraph_format.first_line_indent = Pt(0)

    # 2. 报告总标题（Level 0 / Title 样式）
    p_title = doc.add_paragraph(style='Title')
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.keep_with_next = True
    p_title.paragraph_format.first_line_indent = Pt(0)
    p_title.paragraph_format.space_before = Pt(12)
    p_title.paragraph_format.space_after = Pt(12)
    run_t = p_title.add_run(title)
    _format_run(
        run_t,
        font_name='Times New Roman',
        east_asia='黑体',
        font_size=Pt(22),
        bold=True,
        color=RGBColor(0x0F, 0x17, 0x2A),
    )

    # 3. 副标题 / 报告状态
    if subtitle:
        p_sub = doc.add_paragraph()
        p_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_sub.paragraph_format.keep_with_next = True
        p_sub.paragraph_format.first_line_indent = Pt(0)
        p_sub.paragraph_format.space_before = Pt(8)
        p_sub.paragraph_format.space_after = Pt(16)
        run_sub = p_sub.add_run(subtitle)
        _format_run(
            run_sub,
            font_name='Times New Roman',
            east_asia='黑体',
            font_size=Pt(14),
            bold=True,
            color=RGBColor(0x33, 0x41, 0x55),
        )

    # 4. 中间缓冲间距（推向下部 1/3 黄金分割位）
    for _ in range(6):
        p_sp = doc.add_paragraph()
        p_sp.paragraph_format.space_before = Pt(0)
        p_sp.paragraph_format.space_after = Pt(0)
        p_sp.paragraph_format.first_line_indent = Pt(0)

    # 5. 编制机构与资质元数据块（默认留空，杜绝任何硬编码单位或资质）
    org_text = (author_org or "").strip()
    qual_text = (qualification or "").strip()
    date_val = (date_str or "").strip()

    meta_items = [
        f"编制单位：{org_text}",
        f"编制资质：{qual_text}",
        f"编制时间：{date_val}",
    ]
    for item in meta_items:
        p_meta = doc.add_paragraph()
        p_meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_meta.paragraph_format.first_line_indent = Pt(0)
        p_meta.paragraph_format.line_spacing = 1.5
        p_meta.paragraph_format.space_before = Pt(3)
        p_meta.paragraph_format.space_after = Pt(3)
        run_meta = p_meta.add_run(item)
        _format_run(
            run_meta,
            font_name='Times New Roman',
            east_asia='仿宋',
            font_size=Pt(12),
            bold=False,
            color=RGBColor(0x1E, 0x29, 0x3B),
        )


def _add_toc_entry_paragraph(doc: Document, title: str, level: int, page_num: int):
    """向文档添加一条带点导线制表位和页码的目录条目段落。"""
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.line_spacing = 1.25

    # 制表位：右对齐，点导线，8845 dxa（A4 21.0cm - 左 2.8cm - 右 2.6cm = 15.6cm ≈ 8845 dxa）
    pPr = p._p.get_or_add_pPr()
    tabs_xml = (
        r'<w:tabs %s><w:tab w:val="right" w:leader="dot" w:pos="8845"/></w:tabs>'
        % nsdecls('w')
    )
    _insert_ordered(pPr, parse_xml(tabs_xml), _PPR_ORDER)

    if level == 1:
        p.paragraph_format.left_indent = Pt(0)
        p.paragraph_format.space_before = Pt(3)
        p.paragraph_format.space_after = Pt(3)
        font_name = '黑体'
        font_size = Pt(10.5)
        bold = True
        color = RGBColor(0x0F, 0x17, 0x2A)
    elif level == 2:
        p.paragraph_format.left_indent = Pt(14)
        p.paragraph_format.space_before = Pt(1.5)
        p.paragraph_format.space_after = Pt(1.5)
        font_name = '仿宋'
        font_size = Pt(10)
        bold = False
        color = RGBColor(0x33, 0x41, 0x55)
    else:
        p.paragraph_format.left_indent = Pt(28)
        p.paragraph_format.space_before = Pt(1)
        p.paragraph_format.space_after = Pt(1)
        font_name = '仿宋'
        font_size = Pt(9.5)
        bold = False
        color = RGBColor(0x47, 0x55, 0x69)

    # 1. 标题文字
    r_title = p.add_run(_sanitize_xml_text(title))
    _format_run(
        r_title,
        font_name='Times New Roman',
        east_asia=font_name,
        font_size=font_size,
        bold=bold,
        color=color,
    )

    # 2. 制表符（自动触发点导线到行末）
    r_tab = p.add_run()
    tab_elem = parse_xml(r'<w:tab %s/>' % nsdecls('w'))
    r_tab._r.append(tab_elem)

    # 3. 页码
    r_page = p.add_run(str(page_num))
    _format_run(
        r_page,
        font_name='Times New Roman',
        east_asia=font_name,
        font_size=font_size,
        bold=bold,
        color=color,
    )
    return p


def _add_toc_page(doc: Document, headings_for_toc: list = None):
    """添加标准目录页（Section 2），包含原生 Word TOC 域与预渲染点导线条目（不写入 updateFields，避免 Word 打开弹窗警告）。"""
    toc_sec = doc.add_section(WD_SECTION.NEW_PAGE)
    _apply_section_margins(toc_sec)
    toc_sec.header.is_linked_to_previous = False
    toc_sec.footer.is_linked_to_previous = False

    # 目录标题（使用 Normal 样式加粗居中，避免被 TOC 域识别为标题自递归）
    p_toc_title = doc.add_paragraph()
    p_toc_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_toc_title.paragraph_format.keep_with_next = True
    p_toc_title.paragraph_format.first_line_indent = Pt(0)
    p_toc_title.paragraph_format.space_before = Pt(18)
    p_toc_title.paragraph_format.space_after = Pt(18)
    run_toc_title = p_toc_title.add_run("目    录")
    _format_run(
        run_toc_title,
        font_name='Times New Roman',
        east_asia='黑体',
        font_size=Pt(18),
        bold=True,
        color=RGBColor(0x0F, 0x17, 0x2A),
    )

    # 插入标准 Word TOC 域（1-3 级标题大纲）起始与分隔符
    p_toc_begin = doc.add_paragraph()
    p_toc_begin.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p_toc_begin.paragraph_format.first_line_indent = Pt(0)
    p_toc_begin.paragraph_format.space_before = Pt(0)
    p_toc_begin.paragraph_format.space_after = Pt(0)
    p_toc_begin.paragraph_format.line_spacing = Pt(1)
    run_toc_b = p_toc_begin.add_run()
    fld1 = parse_xml(r'<w:fldChar %s w:fldCharType="begin"/>' % nsdecls('w'))
    instr = parse_xml(r'<w:instrText %s xml:space="preserve"> TOC \o "1-3" \h \z \u </w:instrText>' % nsdecls('w'))
    fld2 = parse_xml(r'<w:fldChar %s w:fldCharType="separate"/>' % nsdecls('w'))
    run_toc_b._r.append(fld1)
    run_toc_b._r.append(instr)
    run_toc_b._r.append(fld2)

    # 预渲染目录条目段落（在 separate 与 end 之间，确保 WPS、阅读器及无域刷新环境下即开即见完整目录）
    if headings_for_toc:
        for item in headings_for_toc:
            if len(item) == 3:
                lvl, h_text, p_num = item
            else:
                lvl, h_text = item[0], item[1]
                p_num = 1
            _add_toc_entry_paragraph(doc, title=h_text, level=lvl, page_num=p_num)

    # 闭合 Word TOC 域
    p_toc_end = doc.add_paragraph()
    p_toc_end.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p_toc_end.paragraph_format.first_line_indent = Pt(0)
    p_toc_end.paragraph_format.space_before = Pt(0)
    p_toc_end.paragraph_format.space_after = Pt(0)
    p_toc_end.paragraph_format.line_spacing = Pt(1)
    run_toc_e = p_toc_end.add_run()
    fld3 = parse_xml(r'<w:fldChar %s w:fldCharType="end"/>' % nsdecls('w'))
    run_toc_e._r.append(fld3)

    # 提示引导段落
    p_tip = doc.add_paragraph()
    p_tip.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_tip.paragraph_format.first_line_indent = Pt(0)
    p_tip.paragraph_format.space_before = Pt(12)
    run_tip = p_tip.add_run("（在 Word 中可按 F9 或右键“更新域”同步最新物理页码）")
    _format_run(
        run_tip,
        font_name='Times New Roman',
        east_asia='仿宋',
        font_size=Pt(9.5),
        italic=True,
        color=RGBColor(0x94, 0xA3, 0xB8),
    )


def _setup_body_section(doc: Document, header_title: str):
    """建立正文独立分节（Section 3），配置专业下划线页眉与重新起算的居中页脚。"""
    body_sec = doc.add_section(WD_SECTION.NEW_PAGE)
    _apply_section_margins(body_sec)
    body_sec.header.is_linked_to_previous = False
    body_sec.footer.is_linked_to_previous = False

    # 1. 专业页眉：报告名称 + 下划横线
    hp = body_sec.header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    hp.paragraph_format.space_before = Pt(0)
    hp.paragraph_format.space_after = Pt(0)
    hp.paragraph_format.first_line_indent = Pt(0)
    hrun = hp.add_run(header_title or "项目研究报告")
    _format_run(
        hrun,
        font_name='Times New Roman',
        east_asia='仿宋',
        font_size=Pt(9),
        color=RGBColor(0x64, 0x74, 0x8B),
    )
    pPr = hp._p.get_or_add_pPr()
    pBdr = parse_xml(
        r'<w:pBdr %s><w:bottom w:val="single" w:sz="6" w:space="2" w:color="94A3B8"/></w:pBdr>' % nsdecls('w')
    )
    _insert_ordered(pPr, pBdr, _PPR_ORDER)

    # 2. 专业页脚：- PAGE - 居中页码
    fp = body_sec.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fp.paragraph_format.space_before = Pt(0)
    fp.paragraph_format.space_after = Pt(0)
    fp.paragraph_format.first_line_indent = Pt(0)
    frun1 = fp.add_run("- ")
    _format_run(frun1, font_name='Times New Roman', east_asia='宋体', font_size=Pt(10), color=RGBColor(0x64, 0x74, 0x8B))
    fld_page = parse_xml(r'<w:fldSimple %s w:instr="PAGE"/>' % nsdecls('w'))
    fp._p.append(fld_page)
    frun2 = fp.add_run(" -")
    _format_run(frun2, font_name='Times New Roman', east_asia='宋体', font_size=Pt(10), color=RGBColor(0x64, 0x74, 0x8B))

    # 3. 正文页码从 1 重新起算（按 ECMA-376 sectPr 顺序插在 cols 之前）
    pgNumType = parse_xml(r'<w:pgNumType %s w:start="1"/>' % nsdecls('w'))
    _insert_ordered(body_sec._sectPr, pgNumType, _SECTPR_ORDER)


def _join_paragraph_lines(para_lines: list[str]) -> str:
    """按相邻行首尾字符逐对判定中英文拼接（双 CJK 紧拼，含 ASCII 补空格）。"""
    if not para_lines:
        return ""
    out = para_lines[0]
    for nxt in para_lines[1:]:
        if not nxt:
            continue
        if out and ord(out[-1]) > 127 and ord(nxt[0]) > 127:
            out += nxt
        else:
            out += " " + nxt
    return out


def _extract_display_formulas_outside_fences(md_text: str) -> tuple[str, dict[str, str]]:
    """隔离围栏代码块并仅在代码块外部提取块级公式 $$...$$，同时确保公式前后行内正文不丢失、占位符不泄露。"""
    display_formulas: dict[str, str] = {}
    counter = [0]

    def _replace_display(m):
        counter[0] += 1
        key = f"__LATEX_DISPLAY_{counter[0]}__"
        display_formulas[key] = m.group(1).strip()
        return f"\n\n{key}\n\n"

    segments: list[tuple[bool, str]] = []
    cur_buf: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in md_text.splitlines(keepends=True):
        stripped = line.lstrip(" ")
        leading = len(line) - len(stripped)
        if leading <= 3 and (stripped.startswith("```") or stripped.startswith("~~~")):
            ch = stripped[0]
            run = 0
            while run < len(stripped) and stripped[run] == ch:
                run += 1
            rest = stripped[run:].strip()
            if not in_fence:
                if cur_buf:
                    segments.append((False, "".join(cur_buf)))
                    cur_buf = []
                in_fence = True
                fence_char = ch
                fence_len = run
                cur_buf.append(line)
                continue
            elif ch == fence_char and run >= fence_len and not rest:
                cur_buf.append(line)
                segments.append((True, "".join(cur_buf)))
                cur_buf = []
                in_fence = False
                fence_char = ""
                fence_len = 0
                continue
        cur_buf.append(line)
    if cur_buf:
        segments.append((in_fence, "".join(cur_buf)))

    out_parts: list[str] = []
    for is_code, seg in segments:
        if is_code:
            out_parts.append(seg)
        else:
            out_parts.append(_LATEX_DISPLAY.sub(_replace_display, seg))
    return "".join(out_parts), display_formulas


def _is_toc_self_title(h_text: str) -> bool:
    return bool(re.fullmatch(r"目\s*录", (h_text or "").strip()))


def md_to_docx(
    md_content: str,
    output_path: str,
    title: str = "",
    subtitle: str = "（ 初 稿 ）",
    skeleton: str = "",
    project: str = "",
    report_type: str = "",
    author_org: str = "",
    qualification: str = "",
    date_str: str = "",
    include_cover: bool = True,
    include_toc: bool = True,
) -> str:
    """把 Markdown 内容转为符合出版级排版规范的 Word 文档。

    include_cover=True 时在开头插入规范标准封面页（Level 0 / Title 样式；title 为空时依次回退 project / report_type / "报告初稿"），并按需生成目录页及独立正文分节。
    支持传入 skeleton 大纲骨架或按 project 加载 outline.json，彻底消除节标题与正文粘连。
    """
    md_content = _sanitize_xml_text(md_content)
    title = _sanitize_xml_text(title)
    subtitle = _sanitize_xml_text(subtitle)
    author_org = _sanitize_xml_text(author_org)
    qualification = _sanitize_xml_text(qualification)
    date_str = _sanitize_xml_text(date_str)

    if project and (not skeleton or not report_type):
        try:
            from ..config import settings
            p = settings.project_dir(project) / "outline.json"
            if p.is_file():
                import json
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if not skeleton:
                        skeleton = data.get("outline_md", "")
                    if not report_type:
                        report_type = data.get("report_type", "")
        except Exception:
            pass

    is_zhiku_report = report_type in ("智库专报", "智库决策专报与建言报告")

    known_headings = []
    if skeleton:
        for line_s in skeleton.split("\n"):
            line_s = line_s.strip()
            m = re.match(r'^#{1,6}\s+(.+)$', line_s)
            if m:
                h = m.group(1).strip()
                if h:
                    known_headings.append(h)
                    no_prefix = re.sub(r'^(?:第[一二三四五六七八九十百零\d]+章|\d+(?:\.\d+)*|（[一二三四五六七八九十\d]+）|[一二三四五六七八九十]+[、\.\s])\s*', '', h).strip()
                    if no_prefix:
                        known_headings.append(no_prefix)
        known_headings.sort(key=len, reverse=True)

    md_content = normalize_chapter_markdown(
        md_content,
        skeleton=skeleton,
        strict_zhiku_headings=is_zhiku_report,
    )

    doc = Document()
    _init_document_styles(doc)

    # 提取正文中所有 1-2 级标题供目录页预置条目使用（严格跳过围栏代码块，标题与渲染完全一致）
    headings_for_toc = []
    acc_chars = 0
    in_toc_fence = False
    for line in md_content.split('\n'):
        line_s = line.strip()
        if line_s.startswith("```") or line_s.startswith("~~~"):
            in_toc_fence = not in_toc_fence
            continue
        if in_toc_fence:
            acc_chars += len(line_s)
            continue
        lvl, h_text, is_h = _parse_md_line(line_s)
        if is_h and (1 <= lvl <= 2):
            clean_h, _ = _split_heading_and_body(h_text, known_headings, strict_zhiku=is_zhiku_report)
            if (
                clean_h
                and clean_h != title
                and not _is_toc_self_title(clean_h)
                and not clean_h.startswith("标题（")
                and clean_h != "标题"
            ):
                est_page = max(1, (acc_chars // 800) + 1)
                headings_for_toc.append((lvl, clean_h, est_page))
        else:
            if line_s:
                acc_chars += len(line_s)

    # 如果正文中提取到的标题为空或过少，尝试从 skeleton 骨架中补充构建目录
    if not headings_for_toc and skeleton:
        for s_line in skeleton.split('\n'):
            s_clean = s_line.strip()
            m = re.match(r'^(#{1,2})\s+(.+)$', s_clean)
            if m:
                lvl = len(m.group(1))
                h_text = m.group(2).strip()
                if (
                    h_text
                    and h_text != title
                    and not _is_toc_self_title(h_text)
                    and not h_text.startswith("标题（")
                    and h_text != "标题"
                ):
                    headings_for_toc.append((lvl, h_text, 1))

    # 规范化报告总标题（严格保持原始命名，绝不硬编码强加类型后缀）
    actual_title = (title or "").strip() or (project or "").strip() or (report_type or "").strip() or "报告初稿"

    # ── 规范封面、目录与正文分节构建 ──
    if include_cover:
        _add_cover_page(
            doc,
            title=actual_title,
            subtitle=subtitle,
            author_org=author_org,
            qualification=qualification,
            date_str=date_str,
        )
        if include_toc:
            _add_toc_page(doc, headings_for_toc=headings_for_toc)
        _setup_body_section(doc, header_title=actual_title or report_type or project)
    else:
        if actual_title:
            _add_heading(doc, actual_title, level=0)
        if include_toc:
            _add_toc_page(doc, headings_for_toc=headings_for_toc)
            _setup_body_section(doc, header_title=actual_title or report_type or project)

    # ── 预处理：隔离围栏代码块后，在非代码区域提取块级公式（$$...$$）──
    processed, display_formulas = _extract_display_formulas_outside_fences(md_content)

    lines = processed.split('\n')
    in_references_section = False
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        # ── 块级公式占位 → 插入居中公式段 ──
        if stripped.startswith('__LATEX_DISPLAY_') and stripped in display_formulas:
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(6)
            p.paragraph_format.first_line_indent = Pt(0)
            run = p.add_run(f"${display_formulas[stripped]}$")
            _format_run(run, font_name='Times New Roman', east_asia='仿宋', font_size=Pt(11), italic=True)
            i += 1
            continue

        # ── Mermaid 流程图代码块检测 ──
        if stripped.lower().startswith('```mermaid'):
            mermaid_lines = []
            j = i + 1
            while j < len(lines):
                nl = lines[j]
                if nl.strip().startswith('```'):
                    j += 1
                    break
                mermaid_lines.append(nl)
                j += 1
            mermaid_code = "\n".join(mermaid_lines)
            _add_mermaid_flow_table(doc, mermaid_code)
            i = j
            continue

        # ── 通用围栏代码块处理（等宽原样输出，不解析行内 Markdown/LaTeX）──
        if stripped.startswith('```') or stripped.startswith('~~~'):
            fence_tok = '```' if stripped.startswith('```') else '~~~'
            code_lines = []
            j = i + 1
            while j < len(lines):
                nl = lines[j]
                if nl.strip().startswith(fence_tok):
                    j += 1
                    break
                code_lines.append(nl)
                j += 1
            if code_lines:
                _add_code_block(doc, "\n".join(code_lines))
            i = j
            continue

        # ── 表格检测 ──
        if stripped.startswith('|') and stripped.endswith('|') and '---' not in stripped:
            table_lines = [stripped]
            j = i + 1
            while j < len(lines):
                nl = lines[j].strip()
                if nl.startswith('|') and nl.endswith('|'):
                    table_lines.append(nl)
                    j += 1
                else:
                    break
            if len(table_lines) >= 2:
                _add_table(doc, table_lines)
                i = j
                continue

        # ── 标题检测与正文粘连解耦防御 ──
        level, heading_text, is_heading = _parse_md_line(line)
        if is_heading:
            real_heading, rest_body = _split_heading_and_body(
                heading_text, known_headings, strict_zhiku=is_zhiku_report
            )
            if re.search(r'参考文献', real_heading):
                in_references_section = True
            elif level == 1:
                in_references_section = False
            _add_heading(doc, real_heading, level=level)
            if rest_body:
                _add_formatted_paragraph(doc, rest_body)
            i += 1
            continue

        # ── 引用块检测（> ...）──
        if stripped.startswith('>'):
            quote_text = re.sub(r'^>\s*', '', stripped)
            if quote_text:
                _add_blockquote(doc, quote_text)
            i += 1
            continue

        # ── 无序列表检测（- ... 或 * ...）──
        list_match = re.match(r'^[-*]\s+(.*)', stripped)
        if list_match:
            item_text = list_match.group(1).strip()
            if item_text:
                _add_bullet_item(doc, item_text)
            i += 1
            continue

        # ── 有序列表检测（1. ... 或 1、...）──
        num_list_match = re.match(r'^(\d+[\.、])\s+(.*)', stripped)
        if num_list_match:
            prefix = num_list_match.group(1).strip()
            item_text = num_list_match.group(2).strip()
            if item_text:
                _add_numbered_item(doc, prefix, item_text)
            i += 1
            continue

        # ── 参考文献条目检测（严格限定在 # 参考文献 章节内，防误伤正文 [1] 段落）──
        if in_references_section:
            ref_match = re.match(r'^(\[\d+\])\s*(.*)', stripped)
            if ref_match:
                prefix = ref_match.group(1).strip()
                item_text = ref_match.group(2).strip()
                _add_ref_item(doc, prefix, item_text)
                i += 1
                continue

        # ── 普通正文段落（按空行合并连续行，逐对判定中英文拼接）──
        if stripped:
            para_lines = [stripped]
            j = i + 1
            while j < len(lines):
                next_line = lines[j]
                next_stripped = next_line.strip()
                if not next_stripped:
                    break
                if (
                    next_stripped.startswith('#') or
                    (next_stripped.startswith('|') and next_stripped.endswith('|')) or
                    next_stripped.startswith('```') or
                    next_stripped.startswith('~~~') or
                    next_stripped.startswith('>') or
                    re.match(r'^[-*]\s+', next_stripped) or
                    re.match(r'^\d+[\.、]\s+', next_stripped) or
                    (in_references_section and re.match(r'^\[\d+\]\s*', next_stripped)) or
                    next_stripped.startswith('__LATEX_DISPLAY_')
                ):
                    break
                para_lines.append(next_stripped)
                j += 1

            merged_para = _join_paragraph_lines(para_lines)
            _add_formatted_paragraph(doc, merged_para)
            i = j
            continue

        i += 1

    doc.save(output_path)
    return output_path


def _append_formatted_runs(
    p,
    text: str,
    east_asia: str = '仿宋',
    font_size: Pt = Pt(12),
    force_bold: bool = False,
    color: RGBColor = None,
):
    """按行内 LaTeX ($...$) 与 Markdown (**粗体** / *斜体*) 向段落追加格式化 run（自动清洗 XML 非法字符）。"""
    safe_text = _sanitize_xml_text(text)
    last_end = 0
    segments: list[tuple[bool, str]] = []
    for m in _LATEX_INLINE.finditer(safe_text):
        inner = m.group(1)
        if _is_likely_currency_span(inner):
            continue
        if m.start() > last_end:
            segments.append((False, safe_text[last_end:m.start()]))
        segments.append((True, inner))
        last_end = m.end()
    if last_end < len(safe_text):
        segments.append((False, safe_text[last_end:]))

    for is_math, part in segments:
        if is_math:
            run = p.add_run(f"${part}$")
            _format_run(
                run,
                font_name='Times New Roman',
                east_asia=east_asia,
                font_size=font_size,
                bold=force_bold,
                italic=True,
                color=color,
            )
        else:
            for seg_text, is_bold, is_italic in _parse_inline_formatting(part):
                if not seg_text:
                    continue
                run = p.add_run(seg_text)
                _format_run(
                    run,
                    font_name='Times New Roman',
                    east_asia=east_asia,
                    font_size=font_size,
                    bold=True if force_bold else is_bold,
                    italic=is_italic,
                    color=color,
                )


def _add_heading(doc: Document, text: str, level: int):
    """添加符合出版级规范的各级标题：

    - Title（Level 0）：黑体 22pt（二号），居中加粗，段前 12pt / 段后 12pt，无首行缩进
    - Heading 1（Level 1）：黑体 16pt（三号），居左加粗，段前 12pt / 段后 6pt，无首行缩进，keep_with_next
    - Heading 2（Level 2）：黑体 14pt（四号），居左加粗，段前 6pt / 段后 3pt，无首行缩进，keep_with_next
    - Heading 3（Level 3）：楷体 12pt（小四），居左加粗，段前 3pt / 段后 2pt，无首行缩进，keep_with_next
    - Heading 4+（Level 4+）：仿宋 12pt（小四），居左加粗，段前 2pt / 段后 1pt，无首行缩进，keep_with_next
    """
    style_name = 'Title' if level == 0 else f'Heading {min(level, 9)}'
    try:
        p = doc.add_paragraph(style=style_name)
    except KeyError:
        p = doc.add_paragraph()

    p.paragraph_format.keep_with_next = True
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.left_indent = Pt(0)
    p.paragraph_format.right_indent = Pt(0)

    if level == 0:
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(12)
        east_asia = '黑体'
        font_size = Pt(22)
        bold = True
        color = RGBColor(0x0F, 0x17, 0x2A)
    elif level == 1:
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(6)
        east_asia = '黑体'
        font_size = Pt(16)
        bold = True
        color = RGBColor(0x0F, 0x17, 0x2A)
    elif level == 2:
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(3)
        east_asia = '黑体'
        font_size = Pt(14)
        bold = True
        color = RGBColor(0x1E, 0x29, 0x3B)
    elif level == 3:
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        p.paragraph_format.space_before = Pt(3)
        p.paragraph_format.space_after = Pt(2)
        east_asia = '楷体'
        font_size = Pt(12)
        bold = True
        color = RGBColor(0x1E, 0x29, 0x3B)
    else:  # level >= 4
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        p.paragraph_format.space_before = Pt(2)
        p.paragraph_format.space_after = Pt(1)
        east_asia = '仿宋'
        font_size = Pt(12)
        bold = True
        color = RGBColor(0x33, 0x41, 0x55)

    _append_formatted_runs(p, text, east_asia=east_asia, font_size=font_size, force_bold=bold, color=color)


def _set_three_line_table_borders(table, has_header: bool = True):
    """为 Word 表格应用出版级标准三线表边框格式：
    - 顶线 (Top): 1.5 pt (w:sz="12", color="334155")
    - 底线 (Bottom): 1.5 pt (w:sz="12", color="334155")
    - 栏目线 (Header bottom): 0.75 pt (w:sz="6", color="475569")
    - 无左右外边框与纵向竖线 (Left/Right/InsideV: none)
    - 无数据行内横线 (InsideH: none)
    - 表格单元格默认内边距: 上下 6pt (120 dxa), 左右 8pt (160 dxa)
    """
    tblPr = table._tbl.tblPr
    tblBorders = parse_xml(
        r'<w:tblBorders %s>'
        r'  <w:top w:val="single" w:sz="12" w:space="0" w:color="334155"/>'
        r'  <w:left w:val="none"/>'
        r'  <w:bottom w:val="single" w:sz="12" w:space="0" w:color="334155"/>'
        r'  <w:right w:val="none"/>'
        r'  <w:insideH w:val="none"/>'
        r'  <w:insideV w:val="none"/>'
        r'</w:tblBorders>' % nsdecls('w')
    )
    _insert_ordered(tblPr, tblBorders, _TBLPR_ORDER)

    # 单元格边距优化（ECMA-376 顺序: top, left, bottom, right）
    tblCellMar = parse_xml(
        r'<w:tblCellMar %s>'
        r'  <w:top w:w="120" w:type="dxa"/>'
        r'  <w:left w:w="160" w:type="dxa"/>'
        r'  <w:bottom w:w="120" w:type="dxa"/>'
        r'  <w:right w:w="160" w:type="dxa"/>'
        r'</w:tblCellMar>' % nsdecls('w')
    )
    _insert_ordered(tblPr, tblCellMar, _TBLPR_ORDER)

    if len(table.rows) > 0 and has_header:
        for cell in table.rows[0].cells:
            tcPr = cell._tc.get_or_add_tcPr()
            tcBorders = parse_xml(
                r'<w:tcBorders %s>'
                r'  <w:top w:val="none"/>'
                r'  <w:left w:val="none"/>'
                r'  <w:bottom w:val="single" w:sz="6" w:space="0" w:color="475569"/>'
                r'  <w:right w:val="none"/>'
                r'</w:tcBorders>' % nsdecls('w')
            )
            _insert_ordered(tcPr, tcBorders, _TCPR_ORDER)
            shd = parse_xml(r'<w:shd %s w:val="clear" w:color="auto" w:fill="F1F5F9"/>' % nsdecls('w'))
            _insert_ordered(tcPr, shd, _TCPR_ORDER)


def _clean_mermaid_label(label: str) -> str:
    """清理 Mermaid 节点标签中的多余引号与转义符。"""
    s = label.strip()
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        s = s[1:-1]
    return s.strip().replace('<br>', ' ').replace('<br/>', ' ').replace('\\n', ' ')


def _parse_mermaid_node_token(token: str) -> tuple[str, str, str]:
    """解析节点 ID、标签与形状。返回 (id, label, shape_type)。"""
    t = token.strip()
    if not t:
        return ("", "", "")
    # 胶囊 ([text])
    m = re.match(r'^([a-zA-Z0-9_\-\u4e00-\u9fa5]+)\s*\(\[\s*(.*?)\s*\]\)$', t)
    if m:
        return (m.group(1), _clean_mermaid_label(m.group(2)), "capsule")
    # 数据库/圆柱 [(text)]
    m = re.match(r'^([a-zA-Z0-9_\-\u4e00-\u9fa5]+)\s*\[\(\s*(.*?)\s*\)\]$', t)
    if m:
        return (m.group(1), _clean_mermaid_label(m.group(2)), "storage")
    # 圆形 ((text))
    m = re.match(r'^([a-zA-Z0-9_\-\u4e00-\u9fa5]+)\s*\(\(\s*(.*?)\s*\)\)$', t)
    if m:
        return (m.group(1), _clean_mermaid_label(m.group(2)), "circle")
    # 菱形决策 {text}
    m = re.match(r'^([a-zA-Z0-9_\-\u4e00-\u9fa5]+)\s*\{\s*(.*?)\s*\}$', t)
    if m:
        return (m.group(1), _clean_mermaid_label(m.group(2)), "decision")
    # 平行四边形 [/text/] 或 [\text\]
    m = re.match(r'^([a-zA-Z0-9_\-\u4e00-\u9fa5]+)\s*\[[/\\]\s*(.*?)\s*[/\\]\]$', t)
    if m:
        return (m.group(1), _clean_mermaid_label(m.group(2)), "io")
    # 子程序 [[text]]
    m = re.match(r'^([a-zA-Z0-9_\-\u4e00-\u9fa5]+)\s*\[\[\s*(.*?)\s*\]\]$', t)
    if m:
        return (m.group(1), _clean_mermaid_label(m.group(2)), "subroutine")
    # 圆角矩形 (text)
    m = re.match(r'^([a-zA-Z0-9_\-\u4e00-\u9fa5]+)\s*\(\s*(.*?)\s*\)$', t)
    if m:
        return (m.group(1), _clean_mermaid_label(m.group(2)), "process")
    # 标准矩形 [text]
    m = re.match(r'^([a-zA-Z0-9_\-\u4e00-\u9fa5]+)\s*\[\s*(.*?)\s*\]$', t)
    if m:
        return (m.group(1), _clean_mermaid_label(m.group(2)), "process")
    # 纯 ID
    m = re.match(r'^([a-zA-Z0-9_\-\u4e00-\u9fa5]+)$', t)
    if m:
        return (m.group(1), m.group(1), "process")
    return (t, t, "process")


def _parse_mermaid_to_topology(mermaid_code: str):
    """解析 Mermaid 流程图代码为节点与流转关系字典。"""
    lines = mermaid_code.strip().split('\n')
    nodes = {}  # id -> {label, shape, in: [(pred_id, lbl)], out: [(succ_id, lbl)]}
    edges = []  # (from_id, to_id, label)

    edge_pattern = re.compile(
        r'(?:==>\|[^|]+\||==\s*[^=>|]+?\s*==>|==>|-\.->\|[^|]+\||'
        r'-\.\s*[^.\->|]+?\s*\.->|-\.->|\.->|-->\|[^|]+\||'
        r'--\s*[^->|]+?\s*-->|-->|===\|[^|]+\||===|-\.-\|[^|]+\||'
        r'-\.-|---\|[^|]+\||--\s*[^->|]+?\s*---|---)'
    )

    for line in lines:
        stripped = line.strip()
        skip_prefixes = ('%%', 'graph', 'flowchart', 'subgraph', 'classDef', 'style', 'class ')
        if not stripped or stripped == 'end' or stripped.startswith(skip_prefixes):
            continue

        matches = list(edge_pattern.finditer(stripped))
        if not matches:
            nid, nlbl, nshape = _parse_mermaid_node_token(stripped)
            if nid:
                if nid not in nodes:
                    nodes[nid] = {"label": nlbl or nid, "shape": nshape, "in": [], "out": []}
                elif nlbl and nlbl != nid:
                    nodes[nid]["label"] = nlbl
            continue

        segments = []
        operators = []
        last_idx = 0
        for m in matches:
            segments.append(stripped[last_idx:m.start()].strip())
            operators.append(m.group(0))
            last_idx = m.end()
        segments.append(stripped[last_idx:].strip())

        parsed_ids = []
        for seg in segments:
            nid, nlbl, nshape = _parse_mermaid_node_token(seg)
            if not nid:
                nid = seg.strip()
                nlbl = seg.strip()
                nshape = "process"
            if nid not in nodes:
                nodes[nid] = {"label": nlbl or nid, "shape": nshape, "in": [], "out": []}
            elif nlbl and nlbl != nid:
                nodes[nid]["label"] = nlbl
            parsed_ids.append(nid)

        for i in range(len(operators)):
            u = parsed_ids[i]
            v = parsed_ids[i + 1]
            op = operators[i]
            lbl_m = (
                re.search(r'\|([^|]+)\|', op)
                or re.search(r'--\s*([^->|]+?)\s*-->', op)
                or re.search(r'==\s*([^=>|]+?)\s*==>', op)
            )
            edge_lbl = lbl_m.group(1).strip() if lbl_m else ""
            edges.append((u, v, edge_lbl))
            if u in nodes and v in nodes:
                nodes[u]["out"].append((v, edge_lbl))
                nodes[v]["in"].append((u, edge_lbl))

    return nodes, edges


def _is_non_flowchart_mermaid(mermaid_code: str) -> bool:
    for line in (mermaid_code or "").splitlines():
        s = line.strip()
        if not s or s.startswith("%%"):
            continue
        low = s.lower()
        return any(low.startswith(pref) for pref in _NON_FLOWCHART_MERMAID_PREFIXES)
    return False


def _add_mermaid_flow_table(doc: Document, mermaid_code: str):
    """把 Mermaid 流程图转换为出版级【工艺/工程流程步骤与拓扑关系对照表】（非流程图降级为等宽代码块，直接传行矩阵避免 `|` 截断）。"""
    if _is_non_flowchart_mermaid(mermaid_code):
        _add_code_block(doc, mermaid_code.strip())
        return

    nodes, edges = _parse_mermaid_to_topology(mermaid_code)
    if not nodes:
        if mermaid_code.strip():
            _add_code_block(doc, mermaid_code.strip())
        return

    # 表格居中题注
    caption_p = doc.add_paragraph()
    caption_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    caption_p.paragraph_format.space_before = Pt(8)
    caption_p.paragraph_format.space_after = Pt(4)
    caption_p.paragraph_format.first_line_indent = Pt(0)
    caption_p.paragraph_format.keep_with_next = True
    c_run = caption_p.add_run("【表: 工艺/工程流程步骤与拓扑关系对照表】")
    _format_run(c_run, font_name='Times New Roman', east_asia='黑体', font_size=Pt(10.5), bold=True)

    # 直接构造二维行矩阵与列对齐（彻底避免节点文本含 `|` 导致 Markdown 串拆列）
    raw_rows: list[list[str]] = [
        ["序号", "工序/环节名称", "环节类型", "前置/输入工序", "承接/输出工序", "流转说明与控制要点"]
    ]
    alignments = [
        WD_ALIGN_PARAGRAPH.CENTER,
        WD_ALIGN_PARAGRAPH.LEFT,
        WD_ALIGN_PARAGRAPH.CENTER,
        WD_ALIGN_PARAGRAPH.LEFT,
        WD_ALIGN_PARAGRAPH.LEFT,
        WD_ALIGN_PARAGRAPH.LEFT,
    ]

    shape_type_names = {
        "capsule": "起始/终止",
        "storage": "存储/设施",
        "circle": "集散节点",
        "decision": "决策/判定",
        "io": "输入/输出",
        "subroutine": "子系统/分部",
        "process": "主体工序",
    }

    seq = 1
    for nid, data in nodes.items():
        name = data["label"] or nid
        stype = shape_type_names.get(data["shape"], "工序环节")

        # 前置工序
        if data["in"]:
            in_names = []
            for pred_id, lbl in data["in"]:
                p_name = nodes.get(pred_id, {}).get("label", pred_id)
                in_names.append(f"{p_name}" + (f" ({lbl})" if lbl else ""))
            in_str = "、".join(in_names)
        else:
            in_str = "— (初始环节)"

        # 输出工序
        if data["out"]:
            out_names = []
            notes = []
            for succ_id, lbl in data["out"]:
                s_name = nodes.get(succ_id, {}).get("label", succ_id)
                out_names.append(f"{s_name}" + (f" ({lbl})" if lbl else ""))
                if lbl:
                    notes.append(f"至【{s_name}】：{lbl}")
            out_str = "、".join(out_names)
            notes_str = "；".join(notes) if notes else "按设计规程平稳流转"
        else:
            out_str = "— (最终归宿)"
            notes_str = "完成该阶段工艺技术指标"

        raw_rows.append([str(seq), name, stype, in_str, out_str, notes_str])
        seq += 1

    _add_table_from_rows(doc, raw_rows, alignments)


def _add_table(doc: Document, table_lines: list):
    """解析 Markdown 表格行并委托 _add_table_from_rows 生成原生出版级标准三线表格。"""
    raw_rows: list[list[str]] = []
    alignments: list = []

    for tl in table_lines:
        stripped = tl.strip()
        if re.match(r'^\|[\s\-:|]+\|$', stripped):
            sep_cells = [c.strip() for c in stripped[1:-1].split('|')]
            alignments = []
            for c in sep_cells:
                if c.startswith(':') and c.endswith(':'):
                    alignments.append(WD_ALIGN_PARAGRAPH.CENTER)
                elif c.endswith(':'):
                    alignments.append(WD_ALIGN_PARAGRAPH.RIGHT)
                elif c.startswith(':'):
                    alignments.append(WD_ALIGN_PARAGRAPH.LEFT)
                else:
                    alignments.append(None)
            continue
        cells = [c.strip() for c in stripped[1:-1].split('|')]
        raw_rows.append(cells)

    _add_table_from_rows(doc, raw_rows, alignments)


def _add_table_from_rows(doc: Document, raw_rows: list[list[str]], alignments: list):
    """由二维行矩阵 O(R·C) 渲染原生 Word 出版级标准三线表格（居中、淡灰表头加粗、跨页防断与表头跨页重复）。"""
    if not raw_rows:
        return

    num_cols = max(len(r) for r in raw_rows)
    table = doc.add_table(rows=len(raw_rows), cols=num_cols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    has_header = len(raw_rows) > 1
    _set_three_line_table_borders(table, has_header=has_header)

    # 一次遍历同时设置跨页防断行/表头重复并填充单元格（彻底消除 table.cell(ri, ci) 的 O(R²·C) 退化）
    for ri, (row, row_cells) in enumerate(zip(table.rows, raw_rows)):
        trPr = row._tr.get_or_add_trPr()
        trPr.append(parse_xml(r'<w:cantSplit %s/>' % nsdecls('w')))
        is_header = (ri == 0 and has_header)
        if is_header:
            trPr.append(parse_xml(r'<w:tblHeader %s/>' % nsdecls('w')))

        row_cells_obj = row.cells
        for ci, cell_text in enumerate(row_cells):
            if ci >= num_cols:
                break
            cell = row_cells_obj[ci]
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER

            p = cell.paragraphs[0]
            p.clear()
            p.paragraph_format.line_spacing = 1.0
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.first_line_indent = Pt(0)

            if is_header:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            else:
                col_align = alignments[ci] if ci < len(alignments) and alignments[ci] is not None else None
                if col_align is not None:
                    p.alignment = col_align
                elif re.match(r'^-?\d+(?:\.\d+)?%?$', cell_text):
                    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                else:
                    p.alignment = WD_ALIGN_PARAGRAPH.LEFT

            east_asia = '黑体' if is_header else '仿宋'
            font_size = Pt(10.5) if is_header else Pt(10)
            _append_formatted_runs(p, cell_text, east_asia=east_asia, font_size=font_size, force_bold=is_header)


def _add_formatted_paragraph(doc: Document, text: str):
    """添加出版级正文段落（仿宋 小四 12pt，首行缩进 2 字符 24pt，1.35 倍行距，两端对齐）。"""
    p = doc.add_paragraph()
    p.paragraph_format.first_line_indent = Pt(24)
    p.paragraph_format.line_spacing = 1.35
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    _append_formatted_runs(p, text, east_asia='仿宋', font_size=Pt(12))


def _add_bullet_item(doc: Document, text: str):
    """添加出版级无序列表项：悬挂缩进 2 字符，仿宋 12pt，1.35 倍行距。"""
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Pt(24)
    p.paragraph_format.first_line_indent = Pt(-12)
    p.paragraph_format.line_spacing = 1.35
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    bullet_run = p.add_run("•  ")
    _format_run(bullet_run, font_name='Times New Roman', east_asia='仿宋', font_size=Pt(12))

    _append_formatted_runs(p, text, east_asia='仿宋', font_size=Pt(12))


def _add_numbered_item(doc: Document, prefix: str, text: str):
    """添加出版级有序列表项：悬挂缩进 2 字符，仿宋 12pt，1.35 倍行距。"""
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Pt(24)
    p.paragraph_format.first_line_indent = Pt(-12)
    p.paragraph_format.line_spacing = 1.35
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    num_run = p.add_run(f"{prefix} ")
    _format_run(num_run, font_name='Times New Roman', east_asia='仿宋', font_size=Pt(12))

    _append_formatted_runs(p, text, east_asia='仿宋', font_size=Pt(12))


def _add_ref_item(doc: Document, prefix: str, text: str):
    """添加符合 GB/T 7714 出版级规范的参考文献条目：
    悬挂缩进 2 字符，仿宋 10.5pt（五号），1.3 倍行距，段间微距，逐条独立成行。
    """
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Pt(24)
    p.paragraph_format.first_line_indent = Pt(-24)
    p.paragraph_format.line_spacing = 1.3
    p.paragraph_format.space_before = Pt(2)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    num_run = p.add_run(f"{prefix} ")
    _format_run(num_run, font_name='Times New Roman', east_asia='仿宋', font_size=Pt(10.5), bold=True)

    _append_formatted_runs(p, text, east_asia='仿宋', font_size=Pt(10.5))


def _add_code_block(doc: Document, code_text: str):
    """添加等宽原样代码块段落（不解释行内 Markdown/LaTeX，合规 ECMA-376 pBdr/shd 顺序）。"""
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Pt(18)
    p.paragraph_format.right_indent = Pt(18)
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.line_spacing = 1.15
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT

    pPr = p._p.get_or_add_pPr()
    pBdr = parse_xml(
        r'<w:pBdr %s>'
        r'  <w:top w:val="single" w:sz="4" w:space="4" w:color="CBD5E1"/>'
        r'  <w:left w:val="single" w:sz="12" w:space="8" w:color="64748B"/>'
        r'  <w:bottom w:val="single" w:sz="4" w:space="4" w:color="CBD5E1"/>'
        r'  <w:right w:val="single" w:sz="4" w:space="4" w:color="CBD5E1"/>'
        r'</w:pBdr>' % nsdecls('w')
    )
    _insert_ordered(pPr, pBdr, _PPR_ORDER)
    shd = parse_xml(r'<w:shd %s w:val="clear" w:color="auto" w:fill="F8FAFC"/>' % nsdecls('w'))
    _insert_ordered(pPr, shd, _PPR_ORDER)

    run = p.add_run(_sanitize_xml_text(code_text))
    _format_run(
        run,
        font_name='Consolas',
        east_asia='仿宋',
        font_size=Pt(9.5),
        color=RGBColor(0x1E, 0x29, 0x3B),
    )


def _add_blockquote(doc: Document, text: str):
    """添加出版级引用块：楷体 10.5pt，左右缩进 2 字符，淡灰边框与浅灰底纹（严格遵守 ECMA-376 子元素顺序）。"""
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Pt(24)
    p.paragraph_format.right_indent = Pt(24)
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.line_spacing = 1.35
    p.paragraph_format.space_before = Pt(3)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    pPr = p._p.get_or_add_pPr()
    pBdr = parse_xml(
        r'<w:pBdr %s>'
        r'  <w:top w:val="none"/>'
        r'  <w:left w:val="single" w:sz="24" w:space="8" w:color="94A3B8"/>'
        r'  <w:bottom w:val="none"/>'
        r'  <w:right w:val="none"/>'
        r'</w:pBdr>' % nsdecls('w')
    )
    _insert_ordered(pPr, pBdr, _PPR_ORDER)
    shd = parse_xml(r'<w:shd %s w:val="clear" w:color="auto" w:fill="F8FAFC"/>' % nsdecls('w'))
    _insert_ordered(pPr, shd, _PPR_ORDER)

    _append_formatted_runs(p, text, east_asia='楷体', font_size=Pt(10.5), color=RGBColor(0x33, 0x41, 0x55))


def _parse_inline_formatting(text: str) -> list:
    """解析行内格式，返回 [(text, is_bold, is_italic), ...]（避免将 3 * 4 * 5 乘法表达式误判为斜体）。"""
    pattern = re.compile(r'(\*\*(.+?)\*\*|\*(?!\s)(.+?)(?<!\s)\*)')
    result = []
    last_end = 0

    for m in pattern.finditer(text):
        if m.start() > last_end:
            result.append((text[last_end:m.start()], False, False))

        if m.group(2) is not None:
            result.append((m.group(2), True, False))
        elif m.group(3) is not None:
            result.append((m.group(3), False, True))
        last_end = m.end()

    if last_end < len(text):
        result.append((text[last_end:], False, False))

    return result if result else [(text, False, False)]


_BODY_STARTERS = (
    "本项目", "项目", "本工程", "工程", "本报告",
    "从宏观", "从中观", "从微观", "从区域", "从空间", "从规划", "从技术", "从经济", "从环境",
    "截至", "目前", "当前", "根据", "按照", "依据", "随着",
    "经调查", "经核实", "经核算", "经评估", "经核查", "经分析", "经测算",
    "为贯彻", "为落实", "为推进", "为进一步", "为了",
    "在宏观", "在中观", "在微观", "在产业", "在规划", "在政策", "在土地",
    "在资源", "在生态", "在环境", "在就业", "在市场", "在乡村", "在绿色",
    "国内", "省内", "县域"
)


def _clean_heading_text(text: str, *, strict_zhiku: bool = False) -> str:
    """仅对智库专报公文小节做纯化（去引号、中文语境加号转与）；常规工程标题保留引号、+ 与技术符号。"""
    s = text.strip()
    is_zhiku_item = strict_zhiku or bool(re.match(r'^（[一二三四五六七八九十\d]+）', s))
    if not is_zhiku_item:
        return s
    s = re.sub(r'[""\'\'“”‘’]', '', s)
    s = re.sub(r'(?<=[\u4e00-\u9fff])[+＋](?=[\u4e00-\u9fff])', '与', s)
    return s.strip()


def _split_heading_and_body(
    heading_text: str,
    known_headings: list = None,
    *,
    strict_zhiku: bool = False,
) -> tuple:
    """严格解耦标题与可能粘连的正文内容：
    返回 (pure_heading, remaining_body_text)。若无粘连，remaining_body_text 为空。
    保护正常短标题（<=45 字且无句末标点）以及含单连字符 `-`（如 GB/T 50353-2013）的工程标题不被误切。
    """
    text = heading_text.strip()
    if not text:
        return "", ""

    is_zhiku_item = strict_zhiku or bool(re.match(r'^（[一二三四五六七八九十\d]+）', text))
    text = _clean_heading_text(text, strict_zhiku=strict_zhiku)

    # 1. 优先根据已知大纲标题库高精度匹配
    if known_headings:
        for kh in known_headings:
            if not kh or not isinstance(kh, str):
                continue
            kh_clean = _clean_heading_text(kh, strict_zhiku=strict_zhiku)
            kh_escaped = re.escape(kh_clean)
            pat_prefix = r'(?:\d+(?:\.\d+)*\s+|（[一二三四五六七八九十\d]+）\s*|[一二三四五六七八九十]+[、\.\s]\s*)?'
            m = re.match(rf'^({pat_prefix}{kh_escaped})\s*([:：，。—\s]*)(.*)$', text)
            if m:
                h_part = m.group(1).strip()
                rest = m.group(3).strip()
                if rest and (any(rest.startswith(s) for s in _BODY_STARTERS) or "。" in rest or len(rest) > 25):
                    return h_part, rest
                elif not rest:
                    return h_part, ""

    # 2. 保护正常纯净标题（<=45 字且不含句末标点 [。！？；] 且不含冒号/破折号正文分隔），绝不因“项目/工程”等词误切
    has_sentence_end = bool(re.search(r'[。！？；]', text))
    num_pat = r'^((?:\d+(?:\.\d+)*|（[一二三四五六七八九十\d]+）|[一二三四五六七八九十]+[、\.\s])\s*)?(.*)$'
    num_m = re.match(num_pat, text)
    num_prefix = (num_m.group(1) or "") if num_m else ""
    rest_title = num_m.group(2).strip() if num_m else text

    # 2.1 显式冒号/长破折号分隔（绝不在单 ASCII `-` 处切分，保护 GB/T 50353-2013 / 2025-2030）
    p_split = re.split(r'(?:[:：—\u2014\u2013]+|--+)\s*', rest_title, maxsplit=1)
    if len(p_split) == 2 and 2 <= len(p_split[0]) <= 30 and p_split[1].strip():
        rhs = p_split[1].strip()
        if has_sentence_end or len(rhs) > 15 or any(rhs.startswith(s) for s in _BODY_STARTERS):
            return f"{num_prefix}{p_split[0]}".strip(), rhs

    if len(text) <= 45 and not has_sentence_end:
        if is_zhiku_item and re.search(r'[,，]', text):
            return re.sub(r'[,，]', '与', text), ""
        return text, ""

    # 2.2 含句末标点或超长粘连行：按正文引导词（如 本项目、目前、经调查）切分
    if num_m:
        for starter in _BODY_STARTERS:
            idx = rest_title.find(starter)
            if 2 <= idx <= 30:
                h = rest_title[:idx].strip()
                b = rest_title[idx:].strip()
                if len(b) >= 12 or "。" in b:
                    return f"{num_prefix}{h}".strip(), b

    # 3. 若有句号切分
    if num_m:
        p_split = re.split(r'。\s*', rest_title, maxsplit=1)
        if len(p_split) == 2 and 2 <= len(p_split[0]) <= 30 and p_split[1].strip():
            return f"{num_prefix}{p_split[0]}".strip(), p_split[1].strip()

    # 4. 若有逗号：仅在逗号后明显是正文起始时才拆分
    if num_m:
        comma_idx = rest_title.find("，")
        if comma_idx != -1 and 2 <= comma_idx <= 25:
            b_cand = rest_title[comma_idx + 1:].strip()
            if any(b_cand.startswith(s) for s in _BODY_STARTERS) or "。" in b_cand or len(b_cand) > 30:
                return f"{num_prefix}{rest_title[:comma_idx]}".strip(), b_cand

    if is_zhiku_item:
        return re.sub(r'[,，]', '与', text), ""
    return text, ""


def _parse_md_line(line: str):
    """解析 Markdown 行为 (level, text, is_heading)。"""
    stripped = line.strip()
    match = re.match(r'^(#{1,6})\s+(.*)', stripped)
    if match:
        return len(match.group(1)), match.group(2).strip(), True
    # 兼容无 # 前缀的规范多级数字标题（如 2.3.1 宏观层面必要性、第2章 项目建设背景）
    num_match = re.match(r'^(\d+(?:\.\d+){1,4})\s+([^\n:：。]{2,30})$', stripped)
    if num_match:
        dot_count = num_match.group(1).count('.')
        level = min(dot_count + 1, 4)
        return level, stripped, True
    ch_match = re.match(r'^(第[一二三四五六七八九十百零\d]+章)\s+([^\n:：。]{2,30})$', stripped)
    if ch_match:
        return 1, stripped, True
    # 兼容公文序号无 # 前缀的章标题（如 一、总体态势与基本认识、二、面临的突出矛盾与风险研判）
    cn_ch_match = re.match(r'^([一二三四五六七八九十]+[、\.\s][^\n:：。]{2,40})$', stripped)
    if cn_ch_match:
        return 1, stripped, True
    return 0, line, False


def format_ref_appendix(global_refs: list, numbering: dict) -> str:
    """生成符合学术论文与著录规范（GB/T 7714 顺序编码制）的《参考文献》章 Markdown。"""
    if not global_refs:
        return "# 参考文献\n\n（全书未引用外部参考资料）\n"

    # 按全文首次出现的编号严格升序排列 [1], [2], [3]...
    sorted_refs = sorted(
        global_refs,
        key=lambda r: numbering.get(r.get("label", ""), 99999),
    )

    lines = [
        "# 参考文献",
        "",
        "> 依据 GB/T 7714 信息与文献 参考文献著录规则 自动汇总排序",
        "",
    ]

    for r in sorted_refs:
        label = r.get("label", "")
        n = numbering.get(label, "?")
        name = r.get("name", "")
        source = r.get("source", "")
        ref_type = r.get("type", "项目资料")

        if ref_type in ("网页链接", "web"):
            url_part = f" 访问网址: {source}" if (source and source.startswith("http")) else ""
            lines.append(f"[{n}] [联网检索] {name}.{url_part}")
        elif ref_type in ("规程标准", "standard"):
            lines.append(f"[{n}] [规程标准] {name}.")
        elif ref_type == "AI自有知识":
            lines.append(f"[{n}] [领域知识] {name} — 通用领域工程专业知识补充.")
        else:
            source_part = f" — 来源: {source}" if (source and source != name) else ""
            lines.append(f"[{n}] [项目资料] {name}{source_part}.")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def build_merged_md(chapters: dict, include_refs: bool = True, project: str = "") -> str:
    """按 seq 合并各章正文；include_refs 时做全局编号并附参考文献表。

    chapters: {seq(可str/int): markdown}，按 seq 数值升序合并。
    """
    def _sort_key(k):
        try:
            return int(k)
        except (TypeError, ValueError):
            return 0

    ordered = sorted(chapters.keys(), key=_sort_key)

    skeleton = ""
    outline_titles = {}
    if project:
        try:
            from ..config import settings
            p = settings.project_dir(project) / "outline.json"
            if p.is_file():
                import json
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    skeleton = data.get("outline_md", "")
                    if skeleton:
                        from ..writing.outline import _extract_chapter_titles
                        outline_titles = _extract_chapter_titles(skeleton)
        except Exception:
            pass

    # 各章正文（剥离 📎 段，并严格保障每章一级标题存在）
    body_parts = []
    for ch_key in ordered:
        content = chapters.get(ch_key, "")
        if not content or not str(content).strip():
            continue
        stripped_content = _strip_ref_section(str(content)).strip()
        if not stripped_content:
            continue

        try:
            seq_num = int(ch_key)
        except (TypeError, ValueError):
            seq_num = 0

        expected_title = outline_titles.get(seq_num, "") if seq_num > 0 else ""

        # 检查 stripped_content 是否以一级标题 (# ) 开头
        first_line = stripped_content.split("\n")[0].strip()
        if not re.match(r'^#\s+[^#\n]+$', first_line):
            # 未包含规范的一级标题
            if expected_title:
                clean_exp = expected_title.replace("#", "").strip()
                clean_first = first_line.replace("#", "").strip()
                if clean_first == clean_exp:
                    rest_lines = stripped_content.split("\n", 1)[1].lstrip() if "\n" in stripped_content else ""
                    stripped_content = f"# {clean_exp}\n\n{rest_lines}" if rest_lines else f"# {clean_exp}"
                else:
                    stripped_content = f"# {clean_exp}\n\n{stripped_content}"
            elif re.match(
                r'^(第[一二三四五六七八九十百零\d]+章|[一二三四五六七八九十]+[、\.\s])[^\n:：。]{2,40}$',
                first_line,
            ):
                # 首行本身是公文或章标题，只是缺 #
                rest_lines = stripped_content.split("\n", 1)[1].lstrip() if "\n" in stripped_content else ""
                stripped_content = f"# {first_line}\n\n{rest_lines}" if rest_lines else f"# {first_line}"

        body_parts.append(stripped_content)

    full_body = "\n\n".join(body_parts)
    full_body = normalize_chapter_markdown(full_body, skeleton=skeleton)

    if not include_refs:
        return full_body

    # 全局编号 + 规范参考文献附录
    global_refs = merge_global_refs(chapters, project_name=project)
    numbered_body, numbering = global_assign_ref_numbers(full_body)
    ref_md = format_ref_appendix(global_refs, numbering)
    if ref_md.strip():
        return numbered_body + "\n\n" + ref_md
    return numbered_body


