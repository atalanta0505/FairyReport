"""
写作链路路由 — 大纲/章节/审阅/修订/提示。

- llm_config 缺字段 → 422（Pydantic 校验）
- 通用包与本地内置模板均不可用 → 409（outline/chapter 需模板与字数预算）
- chapter stream=true → SSE 透传；stream=false → JSON
- 上游 5xx/超时 → 502/504；key 不落盘（仅请求内持有）
"""
import json
import logging
import os
import shutil
import tempfile
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Path as ApiPath
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from ..config import settings, validate_project_name

_logger = logging.getLogger(__name__)
_PROJECT_LOCKS_GUARD = threading.Lock()
_PROJECT_LOCKS: dict[str, threading.RLock] = {}


def _project_lock(name: str) -> threading.RLock:
    key = (name or "").strip().lower()
    with _PROJECT_LOCKS_GUARD:
        lock = _PROJECT_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PROJECT_LOCKS[key] = lock
        return lock


def _atomic_write_text(path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
from . import templates_loader as tmpl
from .llm_client import LLMClient, LLMError
from .outline import DYNAMIC_OPINION_REPORT_TYPES, OutlineGenerator, _extract_chapter_titles
from .prompts import (
    FREQUENCY_PENALTY,
    PRESENCE_PENALTY,
    REPORT_TYPES,
    TEMPERATURE_WRITING,
    TOP_P,
)
from .rag import query_rag
from .refs import build_chapter_ref_section, extract_chapter_refs, strip_fabricated_labels
from .templates_loader import TemplatesNotInstalled
from .writer import (
    ChapterWriter,
    clean_revised_paragraph,
    normalize_chapter_markdown,
    _extract_chapter_skeleton,
    parse_expert_review_result,
    parse_tech_review_result,
)

router = APIRouter(tags=["writing"])


# ── 请求与响应模型 ──
class OutlineData(BaseModel):
    report_type: str = "可行性研究报告"
    outline_md: str = ""
    chapters: list[dict] = Field(default_factory=list)
    writing_order: list[int] = Field(default_factory=list)
    writing_order_reason: str = ""
    updated_at: str = ""


class ChaptersData(BaseModel):
    chapters: dict[str, str] = Field(default_factory=dict)
    updated_at: str = ""


class ChapterSaveRequest(BaseModel):
    text: str = ""


class ReviewsData(BaseModel):
    reviews: dict[str, dict] = Field(default_factory=dict)
    updated_at: str = ""


class ReviewSaveRequest(BaseModel):
    review: dict = Field(default_factory=dict)


class FullReviewData(BaseModel):
    summary: str = ""
    compliance_rate: int = 100
    health_status: str = "达标"  # "达标" | "待完善" | "存在重大缺陷"
    issues: list[dict] = Field(default_factory=list)
    numerical_checks: list[dict] = Field(default_factory=list)
    data_gap_checklist: list[dict | str] = Field(default_factory=list)
    chapter_evaluations: dict[str, dict] = Field(default_factory=dict)
    general_suggestions: list[str] = Field(default_factory=list)
    updated_at: str = ""


class TemplateItemOut(BaseModel):
    report_type: str
    total_words_max: int = 0
    notes: str = ""
    writing_order: list[int] = Field(default_factory=list)
    writing_order_reason: str = ""


class LLMConfig(BaseModel):
    api_key: str = Field(..., min_length=1)
    base_url: str = Field(..., min_length=1)
    model: str = Field(..., min_length=1)


class LLMTestRequest(BaseModel):
    llm_config: LLMConfig


class OutlineRequest(BaseModel):
    project: str = ""
    report_type: str
    llm_config: LLMConfig

    @field_validator("project")
    @classmethod
    def _check_project(cls, v: str) -> str:
        s = (v or "").strip()
        return validate_project_name(s) if s else ""


class ChapterRequest(BaseModel):
    project: str = ""
    report_type: str
    outline_md: str
    chapter_seq: int = Field(..., ge=1)
    stream: bool = False
    llm_config: LLMConfig
    topic: str = ""
    report_name: str = ""
    predecessor_chapters: dict = Field(default_factory=dict)
    writing_hint: str = ""
    include_web: bool = False

    @field_validator("project")
    @classmethod
    def _check_project(cls, v: str) -> str:
        s = (v or "").strip()
        return validate_project_name(s) if s else ""


class ReviewRequest(BaseModel):
    chapter_text: str
    report_type: str = ""
    chapter_title: str = ""
    mode: str = "fast"
    llm_config: LLMConfig


class ReviseRequest(BaseModel):
    chapter_text: str
    instruction: str
    llm_config: LLMConfig
    chapter_title: str = ""
    report_type: str = ""
    chapter_budget: int = 0


class ReviseParagraphRequest(BaseModel):
    paragraph_text: str
    instruction: str
    llm_config: LLMConfig
    chapter_title: str = ""
    report_type: str = "可行性研究报告"


# ── 辅助 ──
def _require_pack() -> None:
    """通用包未装 → 409。"""
    try:
        tmpl.require_installed()
    except TemplatesNotInstalled as e:
        raise HTTPException(status_code=409, detail=str(e))


def _make_llm(cfg: LLMConfig) -> LLMClient:
    try:
        return LLMClient(cfg.model_dump())
    except LLMError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


def _map_llm_error(e: LLMError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=e.detail)


def _sse_event(data: str) -> str:
    return f"data: {data}\n\n"


def _sse_json(payload: dict) -> str:
    return _sse_event(json.dumps(payload, ensure_ascii=False))


def _sse_stage(stage: str, message: str) -> str:
    return _sse_json({"type": "stage", "stage": stage, "message": message})


def _safe_project_dir(name: str):
    try:
        return settings.project_dir(name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _load_project_json(name: str, filename: str, model_cls, *, fail_on_corrupt: bool = False):
    p = _safe_project_dir(name) / filename
    with _project_lock(name):
        if p.exists():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return model_cls(**json.load(f))
            except Exception as e:
                _logger.error("读取项目数据文件 %s 损坏: %s", p, e)
                if fail_on_corrupt:
                    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
                    backup = p.with_name(f"{p.name}.corrupt.{ts}")
                    try:
                        shutil.copy2(p, backup)
                    except OSError:
                        pass
                    raise HTTPException(
                        status_code=500,
                        detail=f"项目数据文件 {filename} 已损坏，已自动备份为 {backup.name} 并阻止覆盖写入",
                    ) from e
        return model_cls()


def _save_project_json(name: str, filename: str, data):
    pdir = _safe_project_dir(name)
    with _project_lock(name):
        pdir.mkdir(parents=True, exist_ok=True)
        data.updated_at = datetime.now(timezone.utc).isoformat()
        payload = json.dumps(data.model_dump(), ensure_ascii=False, indent=2)
        _atomic_write_text(pdir / filename, payload)
        return data


def _read_outline_file(name: str) -> OutlineData:
    p = _safe_project_dir(name) / "outline.json"
    if not p.exists():
        return OutlineData()
    outline_data: OutlineData = _load_project_json(name, "outline.json", OutlineData)
    if not outline_data.writing_order and outline_data.report_type:
        try:
            outline_data.writing_order = tmpl.get_writing_order(
                outline_data.report_type, total_chapters=len(outline_data.chapters)
            )
            outline_data.writing_order_reason = tmpl.get_writing_order_reason(outline_data.report_type)
        except Exception:
            pass
    return outline_data


def _write_outline_file(name: str, data: OutlineData) -> OutlineData:
    return _save_project_json(name, "outline.json", data)


def _read_chapters_file(name: str) -> ChaptersData:
    return _load_project_json(name, "chapters.json", ChaptersData)


def _write_chapters_file(name: str, data: ChaptersData) -> ChaptersData:
    return _save_project_json(name, "chapters.json", data)


# ── 大纲持久化端点 ──
@router.get("/projects/{name}/outline", response_model=OutlineData)
def get_project_outline(name: str):
    """读取项目大纲持久化文件；不存在则返回默认空数据。"""
    return _read_outline_file(name)


@router.post("/projects/{name}/outline", response_model=OutlineData)
def save_project_outline(name: str, data: OutlineData):
    """保存项目大纲与模板类型到 outline.json。"""
    return _write_outline_file(name, data)


# ── 章节持久化端点 ──
@router.get("/projects/{name}/chapters", response_model=ChaptersData)
def get_project_chapters(name: str):
    """读取项目章节持久化数据；不存在则返回空映射。"""
    return _read_chapters_file(name)


@router.post("/projects/{name}/chapters/{seq}", response_model=ChaptersData)
def save_project_chapter(name: str, req: ChapterSaveRequest, seq: int = ApiPath(..., ge=1)):
    """保存单章 markdown 内容到 chapters.json 并原子落盘 chapters/chapter_{seq}.md。"""
    pdir = _safe_project_dir(name)
    with _project_lock(name):
        skeleton = ""
        try:
            outline_data = _read_outline_file(name)
            if outline_data.outline_md:
                skeleton = _extract_chapter_skeleton(outline_data.outline_md, seq)
        except Exception:
            pass

        cleaned_text = normalize_chapter_markdown(req.text, skeleton=skeleton)
        data = _load_project_json(name, "chapters.json", ChaptersData, fail_on_corrupt=True)
        data.chapters[str(seq)] = cleaned_text
        _write_chapters_file(name, data)

        ch_dir = pdir / "chapters"
        ch_dir.mkdir(parents=True, exist_ok=True)
        md_file = ch_dir / f"chapter_{seq}.md"
        try:
            _atomic_write_text(md_file, cleaned_text)
        except OSError as e:
            _logger.warning("写入单章 Markdown 文件失败 %s: %s", md_file, e)

        return data


@router.delete("/projects/{name}/chapters/{seq}")
def delete_project_chapter(name: str, seq: int = ApiPath(..., ge=1)):
    """从 chapters.json 中移除单章并删除对应 markdown 文件。"""
    pdir = _safe_project_dir(name)
    with _project_lock(name):
        data = _load_project_json(name, "chapters.json", ChaptersData, fail_on_corrupt=True)
        if str(seq) in data.chapters:
            del data.chapters[str(seq)]
            _write_chapters_file(name, data)

        md_file = pdir / "chapters" / f"chapter_{seq}.md"
        if md_file.exists():
            try:
                md_file.unlink()
            except OSError as e:
                _logger.warning("删除单章 Markdown 文件失败 %s: %s", md_file, e)

        return {"ok": True, "seq": seq}


# ── 专家审阅持久化辅助与端点 ──
def _read_reviews_file(name: str) -> ReviewsData:
    return _load_project_json(name, "reviews.json", ReviewsData)


def _write_reviews_file(name: str, data: ReviewsData) -> ReviewsData:
    return _save_project_json(name, "reviews.json", data)


@router.get("/projects/{name}/reviews", response_model=ReviewsData)
def get_project_reviews(name: str):
    """读取项目专家审阅持久化数据。"""
    return _read_reviews_file(name)


@router.post("/projects/{name}/reviews/{seq}", response_model=ReviewsData)
def save_project_review(name: str, req: ReviewSaveRequest, seq: int = ApiPath(..., ge=1)):
    """保存项目单章专家审阅诊断结果到 reviews.json。"""
    with _project_lock(name):
        data = _load_project_json(name, "reviews.json", ReviewsData, fail_on_corrupt=True)
        data.reviews[str(seq)] = req.review
        _write_reviews_file(name, data)
        return data


@router.delete("/projects/{name}/reviews/{seq}")
def delete_project_review(name: str, seq: int = ApiPath(..., ge=1)):
    """删除单章审阅记录。"""
    with _project_lock(name):
        data = _load_project_json(name, "reviews.json", ReviewsData, fail_on_corrupt=True)
        if str(seq) in data.reviews:
            del data.reviews[str(seq)]
            _write_reviews_file(name, data)
        return {"ok": True, "seq": seq}


# ── 全书一体化审阅总档案持久化 ──
def _read_full_review_file(name: str) -> FullReviewData:
    return _load_project_json(name, "full_review.json", FullReviewData)


def _write_full_review_file(name: str, data: FullReviewData) -> FullReviewData:
    return _save_project_json(name, "full_review.json", data)


@router.get("/projects/{name}/full_review", response_model=FullReviewData)
def get_project_full_review(name: str):
    """读取项目全书专家审阅诊断持久化数据；不存在则返回默认空数据。"""
    return _read_full_review_file(name)


@router.post("/projects/{name}/full_review", response_model=FullReviewData)
def save_project_full_review(name: str, data: FullReviewData):
    """保存项目全书专家审阅诊断总台账到 full_review.json。"""
    return _write_full_review_file(name, data)


@router.delete("/projects/{name}/full_review")
def delete_project_full_review(name: str):
    """删除全书专家审阅档案 full_review.json。"""
    p = _safe_project_dir(name) / "full_review.json"
    if p.exists():
        try:
            p.unlink()
        except Exception:
            pass
    return {"ok": True}



# ── 写作端点 ──
@router.get("/writing/templates", response_model=list[TemplateItemOut])
def list_templates():
    """返回 15 种标准投前咨询报告类型及其建议字数预算列表。"""
    items = []
    for rt in REPORT_TYPES:
        limit = tmpl.get_word_limit(rt)
        notes = tmpl.get_template_notes(rt)
        writing_order = tmpl.get_writing_order(rt)
        writing_order_reason = tmpl.get_writing_order_reason(rt)
        items.append(TemplateItemOut(
            report_type=rt,
            total_words_max=limit,
            notes=notes,
            writing_order=writing_order,
            writing_order_reason=writing_order_reason,
        ))
    return items


@router.post("/writing/outline")
def outline(req: OutlineRequest):
    """生成大纲 → outline_md + 章节列表。通用包与内置模板均不可用时返回 409。若 req.project 存在，自动落盘保存。"""
    _require_pack()
    llm = _make_llm(req.llm_config)
    gen = OutlineGenerator(llm, req.report_type, tmpl.get_word_limit(req.report_type))
    context = ""
    if req.project and req.report_type in DYNAMIC_OPINION_REPORT_TYPES:
        try:
            rag_res = query_rag(
                req.project,
                "发展现状与主要矛盾 对策建议",
                include_generic=False,
                include_web=False,
                topic=req.project,
                report_name=req.project,
                report_type=req.report_type,
            )
            if rag_res and "无相关参考资料" not in rag_res:
                context = rag_res
        except Exception:
            context = ""

    try:
        outline_md = gen.generate(report_name=req.project, context=context)
    except LLMError as e:
        raise _map_llm_error(e)

    titles = _extract_chapter_titles(outline_md)
    chapters = [{"seq": seq, "title": t} for seq, t in sorted(titles.items())]
    if not chapters and req.report_type:
        tmpl_data = tmpl.load_template(req.report_type)
        if tmpl_data and "chapters" in tmpl_data and tmpl_data["chapters"]:
            chapters = [
                {"seq": ch.get("seq", i + 1), "title": ch.get("title", "")}
                for i, ch in enumerate(tmpl_data["chapters"])
            ]
    writing_order = tmpl.get_writing_order(req.report_type, total_chapters=len(chapters))
    writing_order_reason = tmpl.get_writing_order_reason(req.report_type)

    if req.project:
        try:
            _write_outline_file(
                req.project,
                OutlineData(
                    report_type=req.report_type,
                    outline_md=outline_md,
                    chapters=chapters,
                    writing_order=writing_order,
                    writing_order_reason=writing_order_reason,
                    updated_at=datetime.now(timezone.utc).isoformat(),
                ),
            )
        except Exception:
            pass

    return {
        "outline_md": outline_md,
        "chapters": chapters,
        "writing_order": writing_order,
        "writing_order_reason": writing_order_reason,
    }


@router.post("/writing/chapter")
def chapter(req: ChapterRequest):
    """流式/非流式写作章节（含 RAG、字数预算、适用时技术分析框架）。"""
    _require_pack()
    llm = _make_llm(req.llm_config)

    # 从大纲提取章标题
    titles = _extract_chapter_titles(req.outline_md)
    chapter_title = titles.get(req.chapter_seq, f"第{req.chapter_seq}章")
    topic = req.topic or req.project

    # 字数预算与是否综述章
    chapter_budget = tmpl.get_chapter_word_budget(req.report_type, req.chapter_seq)
    is_summary = tmpl.is_summary_chapter(req.report_type, req.chapter_seq)

    writer = ChapterWriter(llm, req.report_type)

    if req.stream:
        return StreamingResponse(
            _stream_chapter(writer, llm, req, chapter_title,
                            chapter_budget, is_summary, topic),
            media_type="text/event-stream",
        )

    # 非流式 JSON
    rep_name = req.report_name or req.project
    rag_context = query_rag(
        req.project,
        chapter_title,
        include_generic=True,
        include_web=bool(req.include_web),
        topic=topic,
        report_name=rep_name,
        report_type=req.report_type,
    )
    try:
        content = writer.write_chapter(
            chapter_title, req.outline_md, req.predecessor_chapters,
            rag_context, topic, writing_hint=req.writing_hint,
            report_name=rep_name, chapter_budget=chapter_budget,
            is_summary=is_summary, chapter_seq=req.chapter_seq,
        )
        content = strip_fabricated_labels(content, rag_context)
        if content and "## 📎 本章参考资料" not in content:
            refs = extract_chapter_refs(content, rag_context=rag_context, project_name=req.project)
            ref_sec = build_chapter_ref_section(refs)
            if ref_sec:
                content = content.rstrip() + "\n\n" + ref_sec
    except LLMError as e:
        raise _map_llm_error(e)
    return {"chapter_text": content}


def _guard_sse(gen):
    """统一捕获 SSE 流生成器内的 LLMError 与未预期异常，转换为标准 JSON 错误事件（隐藏内部异常栈与路径）。"""
    try:
        yield from gen
    except LLMError as e:
        yield _sse_json({"error": e.detail, "status": e.status_code})
    except Exception:
        _logger.exception("SSE 流式写作/审阅内部异常")
        yield _sse_json({"error": "内部服务异常，请查看本地引擎日志", "status": 500})


def _stream_llm_with_buffer(llm: LLMClient, messages: list[dict], temperature: float, raw_acc: list[str]):
    """迭代大模型流输出，透传 thought 事件并将正文分片包装为 chunk 事件同时累加到 raw_acc。"""
    for chunk in llm.chat_stream_iter(messages, temperature=temperature):
        if chunk.startswith('{"type": "thought"'):
            yield _sse_event(chunk)
        else:
            raw_acc.append(chunk)
            yield _sse_json({"type": "chunk", "chunk": chunk})


def _stream_chapter(writer, llm, req, chapter_title,
                    chapter_budget, is_summary, topic):
    """SSE 生成器：阶段事件 + 思考事件 + 结构化 JSON 分片 + 剥离编造标签与规范化终态正文 + 附带URL参考资料段。"""
    def _inner():
        rag_msg = (
            "🔍 正在三源检索：工程底稿库 + 行业规程库 + 权威公开政策检索..."
            if req.include_web
            else "🔍 正在双源检索：工程底稿库 + 行业规程库（联网检索已按隐私默认关闭）..."
        )
        yield _sse_stage("rag", rag_msg)

        rep_name = getattr(req, "report_name", "") or req.project
        rag_context = query_rag(
            req.project,
            chapter_title,
            include_generic=True,
            include_web=bool(req.include_web),
            topic=topic,
            report_name=rep_name,
            report_type=getattr(req, "report_type", ""),
        )

        yield _sse_stage("skeleton", "📋 正在提取并锁定章节全层级大纲骨架...")

        prompt, system = writer._build_chapter_write_args(
            chapter_title, req.outline_md, req.predecessor_chapters,
            rag_context, topic, writing_hint=req.writing_hint,
            report_name=rep_name, chapter_budget=chapter_budget,
            is_summary=is_summary, chapter_seq=req.chapter_seq,
        )

        yield _sse_stage("reasoning", "🧠 大模型正在深度构思与组织专业工程论证与数据表格...")

        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        full_content_parts: list[str] = []
        for chunk in llm.chat_stream_iter(
            messages, temperature=TEMPERATURE_WRITING,
            frequency_penalty=FREQUENCY_PENALTY,
            presence_penalty=PRESENCE_PENALTY,
            top_p=TOP_P,
        ):
            if chunk.startswith('{"type": "thought"'):
                yield _sse_event(chunk)
                continue
            full_content_parts.append(chunk)
            yield _sse_json({"type": "chunk", "chunk": chunk})

        raw_body = "".join(full_content_parts)
        skeleton = _extract_chapter_skeleton(req.outline_md, req.chapter_seq) if req.outline_md else ""
        cleaned_body = normalize_chapter_markdown(
            strip_fabricated_labels(raw_body, rag_context),
            skeleton=skeleton,
            strict_zhiku_headings=req.report_type in DYNAMIC_OPINION_REPORT_TYPES,
        )
        if cleaned_body and "## 📎 本章参考资料" not in cleaned_body:
            refs = extract_chapter_refs(cleaned_body, rag_context=rag_context, project_name=req.project)
            ref_sec = build_chapter_ref_section(refs)
            if ref_sec:
                yield _sse_json({"type": "chunk", "chunk": "\n\n" + ref_sec})
                cleaned_body = cleaned_body.rstrip() + "\n\n" + ref_sec

        yield _sse_json({"type": "done", "text": cleaned_body})
        yield "data: [DONE]\n\n"

    return _guard_sse(_inner())


_REVIEW_STAGE_MESSAGES = {
    "fast": "⚡ 正在执行常规快速体检：校核专有名词称谓、关键数值自洽与底线合规...",
    "compliance": "🔍 正在对照现行政策法规与行业技术规程进行专项合规校核...",
    "numeric": "🔢 正在提取并复核关键工程技术参数与投资测算自洽性...",
    "numerical": "🔢 正在提取并复核关键工程技术参数与投资测算自洽性...",
    "technical": "🛠️ 正在进行技术方案可行性与工艺路线专项审校...",
}


def _stream_review(writer: ChapterWriter, llm: LLMClient, req: ReviewRequest):
    """SSE 生成器：阶段事件 + 思考事件 + 输出 chunks + 最终解析 review 结果。"""
    def _inner():
        mode = req.mode or "fast"
        stage_msg = _REVIEW_STAGE_MESSAGES.get(
            mode, "🔍 正在对照行业编制规程与工程底稿进行全维度专家逐句诊断..."
        )
        yield _sse_stage("init", stage_msg)

        prompt, system = writer._build_expert_review_args(
            chapter_title=req.chapter_title,
            chapter_text=req.chapter_text,
            mode=mode,
        )
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]

        raw_parts: list[str] = []
        yield from _stream_llm_with_buffer(llm, messages, temperature=0.2, raw_acc=raw_parts)
        raw_buffer = "".join(raw_parts)

        parsed = (
            parse_tech_review_result(raw_buffer)
            if mode == "technical"
            else parse_expert_review_result(raw_buffer)
        )
        yield _sse_json({"type": "done", "review": parsed, "raw": raw_buffer})
        yield "data: [DONE]\n\n"

    return _guard_sse(_inner())


@router.post("/writing/review_stream")
def review_stream(req: ReviewRequest):
    """流式全维专家审阅：返回 SSE 事件流 (stage / thought / chunk / done)。"""
    llm = _make_llm(req.llm_config)
    writer = ChapterWriter(llm, report_type=req.report_type)
    return StreamingResponse(
        _stream_review(writer, llm, req),
        media_type="text/event-stream",
    )


def _stream_revise(writer: ChapterWriter, llm: LLMClient, req: ReviseRequest):
    def _inner():
        yield _sse_stage("locate", "统筹专家诊断意见与修改清单...")

        prompt, system = writer._build_modify_args(
            req.chapter_text,
            req.instruction,
            chapter_budget=req.chapter_budget,
            report_type=req.report_type,
            chapter_title=req.chapter_title,
        )
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]

        yield _sse_stage("reasoning", "AI 专家正在推演深度重构方案...")

        raw_parts: list[str] = []
        yield from _stream_llm_with_buffer(llm, messages, temperature=0.35, raw_acc=raw_parts)
        raw_buffer = "".join(raw_parts)
        normalized = normalize_chapter_markdown(raw_buffer)

        yield _sse_json({"type": "done", "revised_text": normalized, "raw": raw_buffer})
        yield "data: [DONE]\n\n"

    return _guard_sse(_inner())


@router.post("/writing/revise_stream")
def revise_stream(req: ReviseRequest):
    """流式 AI 智能修订：返回 SSE 事件流 (stage / thought / chunk / done)。"""
    llm = _make_llm(req.llm_config)
    writer = ChapterWriter(llm, report_type=req.report_type)
    return StreamingResponse(
        _stream_revise(writer, llm, req),
        media_type="text/event-stream",
    )


@router.post("/writing/revise-paragraph")
def revise_paragraph(req: ReviseParagraphRequest):
    """按指令针对局部段落执行外科手术式精准修订。"""
    llm = _make_llm(req.llm_config)
    writer = ChapterWriter(llm, report_type=req.report_type)
    try:
        revised = writer.modify_paragraph(
            req.paragraph_text,
            req.instruction,
            chapter_title=req.chapter_title,
            report_type=req.report_type,
        )
    except LLMError as e:
        raise _map_llm_error(e)
    return {"revised_paragraph": revised}


def _stream_revise_paragraph(writer: ChapterWriter, llm: LLMClient, req: ReviseParagraphRequest):
    def _inner():
        yield _sse_stage("locate", "AI 专家正在锁定目标段落并对照投资项目编制规程...")

        prompt, system = writer._build_paragraph_modify_args(
            req.paragraph_text,
            req.instruction,
            chapter_title=req.chapter_title,
            report_type=req.report_type,
        )
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]

        yield _sse_stage("reasoning", "AI 专家正在推演段落精准重构与合规表述方案...")

        raw_parts: list[str] = []
        yield from _stream_llm_with_buffer(llm, messages, temperature=0.3, raw_acc=raw_parts)
        raw_buffer = "".join(raw_parts)

        yield _sse_json({"type": "done", "revised_paragraph": clean_revised_paragraph(raw_buffer)})
        yield "data: [DONE]\n\n"

    return _guard_sse(_inner())


@router.post("/writing/revise_paragraph_stream")
def revise_paragraph_stream(req: ReviseParagraphRequest):
    """流式单段落精准重构：返回 SSE 事件流 (stage / thought / chunk / done)。"""
    llm = _make_llm(req.llm_config)
    writer = ChapterWriter(llm, report_type=req.report_type)
    return StreamingResponse(
        _stream_revise_paragraph(writer, llm, req),
        media_type="text/event-stream",
    )


@router.post("/writing/test-llm")
def test_llm_endpoint(req: LLMTestRequest):
    """发起极轻量级真实对话与额度连通性探针（提前暴露 402 账户余额不足、401 密钥无效或 404 模型不存在）。"""
    llm = _make_llm(req.llm_config)
    try:
        return llm.ping()
    except LLMError as e:
        raise _map_llm_error(e)


class OpenUrlRequest(BaseModel):
    url: str


@router.post("/writing/open-url")
def open_url_endpoint(req: OpenUrlRequest):
    """在系统默认浏览器中打开外部公网 HTTP/HTTPS 参考链接（拦截伪协议、凭证伪装、内网与控制字符）。"""
    import ipaddress
    from urllib.parse import urlparse
    import webbrowser

    u = (req.url or "").strip()
    if not u or any(ord(ch) < 32 or ch.isspace() for ch in u):
        return {"ok": False, "detail": "非法的 URL（包含控制或空白字符）"}
    parsed = urlparse(u)
    host = (parsed.hostname or "").lower().rstrip(".")
    if (
        parsed.scheme not in ("http", "https")
        or not host
        or parsed.username is not None
        or parsed.password is not None
    ):
        return {"ok": False, "detail": "非法的 URL（仅允许无凭证公网 http/https 协议）"}
    if host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal", ".localhost")):
        return {"ok": False, "detail": "禁止通过该接口打开本地或内网地址"}
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        if not ip.is_global:
            return {"ok": False, "detail": "禁止通过该接口打开非公网 IP 地址"}
    except ValueError:
        pass
    try:
        webbrowser.open(u)
        return {"ok": True, "url": u}
    except Exception as e:
        _logger.warning("打开外部网页失败: %s", e)
        raise HTTPException(status_code=500, detail="打开网页失败") from e

