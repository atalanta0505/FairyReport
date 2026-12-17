"""Wave 3 回归与边界测试：分块/嵌入/底稿/自洽核验/写作管线/LLM客户端/DOCX排版编译器。"""
from __future__ import annotations

import json
import time
from unittest.mock import patch

import httpx
import pytest
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt

from engine.app.config import settings
from engine.app.embedding import _is_ort_native_load_failure
from engine.app.export.docx_builder import md_to_docx
from engine.app.materials.chunking import chunk_text
from engine.app.writing import llm_client as llm_mod
from engine.app.writing.context_verifier import (
    extract_indicators_from_chapters,
    run_full_context_verification,
    verify_citation_traceability,
    verify_indicator_consistency,
    verify_upstream_downstream_coherence,
)
from engine.app.writing.llm_client import LLMClient, LLMError
from engine.app.writing.outline import _cn_to_int, _extract_chapter_titles, find_chapter_heading_indices
from engine.app.writing.rag import extract_smart_web_query, query_rag
from engine.app.writing.refs import _extract_url_for_label, global_assign_ref_numbers, strip_fabricated_labels
from engine.app.writing.web_search import is_authoritative_domain, is_authoritative_url
from engine.app.writing.writer import (
    ChapterWriter,
    clean_revised_paragraph,
    normalize_chapter_markdown,
    parse_expert_review_result,
    parse_tech_review_result,
)


# ── Wave 3A: Chunking, Embedding, Materials, Context Verifier ──


def test_chunking_fences_preamble_overlap_and_table_headers():
    doc = (
        "项目前置导语元信息：本工程位于长三角核心区。\n\n"
        "# 第一章 概述\n\n"
        "```python\n"
        "# 代码注释绝不能触发标题切分\n"
        "x = 1\n"
        "```\n\n"
        "# 第二章 数据表\n\n"
        "| 序号 | 指标名称 | 数值 |\n"
        "| --- | --- | --- |\n"
        + "".join(f"| {i} | 关键工程参数条目名称编号{i:02d} | {i * 100}万元 |\n" for i in range(1, 18))
    )
    chunks = chunk_text(doc, source_name="test.md", size=220, overlap=200)
    assert any("项目前置导语元信息" in c["text"] for c in chunks)
    assert not any(c["text"].startswith("# 代码注释") for c in chunks)
    # overlap 被钳制在 <= size // 2，绝不产生 1 字符步长爆炸
    assert len(chunks) < 20
    # 跨块拆分的表格续块均保留 Markdown 表头
    table_chunks = [c["text"] for c in chunks if "关键工程参数条目名称编号" in c["text"]]
    assert len(table_chunks) >= 2
    for tc in table_chunks:
        assert "| 序号 | 指标名称 | 数值 |" in tc


def test_embedding_ort_failure_classifier_is_narrow():
    assert _is_ort_native_load_failure(ConnectionError("network reset")) is False
    assert _is_ort_native_load_failure(TimeoutError("download timeout")) is False
    assert _is_ort_native_load_failure(PermissionError("access denied")) is False
    assert _is_ort_native_load_failure(FileNotFoundError("model missing")) is False
    assert _is_ort_native_load_failure(ImportError("DLL load failed while importing onnxruntime_pybind11_state")) is True
    err = OSError("dll init failed")
    err.winerror = 1114
    assert _is_ort_native_load_failure(err) is True


def test_materials_scan_skips_dotfiles_lockfiles_and_unchanged(client):
    client.post("/projects", json={"name": "scan_inc"})
    fdir = settings.files_dir("scan_inc")
    (fdir / "valid.md").write_text("# 标题\n\n工程总投资 8800 万元。", encoding="utf-8")
    (fdir / ".hidden.md").write_text("# 隐藏文件", encoding="utf-8")
    (fdir / "~$temp.docx").write_bytes(b"lock")

    r1 = client.post("/projects/scan_inc/materials/scan")
    assert r1.status_code == 200
    assert [x["filename"] for x in r1.json()] == ["valid.md"]

    # 二次扫描未改动文件时不再重复触发嵌入编码
    with patch("engine.app.materials.router._process_file", side_effect=AssertionError("should skip unchanged")):
        r2 = client.post("/projects/scan_inc/materials/scan")
    assert r2.status_code == 200
    assert len(r2.json()) == 1 and r2.json()[0]["status"] == "ok"


def test_materials_delete_surfaces_locked_file_error(client):
    client.post("/projects", json={"name": "del_lock"})
    fdir = settings.files_dir("del_lock")
    (fdir / "locked.md").write_text("# 锁定测试\n\n正文内容。", encoding="utf-8")
    client.post("/projects/del_lock/materials/scan")

    with patch("engine.app.materials.router.os.remove", side_effect=PermissionError("in use")):
        resp = client.delete("/projects/del_lock/materials/locked.md")
    assert resp.status_code == 409
    # DB 记录保持完好未被孤立删除
    assert len(client.get("/projects/del_lock/materials").json()) == 1


def test_context_verifier_land_units_pretax_irr_negation_and_unverified_refs():
    # 1. 建设用地全单位换算：10 公顷 = 150 亩 = 10 万平方米 = 100000 平方米
    chapters_land = {
        "1": "规划用地面积 100000 平方米，所得税前财务内部收益率 11.5%，所得税后财务内部收益率 8.9%。",
        "4": "项目净用地面积 150 亩，税前内部收益率 11.5%，所得税后内部收益率 8.9%。",
    }
    ext = extract_indicators_from_chapters(chapters_land)
    assert abs(ext["建设用地"][0]["std_val"] - 150.0) < 0.01
    assert "所得税前财务内部收益率" in ext and "财务内部收益率" in ext
    items = verify_indicator_consistency(ext)
    assert not [x for x in items if x.status == "conflict"]

    # 2. 可行性否定与“可行性研究”误判防线
    conflict_chs = {
        "1": "第一章总论：经初步论证本项目切实可行。",
        "2": "第二章方案：规模合理。",
        "3": "第三章结论：经复核财务净现值为负，本项目总体不可行。",
    }
    logic_items = verify_upstream_downstream_coherence(conflict_chs)
    assert any(x.status == "conflict" and "矛盾" in x.title for x in logic_items)

    title_only_chs = {
        "1": "本报告为某项目可行性研究报告总论。",
        "2": "本节为可行性分析框架。",
    }
    assert not any("呼应自洽" in x.title for x in verify_upstream_downstream_coherence(title_only_chs))

    # 3. 核查未匹配项目底稿的编造 【源:...】
    cit_items = verify_citation_traceability(
        {"1": "数据来源【源:真实底稿.docx】与【源:编造文件.pdf】。"},
        project_materials=["真实底稿.docx"],
    )
    assert any(x.status == "warning" and "未匹配到项目底稿库" in x.title for x in cit_items)


# ── Wave 3B: Writing Pipeline, Review Fail-Closed, RAG, Web Search, LLM Client ──


def test_review_parsers_fail_closed_and_support_bracket_format():
    # 乱码与截断 JSON 绝不可默认“通过 85 分”
    bad_expert = parse_expert_review_result('{"status": "通过", "score": 95')
    assert bad_expert["status"] == "需补充"
    assert bad_expert["score"] == 0
    assert bad_expert["parse_error"] is not None

    garbage = parse_expert_review_result("抱歉，模型输出异常无法完成审查。")
    assert garbage["status"] == "需补充"
    assert garbage["score"] == 0
    assert garbage["parse_error"] is not None

    neg = parse_expert_review_result("【校核结果】未通过\n【原因说明】缺少前置批复")
    assert neg["status"] == "风险警告"

    # 技术审阅无冒号 【校核结果】 标准格式
    tech_bracket = (
        "【校核结果】需补充\n\n"
        "【原因说明】缺少多方案能耗比选\n\n"
        "【校核详情】方案一与方案二缺少单位能耗数值。\n\n"
        "【修改建议】补充两套工艺的 kWh/t 对比表。\n\n"
        "【需补充资料清单】\n"
        "- 项目规模：待确认日处理量\n"
        "- 指标约束：2026年能耗限额标准\n"
    )
    r_tech = parse_tech_review_result(tech_bracket)
    assert r_tech["status"] == "需补充"
    assert r_tech["parse_error"] is None
    assert len(r_tech["data_gap_checklist"]) == 2
    assert "待确认日处理量" in r_tech["data_gap_checklist"][0]

    # 技术审阅 prompt 不应再与 TECH_REVIEW_SYSTEM_PROMPT 冲突（不再要求输出 JSON）
    w = ChapterWriter(llm=None, report_type="可行性研究报告")
    tech_prompt, _ = w._build_expert_review_args("第一章 概述", "正文内容", mode="technical")
    assert "JSON" not in tech_prompt
    assert "【校核结果】" in tech_prompt

    # 技术审阅解析器兼容中文字段 JSON（BYOK 模型容错）与 Markdown 标题/括号装饰
    tech_cn_json = (
        '```json\n'
        '{"校核结果": "需补充", "原因说明": "缺少主设备能耗参数", '
        '"校核详情": ["路线完整性：缺少比选"], '
        '"修改建议": ["补充单位能耗表"], '
        '"需补充资料清单": {"项目规模": "明确年产能", "设备参数": "补充装机功率"}}\n'
        '```'
    )
    r_cn = parse_tech_review_result(tech_cn_json)
    assert r_cn["status"] == "需补充"
    assert r_cn["parse_error"] is None
    assert len(r_cn["data_gap_checklist"]) == 2
    assert any("项目规模" in x for x in r_cn["data_gap_checklist"])

    tech_md_decorated = (
        "### 【校核结果】\n需补充\n\n"
        "**【原因说明】**\n缺少工艺指标。\n\n"
        "**【需补充资料清单】（仅当结果为\"需补充\"时输出）**\n"
        "- 设备参数：主产线功率\n"
    )
    r_md = parse_tech_review_result(tech_md_decorated)
    assert r_md["status"] == "需补充"
    assert r_md["parse_error"] is None
    assert len(r_md["data_gap_checklist"]) == 1

    # 局部段落修订清理大模型偶发回显的提示词标题外壳，同时保留合法业务小节标题
    assert clean_revised_paragraph("## 待修改段落原文\n经核查总投资 12000 万元。") == "经核查总投资 12000 万元。"
    assert clean_revised_paragraph("```markdown\n## 修改后段落\n\n正文内容。\n```") == "正文内容。"
    assert clean_revised_paragraph("## 1.1 项目背景\n\n合法小节正文。") == "## 1.1 项目背景\n\n合法小节正文。"


def test_normalize_markdown_empty_table_cells_hyphen_headings_and_linear_perf():
    table_with_empty = (
        "| 序号 | 指标 | 备注 |\n"
        "| --- | --- | --- |\n"
        "| 1 | 总投资 |  |\n"
    )
    norm_tbl = normalize_chapter_markdown(table_with_empty)
    assert "| 1 | 总投资 |  |" in norm_tbl

    tech_headings = (
        "### 5.1 GB/T 50353-2013 建筑面积规范\n\n"
        "### 5.2 C++ 与 5G+AI 平台架构\n\n"
        "正文内容。"
    )
    norm_h = normalize_chapter_markdown(tech_headings)
    assert "### 5.1 GB/T 50353-2013 建筑面积规范" in norm_h
    assert "### 5.2 C++ 与 5G+AI 平台架构" in norm_h

    # ReDoS 线性性能测试：大量换行不应引发指数/三次方卡顿
    t0 = time.perf_counter()
    normalize_chapter_markdown("正文。" + ("\n" * 4000) + "尾句。")
    assert time.perf_counter() - t0 < 1.0

    # 修改指令中的“数字化”不应误触发字数约束开关
    w = ChapterWriter(llm=None, report_type="可行性研究报告")
    _, sys_mod = w._build_modify_args("原文章节内容", "请深化数字化转型方案论述", chapter_budget=3000)
    assert "3,000" in sys_mod


def test_outline_cn_to_int_hundreds_and_refs_web_security():
    assert _cn_to_int("一百") == 100
    assert _cn_to_int("一百零五") == 105
    assert _cn_to_int("一百二十三") == 123

    # refs 支持全角冒号、防短标题劫持、清理 [Z]
    rag = "【源:底稿A.docx】: 事实\n【网:国家标准规划发布通知】\n  https://www.gov.cn/a.html"
    cleaned = strip_fabricated_labels("依据【源：底稿A.docx】与【源:假.pdf】[Z]。", rag)
    assert "【源:底稿A.docx】" in cleaned
    assert "假.pdf" not in cleaned
    assert "[Z]" not in cleaned
    assert _extract_url_for_label("【网:标准】", rag_context=rag) == ""
    numbered, _ = global_assign_ref_numbers("正文【源：底稿A.docx】。")
    assert "[1]" in numbered

    # web_search 严格拦截凭证伪装、内网/回环 IP、尾点绕过、百度加密跳转
    assert not is_authoritative_url("https://gov.cn@evil.com/path")
    assert not is_authoritative_url("http://127.0.0.1/admin")
    assert not is_authoritative_url("http://169.254.169.254/latest/meta-data")
    assert not is_authoritative_url("https://www.baidu.com/link?url=abc123")
    assert not is_authoritative_domain("zhihu.com.")

    # rag 默认关闭外网检索且脱敏敏感企业名
    q = extract_smart_web_query("华东新能源科技有限公司内部机密项目可行性研究报告", "第五章 环境保护方案")
    assert "华东新能源科技有限公司" not in q
    assert "内部机密" not in q
    with patch("engine.app.writing.web_search.search_gov_web", side_effect=AssertionError("web should default off")):
        assert query_rag("", "环保方案", include_generic=False) == "（无相关参考资料）"


def test_llm_client_gpt4o_params_ssrf_and_stream_errors(monkeypatch):
    monkeypatch.setattr(llm_mod, "RETRY_DELAYS", [0, 0, 0])

    # 1. gpt-4o 在 api.openai.com 保留 temperature / max_tokens
    c4o = LLMClient({"api_key": "sk-test", "base_url": "https://api.openai.com", "model": "gpt-4o"})
    p = c4o._payload([{"role": "user", "content": "hi"}], 0.3, 0.4, 0.2, 0.9, 1024)
    assert p["temperature"] == 0.3
    assert p["max_tokens"] == 1024

    # 2. 拦截云元数据 SSRF
    with pytest.raises(LLMError) as ei_ssrf:
        LLMClient({"api_key": "sk-test", "base_url": "http://169.254.169.254/latest", "model": "m"})
    assert ei_ssrf.value.status_code == 400

    # 3. 兼容无空格 data:{...} 与流中途错误抛 LLMError
    sse_no_space = 'data:{"choices":[{"delta":{"content":"A"}}]}\n\ndata:{"error":{"message":"upstream crash"}}\n\n'
    llm_mod.set_transport(httpx.MockTransport(lambda req: httpx.Response(200, text=sse_no_space)))
    try:
        c = LLMClient({"api_key": "sk-test", "base_url": "http://llm.stub/v1", "model": "m"})
        it = c.chat_stream_iter([{"role": "user", "content": "x"}])
        assert next(it) == "A"
        with pytest.raises(LLMError) as ei_mid:
            next(it)
        assert ei_mid.value.status_code == 502
        assert "upstream crash" in ei_mid.value.detail

        # 4. 非 JSON 200 响应映射为 LLMError(502)
        llm_mod.set_transport(httpx.MockTransport(lambda req: httpx.Response(200, text="<html>gateway</html>")))
        with pytest.raises(LLMError) as ei_html:
            c.chat("hi")
        assert ei_html.value.status_code == 502

        # 5. ping 脱敏 URL 中的凭证
        llm_mod.set_transport(
            httpx.MockTransport(lambda req: httpx.Response(200, json={"choices": [{"message": {"content": "就绪"}}]}))
        )
        c_cred = LLMClient({"api_key": "sk-test", "base_url": "http://user:secretpass@llm.stub/v1", "model": "m"})
        ping_res = c_cred.ping()
        assert "secretpass" not in ping_res["base_url"]
    finally:
        llm_mod.set_transport(None)


def test_templates_loader_single_chapter_dedup(monkeypatch):
    from engine.app.writing import templates_loader as tmpl

    monkeypatch.setattr(
        tmpl,
        "load_template",
        lambda rt: {"chapters": [{"seq": 1, "title": "单章报告", "is_summary": True}]},
    )
    assert tmpl.get_writing_order("单章测试") == [1]


def test_stream_chapter_structured_json_framing_and_fabricated_strip(client, monkeypatch):
    monkeypatch.setattr(llm_mod, "RETRY_DELAYS", [0, 0, 0])
    chunks = ["第一段\n\n[DONE]\n\n含双换行与伪结束符", "，依据【源:不存在的假底稿.docx】结论。"]
    events = "".join(
        f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n\n" for c in chunks
    ) + "data: [DONE]\n\n"
    llm_mod.set_transport(httpx.MockTransport(lambda req: httpx.Response(200, text=events)))
    try:
        resp = client.post(
            "/writing/chapter",
            json={
                "project": "",
                "report_type": "可行性研究报告",
                "outline_md": "# 第一章 概述\n## 1.1 项目概况",
                "chapter_seq": 1,
                "stream": True,
                "llm_config": {"api_key": "sk-test", "base_url": "http://llm.stub/v1", "model": "m"},
            },
        )
        assert resp.status_code == 200
        parsed_events = [
            json.loads(line[6:])
            for line in resp.text.splitlines()
            if line.startswith("data: ") and line[6:] != "[DONE]"
        ]
        chunk_evs = [e for e in parsed_events if e.get("type") == "chunk"]
        assert len(chunk_evs) >= 2
        done_ev = next(e for e in parsed_events if e.get("type") == "done")
        assert "不存在的假底稿.docx" not in done_ev["text"]
    finally:
        llm_mod.set_transport(None)


# ── Wave 3C: DOCX Builder OOXML & Typography Hardening ──


def test_docx_builder_ooxml_order_a4_xml_sanitize_fences_and_headings(tmp_path):
    md = (
        "# 目标与任务\n\n"
        "含非法控制字符\x00\x0b\x1f的正常正文，投资额在 $100 至 $200 美元区间，计算 3 * 4 * 5 = 60。\n\n"
        "行内带块级公式测试 $$E = mc^2$$ 后方正文绝不丢失。\n\n"
        "## 2.1 区域项目工程概况\n\n"
        "### 5.1 GB/T 50353-2013 规范要求\n\n"
        "### 5.2 C++ 与 5G+AI 平台\n\n"
        "[1] 正文中以编号开头的普通段落不应被识别为参考文献条目。\n\n"
        "```python\n"
        "# 代码注释不应进入目录\n"
        "val = '$$not_a_formula$$'\n"
        "```\n\n"
        "```mermaid\n"
        "flowchart LR\n"
        "  A[入口|含竖线标签] --> B[出口]\n"
        "```\n\n"
        "```mermaid\n"
        "sequenceDiagram\n"
        "  用户->>引擎: 发起请求\n"
        "```\n\n"
        "| 指标 | 数值 |\n"
        "| :--- | ---: |\n"
        "| 投资 | 5000 |\n\n"
        "> 引用段落检验边框与底纹 schema 顺序。\n\n"
        "# 参考文献\n\n"
        "[1] [项目资料] 立项文件.docx.\n"
    )
    out = str(tmp_path / "wave3_hardened.docx")
    md_to_docx(md, out, title="测试\x00报告", include_cover=False, include_toc=True)

    doc = Document(out)
    # 1. A4 尺寸（21.0×29.7cm）与 include_cover=False + include_toc=True 正确创建正文独立节
    assert len(doc.sections) == 3
    for sec in doc.sections:
        assert abs(sec.page_width.cm - 21.0) < 0.05
        assert abs(sec.page_height.cm - 29.7) < 0.05

    # 2. TOC 保留“目标与任务”，排除代码块内“# 代码注释不应进入目录”，制表位为 A4 8845 dxa
    all_paras = [p.text for p in doc.paragraphs]
    all_xml = "".join(p._p.xml for p in doc.paragraphs)
    assert 'w:pos="8845"' in all_xml
    assert any("目标与任务" in t for t in all_paras)
    assert not any("代码注释不应进入目录" in t and "8845" in p._p.xml for p, t in zip(doc.paragraphs, all_paras))

    # 3. 块级公式不泄露占位符且不丢失尾随正文；代码内 $$ 保持原样；货币与乘法不误斜体
    full_text = "\n".join(all_paras)
    assert "__LATEX_DISPLAY_" not in full_text
    assert "后方正文绝不丢失" in full_text
    assert "$$not_a_formula$$" in full_text
    assert "$100 至 $200" in full_text
    assert "3 * 4 * 5 = 60" in full_text

    # 4. 工程标题保护不被误拆或篡改
    headings = [p.text for p in doc.paragraphs if p.style.name.startswith("Heading")]
    assert "2.1 区域项目工程概况" in headings
    assert "5.1 GB/T 50353-2013 规范要求" in headings
    assert "5.2 C++ 与 5G+AI 平台" in headings

    # 5. Mermaid 含 `|` 标签不拆列（6 列稳定），非 flowchart 降级为代码块
    mermaid_tbl = doc.tables[0]
    assert len(mermaid_tbl.columns) == 6
    assert any("入口|含竖线标签" in cell.text for row in mermaid_tbl.rows for cell in row.cells)
    assert "sequenceDiagram" in full_text

    # 6. 正文 [1] 保持正文缩进，仅参考文献章内 [1] 启用悬挂缩进
    body_br = next(p for p in doc.paragraphs if "普通段落不应被识别为参考文献条目" in p.text)
    assert body_br.paragraph_format.first_line_indent == Pt(24)
    ref_br = next(p for p in doc.paragraphs if "立项文件.docx" in p.text)
    assert ref_br.paragraph_format.first_line_indent == Pt(-24)

    # 7. ECMA-376 OOXML 子元素顺序与 <w:shd w:val="clear"> 校验
    for p in doc.paragraphs:
        pPr = p._p.find(qn("w:pPr"))
        if pPr is not None:
            tags = [el.tag.split("}")[-1] for el in pPr]
            if "pBdr" in tags and "jc" in tags:
                assert tags.index("pBdr") < tags.index("jc")
            if "tabs" in tags and "spacing" in tags:
                assert tags.index("tabs") < tags.index("spacing")
            shd = pPr.find(qn("w:shd"))
            if shd is not None:
                assert shd.get(qn("w:val")) == "clear"
            pBdr = pPr.find(qn("w:pBdr"))
            if pBdr is not None:
                b_tags = [el.tag.split("}")[-1] for el in pBdr]
                expected_b = [t for t in ("top", "left", "bottom", "right") if t in b_tags]
                assert b_tags == expected_b

    for sec in doc.sections:
        s_tags = [el.tag.split("}")[-1] for el in sec._sectPr]
        if "pgNumType" in s_tags and "cols" in s_tags:
            assert s_tags.index("pgNumType") < s_tags.index("cols")

    for tbl in doc.tables:
        t_tags = [el.tag.split("}")[-1] for el in tbl._tbl.tblPr]
        if "tblBorders" in t_tags and "tblLook" in t_tags:
            assert t_tags.index("tblBorders") < t_tags.index("tblLook")
        if "tblCellMar" in t_tags and "tblLook" in t_tags:
            assert t_tags.index("tblCellMar") < t_tags.index("tblLook")
        tb = tbl._tbl.tblPr.find(qn("w:tblBorders"))
        if tb is not None:
            tb_tags = [el.tag.split("}")[-1] for el in tb]
            assert tb_tags == ["top", "left", "bottom", "right", "insideH", "insideV"]
        for cell in tbl.rows[0].cells:
            shd = cell._tc.tcPr.find(qn("w:shd"))
            if shd is not None:
                assert shd.get(qn("w:val")) == "clear"
