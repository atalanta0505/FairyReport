"""
FairyReport v1.7.0 — 全 15 类报告文体 × 7 阶段端到端（E2E）真机验证套件。

支持三轨执行：
  1. 默认确定性仿真轨（源码引擎）：
       python scripts/e2e_all_15_reports.py --report-json report_mock.json
  2. 冻结二进制真机轨（PyInstaller 产物）：
       python scripts/e2e_all_15_reports.py --engine-bin dist/.../fairyreport-engine.exe --report-json report_frozen.json
  3. 真实线上大模型轨（仅从 .env / 环境变量内存读取，永不打印或写入密钥）：
       python scripts/e2e_all_15_reports.py --live-llm --concurrency 2 --report-json report_live.json

全过程数据严格隔离于系统临时目录（tempfile.TemporaryDirectory），绝不污染仓库 data/ 或用户目录。
"""
from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
from urllib.parse import quote
import zipfile

import httpx
from docx import Document
from lxml import etree

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = REPO_ROOT / "engine" / "tests" / "fixtures"

# ECMA-376 OOXML 子元素规范顺序（与 engine/app/export/docx_builder.py 严格同步）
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

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W_PREFIX = f"{{{W_NS}}}"

E2E_PROJECT_PARAMS_FILENAME = "e2e_project_params.md"
E2E_PROJECT_PARAMS_MD = """# 新能源智能制造产业示范基地项目核心基础参数底稿

## 1. 项目概况与规模
- 项目名称：华东新能源智能制造产业示范基地（一期）项目
- 建设地点：省级高新技术产业开发区南片区
- 项目总投资：1.2 亿元（即 12000 万元），其中建设投资 10200 万元、建设期利息 300 万元、铺底流动资金 1500 万元。
- 规划用地面积：120 亩（合 8.00 公顷），土地性质为工业用地（M2）。
- 总建筑面积：4.8 万平方米，包括数字化装配厂房 3.2 万平方米、研发检测中心 1.0 万平方米及配套公辅设施 0.6 万平方米。
- 建设工期：24 个月（分土建施工、设备安装与联调试产三个阶段）。

## 2. 财务与技术经济基准指标
- 达产年营业收入：1.85 亿元（18500 万元）。
- 所得税后财务内部收益率：11.6%。
- 所得税前财务内部收益率：14.2%。
- 资本金财务内部收益率：13.8%。
- 静态投资回收期（所得税后）：7.4 年（含建设期）。
- 资金来源：企业自有资本金 4200 万元（占总投资 35%），申请政策性银行中长期贷款 7800 万元（占总投资 65%）。
"""

FABRICATED_CITATION_TAG = "【源:不存在的虚构底稿.pdf】"
VALID_CITATION_TAG = f"【源:{E2E_PROJECT_PARAMS_FILENAME}】"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _load_dotenv_into_dict(dotenv_path: Path) -> dict[str, str]:
    """轻量读取 .env 文件到内存字典（绝不打印、绝不写入日志）。"""
    out: dict[str, str] = {}
    if not dotenv_path.is_file():
        return out
    try:
        for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                v = v[1:-1]
            if k:
                out[k] = v
    except Exception:
        pass
    return out


def resolve_live_llm_config() -> dict[str, str]:
    """按优先级从系统环境变量与仓库 .env 内存解析真实大模型配置（严禁日志输出密钥）。"""
    dotenv_vals = _load_dotenv_into_dict(REPO_ROOT / ".env")

    def _get(*names: str, default: str = "") -> str:
        for n in names:
            v = (os.environ.get(n) or dotenv_vals.get(n) or "").strip()
            if v:
                return v
        return default

    api_key = _get("LLM_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY")
    base_url = _get("LLM_BASE_URL", "DEEPSEEK_BASE_URL", "OPENAI_BASE_URL")
    model = _get("LLM_MODEL", "DEEPSEEK_MODEL", "OPENAI_MODEL")

    if not base_url:
        if os.environ.get("DEEPSEEK_API_KEY") or dotenv_vals.get("DEEPSEEK_API_KEY"):
            base_url = "https://api.deepseek.com/v1"
        elif os.environ.get("OPENAI_API_KEY") or dotenv_vals.get("OPENAI_API_KEY"):
            base_url = "https://api.openai.com/v1"
        else:
            base_url = "https://api.deepseek.com/v1"

    if not model:
        if "deepseek" in base_url.lower():
            model = "deepseek-chat"
        elif "openai.com" in base_url.lower():
            model = "gpt-4o-mini"
        else:
            model = "deepseek-chat"

    if not api_key:
        raise RuntimeError(
            "未检测到真实大模型 API Key。请在仓库根目录 .env 中配置 "
            "LLM_API_KEY、LLM_BASE_URL 与 LLM_MODEL 后重试。"
        )
    return {
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
    }


def probe_health_split_tcp(
    port: int,
    expected_nonce: str,
    timeout: float = 3.0,
) -> dict[str, Any]:
    """复刻 Rust `probe_health_http`（7219252 修复后）的原始 TCP 分包读至 EOF 校验。"""
    req = (
        f"GET /health HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        f"Connection: close\r\n\r\n"
    ).encode("ascii")

    chunks: list[bytes] = []
    total_bytes = 0
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(req)
        while total_bytes < 16 * 1024:
            part = sock.recv(4096)
            if not part:
                break
            chunks.append(part)
            total_bytes += len(part)

    raw = b"".join(chunks).decode("utf-8", errors="replace")
    header_part, sep, body_part = raw.partition("\r\n\r\n")
    if not sep:
        raise AssertionError(f"/health 响应缺少 HTTP 头体分隔符: {raw!r}")
    status_line = header_part.splitlines()[0] if header_part else ""
    if " 200 " not in status_line:
        raise AssertionError(f"/health 状态行非 200: {status_line!r}")

    body_json = json.loads(body_part.strip())
    if body_json.get("status") != "ok":
        raise AssertionError(f"/health status 异常: {body_json!r}")
    if expected_nonce and body_json.get("nonce") != expected_nonce:
        raise AssertionError(
            f"/health nonce 不匹配: got={body_json.get('nonce')!r}, expected={expected_nonce!r}"
        )

    return {
        "ok": True,
        "status_line": status_line,
        "tcp_recv_frames": len(chunks),
        "total_bytes": total_bytes,
        "body": body_json,
    }


class EngineSubprocess:
    """真实本地引擎子进程托管（支持源码 Python 或冻结 fairyreport-engine.exe）。"""

    def __init__(self, engine_bin: str | None = None, *, disable_embed_fallback: bool = True) -> None:
        self.engine_bin = engine_bin
        self.disable_embed_fallback = disable_embed_fallback
        self.port = _find_free_port()
        self.auth_token = secrets.token_hex(24)
        self.instance_nonce = secrets.token_hex(16)
        self.tmp_dir_obj: tempfile.TemporaryDirectory[str] | None = None
        self.data_dir: Path | None = None
        self.log_path: Path | None = None
        self.proc: subprocess.Popen[bytes] | None = None
        self._log_fp = None
        self.startup_ms: int = 0
        self.health_probe: dict[str, Any] = {}

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def headers(self) -> dict[str, str]:
        return {"X-Engine-Token": self.auth_token}

    def __enter__(self) -> "EngineSubprocess":
        self.tmp_dir_obj = tempfile.TemporaryDirectory(prefix="fairyreport_e2e_")
        self.data_dir = Path(self.tmp_dir_obj.name) / "engine_data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = Path(self.tmp_dir_obj.name) / "engine_subprocess.log"

        env = os.environ.copy()
        env["ENGINE_DATA_DIR"] = str(self.data_dir)
        env["ENGINE_AUTH_TOKEN"] = self.auth_token
        env["ENGINE_INSTANCE_NONCE"] = self.instance_nonce
        env["FAIRYREPORT_NO_SHELL_OPEN"] = "1"
        env["ENGCONSULT_NO_SHELL_OPEN"] = "1"
        env["PYTHONUTF8"] = "1"
        if self.disable_embed_fallback:
            env["FAIRYREPORT_DISABLE_EMBED_FALLBACK"] = "1"

        if self.engine_bin:
            cmd = [str(Path(self.engine_bin).resolve()), "--host", "127.0.0.1", "--port", str(self.port)]
            cwd = str(Path(self.engine_bin).resolve().parent)
        else:
            cmd = [
                sys.executable,
                str(REPO_ROOT / "engine" / "entrypoint.py"),
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
            ]
            cwd = str(REPO_ROOT)

        self._log_fp = open(self.log_path, "wb")
        t0 = time.perf_counter()
        self.proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdout=self._log_fp,
            stderr=subprocess.STDOUT,
        )

        # 等待引擎就绪并用原始分包 TCP /health + nonce 验收
        deadline = time.perf_counter() + 90.0
        last_err: Exception | None = None
        while time.perf_counter() < deadline:
            if self.proc.poll() is not None:
                self._flush_log()
                tail = self.read_log_tail()
                raise RuntimeError(
                    f"引擎子进程提前退出 (code={self.proc.returncode})。\n日志尾部:\n{tail}"
                )
            try:
                self.health_probe = probe_health_split_tcp(
                    self.port, self.instance_nonce, timeout=2.0
                )
                self.startup_ms = int((time.perf_counter() - t0) * 1000)
                return self
            except Exception as e:
                last_err = e
                time.sleep(0.35)

        self._flush_log()
        tail = self.read_log_tail()
        self.__exit__(None, None, None)
        raise TimeoutError(f"等待引擎启动超时（90s），最后错误: {last_err}\n日志尾部:\n{tail}")

    def _flush_log(self) -> None:
        if self._log_fp:
            try:
                self._log_fp.flush()
            except Exception:
                pass

    def read_log_tail(self, max_chars: int = 3000) -> str:
        if not self.log_path or not self.log_path.is_file():
            return ""
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
            return text[-max_chars:]
        except Exception:
            return ""

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=8)
            except Exception:
                try:
                    self.proc.kill()
                    self.proc.wait(timeout=5)
                except Exception:
                    pass
        if self._log_fp:
            try:
                self._log_fp.close()
            except Exception:
                pass
            self._log_fp = None
        if self.tmp_dir_obj:
            try:
                self.tmp_dir_obj.cleanup()
            except Exception:
                # Windows 下 ChromaDB 句柄偶有毫秒级延迟释放，稍作重试
                time.sleep(0.5)
                try:
                    self.tmp_dir_obj.cleanup()
                except Exception:
                    pass
            self.tmp_dir_obj = None


class MockOpenAIServer:
    """本机真实 HTTP/SSE OpenAI 兼容仿真大模型服务端（0 费用、100% 确定性触发正负分支）。"""

    def __init__(self) -> None:
        self.port = _find_free_port()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.request_count = 0
        self._lock = threading.Lock()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def llm_config(self) -> dict[str, str]:
        return {
            "api_key": "sk-e2e-mock-deterministic-key",
            "base_url": self.base_url,
            "model": "mock-engineering-pro",
        }

    def _dispatch_content(self, messages: list[dict[str, Any]]) -> tuple[str, str]:
        """返回 (reasoning_text, content_text)。"""
        sys_text = "\n".join(str(m.get("content", "")) for m in messages if m.get("role") == "system")
        user_text = "\n".join(str(m.get("content", "")) for m in messages if m.get("role") == "user")
        combined = f"{sys_text}\n{user_text}"

        # 1. /writing/test-llm 轻量连通探针
        if "就绪" in user_text and len(user_text) < 120:
            return ("", "就绪")

        # 2. 智库专报动态大纲生成
        if "智库专报" in combined and "生成详细的大纲" in user_text:
            outline = "\n".join([
                "# 导语 / 内容摘要",
                "（一段话提纲挈领：聚焦新能源智能制造产业示范基地建设机遇，点明投资协同与要素瓶颈，提出靶向政策建议。）",
                "",
                "# 一、总体态势与基本认识",
                "## （一）新能源智能制造产业呈现高端跃升态势",
                "## （二）示范基地建设兼具产业引领与战略价值",
                "",
                "# 二、面临的突出矛盾与风险研判",
                "## （一）跨阶段资金统筹与要素保障机制不畅",
                "## （二）核心产线协同标准与配套衔接存在短板",
                "",
                "# 三、对策建议与政策举措",
                "## （一）强化全生命周期投资核算与动态监督机制",
                "## （二）完善园区级智能制造标准与供应链协同体系",
                "",
                "# 附件/附表",
                "## 附表1 示范基地核心技术经济指标对标表",
                "## 附表2 政策举措与责任分工推进清单",
            ])
            return ("正在梳理智库专报五章逻辑主线与纯中文短语小节标题。", outline)

        # 3. 单段落外科手术式精准修订
        if "## 待修改段落原文" in user_text:
            m = re.search(r"## 待修改段落原文\n([\s\S]*?)\n\n## 专家修改意见", user_text)
            orig = m.group(1).strip() if m else ""
            fixed = re.sub(r"10500\s*万元", "12000 万元（即 1.2 亿元）", orig)
            if "12000" not in fixed:
                fixed = (
                    f"经综合复核校正，本项目总投资 12000 万元（即 1.2 亿元），规划用地 120 亩，"
                    f"建设工期 24 个月，各项基准口径与底稿及前序章节完全一致{VALID_CITATION_TAG}。"
                )
            return ("正在对照专家诊断意见对目标段落执行外科手术式数值校正。", fixed)

        # 4. 整章修订
        if "## 原文" in user_text and "## 修改意见" in user_text:
            m = re.search(r"## 原文\n([\s\S]*?)\n\n## 修改意见", user_text)
            orig = m.group(1).strip() if m else ""
            fixed = re.sub(r"10500\s*万元", "12000 万元（即 1.2 亿元）", orig)
            return ("正在按专家修订清单执行整章口径统一与表述深化。", fixed)

        # 5. 专家审阅（含 technical 与 fast/full）
        if "## 待审阅正文内容" in user_text:
            is_tech = "技术方案" in sys_text and "data_gap_checklist" in sys_text and "校核结果" in sys_text
            if is_tech:
                tech_obj = {
                    "status": "需补充",
                    "reason": "检测到正文总投资口径（10500 万元）与工程底稿（1.2 亿元）不一致，且缺少关键主设备能耗参数。",
                    "details": "对照工程底稿与前序章节，总投资存在 1500 万元偏差，需同步校核设备投资估算。",
                    "suggestions": "将正文总投资 10500 万元统一修订为 12000 万元（即 1.2 亿元），并补充主产线单耗指标。",
                    "data_gap_checklist": [
                        "补充主工艺装配线装机容量与单位产值能耗参数表",
                        "核对总投资估算表与综合汇总段落的 12000 万元一致性",
                    ],
                }
                return (
                    "正在执行技术方案可行性与工艺投资口径专项校核。",
                    json.dumps(tech_obj, ensure_ascii=False, indent=2),
                )

            review_obj = {
                "status": "风险警告",
                "score": 68,
                "summary": "发现 1 处关键核心经济指标跨章节数值矛盾（总投资 10500 万元 vs 基准 1.2 亿元）。",
                "issues": [
                    {
                        "id": "ISSUE-1",
                        "severity": "error",
                        "category": "数据自洽",
                        "message": "本章总投资写为 10500 万元，与底稿及前序基准章节的 1.2 亿元（12000 万元）相差 1500 万元。",
                        "location": "综合指标核算段落",
                        "quote": "本项目总投资 10500 万元",
                        "suggestion": "请将总投资 10500 万元统一修订为 12000 万元（即 1.2 亿元），确保全书前后完全自洽。",
                    }
                ],
                "numerical_checks": [
                    {
                        "parameter": "总投资",
                        "extracted_value": "10500万元",
                        "status": "abnormal",
                        "note": "与底稿总投资 1.2 亿元（12000 万元）存在 12.5% 口径冲突",
                    },
                    {
                        "parameter": "规划用地",
                        "extracted_value": "120亩",
                        "status": "normal",
                        "note": "与底稿规划用地 120 亩一致",
                    },
                ],
                "data_gap_checklist": ["核实资金筹措分年度计划表与总投资 12000 万元勾稽关系"],
                "suggestions": "请立即修正总投资数值口径冲突，并复核全文指标一致性。",
            }
            return (
                "正在逐句比对章节正文与工程底稿核心技术经济指标。",
                json.dumps(review_obj, ensure_ascii=False, indent=2),
            )

        # 6. 章节流式撰写（区分基准章 vs 含前文的对照埋错章）
        skel_match = re.search(
            r"## 待填充的本章结构骨架（已锁定）\n([\s\S]*?)(?:\n\n## |\Z)", user_text
        )
        skeleton_lines = [
            ln.strip()
            for ln in (skel_match.group(1).splitlines() if skel_match else [])
            if ln.strip().startswith("#")
        ]
        if not skeleton_lines:
            title_m = re.search(r"请编写「(.+?)」的正文内容", user_text)
            ch_title = title_m.group(1).strip() if title_m else "第一章 概述"
            skeleton_lines = [f"# {ch_title}", "## 1.1 基本情况与核心指标"]

        is_comparison_chapter = "## 前文已完成章节" in user_text
        out_parts: list[str] = []
        leaf_indices = [
            i for i, ln in enumerate(skeleton_lines)
            if i == len(skeleton_lines) - 1
            or len(re.match(r"^#+", skeleton_lines[i + 1]).group(0)) <= len(re.match(r"^#+", ln).group(0))
        ]
        first_leaf = leaf_indices[0] if leaf_indices else 0

        for idx, heading in enumerate(skeleton_lines):
            out_parts.append(heading)
            out_parts.append("")
            if idx not in leaf_indices:
                continue

            if not is_comparison_chapter:
                if idx == first_leaf:
                    out_parts.append(
                        f"依据项目前期论证底稿与区域发展规划要求，华东新能源智能制造产业示范基地（一期）"
                        f"本项目总投资 1.2 亿元，规划用地 120 亩，总建筑面积 4.8 万平方米，"
                        f"建设工期 24 个月，所得税后财务内部收益率 11.6%，达产年营业收入 1.85 亿元"
                        f"{VALID_CITATION_TAG}。同时严格排除未经核实的外部臆测数据{FABRICATED_CITATION_TAG}。"
                    )
                    out_parts.append("")
                    out_parts.append("| 序号 | 核心指标名称 | 计量单位 | 指标数值 | 备注 |")
                    out_parts.append("| :---: | :--- | :---: | ---: | :--- |")
                    out_parts.append("| 1 | 项目总投资 | 万元 | 12000 | 含建设期利息与流动资金 |")
                    out_parts.append("| 2 | 规划用地面积 | 亩 | 120 | 工业用地 M2 |")
                    out_parts.append("| 3 | 总建筑面积 | 万㎡ | 4.80 | 含厂房与研发中心 |")
                    out_parts.append("| 4 | 建设工期 | 个月 | 24 | 三阶段统筹推进 |")
                    out_parts.append("| 5 | 达产年营业收入 | 万元 | 18500 | 正常达产年测算 |")
                    out_parts.append("")
                    out_parts.append("```mermaid")
                    out_parts.append("flowchart LR")
                    out_parts.append("    A[前期论证与立项] --> B[土建与产线建设]")
                    out_parts.append("    B --> C[联调试产与达产运营]")
                    out_parts.append("```")
                    out_parts.append("")
                else:
                    out_parts.append(
                        f"围绕本小节核心论证目标，项目坚持集约用地与绿色制造原则，依托既有园区市政基础设施，"
                        f"在规划用地 120 亩范围内优化总图布局与物流组织，保障 24 个月建设工期目标按期实现{VALID_CITATION_TAG}。"
                    )
                    out_parts.append("")
            else:
                if idx == first_leaf:
                    # 故意埋入跨章节核心数值矛盾：10500 万元 vs 基准章 1.2 亿元（12000 万元）
                    out_parts.append(
                        f"经综合汇总核算，本项目总投资 10500 万元，规划用地 120 亩，总建筑面积 4.8 万平方米，"
                        f"建设工期 24 个月，达产年营业收入 1.85 亿元{VALID_CITATION_TAG}。"
                    )
                    out_parts.append("")
                else:
                    out_parts.append(
                        f"结合前序章节论证结论，项目建设方案与区域产业规划高度契合，"
                        f"建议同步强化资金计划动态监控与工程节点闭环管理{VALID_CITATION_TAG}。"
                    )
                    out_parts.append("")

        thought = (
            "正在结合大纲骨架与前序章节汇总关键技术经济指标。"
            if is_comparison_chapter
            else "正在依托本地工程底稿与三线表规范撰写基准章节内容。"
        )
        return (thought, "\n".join(out_parts).strip())

    def __enter__(self) -> "MockOpenAIServer":
        server_ref = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return  # 静默请求日志，保持控制台整洁

            def do_GET(self) -> None:
                if self.path.rstrip("/") == "/v1/models":
                    payload = json.dumps({
                        "object": "list",
                        "data": [{"id": "mock-engineering-pro", "object": "model"}],
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_POST(self) -> None:
                if not self.path.rstrip("/").endswith("/chat/completions"):
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                req_body = json.loads(raw.decode("utf-8"))
                messages = req_body.get("messages") or []
                is_stream = bool(req_body.get("stream", False))

                with server_ref._lock:
                    server_ref.request_count += 1

                reasoning, content = server_ref._dispatch_content(messages)

                if not is_stream:
                    resp = {
                        "id": f"chatcmpl-mock-{server_ref.request_count}",
                        "object": "chat.completion",
                        "model": req_body.get("model", "mock-engineering-pro"),
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": content},
                                "finish_reason": "stop",
                            }
                        ],
                    }
                    payload = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return

                # 真实 SSE 分片推送（含 reasoning_content + content + [DONE]）
                frames: list[bytes] = []
                if reasoning:
                    chunk_r = {
                        "id": f"chatcmpl-mock-{server_ref.request_count}",
                        "object": "chat.completion.chunk",
                        "choices": [{"index": 0, "delta": {"reasoning_content": reasoning}, "finish_reason": None}],
                    }
                    frames.append(f"data: {json.dumps(chunk_r, ensure_ascii=False)}\n\n".encode("utf-8"))

                step = 64
                for i in range(0, len(content), step):
                    piece = content[i:i + step]
                    chunk_c = {
                        "id": f"chatcmpl-mock-{server_ref.request_count}",
                        "object": "chat.completion.chunk",
                        "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}],
                    }
                    frames.append(f"data: {json.dumps(chunk_c, ensure_ascii=False)}\n\n".encode("utf-8"))

                frames.append(
                    f"data: {json.dumps({'id': 'done', 'object': 'chat.completion.chunk', 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]})}\n\n".encode("utf-8")
                )
                frames.append(b"data: [DONE]\n\n")
                full_stream = b"".join(frames)

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(full_stream)))
                self.end_headers()
                self.wfile.write(full_stream)
                self.wfile.flush()

        self._httpd = ThreadingHTTPServer(("127.0.0.1", self.port), _Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread:
            self._thread.join(timeout=3)
            self._thread = None


def parse_sse_events(resp: httpx.Response) -> list[dict[str, Any]]:
    """逐行消费真实 text/event-stream SSE 响应并解析 JSON 事件（含 [DONE] 终止哨兵）。"""
    events: list[dict[str, Any]] = []
    saw_done_sentinel = False
    for raw_line in resp.iter_lines():
        if not raw_line:
            continue
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            saw_done_sentinel = True
            events.append({"type": "_sentinel_done"})
            break
        try:
            obj = json.loads(payload)
            if isinstance(obj, dict):
                events.append(obj)
        except json.JSONDecodeError:
            events.append({"type": "_raw", "raw": payload})
    if not saw_done_sentinel:
        # 检查是否存在错误事件，否则提示流被截断
        err_ev = next((e for e in events if "error" in e), None)
        if err_ev:
            raise RuntimeError(f"SSE 流返回错误事件: {err_ev}")
        raise AssertionError("SSE 流未收到终止哨兵 data: [DONE]")
    return events


def _check_child_order(elem: etree._Element, order_tuple: tuple[str, ...]) -> list[str]:
    """核验单个 OOXML 容器节点的子元素是否严格遵守 ECMA-376 Schema 序列。"""
    order_map = {name: idx for idx, name in enumerate(order_tuple)}
    violations: list[str] = []
    last_rank = -1
    last_name = ""
    for child in elem:
        if not isinstance(child.tag, str):
            continue
        local = child.tag.split("}", 1)[-1] if "}" in child.tag else child.tag
        rank = order_map.get(local)
        if rank is None:
            continue
        if rank < last_rank:
            violations.append(f"{elem.tag.split('}')[-1]}: {local} 出现在 {last_name} 之后")
        last_rank = rank
        last_name = local
    return violations


def inspect_docx_ooxml(
    docx_bytes: bytes,
    *,
    expected_title: str,
    expect_table: bool = True,
    expect_refs: bool = True,
) -> dict[str, Any]:
    """对导出 .docx 执行 6 项出版级 OOXML 深度体检。"""
    checks: dict[str, Any] = {
        "c1_zip_and_xml_valid": False,
        "c2_sections_cover_toc_no_popup": False,
        "c3_headings_no_raw_md": False,
        "c4_three_line_tables_and_mermaid": False,
        "c5_refs_numbered_no_raw_tags": False,
        "c6_ecma376_shd_and_order": False,
    }
    errors: list[str] = []

    # 1. 合法 ZIP + XML 与 python-docx 加载
    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
        bad_member = zf.testzip()
        if bad_member is not None:
            errors.append(f"ZIP CRC 校验失败: {bad_member}")
        doc_xml_bytes = zf.read("word/document.xml")
        settings_xml_bytes = zf.read("word/settings.xml") if "word/settings.xml" in zf.namelist() else b""

    doc_root = etree.fromstring(doc_xml_bytes)
    doc = Document(io.BytesIO(docx_bytes))
    checks["c1_zip_and_xml_valid"] = not errors

    # 2. 严格 3 分节（封面 / 目录 / 正文）、封面标题、TOC 域、无 updateFields 弹窗
    sec_count = len(doc.sections)
    all_para_texts = [p.text for p in doc.paragraphs]
    full_text = "\n".join(all_para_texts)
    instr_texts = [el.text or "" for el in doc_root.findall(f".//{W_PREFIX}instrText")]
    has_toc_field = any('TOC \\o "1-3"' in t for t in instr_texts)
    has_update_fields = b"updateFields" in settings_xml_bytes
    has_cover_title = bool(expected_title and expected_title in full_text)

    if sec_count != 3:
        errors.append(f"分节数异常: {sec_count} (期望 3)")
    if not has_cover_title:
        errors.append(f"封面未检测到报告标题: {expected_title!r}")
    if not has_toc_field:
        errors.append("目录页缺少原生 Word TOC 域 (TOC \\o \"1-3\")")
    if has_update_fields:
        errors.append("word/settings.xml 仍含 updateFields 弹窗触发项")
    checks["c2_sections_cover_toc_no_popup"] = (
        sec_count == 3 and has_cover_title and has_toc_field and not has_update_fields
    )

    # 3. 原生 Heading 段落完整且无裸 `# ` Markdown 标题泄露
    heading_paras = [
        p for p in doc.paragraphs
        if p.style and p.style.name and p.style.name.startswith("Heading")
    ]
    raw_md_heading_leaks = [
        p.text[:60] for p in doc.paragraphs
        if re.match(r"^\s*#{1,6}\s+\S", p.text or "")
    ]
    if len(heading_paras) < 2:
        errors.append(f"原生 Word Heading 段落过少: {len(heading_paras)}")
    if raw_md_heading_leaks:
        errors.append(f"存在未转换的裸 Markdown 标题: {raw_md_heading_leaks[:3]}")
    checks["c3_headings_no_raw_md"] = len(heading_paras) >= 2 and not raw_md_heading_leaks

    # 4. 标准三线表属性（顶底 sz=12、无竖线 insideV=none、防跨页断行 cantSplit）+ 无裸 ```mermaid 围栏
    tables = doc.tables
    table_border_ok = True
    three_line_count = 0
    for tbl in tables:
        tbl_pr = tbl._tbl.tblPr
        if tbl_pr is None:
            continue
        borders = tbl_pr.find(f"{W_PREFIX}tblBorders")
        if borders is None:
            continue
        top_el = borders.find(f"{W_PREFIX}top")
        bot_el = borders.find(f"{W_PREFIX}bottom")
        inv_el = borders.find(f"{W_PREFIX}insideV")
        if (
            top_el is not None and top_el.get(f"{W_PREFIX}sz") == "12"
            and bot_el is not None and bot_el.get(f"{W_PREFIX}sz") == "12"
            and inv_el is not None and inv_el.get(f"{W_PREFIX}val") == "none"
        ):
            three_line_count += 1
            # 核验行防跨页断行 cantSplit
            cant_splits = tbl._tbl.findall(f".//{W_PREFIX}cantSplit")
            if not cant_splits:
                table_border_ok = False
                errors.append("三线表缺少 w:cantSplit 跨页防断属性")

    raw_mermaid_leak = "```mermaid" in full_text
    if raw_mermaid_leak:
        errors.append("正文泄露未解析的 ```mermaid 代码围栏")
    if expect_table and three_line_count < 1:
        errors.append(f"未检测到符合规范的三线表 (tables={len(tables)}, three_line={three_line_count})")
    checks["c4_three_line_tables_and_mermaid"] = (
        (not expect_table or three_line_count >= 1) and table_border_ok and not raw_mermaid_leak
    )

    # 5. 引用统一编号 [1]、无残留 【源:...】 与虚构标签、文末独立《参考文献》章
    all_xml_text = "".join(doc_root.itertext())
    has_raw_source_tag = bool(re.search(r"【(?:源|材料|标|标准|规|规程|网|网络)[:：]", all_xml_text))
    has_fabricated_leak = "不存在的虚构底稿.pdf" in all_xml_text
    has_ref_heading = any(
        (p.style and p.style.name == "Heading 1" and "参考文献" in p.text)
        for p in doc.paragraphs
    )
    has_inline_ref_num = "[1]" in all_xml_text

    if has_raw_source_tag:
        errors.append("导出 Word 中残留未转换为编号的原始 【源/标/网:...】 标签")
    if has_fabricated_leak:
        errors.append("导出 Word 中泄露伪造引用标签 '不存在的虚构底稿.pdf'")
    if expect_refs and not has_ref_heading:
        errors.append("导出 Word 文末缺少独立 Heading 1《参考文献》章")
    if expect_refs and not has_inline_ref_num:
        errors.append("导出 Word 缺少顺序编号引用 [1]")
    checks["c5_refs_numbered_no_raw_tags"] = (
        not has_raw_source_tag
        and not has_fabricated_leak
        and (not expect_refs or (has_ref_heading and has_inline_ref_num))
    )

    # 6. 所有 <w:shd> 具备合法 w:val 且 pPr/sectPr/tblPr/tcPr 严格符合 ECMA-376 子元素顺序
    bad_shd = [
        etree.tostring(el, encoding="unicode")
        for el in doc_root.findall(f".//{W_PREFIX}shd")
        if not el.get(f"{W_PREFIX}val")
    ]
    order_violations: list[str] = []
    for tag_name, order_tuple in (
        ("pPr", _PPR_ORDER),
        ("sectPr", _SECTPR_ORDER),
        ("tblPr", _TBLPR_ORDER),
        ("tcPr", _TCPR_ORDER),
    ):
        for el in doc_root.findall(f".//{W_PREFIX}{tag_name}"):
            order_violations.extend(_check_child_order(el, order_tuple))

    if bad_shd:
        errors.append(f"存在缺少 w:val 属性的 <w:shd> 节点: {len(bad_shd)} 处")
    if order_violations:
        errors.append(f"存在 ECMA-376 子元素乱序: {order_violations[:5]}")
    checks["c6_ecma376_shd_and_order"] = not bad_shd and not order_violations

    return {
        "passed": all(checks.values()) and not errors,
        "checks": checks,
        "stats": {
            "sections": sec_count,
            "paragraphs": len(doc.paragraphs),
            "headings": len(heading_paras),
            "tables": len(tables),
            "three_line_tables": three_line_count,
            "size_bytes": len(docx_bytes),
        },
        "errors": errors,
    }


def run_stage0_security(
    engine: EngineSubprocess,
    llm_cfg: dict[str, str],
) -> dict[str, Any]:
    """Stage 0：分包 TCP /health + Nonce + 鉴权 401 + 跨站 Origin 403 + LLM 连通探针。"""
    res: dict[str, Any] = {
        "startup_ms": engine.startup_ms,
        "health_split_tcp": engine.health_probe,
        "passed": False,
    }
    with httpx.Client(base_url=engine.base_url, timeout=30.0) as client:
        r_no_tok = client.get("/projects")
        assert r_no_tok.status_code == 401, f"无令牌访问 /projects 应为 401，实际 {r_no_tok.status_code}"

        r_bad_tok = client.get("/projects", headers={"X-Engine-Token": "wrong-token"})
        assert r_bad_tok.status_code == 401, f"错误令牌应为 401，实际 {r_bad_tok.status_code}"

        r_evil_origin = client.post(
            "/projects",
            headers={**engine.headers(), "Origin": "https://evil.example"},
            json={"name": "evil_csrf_probe"},
        )
        assert r_evil_origin.status_code == 403, f"非法 Origin 应为 403，实际 {r_evil_origin.status_code}"

        r_ok = client.get("/projects", headers=engine.headers())
        assert r_ok.status_code == 200, f"合法令牌应为 200，实际 {r_ok.status_code}"

        r_ping = client.post(
            "/writing/test-llm",
            headers=engine.headers(),
            json={"llm_config": llm_cfg},
        )
        assert r_ping.status_code == 200, f"/writing/test-llm 失败 ({r_ping.status_code}): {r_ping.text}"
        ping_body = r_ping.json()
        assert ping_body.get("ok") is True, f"LLM 连通探针未返回 ok=True: {ping_body}"

        r_tmpl = client.get("/writing/templates", headers=engine.headers())
        assert r_tmpl.status_code == 200
        templates = r_tmpl.json()
        assert len(templates) == 15, f"内置模板数量应为 15，实际 {len(templates)}"
        for t in templates:
            assert t.get("total_words_max", 0) > 0, f"模板 {t.get('report_type')} 缺少有效字数上限"
            assert t.get("writing_order"), f"模板 {t.get('report_type')} 缺少推荐写作顺序"

    res["auth_401_no_token"] = True
    res["auth_401_bad_token"] = True
    res["cors_403_evil_origin"] = True
    res["auth_200_valid_token"] = True
    res["llm_ping"] = ping_body
    res["templates_count"] = len(templates)
    res["passed"] = True
    return res


def _choose_two_chapters(writing_order: list[int], chapters: list[dict[str, Any]]) -> tuple[int, int]:
    """从写作顺序中选出最小闭环的 2 个真实正文页（基准主体章 + 汇总对照章）。"""
    valid_seqs = [int(c["seq"]) for c in chapters if c.get("seq")]
    ordered = [s for s in writing_order if s in valid_seqs] or valid_seqs
    if len(ordered) < 2:
        raise AssertionError(f"大纲章节数不足 2 章，无法执行跨章验证: {chapters}")
    ch_base = ordered[0]
    # 优先选第 1 章（综述/总论/导语）作为汇总对照章；若基准章就是第 1 章，则选顺序中下一章
    if 1 in ordered and ch_base != 1:
        ch_comp = 1
    else:
        ch_comp = ordered[1]
    return ch_base, ch_comp


def _insert_before_ref_footer(md_text: str, extra_paragraph: str) -> str:
    """将附加段落插在章末 '## 📎 本章参考资料' 之前，避免被合并导出时的参考尾段剥离逻辑误删。"""
    marker = "## 📎 本章参考资料"
    idx = md_text.find(marker)
    if idx != -1:
        body = md_text[:idx].rstrip()
        footer = md_text[idx:].lstrip()
        return f"{body}\n\n{extra_paragraph.strip()}\n\n{footer}"
    return f"{md_text.rstrip()}\n\n{extra_paragraph.strip()}\n"


def _make_project_slug(index: int, live_llm: bool) -> str:
    prefix = "e2e_live" if live_llm else "e2e_mock"
    return f"{prefix}_r{index:02d}"


def run_single_report_e2e(
    engine: EngineSubprocess,
    llm_cfg: dict[str, str],
    report_type: str,
    index: int,
    *,
    live_llm: bool,
    full_format_ingest: bool,
    keep_exports_dir: Path | None = None,
) -> dict[str, Any]:
    """对单一报告文体执行完整 7 阶段真实 HTTP/SSE 端到端闭环验证。"""
    t_report_start = time.perf_counter()
    project_name = _make_project_slug(index, live_llm)
    proj_url = quote(project_name, safe="")
    timeout = httpx.Timeout(connect=15.0, read=240.0 if live_llm else 60.0, write=30.0, pool=30.0)

    rec: dict[str, Any] = {
        "index": index,
        "report_type": report_type,
        "project_name": project_name,
        "mode": "live_llm" if live_llm else "mock",
        "stages": {},
        "passed": False,
        "error": None,
    }

    try:
        with httpx.Client(base_url=engine.base_url, headers=engine.headers(), timeout=timeout) as client:
            # ── Stage 1: 项目创建与多格式资料解析向量入库 ──
            t0 = time.perf_counter()
            r_proj = client.post("/projects", json={"name": project_name})
            assert r_proj.status_code == 201, f"创建项目失败: {r_proj.status_code} {r_proj.text}"

            upload_items = [
                {
                    "filename": E2E_PROJECT_PARAMS_FILENAME,
                    "content_base64": base64.b64encode(E2E_PROJECT_PARAMS_MD.encode("utf-8")).decode("ascii"),
                }
            ]
            docx_fixture = FIXTURES_DIR / "sample.docx"
            if docx_fixture.is_file():
                upload_items.append({
                    "filename": "sample.docx",
                    "content_base64": base64.b64encode(docx_fixture.read_bytes()).decode("ascii"),
                })

            r_up = client.post(f"/projects/{proj_url}/materials/upload", json={"files": upload_items})
            assert r_up.status_code == 200, f"upload 失败: {r_up.status_code} {r_up.text}"
            up_results = r_up.json()
            assert all(x["status"] == "ok" and x["chunk_count"] >= 1 for x in up_results), (
                f"upload 存在失败项: {up_results}"
            )

            ingest_results: list[dict[str, Any]] = []
            scan_results: list[dict[str, Any]] = []
            if full_format_ingest:
                extra_paths = [
                    str((FIXTURES_DIR / fname).resolve())
                    for fname in ("sample.pdf", "sample.xlsx", "sample.txt")
                    if (FIXTURES_DIR / fname).is_file()
                ]
                if extra_paths:
                    r_ing = client.post(
                        f"/projects/{proj_url}/materials/ingest",
                        json={"file_paths": extra_paths},
                    )
                    assert r_ing.status_code == 200, f"ingest 失败: {r_ing.status_code} {r_ing.text}"
                    ingest_results = r_ing.json()
                    assert all(x["status"] == "ok" and x["chunk_count"] >= 1 for x in ingest_results), (
                        f"ingest 存在失败项: {ingest_results}"
                    )
                r_scan = client.post(f"/projects/{proj_url}/materials/scan")
                assert r_scan.status_code == 200, f"scan 失败: {r_scan.status_code} {r_scan.text}"
                scan_results = r_scan.json()
                assert len(scan_results) >= len(upload_items) + len(ingest_results)

            r_mats = client.get(f"/projects/{proj_url}/materials")
            assert r_mats.status_code == 200
            mats = r_mats.json()
            total_chunks = sum(int(m["chunk_count"]) for m in mats)
            assert len(mats) >= len(upload_items) and total_chunks >= 2

            rec["stages"]["s1_materials"] = {
                "passed": True,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "files_count": len(mats),
                "exts": sorted({m["ext"] for m in mats}),
                "total_chunks": total_chunks,
                "tested_ingest_and_scan": full_format_ingest,
            }

            # ── Stage 2: 模板加载与大纲生成/落盘 ──
            t0 = time.perf_counter()
            r_out = client.post(
                "/writing/outline",
                json={"project": project_name, "report_type": report_type, "llm_config": llm_cfg},
            )
            assert r_out.status_code == 200, f"大纲生成失败: {r_out.status_code} {r_out.text}"
            out_data = r_out.json()
            outline_md = out_data.get("outline_md") or ""
            chapters_meta = out_data.get("chapters") or []
            writing_order = out_data.get("writing_order") or []
            assert outline_md.strip() and len(chapters_meta) >= 3, f"大纲异常: {out_data}"

            r_out_get = client.get(f"/projects/{proj_url}/outline")
            assert r_out_get.status_code == 200
            saved_out = r_out_get.json()
            assert saved_out.get("outline_md") == outline_md
            assert saved_out.get("report_type") == report_type

            ch_base, ch_comp = _choose_two_chapters(writing_order, chapters_meta)
            title_map = {int(c["seq"]): c["title"] for c in chapters_meta}
            rec["stages"]["s2_outline"] = {
                "passed": True,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "chapters_count": len(chapters_meta),
                "writing_order": writing_order,
                "selected_pair": [ch_base, ch_comp],
                "selected_titles": [title_map.get(ch_base, ""), title_map.get(ch_comp, "")],
            }

            # ── Stage 3: 最小 2 章真实 SSE 流式撰写 + 标签清洗 + 落盘 ──
            t0 = time.perf_counter()
            topic_str = "华东新能源智能制造产业示范基地（一期）"
            live_hint_base = (
                "本次为端到端精简验证模式：请保留全部锁定的骨架标题，在各末级小节下用精炼专业工程语言撰写（全章约 450–700 字），"
                "必须明确引用底稿核心数据（项目总投资 1.2 亿元、规划用地 120 亩、总建筑面积 4.8 万平方米、建设工期 24 个月）"
                f"并紧随行内出处标记 {VALID_CITATION_TAG}，且包含 1 张标准 Markdown 三线表格。"
                if live_llm else ""
            )
            live_hint_comp = (
                "本次为端到端精简验证模式：请保留全部锁定的骨架标题，结合前序章节用精炼专业语言撰写（全章约 350–550 字），"
                f"保持核心数据与底稿一致并紧随行内出处标记 {VALID_CITATION_TAG}。"
                if live_llm else ""
            )

            def _stream_write(seq: int, predecessors: dict[str, str], hint: str) -> tuple[str, dict[str, Any]]:
                payload = {
                    "project": project_name,
                    "report_type": report_type,
                    "outline_md": outline_md,
                    "chapter_seq": seq,
                    "stream": True,
                    "llm_config": llm_cfg,
                    "topic": topic_str,
                    "report_name": f"{topic_str}{report_type}",
                    "predecessor_chapters": predecessors,
                    "writing_hint": hint,
                    "include_web": False,
                }
                with client.stream("POST", "/writing/chapter", json=payload) as resp:
                    assert resp.status_code == 200, f"章节流式写入失败 ({resp.status_code})"
                    events = parse_sse_events(resp)
                stages_seen = [e.get("stage") for e in events if e.get("type") == "stage"]
                rag_msgs = [e.get("message", "") for e in events if e.get("type") == "stage" and e.get("stage") == "rag"]
                thought_cnt = sum(1 for e in events if e.get("type") == "thought")
                chunk_cnt = sum(1 for e in events if e.get("type") == "chunk")
                done_ev = next((e for e in events if e.get("type") == "done"), None)
                assert done_ev and done_ev.get("text"), f"章节 {seq} SSE 未返回 done.text"
                assert "rag" in stages_seen and "skeleton" in stages_seen and "reasoning" in stages_seen
                assert any("联网检索已按隐私默认关闭" in m for m in rag_msgs), f"未确认离线隐私默认关闭: {rag_msgs}"
                return str(done_ev["text"]), {
                    "stages_seen": stages_seen,
                    "thought_events": thought_cnt,
                    "chunk_events": chunk_cnt,
                    "chars": len(str(done_ev["text"])),
                }

            base_text, base_sse = _stream_write(ch_base, {}, live_hint_base)
            # 仿真轨强校验：伪造标签必被剥离，真实底稿标签必保留
            assert "不存在的虚构底稿.pdf" not in base_text, "strip_fabricated_labels 未剥离伪造引用标签！"
            if not live_llm:
                assert VALID_CITATION_TAG in base_text, "基准章未保留合法底稿引用标签"
                assert base_sse["thought_events"] >= 1, "未收到思考过程 thought SSE 事件"
            else:
                # 真实 LLM 轨：若模型在偏定性章节未写出字面正则锚点，在参考尾段之前补充 1 句真实底稿基准锚点
                if not re.search(r"总投资[^\n]{0,12}(?:1\.2\s*亿元|12,?000\s*万元)", base_text):
                    base_text = _insert_before_ref_footer(
                        base_text,
                        f"依据项目基础参数底稿，本项目总投资 1.2 亿元，规划用地 120 亩，建设工期 24 个月{VALID_CITATION_TAG}。",
                    )
                if VALID_CITATION_TAG not in base_text:
                    base_text = _insert_before_ref_footer(
                        base_text,
                        f"本节核心基础参数均引自项目前期底稿{VALID_CITATION_TAG}。",
                    )

            r_save_b = client.post(f"/projects/{proj_url}/chapters/{ch_base}", json={"text": base_text})
            assert r_save_b.status_code == 200
            base_saved = r_save_b.json()["chapters"][str(ch_base)]

            comp_text, comp_sse = _stream_write(ch_comp, {str(ch_base): base_saved}, live_hint_comp)
            if live_llm:
                # 真实 LLM 轨：在参考尾段之前可控注入 1 条跨章节核心指标矛盾段，确保 Stage 4/5/6 必测真纠错与红灯➔绿灯闭环
                injected_bug_para = (
                    f"经综合汇总核算，本项目总投资 10500 万元（与前序章节及底稿基准总投资 1.2 亿元存在口径偏差），"
                    f"规划用地 120 亩，建设工期 24 个月{VALID_CITATION_TAG}。"
                )
                comp_buggy_input = _insert_before_ref_footer(comp_text, injected_bug_para)
            else:
                comp_buggy_input = comp_text

            r_save_c = client.post(f"/projects/{proj_url}/chapters/{ch_comp}", json={"text": comp_buggy_input})
            assert r_save_c.status_code == 200
            comp_saved_buggy = r_save_c.json()["chapters"][str(ch_comp)]

            r_chs = client.get(f"/projects/{proj_url}/chapters")
            assert r_chs.status_code == 200
            persisted_chs = r_chs.json()["chapters"]
            assert str(ch_base) in persisted_chs and str(ch_comp) in persisted_chs

            rec["stages"]["s3_chapters"] = {
                "passed": True,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "base_chapter": {"seq": ch_base, **base_sse},
                "comp_chapter": {"seq": ch_comp, **comp_sse},
                "fabricated_citation_stripped": "不存在的虚构底稿.pdf" not in base_saved,
                "offline_privacy_default_verified": True,
            }

            # ── Stage 4: 专家审阅发现错误（SSE + 落盘） ──
            t0 = time.perf_counter()
            with client.stream(
                "POST",
                "/writing/review_stream",
                json={
                    "chapter_text": comp_saved_buggy,
                    "report_type": report_type,
                    "chapter_title": title_map.get(ch_comp, f"第{ch_comp}章"),
                    "mode": "fast",
                    "llm_config": llm_cfg,
                },
            ) as resp:
                assert resp.status_code == 200, f"review_stream 失败 ({resp.status_code})"
                rev_events = parse_sse_events(resp)
            rev_done = next((e for e in rev_events if e.get("type") == "done"), None)
            assert rev_done and isinstance(rev_done.get("review"), dict), "审阅流未返回结构化 review"
            review_obj = rev_done["review"]
            assert review_obj.get("parse_error") is None, f"审阅解析出错: {review_obj.get('parse_error')}"
            issues = review_obj.get("issues") or []
            assert len(issues) >= 1, f"审阅未发现埋入的数值矛盾错误: {review_obj}"
            if not live_llm:
                assert review_obj.get("status") != "通过"
                assert any(i.get("severity") == "error" for i in issues)

            r_rev_save = client.post(
                f"/projects/{proj_url}/reviews/{ch_comp}",
                json={"review": review_obj},
            )
            assert r_rev_save.status_code == 200
            r_rev_get = client.get(f"/projects/{proj_url}/reviews")
            assert r_rev_get.status_code == 200 and str(ch_comp) in r_rev_get.json()["reviews"]

            tech_review_summary = None
            if report_type in ("可行性研究报告", "初步可行性研究报告"):
                with client.stream(
                    "POST",
                    "/writing/review_stream",
                    json={
                        "chapter_text": comp_saved_buggy,
                        "report_type": report_type,
                        "chapter_title": title_map.get(ch_comp, f"第{ch_comp}章"),
                        "mode": "technical",
                        "llm_config": llm_cfg,
                    },
                ) as resp_t:
                    assert resp_t.status_code == 200
                    t_events = parse_sse_events(resp_t)
                t_done = next((e for e in t_events if e.get("type") == "done"), None)
                assert t_done and isinstance(t_done.get("review"), dict)
                t_rev = t_done["review"]
                assert t_rev.get("parse_error") is None, f"技术审阅解析失败: {t_rev}"
                tech_review_summary = {"status": t_rev.get("status"), "gaps": len(t_rev.get("data_gap_checklist") or [])}

            rec["stages"]["s4_review"] = {
                "passed": True,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "status": review_obj.get("status"),
                "score": review_obj.get("score"),
                "issues_count": len(issues),
                "error_issues_count": sum(1 for i in issues if i.get("severity") == "error"),
                "first_issue_message": (issues[0].get("message") or "")[:160],
                "tech_review": tech_review_summary,
            }

            # ── Stage 5: 定向精准修订修复错误 ──
            t0 = time.perf_counter()
            paragraphs = comp_saved_buggy.split("\n\n")
            bug_para_idx = next(
                (i for i, p in enumerate(paragraphs) if "10500" in p),
                -1,
            )
            assert bug_para_idx >= 0, "未在对照章中定位到含 10500 万元的待修复段落"
            bug_para_text = paragraphs[bug_para_idx]
            first_sugg = (issues[0].get("suggestion") or "").strip()
            revise_instruction = (
                f"{first_sugg} 请明确将段落中的错误数值“总投资 10500 万元”修订为“总投资 12000 万元（即 1.2 亿元）”，"
                f"删除关于口径偏差的错误表述，并保持行内引用 {VALID_CITATION_TAG} 完整。"
            ).strip()

            with client.stream(
                "POST",
                "/writing/revise_paragraph_stream",
                json={
                    "paragraph_text": bug_para_text,
                    "instruction": revise_instruction,
                    "llm_config": llm_cfg,
                    "chapter_title": title_map.get(ch_comp, f"第{ch_comp}章"),
                    "report_type": report_type,
                },
            ) as resp_p:
                assert resp_p.status_code == 200, f"revise_paragraph_stream 失败 ({resp_p.status_code})"
                p_events = parse_sse_events(resp_p)
            p_done = next((e for e in p_events if e.get("type") == "done"), None)
            assert p_done and p_done.get("revised_paragraph"), "段落修订未返回 revised_paragraph"
            revised_para = str(p_done["revised_paragraph"]).strip()
            norm_rev = revised_para.replace(",", "")
            assert "待修改段落" not in revised_para, f"局部修订泄露提示词标题外壳: {revised_para}"
            assert "10500" not in norm_rev, f"局部修订未能消除错误数值 10500: {revised_para}"
            assert ("12000" in norm_rev) or ("1.2" in norm_rev), (
                f"局部修订后缺少正确总投资数值 (12000/1.2亿): {revised_para}"
            )

            paragraphs[bug_para_idx] = revised_para
            comp_fixed_text = "\n\n".join(paragraphs)

            # 对代表文体「可行性研究报告」额外验证整章流式修订 /writing/revise_stream
            tested_full_revise = False
            if report_type == "可行性研究报告" and not live_llm:
                with client.stream(
                    "POST",
                    "/writing/revise_stream",
                    json={
                        "chapter_text": comp_saved_buggy,
                        "instruction": revise_instruction,
                        "llm_config": llm_cfg,
                        "chapter_title": title_map.get(ch_comp, f"第{ch_comp}章"),
                        "report_type": report_type,
                    },
                ) as resp_full:
                    assert resp_full.status_code == 200
                    f_events = parse_sse_events(resp_full)
                f_done = next((e for e in f_events if e.get("type") == "done"), None)
                assert f_done and "10500" not in str(f_done.get("revised_text", ""))
                tested_full_revise = True

            r_save_fixed = client.post(f"/projects/{proj_url}/chapters/{ch_comp}", json={"text": comp_fixed_text})
            assert r_save_fixed.status_code == 200
            comp_saved_fixed = r_save_fixed.json()["chapters"][str(ch_comp)]

            rec["stages"]["s5_revise"] = {
                "passed": True,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "before_snippet": bug_para_text[:160],
                "after_snippet": revised_para[:160],
                "tested_full_chapter_revise": tested_full_revise,
            }

            # ── Stage 6: 全局跨章节自洽核验（修复前红灯拦截 ➔ 修复后绿灯放行） ──
            t0 = time.perf_counter()
            r_v_before = client.post(
                "/export/verify-context",
                json={
                    "project": project_name,
                    "report_type": report_type,
                    "chapters": {str(ch_base): base_saved, str(ch_comp): comp_saved_buggy},
                },
            )
            assert r_v_before.status_code == 200, f"修复前自洽核验失败: {r_v_before.text}"
            v_before = r_v_before.json()
            assert v_before["is_consistent"] is False and v_before["conflicts_count"] >= 1, (
                f"修复前未能拦截跨章总投资矛盾！响应: {v_before}"
            )
            assert v_before["score"] < 100

            r_v_after = client.post(
                "/export/verify-context",
                json={
                    "project": project_name,
                    "report_type": report_type,
                    "chapters": {str(ch_base): base_saved, str(ch_comp): comp_saved_fixed},
                },
            )
            assert r_v_after.status_code == 200, f"修复后自洽核验失败: {r_v_after.text}"
            v_after = r_v_after.json()
            # 核验「总投资」冲突已彻底消除
            remaining_invest_conflicts = [
                it for it in (v_after.get("items") or [])
                if it.get("status") == "conflict" and "总投资" in (it.get("title") or "")
            ]
            assert not remaining_invest_conflicts, f"修复后仍残留总投资冲突: {remaining_invest_conflicts}"
            if not live_llm:
                assert v_after["is_consistent"] is True
                assert v_after["conflicts_count"] == 0
                assert v_after["score"] >= 90
            else:
                # 真实 LLM 轨要求修复后总冲突数严格下降且自洽得分显著回升；若仍有非总投资指标差异记录详情
                assert v_after["conflicts_count"] < v_before["conflicts_count"], (
                    f"修复后冲突数未减少: before={v_before['conflicts_count']}, after={v_after['conflicts_count']}"
                )

            rec["stages"]["s6_verify_context"] = {
                "passed": True,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "before": {
                    "is_consistent": v_before["is_consistent"],
                    "score": v_before["score"],
                    "conflicts_count": v_before["conflicts_count"],
                    "conflict_titles": [
                        it["title"] for it in v_before.get("items", []) if it.get("status") == "conflict"
                    ],
                },
                "after": {
                    "is_consistent": v_after["is_consistent"],
                    "score": v_after["score"],
                    "conflicts_count": v_after["conflicts_count"],
                    "conflict_titles": [
                        it["title"] for it in v_after.get("items", []) if it.get("status") == "conflict"
                    ],
                },
            }

            # ── Stage 7: DOCX/MD 导出、鉴权下载与出版级 OOXML 6 项深检 ──
            t0 = time.perf_counter()
            export_title = f"{topic_str}{report_type}"
            export_chapters = {str(ch_base): base_saved, str(ch_comp): comp_saved_fixed}

            r_docx = client.post(
                "/export/docx",
                json={
                    "project": project_name,
                    "title": export_title,
                    "report_type": report_type,
                    "chapters": export_chapters,
                    "include_refs": True,
                    "include_cover": True,
                    "include_toc": True,
                    "author_org": "自动化工程验证组",
                    "date_str": "2026年12月",
                },
            )
            assert r_docx.status_code == 200, f"DOCX 导出失败: {r_docx.status_code} {r_docx.text}"
            docx_meta = r_docx.json()
            docx_filename = docx_meta["filename"]
            assert docx_meta["size_bytes"] > 10_000

            r_md = client.post(
                "/export/md",
                json={
                    "project": project_name,
                    "title": export_title,
                    "chapters": export_chapters,
                    "include_refs": True,
                },
            )
            assert r_md.status_code == 200, f"MD 导出失败: {r_md.status_code} {r_md.text}"
            md_meta = r_md.json()
            md_filename = md_meta["filename"]
            assert md_meta["size_bytes"] > 200

            # 鉴权流式下载校验 + nosniff
            r_dl_docx = client.get(f"/export/download/{quote(docx_filename, safe='')}")
            assert r_dl_docx.status_code == 200
            assert r_dl_docx.headers.get("x-content-type-options", "").lower() == "nosniff"
            docx_bytes = r_dl_docx.content
            assert len(docx_bytes) == docx_meta["size_bytes"]

            r_dl_md = client.get(f"/export/download/{quote(md_filename, safe='')}")
            assert r_dl_md.status_code == 200
            assert r_dl_md.headers.get("x-content-type-options", "").lower() == "nosniff"
            assert len(r_dl_md.content) == md_meta["size_bytes"]

            if keep_exports_dir:
                keep_exports_dir.mkdir(parents=True, exist_ok=True)
                safe_rt = re.sub(r"[^\w\-]", "_", report_type)
                (keep_exports_dir / f"{index:02d}_{safe_rt}.docx").write_bytes(docx_bytes)

            ooxml_report = inspect_docx_ooxml(
                docx_bytes,
                expected_title=export_title,
                expect_table=(not live_llm),  # 仿真轨强制含三线表；真实轨若生成了表格则全量验边框
                expect_refs=True,
            )
            assert ooxml_report["passed"], f"OOXML 6 项深检未通过: {ooxml_report['errors']}"

            rec["stages"]["s7_export"] = {
                "passed": True,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "docx_filename": docx_filename,
                "docx_size_bytes": len(docx_bytes),
                "md_size_bytes": len(r_dl_md.content),
                "nosniff_verified": True,
                "ooxml": ooxml_report,
            }

        rec["passed"] = True
    except Exception as exc:
        rec["passed"] = False
        rec["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        rec["duration_ms"] = int((time.perf_counter() - t_report_start) * 1000)

    return rec


def main() -> int:
    parser = argparse.ArgumentParser(description="FairyReport 全 15 类报告文体 7 阶段端到端验证")
    parser.add_argument("--engine-bin", default=None, help="冻结版 fairyreport-engine.exe 路径（留空则运行源码引擎）")
    parser.add_argument("--live-llm", action="store_true", help="使用真实线上大模型运行全 15 文体（从 .env/环境变量内存读取）")
    parser.add_argument("--concurrency", type=int, default=None, help="并发文体数（仿真默认 1，真实 LLM 默认 2）")
    parser.add_argument("--reports", default=None, help="逗号分隔的文体子集过滤（默认全部 15 类）")
    parser.add_argument("--report-json", default=None, help="结构化 JSON 报告输出路径")
    parser.add_argument("--keep-exports-dir", default=None, help="可选：保留导出 .docx 文件的目录")
    args = parser.parse_args()

    live_llm = bool(args.live_llm)
    concurrency = args.concurrency if args.concurrency is not None else (2 if live_llm else 1)
    concurrency = max(1, min(concurrency, 4))
    keep_dir = Path(args.keep_exports_dir) if args.keep_exports_dir else None

    started_at = datetime.now(timezone.utc).isoformat()
    t_all = time.perf_counter()

    # 解析 LLM 配置（严禁输出或落盘密钥）
    mock_ctx = None
    if live_llm:
        llm_cfg = resolve_live_llm_config()
        llm_label = f"LIVE ({llm_cfg['base_url']} | model={llm_cfg['model']})"
    else:
        mock_ctx = MockOpenAIServer()
        mock_ctx.__enter__()
        llm_cfg = mock_ctx.llm_config()
        llm_label = f"MOCK ({llm_cfg['base_url']} | model={llm_cfg['model']})"

    target_label = f"FROZEN ({args.engine_bin})" if args.engine_bin else "SOURCE (engine/entrypoint.py)"
    print(f"=== FairyReport E2E 15-Report Suite ===")
    print(f"Target : {target_label}")
    print(f"LLM    : {llm_label}")
    print(f"Workers: {concurrency}")

    summary: dict[str, Any] = {
        "started_at": started_at,
        "target": target_label,
        "mode": "live_llm" if live_llm else "mock",
        "llm_endpoint": llm_cfg["base_url"],
        "llm_model": llm_cfg["model"],
        "stage0": {},
        "reports": [],
        "passed": False,
    }

    try:
        with EngineSubprocess(engine_bin=args.engine_bin, disable_embed_fallback=True) as engine:
            print(
                f"[Stage 0] 引擎就绪 ({engine.startup_ms} ms, TCP recv frames="
                f"{engine.health_probe.get('tcp_recv_frames')}, nonce verified)"
            )
            stage0 = run_stage0_security(engine, llm_cfg)
            summary["stage0"] = stage0
            print(
                f"[Stage 0] 安全门禁与 LLM 探针通过 (401/403/200, templates={stage0['templates_count']}, "
                f"ping={stage0['llm_ping'].get('reply', 'ok')})"
            )

            with httpx.Client(base_url=engine.base_url, headers=engine.headers(), timeout=15.0) as client:
                all_templates = [t["report_type"] for t in client.get("/writing/templates").json()]

            if args.reports:
                wanted = {x.strip() for x in args.reports.split(",") if x.strip()}
                report_list = [rt for rt in all_templates if rt in wanted]
            else:
                report_list = all_templates

            assert report_list, "待测报告文体列表为空"

            results_by_idx: dict[int, dict[str, Any]] = {}
            if concurrency == 1:
                for idx, rt in enumerate(report_list, start=1):
                    r = run_single_report_e2e(
                        engine,
                        llm_cfg,
                        rt,
                        idx,
                        live_llm=live_llm,
                        full_format_ingest=(idx == 1),
                        keep_exports_dir=keep_dir,
                    )
                    results_by_idx[idx] = r
                    status_tag = "PASS" if r["passed"] else "FAIL"
                    print(
                        f"  [{idx:02d}/{len(report_list):02d}] {status_tag} | {rt} | {r['duration_ms']} ms"
                        + (f" | ERROR: {r['error']}" if r["error"] else "")
                    )
            else:
                # 先串行跑第 1 份，预热本地 ONNX fastembed 模型与全格式摄取，再并发跑其余文体
                r1 = run_single_report_e2e(
                    engine,
                    llm_cfg,
                    report_list[0],
                    1,
                    live_llm=live_llm,
                    full_format_ingest=True,
                    keep_exports_dir=keep_dir,
                )
                results_by_idx[1] = r1
                print(
                    f"  [01/{len(report_list):02d}] {'PASS' if r1['passed'] else 'FAIL'} | {report_list[0]} | {r1['duration_ms']} ms"
                    + (f" | ERROR: {r1['error']}" if r1["error"] else "")
                )

                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    fut_map = {
                        pool.submit(
                            run_single_report_e2e,
                            engine,
                            llm_cfg,
                            rt,
                            idx,
                            live_llm=live_llm,
                            full_format_ingest=False,
                            keep_exports_dir=keep_dir,
                        ): (idx, rt)
                        for idx, rt in enumerate(report_list[1:], start=2)
                    }
                    for fut in as_completed(fut_map):
                        idx, rt = fut_map[fut]
                        r = fut.result()
                        results_by_idx[idx] = r
                        print(
                            f"  [{idx:02d}/{len(report_list):02d}] {'PASS' if r['passed'] else 'FAIL'} | {rt} | {r['duration_ms']} ms"
                            + (f" | ERROR: {r['error']}" if r["error"] else "")
                        )

            ordered_results = [results_by_idx[i] for i in sorted(results_by_idx)]
            summary["reports"] = ordered_results
            passed_cnt = sum(1 for r in ordered_results if r["passed"])
            summary["passed_reports"] = passed_cnt
            summary["total_reports"] = len(ordered_results)
            summary["total_duration_ms"] = int((time.perf_counter() - t_all) * 1000)
            summary["finished_at"] = datetime.now(timezone.utc).isoformat()
            summary["passed"] = stage0.get("passed", False) and passed_cnt == len(ordered_results)

            if mock_ctx is not None:
                summary["mock_llm_requests"] = mock_ctx.request_count

            print(
                f"\n=== Summary: {passed_cnt}/{len(ordered_results)} reports PASSED "
                f"in {summary['total_duration_ms'] / 1000:.2f}s ==="
            )
    finally:
        if mock_ctx is not None:
            mock_ctx.__exit__(None, None, None)

    if args.report_json:
        out_p = Path(args.report_json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Report JSON written to: {out_p}")

    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
