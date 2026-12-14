"""
大纲生成 — 移植自根目录 outline.py。

模板函数改调 engine writing.templates_loader（优先读已安装通用包，缺省回退内置模板库）。
"""
import re

from . import templates_loader as tmpl
from .prompts import (
    REASONING_CHINESE_DEFENSE_PROMPT,
    TEMPERATURE_OUTLINE,
    _OUTLINE_BASE_PROMPT,
)


def _suggest_chapter_count(total_words: int) -> int:
    """根据全篇字数建议章节数。"""
    if total_words >= 80000:
        return 18
    elif total_words >= 55000:
        return 14
    elif total_words >= 45000:
        return 12
    elif total_words >= 35000:
        return 10
    elif total_words >= 25000:
        return 7
    else:
        return 5


# 动态观点型报告类型：必须结合项目选题与材料动态推演实质性观点标题，严禁纯静态返回占位模板
DYNAMIC_OPINION_REPORT_TYPES = {
    "智库专报",
    "智库决策专报与建言报告",
}


def _build_zhiku_outline_prompt(report_type: str, total_words: int = 5000) -> str:
    return f"""你是一位专注于宏观政策与产业发展的高端智库资深专家。请为当前的智库专报生成一份结构严密、观点鲜明、针对性极强的决策咨询报告大纲。

【大纲一级章结构（最高红线：必须且只能包含以下 5 个一级章，严禁增删、改动章名或调换顺序）】：
# 导语 / 内容摘要
# 一、总体态势与基本认识
# 二、面临的突出矛盾与风险研判
# 三、对策建议与政策举措
# 附件/附表

【各章二级节标题（## ）与附表生成铁律（结合具体项目选题深度推演确定观点）】：
1. **纯中文字符短语铁律（专报专有·最高红线）**：
   - **绝对禁止包含任何标点符号与特殊字符**：小节标题除公文序号 `（一）` 外，必须是连续的纯中文字符！严禁包含引号“”、加号+、逗号，、句号。、顿号、冒号、分号、破折号、括号等任何标点与特殊符号！
   - **绝对禁止写成长句子**：小节标题必须是简明凝练的动宾短语或主题偏正短语，严禁写成多分句复合长句或包含谓语宾语的完整长句！
   - **字数严格控制**：每个二级节标题（不含序号）字数严格控制在 8~22 个纯汉字以内，醒目精炼、观点明确。
   - **反面典型警示（绝对杜绝）**：
     × `## （一）推进管网确权登记与特许经营改革，打通存量资产证券化与滚动再投资通道`（错误：含有逗号，属于多分句长句）
     × `## （二）创新“平时商业运营+急时政府购买”组合付费机制，健全平急两用项目收益平衡方案。`（错误：含有引号、加号、逗号、句号，属于复合长句）
   - **正面示范（纯中文字符短语）**：
     √ `## （一）推进管网确权登记与特许经营机制改革`
     √ `## （二）创新平急两用商业运营与政府购买机制`
     √ `## （三）构建长期资本专项工具与全周期监管体系`
2. **实质性观点要求**：所有二级小节标题必须直接反映针对当前选题的核心研判、实质性观点或明确举措，必须结合项目名称与行业背景深度展开！
   - 严禁在标题中使用“矛盾一”、“矛盾二”、“建议一”、“建议二”、“维度一”、“方案一”、“问题一”等任何泛化抽象占位词！
   - 严禁在标题后添加括号说明（如“（如体制机制/政策引导）”）。
3. **各章二级小节设置规范**：
   - **# 导语 / 内容摘要**：不设二级小节，下方仅保留“（一段话提纲挈领：选题背景/政策契机 + 核心判断/突出矛盾 + 主要建议方向，300-500字）”。
   - **# 一、总体态势与基本认识**：设置 2 个二级节，结合选题阐述该领域的“发展现状与阶段性特征（数据量化方向）”与“重大战略意义与前瞻定位”。
   - **# 二、面临的突出矛盾与风险研判**：必须紧密针对该选题当前的实际堵点痛点，从要素制约、协同短板、安全合规等维度，提炼 2~3 个纯中文短语论断小节（例如传统产业园区数字化选题应输出：`## （一）中小企业数字化改造成本高企顾虑突出`、`## （二）园区工业互联网标准割裂信息孤岛严重`）。
   - **# 三、对策建议与政策举措**：必须针锋相对地呼应第二章的突出矛盾，提炼 2~3 个具体落地的纯中文短语举措小节（例如：`## （一）完善财税金融协同激励与效益分成机制`、`## （二）加快园区级统一数据底座建设破除数据壁垒`）。
   - **# 附件/附表**：设置 2 个与该专报选题直接相关的支撑附表名称（例如：`## 附表1 传统制造业数字化改造核心指标政策对比表`、`## 附表2 园区数字化转型投入产出效益与风险测算支撑表`）。
4. **格式规范**：直接输出 Markdown 纯文本大纲，标题独占一行，禁止代码块包裹，禁止输出任何开场白或解释性文字。
"""


def _build_outline_system_prompt(report_type: str = "", total_words: int = 0) -> str:
    if report_type in DYNAMIC_OPINION_REPORT_TYPES:
        return _build_zhiku_outline_prompt(report_type, total_words)

    base = _OUTLINE_BASE_PROMPT
    if report_type:
        base += f"\n\n当前报告类型：**{report_type}**，请严格按照该类型的标准结构和章节规范生成大纲。"
    chapter_template = tmpl.get_chapter_template_prompt(report_type)
    if chapter_template:
        base += "\n" + chapter_template
    word_hint = ""
    if total_words > 0:
        if chapter_template:
            word_hint = f"\n**全篇目标字数：约{total_words:,}字**。请据此控制各节的详略深度，确保全篇不超目标字数。"
        else:
            ch_count = _suggest_chapter_count(total_words)
            word_hint = f"\n**全篇目标字数：约{total_words:,}字**。请据此控制大纲的章节数量（建议{ch_count}章左右）和各节深度，确保后续编写时每章节篇幅合理、全篇不超目标字数。"
    base += f"""{word_hint}"""
    template_notes = tmpl.get_template_notes(report_type)
    if template_notes:
        base += f"\n\n**模板规范**：{template_notes}"
    base += """
要求：
0. 禁止开场白：不要输出确认语或自我介绍，直接输出大纲内容。
1. 深度要求（极重要）：大纲必须全面细化下钻至三级（###）或四级（####）末级实施小节，每个二级节（##）下必须细分 2~5 个具体的末级小节，构建全书完整的标题骨架，严禁输出只有一级章或二级节的粗粒度空章。
2. 大纲要覆盖当前报告类型的完整专业结构与标准规范
3. 所有级别的标题都必须带编号：
   - 一级（#）：`# 第一章 xxx`
   - 二级（##）：`## 1.1 xxx`
   - 三级（###）：`### 1.1.1 xxx`
   - 四级（####）：`#### 1.1.1.1 xxx`
   - 五级（#####）：`##### 1.1.1.1.1 xxx`
4. 标题只写简明主题词，禁止添加括号描述。
5. 标题标记（#）只用于结构性标题，不要对描述性、阐释性文字使用 # 格式。
6. 返回纯 Markdown，不要包含 JSON 或代码块标记。
7. 禁止泛化占位标题（极重要）：所有各级标题必须直接了当地反映该小节所要论述的核心思想与实质性观点（例如：`## （一）关键要素供给与核心瓶颈制约`、`## （一）完善顶层制度设计与政策协同机制`）。严禁在标题中使用'矛盾一'、'矛盾二'、'建议一'、'建议二'、'问题一'、'对策一'、'维度一'、'方案一'等泛化抽象占位词！
"""
    return base


class OutlineGenerator:
    def __init__(self, llm, report_type: str = "", total_words: int = 0):
        self.llm = llm
        self.report_type = report_type
        self.total_words = total_words

    def generate(self, report_name: str = "", context: str = "") -> str:
        # 法定规程类报告（如可研、建议书等）：优先用模板预定义 outline_md，跳过 LLM 保证法定结构 100% 严谨
        if self.report_type not in DYNAMIC_OPINION_REPORT_TYPES:
            template_outline = tmpl.get_template_outline_md(self.report_type)
            if template_outline:
                return template_outline

        # 智库决策类专报：必须调用大模型推演具体实质论点，兼顾优雅兜底
        if self.report_type in DYNAMIC_OPINION_REPORT_TYPES:
            if not self.llm:
                return tmpl.get_template_outline_md(self.report_type) or ""

            system = _build_outline_system_prompt(self.report_type, self.total_words)
            prompt = (
                f"请为以下智库专报项目生成详细的大纲：\n\n"
                f"**项目名称**：{report_name}\n\n"
            )
            if context and "无相关参考资料" not in context:
                prompt += f"**参考资料摘要**：\n{context}\n\n"
            prompt += (
                f"请严格按照 5 章标准框架输出 Markdown 大纲（一级标题使用 #，二级小节使用 ##）：\n\n"
                f"{REASONING_CHINESE_DEFENSE_PROMPT}"
            )
            try:
                res = self.llm.chat(prompt, system_prompt=system, temperature=TEMPERATURE_OUTLINE).strip()
                titles = _extract_chapter_titles(res)
                if len(titles) == 5:
                    return res
                # 若生成的章节数不符合 5 章规范，安全降级回退至预设优质模板
                template_outline = tmpl.get_template_outline_md(self.report_type)
                return template_outline or res
            except Exception:
                template_outline = tmpl.get_template_outline_md(self.report_type)
                if template_outline:
                    return template_outline
                raise

        system = _build_outline_system_prompt(self.report_type, self.total_words)
        report_label = f" [{self.report_type}]" if self.report_type else ""
        prompt = (
            f"请为以下项目生成详细的报告大纲{report_label}：\n\n"
            f"**项目名称**：{report_name}\n\n"
            f"**参考资料摘要**：\n{context}\n\n"
            f"请生成详细的 Markdown 大纲（使用 # 到 ##### 的标题层级）：\n\n"
            f"{REASONING_CHINESE_DEFENSE_PROMPT}"
        )
        return self.llm.chat(prompt, system_prompt=system, temperature=TEMPERATURE_OUTLINE)


_H2_CHAPTER_FALLBACK_RE = re.compile(
    r'^##\s+((?:第[一二三四五六七八九十百零\d]+章|[一二三四五六七八九十]+[、\.\s]|【?(?:导语|内容摘要|前言|概述|附件|附表|附录)】?).+)$'
)
_BARE_CHAPTER_FALLBACK_RE = re.compile(
    r'^(第[一二三四五六七八九十百零\d]+章[\s：:].+)$'
)


def is_placeholder_h1(title_body: str) -> bool:
    """判断一级标题文本是否为全书总标题占位提示行。"""
    t = (title_body or "").strip()
    return t.startswith("标题（") or t == "标题" or "（体现核心研判" in t


def find_chapter_heading_indices(lines: list[str]) -> list[int]:
    """统一单一事实源：返回大纲行列表中各独立章标题所在的行下标。

    优先级：
    1. 一级 `#` 标题（排除全书总标题占位行）
    2. 降级二级 `##` 显式章标题/公文序号/导语/附件
    3. 降级无 `#` 裸 `第X章` 标题行
    """
    h1_indices: list[int] = []
    for idx, line in enumerate(lines):
        s = line.strip()
        m = re.match(r'^#\s+([^#\n]+)$', s)
        if m and not is_placeholder_h1(m.group(1)):
            h1_indices.append(idx)
    if h1_indices:
        return h1_indices

    h2_indices = [
        idx for idx, line in enumerate(lines)
        if _H2_CHAPTER_FALLBACK_RE.match(line.strip())
    ]
    if h2_indices:
        return h2_indices

    return [
        idx for idx, line in enumerate(lines)
        if _BARE_CHAPTER_FALLBACK_RE.match(line.strip())
    ]


def _extract_chapter_titles(outline_md: str) -> dict:
    """从大纲 Markdown 提取章标题，返回 {num: title}（与 find_chapter_heading_indices 完全同源）。"""
    if not outline_md or not outline_md.strip():
        return {}

    lines = outline_md.split('\n')
    indices = find_chapter_heading_indices(lines)
    titles = [re.sub(r'^#{1,2}\s+', '', lines[i].strip()).strip() for i in indices]
    return {i + 1: t for i, t in enumerate(titles)}


_CN_NUM_MAP = {
    '一': 1, '二': 2, '三': 3, '四': 4, '五': 5,
    '六': 6, '七': 7, '八': 8, '九': 9, '十': 10,
    '零': 0,
}


def _cn_to_int(num_str: str) -> int:
    s = (num_str or "").strip()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    if s in _CN_NUM_MAP:
        return _CN_NUM_MAP[s]
    total = 0
    rest = s
    if '百' in rest:
        h_part, rest = rest.split('百', 1)
        h_val = _CN_NUM_MAP.get(h_part, 1) if h_part else 1
        total += h_val * 100
        rest = rest.lstrip('零')
    if '十' in rest:
        t_part, rest = rest.split('十', 1)
        t_val = _CN_NUM_MAP.get(t_part, 1) if t_part else 1
        total += t_val * 10
        rest = rest.lstrip('零')
    if rest:
        total += _CN_NUM_MAP.get(rest, 0) if len(rest) == 1 else sum(_CN_NUM_MAP.get(ch, 0) for ch in rest)
    return total


def parse_chapter_seq(chapter_title: str) -> int:
    """从标题提取章序号（阿拉伯数字），支持 '第X章'、'一、'、'1.'、导语(1)等。"""
    if not chapter_title:
        return 0
    t = chapter_title.strip()

    m = re.match(r'第([一二三四五六七八九十百零\d]+)章', t)
    if m:
        res = _cn_to_int(m.group(1))
        return res if res > 0 else 0

    m_cn = re.match(r'^([一二三四五六七八九十]+)[、\.\s]', t)
    if m_cn:
        return _cn_to_int(m_cn.group(1))

    m_ar = re.match(r'^(\d+)[、\.\s]', t)
    if m_ar:
        return int(m_ar.group(1))

    if any(k in t for k in ["导语", "内容摘要", "前言", "概述", "引言"]):
        return 1

    return 0
