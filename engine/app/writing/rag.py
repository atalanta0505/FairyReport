"""
三源知识检索 — 项目底稿库（materials vectorstore）+ 行业标准规程库（generic collection）+ 权威公开政策检索（web_search）。

三类规范引用格式：
1. 项目底稿资料 → 【源:filename】: doc
2. 行业标准规程 → 【标:标准或规程名称】: doc
3. 权威联网检索 → 【网:title】\n  URL\n  > 摘要正文

嵌入走可注入接口（engine.app.embedding.get_embedder）。
"""
from __future__ import annotations

import logging
import re

from ..config import settings
from ..embedding import LexicalHashEmbedder, get_embedder
from ..generic.store import GenericStore
from ..materials.vectorstore import ProjectVectorStore
from . import web_search
from .prompts import RAG_RESULTS_PER_SOURCE

_logger = logging.getLogger(__name__)


def extract_smart_web_query(
    project_name: str,
    chapter_title: str = "",
    report_type: str = "",
) -> str:
    """智能提炼精简联网检索关键词，剥离冗余公文噪音，生成 2~4 个高命中率关键词。

    示例：
      - ("安徽省亳州市利辛县肉牛屠宰加工项目", "第二章 建设背景与产业政策符合性")
        ➔ "利辛县 肉牛屠宰 产业政策 规划"
      - ("制革工业污水治理技改项目", "第五章 环保与水污染排放方案")
        ➔ "制革工业 环保 排放标准"
    """
    # 1. 规范化与清洗章节标题
    clean_ch = (chapter_title or "").strip()
    clean_ch = re.sub(r"^#*\s*(?:第[一二三四五六七八九十百零\d]+章|\d+(?:\.\d+)*)\s*", "", clean_ch).strip()
    clean_ch = re.sub(r"[（\(].*?[）\)]", "", clean_ch).strip()

    # 2. 剥离报告类型与公文词汇噪音
    noise_patterns = [
        r"可行性研究报告", r"初步可行性研究报告", r"可行性研究", r"项目建议书",
        r"项目申请报告", r"项目申请书", r"资金申请报告", r"社会评价报告",
        r"后评价报告", r"特许经营方案", r"项目评估报告", r"专题研究报告",
        r"投资机会研究报告", r"产业发展规划报告", r"企业发展规划报告",
        r"园区发展规划报告", r"发展规划报告", r"实施方案", r"建设方案",
        r"规划报告", r"评估报告", r"研究报告", r"建议书", r"申请报告",
        r"项目", r"工程", r"报告", r"方案",
    ]

    # 2.5 脱敏商业敏感主体与内部编号（防止外部联网搜索泄露企业/标段/涉密项目名）
    sensitive_patterns = [
        r"[\u4e00-\u9fffA-Za-z0-9]{2,20}(?:有限责任公司|股份有限公司|集团有限公司|有限公司|股份公司|集团公司)",
        r"(?:内部|保密|涉密|机密|绝密|拟收购|并购标的)[^\s，。；、]*",
        r"\b[A-Z]{2,}-\d{3,}\b",
        r"第?[一二三四五六七八九十\d]+标段",
    ]

    p_clean = (project_name or "").strip()
    for sp in sensitive_patterns:
        p_clean = re.sub(sp, " ", p_clean)
    for np in noise_patterns:
        p_clean = re.sub(np, " ", p_clean)
    p_clean = re.sub(r"\s+", " ", p_clean).strip()

    # 3. 提取项目主体关键词（区域与产业核心词）
    words = []
    if p_clean:
        p_tokens = [t.strip() for t in p_clean.split() if t.strip()]
        words.extend(p_tokens[:2])

    # 4. 根据章节主题提炼针对性检索词
    topic_words = []
    if clean_ch:
        if any(kw in clean_ch for kw in ["背景", "必要性", "政策", "规划", "符合性", "战略"]):
            topic_words.extend(["产业政策", "规划"])
        elif any(kw in clean_ch for kw in ["环保", "生态", "环境", "水污染", "大气", "固体废物", "污水", "排放"]):
            topic_words.extend(["环保", "排放标准"])
        elif any(kw in clean_ch for kw in ["节能", "能耗", "资源", "碳达峰", "碳中和"]):
            topic_words.extend(["节能标准", "能耗"])
        elif any(kw in clean_ch for kw in ["安全", "消防", "职业卫生", "应急"]):
            topic_words.extend(["安全生产", "行业规程"])
        elif any(kw in clean_ch for kw in ["技术", "工艺", "设备", "工程", "装备"]):
            topic_words.extend(["技术规范", "标准"])
        elif any(kw in clean_ch for kw in ["市场", "需求", "产能", "前景"]):
            topic_words.extend(["市场需求", "前景"])
        elif any(kw in clean_ch for kw in ["投资", "财务", "资金", "经济效益"]):
            topic_words.extend(["投资估算", "指标"])
        else:
            for np in noise_patterns:
                clean_ch = re.sub(np, " ", clean_ch)
            clean_ch = re.sub(r"\s+", " ", clean_ch).strip()
            if clean_ch:
                topic_words.append(clean_ch)
            topic_words.append("产业政策")
    else:
        topic_words.append("产业政策")

    all_tokens = []
    seen = set()
    for tok in words + topic_words:
        if tok and tok not in seen:
            seen.add(tok)
            all_tokens.append(tok)

    query = " ".join(all_tokens[:4]).strip()
    return query or (project_name or chapter_title or "产业政策规划").strip()


def _detect_collection_embed_mode(collection) -> str | None:
    """探测向量集合首条切片记录的 embed_mode 元数据（无记录或旧版未标记时返回 None）。"""
    try:
        sample = collection.get(limit=1, include=["metadatas"])
        metas = sample.get("metadatas") or []
        if metas and isinstance(metas[0], dict):
            mode = metas[0].get("embed_mode")
            return str(mode) if mode else None
    except Exception:
        pass
    return None


def _sanitize_rag_label(text: str) -> str:
    return (text or "").replace("【", "「").replace("】", "」").strip()


def _sanitize_rag_doc(text: str) -> str:
    """转义底稿/规程原文中的伪引用标签，防止混入外层引用白名单。"""
    return re.sub(r"【((?:源|标|网)[:：][^】]*)】", r"「\1」", text or "")


def query_rag(
    project_name: str,
    query_text: str,
    n_results: int = None,
    include_generic: bool = True,
    include_web: bool = False,
    topic: str = "",
    report_name: str = "",
    report_type: str = "",
) -> str:
    """三源 RAG 检索，返回格式化字符串。

    项目库 → 【源:filename】: doc
    标准规程库 → 【标:标准全称】: doc
    权威联网库 → 【网:title】\n  URL\n  > 摘要正文
    无结果 → "（无相关参考资料）"
    """
    if n_results is None:
        n_results = RAG_RESULTS_PER_SOURCE

    results: list[str] = []
    emb = None

    rep_name = report_name or project_name or ""
    # 构造项目/通用向量库精确检索词
    search_parts = []
    if rep_name:
        search_parts.append(rep_name)
    if topic and topic != rep_name:
        search_parts.append(topic)
    if query_text and query_text not in (rep_name, topic):
        search_parts.append(query_text)

    vector_query = " ".join(search_parts) if search_parts else query_text

    # ── 1. 项目底稿资料库 ──
    try:
        if project_name and settings.vector_dir(project_name).exists():
            store = ProjectVectorStore.get(
                project_name, settings.vector_dir(project_name)
            )
            if store.count() > 0:
                embedder = get_embedder()
                col_mode = _detect_collection_embed_mode(store.collection)
                proj_emb: list[float] | None = None

                # 先触发一次当前 embedder 编码（若懒加载触发无损降级，is_degraded/embed_mode 将在此更新）
                cur_vec = embedder.encode([vector_query])[0]
                cur_mode = getattr(embedder, "embed_mode", "fastembed")
                is_degraded = bool(getattr(embedder, "is_degraded", False))
                if not is_degraded:
                    emb = cur_vec

                if col_mode == "lexical_hash" and cur_mode != "lexical_hash":
                    # 兼容历史降级模式入库的项目底稿：自动对齐至词汇特征哈希空间检索
                    proj_emb = LexicalHashEmbedder().encode([vector_query])[0]
                elif col_mode in ("fastembed", None) and is_degraded:
                    _logger.warning(
                        "项目 '%s' 底稿库由神经网络向量构建（或为旧版未标记索引），当前环境降级为词汇哈希模式，已跳过跨空间检索（可点击「扫描本地资料」重建索引）",
                        project_name,
                    )
                else:
                    proj_emb = cur_vec

                if proj_emb is not None:
                    res = store.collection.query(query_embeddings=[proj_emb], n_results=n_results)
                    docs = (res.get("documents") or [[]])[0]
                    metas = (res.get("metadatas") or [[]])[0]
                    for doc, meta in zip(docs, metas):
                        meta = meta or {}
                        source = _sanitize_rag_label(meta.get("source", "项目底稿")) or "项目底稿"
                        results.append(f"【源:{source}】: {_sanitize_rag_doc(doc)}")
    except Exception as e:
        _logger.warning("项目库检索失败: %s", e)

    # ── 2. 行业标准与规程库 ──
    if include_generic:
        try:
            gen_col = GenericStore._get_collection()
            if gen_col and gen_col.count() > 0:
                embedder = get_embedder()
                if emb is None and not getattr(embedder, "is_degraded", False):
                    candidate = embedder.encode([vector_query])[0]
                    if not getattr(embedder, "is_degraded", False):
                        emb = candidate
                if getattr(embedder, "is_degraded", False):
                    _logger.warning("当前向量引擎处于纯 Python 词汇哈希降级模式，已跳过通用规程向量库跨空间检索")
                elif emb is not None:
                    res = gen_col.query(query_embeddings=[emb], n_results=n_results)
                    docs = (res.get("documents") or [[]])[0]
                    metas = (res.get("metadatas") or [[]])[0]
                    for idx, doc in enumerate(docs):
                        meta = metas[idx] if idx < len(metas) and metas[idx] else {}
                        raw_title = meta.get("title") or meta.get("name") or meta.get("source") or "行业标准与技术规程"
                        title = _sanitize_rag_label(raw_title) or "行业标准与技术规程"
                        results.append(f"【标:{title}】: {_sanitize_rag_doc(doc)}")
        except Exception as e:
            _logger.warning("通用规程库检索失败: %s", e)

    # ── 3. 百度免 Key 外部联网 RAG 检索库（仅用户显式启用时调用）──
    if include_web:
        smart_query = extract_smart_web_query(
            project_name=rep_name,
            chapter_title=query_text or topic,
            report_type=report_type,
        )
        if smart_query:
            try:
                web_content = web_search.search_gov_web(smart_query, max_results=n_results, project_name=project_name)
                if web_content and web_content.strip():
                    results.append(web_content.strip())
            except Exception as e:
                _logger.warning("百度免 Key 外部联网检索失败: %s", e)

    return "\n\n---\n\n".join(results) if results else "（无相关参考资料）"
