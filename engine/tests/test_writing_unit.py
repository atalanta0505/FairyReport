"""写作链路单元测试：refs/writer/llm_client（不联网、不需通用包）。"""
import httpx
import pytest

from engine.app.writing import llm_client as llm_mod
from engine.app.writing.llm_client import LLMClient, LLMError, mask_key
from engine.app.writing.refs import strip_fabricated_labels
from engine.app.writing.writer import (
    _allocate_section_budgets,
    _build_section_quota_block,
    _count_content_chars,
    _parse_outline_hierarchy,
    _strip_markdown_tables,
    parse_tech_review_result,
)


# ── refs.strip_fabricated_labels ──
def test_strip_fabricated_labels_keeps_valid_strips_fabricated():
    rag = "【源:policy.md】: 政策内容\n\n【网:示例】: 网页内容"
    body = "正文【源:policy.md】引用，【源:fake.docx】编造标签。"
    cleaned = strip_fabricated_labels(body, rag)
    assert "【源:policy.md】" in cleaned  # 保留有效
    assert "【源:fake.docx】" not in cleaned  # 剥离编造
    assert "[Z]" not in cleaned  # 彻底消灭孤立 [Z]


def test_strip_fabricated_labels_empty_rag():
    cleaned = strip_fabricated_labels("正文【源:fake.docx】", "")
    assert "【源:fake.docx】" not in cleaned
    assert "[Z]" not in cleaned


# ── writer._allocate_section_budgets（移植等价）──
def test_allocate_section_budgets_distributes_by_h3():
    hierarchy = {
        "chapter_title": "第二章 测试",
        "h2_sections": [
            {"title": "2.1 A", "level": 2, "h3_subsections": [
                {"title": "2.1.1 a", "level": 3},
                {"title": "2.1.2 b", "level": 3},
            ]},
            {"title": "2.2 B", "level": 2, "h3_subsections": [
                {"title": "2.2.1 c", "level": 3},
            ]},
        ],
    }
    allocation = _allocate_section_budgets(hierarchy, 5000)
    assert allocation["total_allocated"] == 5000
    h2s = allocation["h2_sections"]
    # 3 个 H3，per_h3_raw=1666.67 → 取整 1650
    assert h2s[0]["budget"] == 3350  # 1650*2 + 50 余数
    assert h2s[1]["budget"] == 1650
    assert h2s[0]["h3_subsections"][0]["budget"] == 1700  # 1650+50
    assert h2s[0]["h3_subsections"][1]["budget"] == 1650
    assert h2s[1]["h3_subsections"][0]["budget"] == 1650


def test_allocate_section_budgets_no_h3_split_by_h2():
    hierarchy = {
        "chapter_title": "第一章",
        "h2_sections": [
            {"title": "1.1 A", "level": 2, "h3_subsections": []},
            {"title": "1.2 B", "level": 2, "h3_subsections": []},
        ],
    }
    allocation = _allocate_section_budgets(hierarchy, 2000)
    assert allocation["total_allocated"] == 1000 * 2
    assert all(h2["budget"] == 1000 for h2 in allocation["h2_sections"])


def test_parse_outline_hierarchy_extracts_h2_h3():
    outline = (
        "# 第一章 概述\n## 1.1 项目概况\n## 1.2 编制依据\n# 第二章 背景\n## 2.1 建"
    )
    h = _parse_outline_hierarchy(outline, 1)
    assert h["chapter_title"] == "第一章 概述"
    assert len(h["h2_sections"]) == 2
    assert h["h2_sections"][0]["title"] == "1.1 项目概况"


def test_build_section_quota_block_unconstrained_depth_advice():
    hierarchy = {
        "chapter_title": "第二章 测试",
        "h2_sections": [
            {"title": "2.1 A", "level": 2, "h3_subsections": [
                {"title": "2.1.1 a", "level": 3, "budget": 1700}
            ], "budget": 1700},
        ],
    }
    block = _build_section_quota_block(hierarchy, {"h2_sections": hierarchy["h2_sections"], "total_allocated": 1700})
    assert "结构参考与小节篇幅建议" in block
    assert "2.1 A" in block
    assert "1,700" in block  # 逗号格式化
    assert "建议深度论证，参考篇幅约" in block
    assert "杜绝空洞简略与内容缩水" in block
    # 验证句数硬控制已彻底移除
    assert "句话以内" not in block
    assert "以中文句号『。』为准计" not in block
    assert "达到句数上限即行收尾" not in block


def test_pure_chinese_reasoning_constraint_in_prompts():
    from engine.app.writing.outline import OutlineGenerator
    from engine.app.writing.prompts import (
        COMPLIANCE_REVIEW_SYSTEM_PROMPT,
        FAST_REVIEW_SYSTEM_PROMPT,
        FULL_EXPERT_REVIEW_SYSTEM_PROMPT,
        NUMERICAL_REVIEW_SYSTEM_PROMPT,
        REASONING_CHINESE_DEFENSE_PROMPT,
        TECH_REVIEW_SYSTEM_PROMPT,
        _BASE_WRITING_PROMPT,
        _MODIFY_SYSTEM_PROMPT,
        _OUTLINE_BASE_PROMPT,
    )
    from engine.app.writing.writer import ChapterWriter

    # 1. 核心防御常量硬性规范核验
    assert "【思考链与语言规范（最高优先级·纯中文绝对纯化防线）】" in REASONING_CHINESE_DEFENSE_PROMPT
    assert "100% 使用通用规范简体中文进行投资项目专业论证" in REASONING_CHINESE_DEFENSE_PROMPT
    assert "绝对禁止夹杂任何英文思考句子、英文短语或英文分析单词" in REASONING_CHINESE_DEFENSE_PROMPT
    assert "'Okay', 'Let me', 'First', 'Next', 'I should', 'We need to'" in REASONING_CHINESE_DEFENSE_PROMPT

    # 2. 验证全部 8 个在用系统提示词资产均包含最高优先级纯中文绝对纯化防线
    all_system_prompts = [
        _BASE_WRITING_PROMPT,
        _OUTLINE_BASE_PROMPT,
        _MODIFY_SYSTEM_PROMPT.format(word_constraint="保持原文规模"),
        FAST_REVIEW_SYSTEM_PROMPT,
        FULL_EXPERT_REVIEW_SYSTEM_PROMPT,
        COMPLIANCE_REVIEW_SYSTEM_PROMPT,
        NUMERICAL_REVIEW_SYSTEM_PROMPT,
        TECH_REVIEW_SYSTEM_PROMPT,
    ]
    for prompt_text in all_system_prompts:
        assert REASONING_CHINESE_DEFENSE_PROMPT in prompt_text

    # 3. 真实调用 OutlineGenerator.generate 验证用户 Prompt 与系统 Prompt 均注入纯中文防线
    captured_outline = []

    class _SpyOutlineLLM:
        def chat(self, prompt, system_prompt="", temperature=0.2):
            captured_outline.append((prompt, system_prompt))
            return "# 第一章 概述\n\n## 1.1 项目背景"

    outline_gen = OutlineGenerator(llm=_SpyOutlineLLM(), report_type="未知自定义报告")
    outline_gen.generate(report_name="测试项目", context="背景摘要")
    assert len(captured_outline) == 1
    assert REASONING_CHINESE_DEFENSE_PROMPT in captured_outline[0][0]
    assert REASONING_CHINESE_DEFENSE_PROMPT in captured_outline[0][1]

    # 4. 验证 ChapterWriter 编写、修订、审阅等用户 Prompt 注入
    writer = ChapterWriter(llm=None, report_type="可行性研究报告")
    write_prompt, _ = writer._build_chapter_write_args(
        chapter_title="第一章 概述",
        outline_md="# 第一章 概述",
        predecessor_chapters={},
        rag_context="",
        topic="数字水利",
    )
    assert REASONING_CHINESE_DEFENSE_PROMPT in write_prompt

    modify_prompt, _ = writer._build_modify_args(
        original_content="原文内容",
        instruction="修改第1段",
        chapter_budget=2000,
    )
    assert REASONING_CHINESE_DEFENSE_PROMPT in modify_prompt

    review_prompt, _ = writer._build_expert_review_args(
        chapter_title="第一章 概述",
        chapter_text="正文段落",
        mode="fast",
    )
    assert REASONING_CHINESE_DEFENSE_PROMPT in review_prompt


# ── writer.parse_tech_review_result ──
def test_parse_tech_review_result_needs_supplement():
    # 使用解析器期望的冒号格式（移植自现版正则）
    raw = (
        "校核结果：需补充\n\n"
        "原因：缺少关键指标\n\n"
        "详情：未给出能耗指标\n\n"
        "建议：补充单位能耗\n\n"
        "资料清单：\n- 项目规模：1000吨\n- 技术路线：待定\n"
    )
    r = parse_tech_review_result(raw)
    assert r["status"] == "需补充"
    assert r["reason"] == "缺少关键指标"
    assert "能耗指标" in r["details"]
    assert r["parse_error"] is None
    assert len(r["data_gap_checklist"]) == 2


def test_parse_tech_review_result_pass():
    raw = "校核结果：通过\n\n原因：指标齐全"
    r = parse_tech_review_result(raw)
    assert r["status"] == "通过"
    assert r["data_gap_checklist"] == []


def test_parse_tech_review_result_empty():
    r = parse_tech_review_result("")
    assert r["status"] == "不适用"
    assert r["parse_error"]


# ── llm_client 脱敏 ──
def test_mask_key():
    assert mask_key("sk-abcdef123456") == "sk***3456"
    assert mask_key("") == "(empty)"
    assert mask_key("short") == "sh***"


# ── llm_client 502/504/重试 ──
@pytest.fixture
def fast_retries(monkeypatch):
    monkeypatch.setattr(llm_mod, "RETRY_DELAYS", [0, 0, 0])


def _make_client():
    return LLMClient({"api_key": "sk-test-123456", "base_url": "http://llm.stub/v1", "model": "m"})


def test_llm_chat_nonstream(fast_retries):
    stub_calls = []

    def handler(request):
        stub_calls.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello world"}}]})

    llm_mod.set_transport(httpx.MockTransport(handler))
    c = _make_client()
    assert c.chat("hi", system_prompt="sys") == "hello world"
    # 请求头含 Authorization 但不打印 key
    assert stub_calls[0].headers["authorization"].startswith("Bearer ")


def test_llm_chat_stream_iter(fast_retries):
    sse = "data: {\"choices\":[{\"delta\":{\"content\":\"段落\"}}]}\n\n" \
          "data: {\"choices\":[{\"delta\":{\"content\":\"内容\"}}]}\n\n" \
          "data: [DONE]\n\n"
    llm_mod.set_transport(httpx.MockTransport(lambda req: httpx.Response(
        200, text=sse, headers={"content-type": "text/event-stream"}
    )))
    c = _make_client()
    chunks = list(c.chat_stream_iter([{"role": "user", "content": "x"}], temperature=0.2))
    assert chunks == ["段落", "内容"]


def test_llm_502_on_upstream_5xx(fast_retries):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(500, text="upstream error")

    llm_mod.set_transport(httpx.MockTransport(handler))
    c = _make_client()
    with pytest.raises(LLMError) as ei:
        c.chat("hi")
    assert ei.value.status_code == 502
    assert len(calls) == 4  # 1 + 3 retries


def test_llm_504_on_timeout(fast_retries):
    def handler(request):
        raise httpx.ReadTimeout("stub timeout", request=request)

    llm_mod.set_transport(httpx.MockTransport(handler))
    c = _make_client()
    with pytest.raises(LLMError) as ei:
        c.chat("hi")
    assert ei.value.status_code == 504


def test_llm_4xx_not_retried(fast_retries):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(401, text="unauthorized")

    llm_mod.set_transport(httpx.MockTransport(handler))
    c = _make_client()
    with pytest.raises(LLMError) as ei:
        c.chat("hi")
    assert ei.value.status_code == 401
    assert len(calls) == 1  # 4xx 非 429 不重试


def test_llm_missing_config_raises_422():
    with pytest.raises(LLMError) as ei:
        LLMClient({"api_key": "", "base_url": "http://x", "model": "m"})
    assert ei.value.status_code == 422


# ── writer.normalize_chapter_markdown ──
def test_normalize_chapter_markdown_heading_separation_and_skeleton():
    from engine.app.writing.writer import normalize_chapter_markdown

    # 1. 骨架匹配与无标点粘连中文断行
    raw = "### 1.4.1 主要研究结论经系统论证，本项目符合国家重大基础设施建设规划。"
    sk = "# 第一章 概述\n### 1.4.1 主要研究结论"
    res = normalize_chapter_markdown(raw, skeleton=sk)
    assert res == "### 1.4.1 主要研究结论\n\n经系统论证，本项目符合国家重大基础设施建设规划。"

    # 2. 标点紧随拆分
    raw2 = "### 1.1.1 建设地点：本项目位于武汉市。"
    assert normalize_chapter_markdown(raw2) == "### 1.1.1 建设地点\n\n本项目位于武汉市。"

    # 3. 标题与加粗/表格粘连拆解
    raw3 = "### 1.1.2 编制依据**产业指导文件**"
    assert normalize_chapter_markdown(raw3) == "### 1.1.2 编制依据\n\n**产业指导文件**"

    # 4. 表格单行 || 拆分
    raw4 = "| 指标 | 数值 || --- | --- || 投资 | 5000 |"
    norm4 = normalize_chapter_markdown(raw4)
    assert "|\n|" in norm4

    # 5. 标题与正文单换行补空行
    raw5 = "### 1.1.3 建设内容\n本项目建设内容包含泵站与涵闸。"
    assert normalize_chapter_markdown(raw5) == "### 1.1.3 建设内容\n\n本项目建设内容包含泵站与涵闸。"

    # 6. V2-T47: 引用标记行内紧随融合（消除孤立换行）
    raw6 = "根据产业指导目录。\n\n【源:产业目录.docx】\n本项目属于鼓励类投资项目。"
    res6 = normalize_chapter_markdown(raw6)
    assert "【源:产业目录.docx】。" in res6
    assert "\n\n【源:产业目录.docx】" not in res6

    # 7. V2-T47: 节首孤立无标点引导短句自动补齐标点与正文段落融合
    raw7 = (
        "### 1.1.1 建设地点\n\n"
        "本项目主要能源消耗品种为电力和天然气\n\n"
        "项目总规划用地面积 120 亩，总建筑面积约 85000 平方米。"
    )
    res7 = normalize_chapter_markdown(raw7)
    assert res7 == "### 1.1.1 建设地点\n\n本项目主要能源消耗品种为电力和天然气。项目总规划用地面积 120 亩，总建筑面积约 85000 平方米。"

    # 8. V2-T47: 节首孤立单句缺少句末标点时自动补充句号
    raw8 = "### 1.1.2 建设规模\n\n本项目年产各类高档皮革制品 500 万件\n\n### 1.1.3 建设周期"
    res8 = normalize_chapter_markdown(raw8)
    assert "### 1.1.2 建设规模\n\n本项目年产各类高档皮革制品 500 万件。\n\n### 1.1.3 建设周期" in res8

    # 9. V2-T48: 彻底消除引用后双句号及各种重复标点（[1]。。 / 【源:...】。。）
    raw9_1 = "产值达60亿元。\n\n【源:政府工作报告.docx】。随着正源牧业二期建成投产。"
    res9_1 = normalize_chapter_markdown(raw9_1)
    assert "【源:政府工作报告.docx】。随着" in res9_1
    assert "。。" not in res9_1

    raw9_2 = "核心竞争力【源:利辛县2026年政府工作报告.docx】。。在市场环境方面。"
    res9_2 = normalize_chapter_markdown(raw9_2)
    assert "【源:利辛县2026年政府工作报告.docx】。在市场环境方面" in res9_2
    assert "。。" not in res9_2

    raw9_3 = "投资规模符合规划。[1]。。资金来源已落实。"
    res9_3 = normalize_chapter_markdown(raw9_3)
    assert "投资规模符合规划[1]。资金来源已落实。" in res9_3
    assert "。。" not in res9_3

    raw9_4 = "重复标点清理测试，，包含、、多个；；标点。。"
    res9_4 = normalize_chapter_markdown(raw9_4)
    assert res9_4 == "重复标点清理测试，包含、多个；标点。"

    # 10. V2-T48: 长粘连数字小节标题与正文彻底拆分
    long_glued = "### 3.1.2 市场需求潜力国内皮革制品市场需求总体保持稳定，生态化、高品质皮化材料及成品革的市场潜力较为突出。我国是世界最大的皮革生产与消费国，皮革制品涵盖鞋面革、服装革、箱包革、沙发革等多个应用领域，年需求量长期保持在较高水平。"
    res10 = normalize_chapter_markdown(long_glued)
    assert "### 3.1.2 市场需求潜力\n\n国内皮革制品市场需求总体保持稳定" in res10

    paren_glued = "### 3.2.5 分期建设安排（如适用）项目采用一次性规划、分两期实施的安排。"
    res_paren = normalize_chapter_markdown(paren_glued)
    assert "### 3.2.5 分期建设安排（如适用）\n\n项目采用一次性规划" in res_paren

    compound_title = "### 1.1.4 投资估算与资金筹措方案"
    res_compound = normalize_chapter_markdown(compound_title)
    assert res_compound == "### 1.1.4 投资估算与资金筹措方案"


# ── rag.query_rag 智能检索词提炼 ──
def test_query_rag_composite_query(monkeypatch):
    from engine.app.writing.rag import query_rag
    from engine.app.writing import web_search

    captured_web_query = []

    def stub_search(q, max_results=5, **kwargs):
        captured_web_query.append(q)
        return "【网:权威报告】\n  http://gov.cn\n  > 摘要"

    monkeypatch.setattr(web_search, "search_gov_web", stub_search)

    res = query_rag(
        project_name="汉江水利枢纽建设工程可行性研究报告",
        query_text="第二章 项目建设背景与生态保护规划符合性",
        include_generic=False,
        include_web=True,
        topic="生态防洪保护",
        report_name="汉江水利枢纽",
    )
    assert len(captured_web_query) == 1
    q = captured_web_query[0]
    assert "汉江水利枢纽" in q
    # 验证公文噪音已被剥离
    assert "可行性研究报告" not in q
    assert "第二章" not in q
    assert "【网:权威报告】" in res


# ── templates_loader.get_writing_order & reason ──
def test_get_writing_order_derivation_from_template(monkeypatch):
    from engine.app.writing import templates_loader as tmpl

    # 模拟可研报告 11 章模板（第 1 章与第 11 章为 is_summary）
    mock_tmpl = {
        "report_type": "可行性研究报告",
        "chapters": [
            {"seq": 1, "title": "第一章 概述", "is_summary": True},
            {"seq": 2, "title": "第二章 项目建设背景和必要性", "is_summary": False},
            {"seq": 3, "title": "第三章 需求分析", "is_summary": False},
            {"seq": 4, "title": "第四章 选址", "is_summary": False},
            {"seq": 5, "title": "第五章 建设方案", "is_summary": False},
            {"seq": 6, "title": "第六章 运营方案", "is_summary": False},
            {"seq": 7, "title": "第七章 投融资方案", "is_summary": False},
            {"seq": 8, "title": "第八章 影响效果", "is_summary": False},
            {"seq": 9, "title": "第九章 风险管控", "is_summary": False},
            {"seq": 10, "title": "第十章 研究结论及建议", "is_summary": False},
            {"seq": 11, "title": "第十一章 附表附图", "is_summary": True},
        ]
    }
    monkeypatch.setattr(tmpl, "load_template", lambda rt: mock_tmpl)

    order = tmpl.get_writing_order("可行性研究报告")
    assert order == [2, 3, 4, 5, 6, 7, 8, 9, 10, 1, 11]

    reason = tmpl.get_writing_order_reason("可行性研究报告")
    assert "先完成背景、需求、选址、工程方案及投资等主体论证章节" in reason


def test_get_writing_order_explicit_config(monkeypatch):
    from engine.app.writing import templates_loader as tmpl

    mock_tmpl = {
        "report_type": "自定义报告",
        "writing_order": [3, 2, 1],
        "writing_order_reason": "自定义推荐顺序说明",
        "chapters": [
            {"seq": 1, "title": "第一章"},
            {"seq": 2, "title": "第二章"},
            {"seq": 3, "title": "第三章"},
        ]
    }
    monkeypatch.setattr(tmpl, "load_template", lambda rt: mock_tmpl)

    assert tmpl.get_writing_order("自定义报告") == [3, 2, 1]
    assert tmpl.get_writing_order_reason("自定义报告") == "自定义推荐顺序说明"


def test_get_writing_order_natural_fallback(monkeypatch):
    from engine.app.writing import templates_loader as tmpl

    monkeypatch.setattr(tmpl, "load_template", lambda rt: None)
    assert tmpl.get_writing_order("未知类型", total_chapters=5) == [1, 2, 3, 4, 5]
    assert "按照报告标准章节结构依次推进编写" in tmpl.get_writing_order_reason("未知类型")


def test_writer_build_prev_context_natural_order_and_lock():
    from engine.app.writing.writer import ChapterWriter

    writer = ChapterWriter(llm=None, report_type="可行性研究报告")
    predecessors = {
        "3": "第三章内容",
        "2": "第二章内容",
        "10": "第十章内容",
    }
    context = writer._build_prev_context(predecessors)
    # 应按 2, 3, 10 升序排列
    idx_2 = context.find("## 第 2 章")
    idx_3 = context.find("## 第 3 章")
    idx_10 = context.find("## 第 10 章")
    assert idx_2 != -1 and idx_3 != -1 and idx_10 != -1
    assert idx_2 < idx_3 < idx_10


def test_standard_three_line_table_rules_in_prompts_and_writer():
    from engine.app.writing.prompts import _BASE_WRITING_PROMPT
    from engine.app.writing.writer import _build_writing_system_prompt, ChapterWriter

    # 1. _BASE_WRITING_PROMPT 12 项规定动作三线表格检查
    assert "通用大纲 12 项规定动作标准三线表格强制规范" in _BASE_WRITING_PROMPT
    assert "主要技术经济指标表" in _BASE_WRITING_PROMPT
    assert "建设规模方案比选表" in _BASE_WRITING_PROMPT
    assert "场址方案比选表" in _BASE_WRITING_PROMPT
    assert "技术路线比选表" in _BASE_WRITING_PROMPT
    assert "关键设备比选表" in _BASE_WRITING_PROMPT
    assert "主要设备清单表" in _BASE_WRITING_PROMPT
    assert "工程方案比选表" in _BASE_WRITING_PROMPT
    assert "项目总投资与建设投资全要素估算表" in _BASE_WRITING_PROMPT
    assert "主要财务指标汇总表" in _BASE_WRITING_PROMPT
    assert "融资方案比选表" in _BASE_WRITING_PROMPT
    assert "债务清偿能力指标表" in _BASE_WRITING_PROMPT
    assert "风险评价与管控矩阵表" in _BASE_WRITING_PROMPT
    assert "对齐分隔线如 `| :--- | :---: | ---: |`" in _BASE_WRITING_PROMPT

    # 2. _build_writing_system_prompt 规则检查
    sys_prompt = _build_writing_system_prompt(report_type="可行性研究报告", chapter_title="第五章 建设方案")
    assert "12 项规定动作标准三线表" in sys_prompt

    # 3. ChapterWriter._build_chapter_write_args prompt 写作要求检查
    writer = ChapterWriter(llm=None, report_type="可行性研究报告")
    prompt, _ = writer._build_chapter_write_args(
        chapter_title="第一章 概述",
        outline_md="# 第一章 概述\n## 1.1 项目概况\n### 1.1.6 主要技术经济指标",
        predecessor_chapters={},
        rag_context="",
        topic="水利枢纽",
    )
    assert "12 项规定动作标准三线表格强制规范（最高优先级）" in prompt
    assert "严禁全篇纯文字堆砌" in prompt
    assert "内容深度与充实展开（极重要）" in prompt
    assert "全面展开实质性工程分析、技术论证" in prompt
    # 验证句数硬控制已彻底删除
    assert "句数与篇幅硬控制" not in prompt


def test_strip_markdown_tables_and_count_content_chars():
    md = (
        "# 第一章 概述\n\n"
        "## 1.1 项目概况\n\n"
        "### 1.1.1 建设地点\n\n"
        "本项目位于湖北省武汉市江夏区。\n\n"
        "### 1.1.6 主要技术经济指标\n\n"
        "| 序号 | 指标名称 | 单位 | 目标值 |\n"
        "| :--- | :---: | ---: | :--- |\n"
        "| 1 | 总库容 | 万m³ | 1500 |\n"
        "| 2 | 防洪标准 | 年一遇 | 100 |\n\n"
        "各项规划指标均符合行业编制规范要求。"
    )

    stripped = _strip_markdown_tables(md)
    assert "| 序号 |" not in stripped
    assert "| :--- |" not in stripped
    assert "| 1 |" not in stripped
    assert "本项目位于湖北省武汉市江夏区。" in stripped
    assert "各项规划指标均符合行业编制规范要求。" in stripped

    # 正文：
    # "本项目位于湖北省武汉市江夏区。" (15 中文/标点字符)
    # "各项规划指标均符合行业编制规范要求。" (18 中文/标点字符)
    # 共 15 + 18 = 33 字符
    wc = _count_content_chars(md)
    assert wc == 33


def test_ndrc_financial_table_prompt_full_elements():
    """验证教材标准全要素财务报表强化提示词规范。"""
    from engine.app.writing.prompts import _BASE_WRITING_PROMPT
    from engine.app.writing.writer import _build_writing_system_prompt

    # 1. 验证基础提示词中的全要素财务报表要求
    assert "项目总投资与建设投资全要素估算表" in _BASE_WRITING_PROMPT
    assert "建筑工程费、设备及工器具购置费、安装工程费" in _BASE_WRITING_PROMPT
    assert "基本预备费、涨价预备费、建设期利息、流动资金" in _BASE_WRITING_PROMPT
    assert "主要财务指标汇总表" in _BASE_WRITING_PROMPT
    assert "FIRR" in _BASE_WRITING_PROMPT
    assert "FNPV" in _BASE_WRITING_PROMPT
    assert "ROI" in _BASE_WRITING_PROMPT
    assert "ROE" in _BASE_WRITING_PROMPT
    assert "利息备付率（ICR）" in _BASE_WRITING_PROMPT
    assert "偿债备付率（DSCR）" in _BASE_WRITING_PROMPT

    # 2. 验证写入系统提示词中的全要素规则
    sys_prompt = _build_writing_system_prompt(report_type="可行性研究报告", chapter_title="第七章 投资估算与财务分析")
    assert "项目总投资与建设投资估算表/分年度资金计划" in sys_prompt
    assert "主要财务指标汇总" in sys_prompt
    assert "债务清偿能力指标" in sys_prompt


def test_normalize_chapter_markdown_glued_zhiku_headings():
    """验证智库专报中出现的长段粘连小节、正文引导词粘连及超长段落精准解耦。"""
    from engine.app.writing.writer import normalize_chapter_markdown

    # 1. 引导词与政策年份粘连拆分
    raw1 = "### 1. 构建多元组合的投融资工具体系在中央超长期特别国债2026年安排\n\n1600亿元专项支持的基础上，应加快形成多元组合工具箱。"
    res1 = normalize_chapter_markdown(raw1)
    assert "### 1. 构建多元组合的投融资工具体系\n\n" in res1
    assert "在中央超长期特别国债2026年安排" in res1

    # 2. 200+字超长正文直接粘连在 ### 2. 后的熔断解耦
    raw2 = "### 2. 推进非开挖与智能感知关键技术攻关超大特大城市核心城区普遍面临“无路可挖”的空间约束，应大力推广非开挖修复技术、微型隧道掘进技术、原位固化修复工艺，最大限度减少路面开挖与交通干扰。同时加快智能感知装备攻关，重点突破高精度管网泄漏监测传感器、管道内检测机器人、分布式光纤测温与声波定位系统等关键设备，提升管网运行状态的实时感知与预警能力。"
    res2 = normalize_chapter_markdown(raw2)
    assert "### 2. 推进非开挖与智能感知关键技术攻关\n\n" in res2
    assert "超大特大城市核心城区普遍面临“无路可挖”的空间约束" in res2
    # 确保没有整段标题
    assert not any(len(line) > 35 and line.startswith("### ") for line in res2.split("\n"))

    # 3. 顿号列举句子直接粘连在底座小节后拆分
    raw3 = "### 3. 建立统一管网数据标准与数字孪生底座数据分散、标准不一、共享不畅是制约智慧管网建设的基础性障碍\n\n建议由城市政府牵头制定统一标准。"
    res3 = normalize_chapter_markdown(raw3)
    assert "### 3. 建立统一管网数据标准与数字孪生底座\n\n" in res3
    assert "数据分散、标准不一、共享不畅是制约智慧管网建设的基础性障碍" in res3

    # 4. 正常纯净标题绝不拆分
    clean_h = "# 三、对策建议与政策举措\n\n## （二）强化关键要素保障与核心技术攻坚\n\n### 4. 强化专业运维人才与应急演练保障"
    res_clean = normalize_chapter_markdown(clean_h)
    assert "# 三、对策建议与政策举措" in res_clean
    assert "## （二）强化关键要素保障与核心技术攻坚" in res_clean
    assert "### 4. 强化专业运维人才与应急演练保障" in res_clean


def test_find_chapter_heading_indices_and_cn_seq_parsing():
    """验证统一抽离的大纲章边界定位与中文序号解析单一事实源。"""
    from engine.app.writing.outline import (
        find_chapter_heading_indices,
        is_placeholder_h1,
        parse_chapter_seq,
    )

    lines_h1 = [
        "# 标题（体现核心研判）",
        "# 一、总体形势",
        "## （一）宏观背景",
        "# 二、政策建议",
    ]
    assert is_placeholder_h1("标题（体现核心研判）") is True
    assert find_chapter_heading_indices(lines_h1) == [1, 3]

    lines_h2_fallback = [
        "## 【导语】核心摘要",
        "### 1. 现状",
        "## 一、存在问题",
    ]
    assert find_chapter_heading_indices(lines_h2_fallback) == [0, 2]
    assert parse_chapter_seq("第十二章 社会评价") == 12
    assert parse_chapter_seq("二十一、专项保障") == 21


def test_llm_multi_provider_compatibility_openai_gemini_anthropic():
    """验证 OpenAI o 系列推理模型、Google Gemini 与 Anthropic Claude 原生接口兼容性。"""
    import json as _json

    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = _json.loads(request.content.decode("utf-8")) if request.content else {}
        captured.append((str(request.url), dict(request.headers), body))
        if "api.anthropic.com" in str(request.url):
            if body.get("stream"):
                sse = (
                    'data: {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "先梳理框架"}}\n\n'
                    'data: {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Claude正文输出"}}\n\n'
                    'data: {"type": "message_stop"}\n\n'
                )
                return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
            return httpx.Response(200, json={"content": [{"type": "text", "text": "Claude非流式结果"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    llm_mod.set_transport(httpx.MockTransport(handler))
    try:
        # 1. OpenAI 官方根域名自动补 /v1，且自动剥离不兼容惩罚参数并转换 max_completion_tokens
        c_openai = LLMClient({"api_key": "sk-openai", "base_url": "https://api.openai.com", "model": "gpt-6-sol"})
        assert c_openai.chat("你好", frequency_penalty=0.4, presence_penalty=0.25, max_tokens=2048) == "OK"
        url_oai, _, body_oai = captured[-1]
        assert url_oai == "https://api.openai.com/v1/chat/completions"
        assert "temperature" not in body_oai
        assert "frequency_penalty" not in body_oai
        assert "presence_penalty" not in body_oai
        assert body_oai["max_completion_tokens"] == 2048

        # 2. Google Gemini 自动补 /v1beta/openai 且剥离不支持的 penalties 与 stream_options
        c_gem = LLMClient({"api_key": "AIza-test", "base_url": "https://generativelanguage.googleapis.com", "model": "gemini-3.1-pro"})
        payload_gem = c_gem._payload([{"role": "user", "content": "hi"}], 0.2, 0.4, 0.25, 0.85, None, stream=True)
        assert c_gem._url() == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
        assert "frequency_penalty" not in payload_gem
        assert "presence_penalty" not in payload_gem
        assert "stream_options" not in payload_gem

        # 3. Anthropic Claude 原生 /v1/messages（x-api-key + system 顶层提取 + 非流式/流式解析）
        c_anth = LLMClient({"api_key": "sk-ant-test", "base_url": "https://api.anthropic.com", "model": "claude-4-6-sonnet"})
        assert c_anth.chat("写一段摘要", system_prompt="你是工程专家") == "Claude非流式结果"
        url_anth, hdr_anth, body_anth = captured[-1]
        assert url_anth == "https://api.anthropic.com/v1/messages"
        assert hdr_anth.get("x-api-key") == "sk-ant-test"
        assert hdr_anth.get("anthropic-version") == "2023-06-01"
        assert body_anth["system"] == "你是工程专家"
        assert body_anth["max_tokens"] == 8192

        chunks = list(c_anth.chat_stream_iter([{"role": "user", "content": "流式测试"}]))
        assert any("先梳理框架" in ch for ch in chunks)
        assert "Claude正文输出" in chunks
    finally:
        llm_mod.set_transport(None)






def test_normalize_chapter_markdown_preserves_building_numbers_and_spaced_titles():
    """工程编号（如 1#~4# 厂房、2# 主变）及含空格短标题（如 1.3 编制 依据）不得被误拆行或破坏表格。"""
    from engine.app.writing.writer import normalize_chapter_markdown

    raw_prose = "本项目新建 1#~4# 数字化重型厂房及 2# 变配电站，单栋跨度 24 米。"
    assert normalize_chapter_markdown(raw_prose) == raw_prose

    raw_table = (
        "| 序号 | 建构筑物名称 | 结构形式 |\n"
        "| :--- | :--- | :--- |\n"
        "| 1 | 1#~4# 数字化重型厂房 | 装配式钢结构 |\n"
    )
    norm_table = normalize_chapter_markdown(raw_table)
    assert "| 1 | 1#~4# 数字化重型厂房 | 装配式钢结构 |" in norm_table
    assert "\n# 数字化重型厂房" not in norm_table

    spaced_short_h2 = "## 1.3 编制 依据"
    assert normalize_chapter_markdown(spaced_short_h2) == "## 1.3 编制 依据"

    spaced_glued_h3 = "### 1.1.1 建设地点 本项目位于芜湖高新区南区，交通便利。"
    assert (
        normalize_chapter_markdown(spaced_glued_h3)
        == "### 1.1.1 建设地点\n\n本项目位于芜湖高新区南区，交通便利。"
    )


def test_llm_402_insufficient_balance_translates_to_actionable_chinese_message(fast_retries):
    """上游返回 HTTP 402（如 DeepSeek 余额不足）时，非流式与流式均返回直观中文充值排障指引且不盲目重试。"""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            402,
            json={"error": {"message": "Insufficient Balance", "type": "invalid_request_error"}},
        )

    llm_mod.set_transport(httpx.MockTransport(handler))
    try:
        c = _make_client()
        with pytest.raises(LLMError) as ei_chat:
            c.chat("测试")
        assert ei_chat.value.status_code == 402
        assert "大模型账户余额不足（上游返回 402）" in ei_chat.value.detail
        assert "Insufficient Balance" in ei_chat.value.detail
        assert len(calls) == 1

        calls.clear()
        with pytest.raises(LLMError) as ei_stream:
            list(c.chat_stream_iter([{"role": "user", "content": "测试"}]))
        assert ei_stream.value.status_code == 402
        assert "大模型账户余额不足（上游返回 402）" in ei_stream.value.detail
        assert len(calls) == 1
    finally:
        llm_mod.set_transport(None)


def test_llm_401_masks_echoed_api_key_and_429_quota_vs_rate_limit(fast_retries):
    """401 回显明文密钥必须脱敏；429 insufficient_quota 快速失败不空等，普通 429 保持 1+3 重试。"""
    secret_key = "sk-secret-abc123456789"
    llm_mod.set_transport(
        httpx.MockTransport(
            lambda req: httpx.Response(
                401,
                json={"error": {"message": f"Incorrect API key provided: {secret_key}"}},
            )
        )
    )
    try:
        c = LLMClient({"api_key": secret_key, "base_url": "http://llm.stub/v1", "model": "m"})
        with pytest.raises(LLMError) as ei_401:
            c.chat("hi")
        assert ei_401.value.status_code == 401
        assert "API Key 无效或已失效（上游返回 401）" in ei_401.value.detail
        assert secret_key not in ei_401.value.detail
        assert "sk***6789" in ei_401.value.detail

        # 永久性配额耗尽 429：1 次即返回余额不足提示，不空等重试
        quota_calls = []

        def quota_handler(req: httpx.Request) -> httpx.Response:
            quota_calls.append(req)
            return httpx.Response(
                429,
                json={
                    "error": {
                        "message": "You exceeded your current quota, please check your billing details.",
                        "code": "insufficient_quota",
                    }
                },
            )

        llm_mod.set_transport(httpx.MockTransport(quota_handler))
        with pytest.raises(LLMError) as ei_quota:
            c.chat("hi")
        assert len(quota_calls) == 1
        assert "大模型账户余额不足（上游返回 429）" in ei_quota.value.detail

        # 瞬时速率限制 429：保持 1+3=4 次重试并映射 502
        rate_calls = []

        def rate_handler(req: httpx.Request) -> httpx.Response:
            rate_calls.append(req)
            return httpx.Response(
                429,
                json={"error": {"message": "Rate limit reached for requests", "code": "rate_limit_exceeded"}},
            )

        llm_mod.set_transport(httpx.MockTransport(rate_handler))
        with pytest.raises(LLMError) as ei_rate:
            c.chat("hi")
        assert len(rate_calls) == 4
        assert ei_rate.value.status_code == 502
        assert "触发限流（上游返回 429）" in ei_rate.value.detail
    finally:
        llm_mod.set_transport(None)


def test_all_15_templates_full_book_sequential_write_args_and_cross_chapter_lock():
    """回归 ISSUE-003：遍历全部 15 类内置报告模板，按推荐写作顺序逐章累加前序章，验证全书构建零异常且可研第 4 章准确生成跨章方案锁定。"""
    from engine.app.writing import templates_loader as tmpl
    from engine.app.writing.outline import _extract_chapter_titles
    from engine.app.writing.prompts import REPORT_TYPES
    from engine.app.writing.writer import ChapterWriter

    checked_chapters = 0
    fe_ch4_prompt = ""

    for rtype in REPORT_TYPES:
        data = tmpl.load_template(rtype)
        assert data is not None, f"内置模板缺失: {rtype}"
        outline_md = data.get("outline_md") or ""
        assert outline_md.strip(), f"内置模板大纲为空: {rtype}"

        titles = _extract_chapter_titles(outline_md)
        assert len(titles) > 0, f"未能提取任何章标题: {rtype}"
        order = tmpl.get_writing_order(rtype, total_chapters=len(titles))
        writer = ChapterWriter(llm=None, report_type=rtype)

        predecessors: dict[str, str] = {"99": "   "}  # 附带空白前序项，验证不会被误锁定
        for seq in order:
            ch_title = titles[seq]
            budget = tmpl.get_chapter_word_budget(rtype, seq)
            is_sum = tmpl.is_summary_chapter(rtype, seq)
            prompt, system = writer._build_chapter_write_args(
                chapter_title=ch_title,
                outline_md=outline_md,
                predecessor_chapters=predecessors,
                rag_context="【源:项目底稿.docx】: 总投资 12000 万元。",
                topic="某县粮食储备仓储建设项目（模拟示例）",
                report_name="某县粮食储备仓储建设项目可行性研究报告",
                chapter_budget=budget,
                is_summary=is_sum,
                chapter_seq=seq,
            )
            assert ch_title in prompt
            assert system
            checked_chapters += 1

            if rtype == "可行性研究报告" and seq == 4:
                fe_ch4_prompt = prompt

            predecessors[str(seq)] = f"# {ch_title}\n\n已完成第 {seq} 章核心论证正文。"

    assert checked_chapters >= 100
    assert "🔒 跨章方案锁定（全局约束）" in fe_ch4_prompt
    assert "第三章 项目需求分析与产出方案 → 3.2.1 建设规模方案比选" in fe_ch4_prompt
    assert "。，" not in fe_ch4_prompt


def test_no_undefined_global_symbols_in_engine_or_scripts():
    """编译期 symtable 全仓静态守卫：确保 engine/ 与 scripts/ 所有分支不存在任何未定义全局符号（根绝 NameError）。"""
    import builtins
    import pathlib
    import symtable

    repo_root = pathlib.Path(__file__).resolve().parents[2]
    allowed_builtins = set(dir(builtins)) | {
        "__file__",
        "__name__",
        "__doc__",
        "__package__",
        "__spec__",
        "__annotations__",
        "__conditional_annotations__",  # Python 3.14 PEP 649 编译器内部注解符号
    }
    undefined_hits: list[str] = []

    def _walk_table(tbl: symtable.SymbolTable, rel_file: str, parent_defs: set[str]) -> None:
        local_defs = set(parent_defs)
        for sym in tbl.get_symbols():
            if sym.is_imported() or sym.is_assigned() or sym.is_parameter() or sym.is_namespace():
                local_defs.add(sym.get_name())
        for sym in tbl.get_symbols():
            name = sym.get_name()
            if (
                sym.is_global()
                and not (sym.is_imported() or sym.is_assigned())
                and name not in local_defs
                and name not in allowed_builtins
            ):
                undefined_hits.append(
                    f"{rel_file}:{tbl.get_lineno()} (scope={tbl.get_name()}) -> undefined symbol '{name}'"
                )
        child_inherit = local_defs if tbl.get_type() != "class" else parent_defs
        for child in tbl.get_children():
            _walk_table(child, rel_file, child_inherit)

    for folder in ("engine", "scripts"):
        for py_file in sorted((repo_root / folder).rglob("*.py")):
            source = py_file.read_text(encoding="utf-8")
            top_tbl = symtable.symtable(source, str(py_file), "exec")
            _walk_table(top_tbl, str(py_file.relative_to(repo_root)), set())

    assert undefined_hits == [], "发现未定义全局符号:\n" + "\n".join(undefined_hits)
