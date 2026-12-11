"""
安全隔离模式下使用本机 Edge (CDP) 自动化截取最新无登录版 UI 界面（5 步实机图）
并基于 Pillow 合成 6 帧（约 14.8 秒）高清核心亮点 GIF（docs/images/demo_highlight.gif）。

安全特性：
1. 绝不触碰用户本地 %LOCALAPPDATA%/FairyReport 或仓库 data/ 目录，全程使用隔离临时 ENGINE_DATA_DIR；
2. 100% 脱敏教学模拟案例（共享储能电站模拟可研），含 3 份模拟底稿与 2 处真实跨章数值冲突；
3. 零外部 Playwright 依赖，直接通过内置 websockets 驱动本机 Edge 无头浏览器；
4. 仅精准清理本脚本启动的子进程，不误杀系统其他进程。
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import websockets
from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.build_demo_sample import (
    DEMO_CONFLICT_CHAPTERS,
    DEMO_MATERIALS,
    DEMO_OUTLINE_DATA,
    DEMO_PROJ_NAME,
    DEMO_REVIEWS_DATA,
)

DOCS_IMAGES = REPO_ROOT / "docs" / "images"
DOCS_IMAGES.mkdir(parents=True, exist_ok=True)
SITE_IMAGES = REPO_ROOT / "site" / "public" / "images"

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def _find_edge() -> str:
    for p in EDGE_CANDIDATES:
        if Path(p).is_file():
            return p
    found = shutil.which("msedge")
    if found:
        return found
    raise FileNotFoundError("未找到 Microsoft Edge 可执行文件")


def _find_free_port(preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_http(url: str, timeout: float = 25.0) -> None:
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status < 500:
                    return
        except Exception as e:
            last_err = e
        time.sleep(0.4)
    raise RuntimeError(f"等待服务就绪超时 ({url}): {last_err}")


def seed_isolated_demo_data(data_dir: Path) -> None:
    """在隔离临时 ENGINE_DATA_DIR 中初始化表结构并注入脱敏演示项目（含模拟底稿与冲突章）。"""
    # 先确保用引擎 ORM 创建完整表结构
    env = os.environ.copy()
    env["ENGINE_DATA_DIR"] = str(data_dir)
    subprocess.run(
        [sys.executable, "-c", "from engine.app.db import create_tables; create_tables()"],
        cwd=str(REPO_ROOT),
        env=env,
        check=True,
    )

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    db_path = data_dir / "engine.db"
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    cur.execute("INSERT INTO projects (name, created_at) VALUES (?, ?);", (DEMO_PROJ_NAME, now_str))
    proj_id = cur.lastrowid

    # 注入 3 份脱敏模拟底稿记录（让 Step 1 展示真实底稿入库列表而非空屏）
    sample_meta = [
        (DEMO_MATERIALS[0], ".docx", 18, 46820),
        (DEMO_MATERIALS[1], ".xlsx", 14, 31240),
        (DEMO_MATERIALS[2], ".md", 10, 14850),
    ]
    for fname, ext, chunks, size_b in sample_meta:
        cur.execute(
            "INSERT INTO materials (project_id, source_id, filename, ext, chunk_count, size_bytes, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?);",
            (proj_id, fname, fname, ext, chunks, size_b, now_str),
        )
    conn.commit()
    conn.close()

    # 写入项目目录文件（outline.json / chapters.json / reviews.json / 模拟底稿占位）
    p_dir = data_dir / "projects" / DEMO_PROJ_NAME
    files_dir = p_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    for fname in DEMO_MATERIALS:
        (files_dir / fname).write_text("模拟演示底稿占位文件（非真实项目数据）\n", encoding="utf-8")

    (p_dir / "outline.json").write_text(
        json.dumps(DEMO_OUTLINE_DATA, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    chapters_payload = {
        "chapters": DEMO_CONFLICT_CHAPTERS,
        "updated_at": "2026-12-01T10:05:00",
    }
    (p_dir / "chapters.json").write_text(
        json.dumps(chapters_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (p_dir / "reviews.json").write_text(
        json.dumps(DEMO_REVIEWS_DATA, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[SEED] Isolated demo data ready at {data_dir}")


class EdgeCDP:
    """极简原生 Chrome DevTools Protocol 客户端（零 Playwright 依赖）。"""

    def __init__(self, ws_url: str) -> None:
        self.ws_url = ws_url
        self._id = 0
        self.ws = None

    async def __aenter__(self):
        self.ws = await websockets.connect(self.ws_url, max_size=50 * 1024 * 1024)
        await self.send("Page.enable")
        await self.send("Runtime.enable")
        await self.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1920, "height": 1080, "deviceScaleFactor": 1, "mobile": False},
        )
        return self

    async def __aexit__(self, *args):
        if self.ws:
            await self.ws.close()

    async def send(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        req_id = self._id
        await self.ws.send(json.dumps({"id": req_id, "method": method, "params": params or {}}))
        while True:
            raw = await self.ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP error ({method}): {msg['error']}")
                return msg.get("result", {})

    async def evaluate(self, js: str):
        res = await self.send(
            "Runtime.evaluate",
            {"expression": js, "awaitPromise": True, "returnByValue": True},
        )
        return res.get("result", {}).get("value")

    async def goto(self, url: str) -> None:
        await self.send("Page.navigate", {"url": url})
        await asyncio.sleep(2.2)

    async def screenshot(self, path: Path) -> None:
        res = await self.send("Page.captureScreenshot", {"format": "png", "fromSurface": True})
        data = base64.b64decode(res["data"])
        path.write_bytes(data)


async def capture_all_steps(cdp_port: int, ui_url: str) -> None:
    targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json", timeout=5).read())
    page_target = next(t for t in targets if t.get("type") == "page")
    ws_url = page_target["webSocketDebuggerUrl"]

    def sync_img(name: str):
        src = DOCS_IMAGES / name
        if SITE_IMAGES.parent.exists():
            SITE_IMAGES.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, SITE_IMAGES / name)
        print(f"  [OK] Captured {name} ({src.stat().st_size // 1024} KB)")

    async with EdgeCDP(ws_url) as cdp:
        await cdp.goto(ui_url)
        await asyncio.sleep(2.5)

        # 若出现向导演示入口则点入（最新免登录版直接进工作台）
        await cdp.evaluate("""
        (() => {
            const btn = document.querySelector('.demo-btn');
            if (btn) btn.click();
        })()
        """)
        await asyncio.sleep(1.5)

        # 选中脱敏演示项目
        await cdp.evaluate(f"""
        (() => {{
            const sel = document.querySelector('select.select-input');
            if (sel) {{
                sel.value = {json.dumps(DEMO_PROJ_NAME)};
                sel.dispatchEvent(new Event('change', {{ bubbles: true }}));
            }}
        }})()
        """)
        await asyncio.sleep(2.0)

        # Step 1: 项目与资料（含 3 份模拟底稿）
        await cdp.evaluate("""
        (() => {
            const steps = [...document.querySelectorAll('.wizard-step')];
            const s1 = steps.find(el => el.textContent.includes('1'));
            if (s1) s1.click();
        })()
        """)
        await asyncio.sleep(1.5)
        await cdp.screenshot(DOCS_IMAGES / "step1_materials.png")
        sync_img("step1_materials.png")

        # Step 2: 模板与大纲（可行性研究报告）
        await cdp.evaluate("""
        (() => {
            const steps = [...document.querySelectorAll('.wizard-step')];
            const s2 = steps.find(el => el.textContent.includes('2'));
            if (s2) s2.click();
        })()
        """)
        await asyncio.sleep(1.8)
        await cdp.screenshot(DOCS_IMAGES / "step2_outline.png")
        sync_img("step2_outline.png")

        # Step 3: 章节写作（选第 1 章，展示三线表 + 绿色溯源胶囊 + 4500+ 总字数）
        await cdp.evaluate("""
        (() => {
            const steps = [...document.querySelectorAll('.wizard-step')];
            const s3 = steps.find(el => el.textContent.includes('3'));
            if (s3) s3.click();
        })()
        """)
        await asyncio.sleep(2.0)
        await cdp.evaluate("""
        (() => {
            const chips = [...document.querySelectorAll('.order-chip, .chapter-item, .chapter-nav-item')];
            const ch1 = chips.find(el => el.textContent.includes('第 1 章') || el.textContent.includes('第1章') || el.textContent.includes('第一章'));
            if (ch1) ch1.click();
        })()
        """)
        await asyncio.sleep(1.5)
        await cdp.screenshot(DOCS_IMAGES / "step3_writing.png")
        sync_img("step3_writing.png")

        # Step 4: 审阅修改（选第 3 章并打开专家诊断抽屉，展示数值校核与跨章冲突诊断）
        await cdp.evaluate("""
        (() => {
            const steps = [...document.querySelectorAll('.wizard-step')];
            const s4 = steps.find(el => el.textContent.includes('4'));
            if (s4) s4.click();
        })()
        """)
        await asyncio.sleep(2.0)
        await cdp.evaluate("""
        (() => {
            const chips = [...document.querySelectorAll('.order-chip')];
            const ch3 = chips.find(el => el.textContent.replace(/\\s+/g, '').includes('第3章'));
            if (ch3) ch3.click();
        })()
        """)
        await asyncio.sleep(1.5)
        await cdp.evaluate("""
        (() => {
            const btns = [...document.querySelectorAll('button')];
            const diag = btns.find(b => b.textContent.includes('专家诊断报告'));
            if (diag) diag.click();
        })()
        """)
        await asyncio.sleep(1.5)
        await cdp.screenshot(DOCS_IMAGES / "step4_review.png")
        sync_img("step4_review.png")

        # 关闭抽屉
        await cdp.evaluate("""
        (() => {
            const overlay = document.querySelector('.ref-drawer-overlay, .drawer-overlay, .close-btn');
            if (overlay) overlay.click();
        })()
        """)
        await asyncio.sleep(0.8)

        # Step 5: 成果导出（触发真实 context_verifier 红框拦截 1.2 亿 vs 10,500 万 + 24 个月 vs 3 年）
        await cdp.evaluate("""
        (() => {
            const steps = [...document.querySelectorAll('.wizard-step')];
            const s5 = steps.find(el => el.textContent.includes('5'));
            if (s5) s5.click();
        })()
        """)
        await asyncio.sleep(2.2)
        await cdp.evaluate("""
        (() => {
            const btns = [...document.querySelectorAll('button')];
            const vbtn = btns.find(b => b.textContent.includes('重新核验') || b.textContent.includes('核验'));
            if (vbtn) vbtn.click();
        })()
        """)
        await asyncio.sleep(2.2)
        await cdp.screenshot(DOCS_IMAGES / "step5_export.png")
        sync_img("step5_export.png")


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/simhei.ttf"]
        if bold
        else ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simsun.ttc"]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def build_highlight_gif() -> None:
    """用 Pillow 生成 6 帧全流程高清 GIF（严格 1:1 对齐软件五步法 + 成品交付对比，每帧独立 256 色调色板）。"""
    slides_spec = [
        (
            DOCS_IMAGES / "step1_materials.png",
            "Step 1 / 5 · 项目与资料：本地底稿离线切片入库",
            "拖入 Word / Excel / PDF / Markdown 工程底稿，离线向量建库、数据 100% 留存本机",
            (29, 78, 216),
            2200,
        ),
        (
            DOCS_IMAGES / "step2_outline.png",
            "Step 2 / 5 · 模板与大纲：15 类标准模板与骨架锁定",
            "内置可研、项目建议书、智库专报等 15 类标准报告大纲，锁定章节层级不跑偏",
            (14, 116, 144),
            2200,
        ),
        (
            DOCS_IMAGES / "step3_writing.png",
            "Step 3 / 5 · 章节写作：多源检索流式撰文与规范表格",
            "自动融合本地底稿与权威检索，正文挂载来源溯源胶囊与规范技术经济表格",
            (5, 150, 105),
            2400,
        ),
        (
            DOCS_IMAGES / "step4_review.png",
            "Step 4 / 5 · 审阅修改：专家多维诊断与段落级精准修复",
            "智能排查跨章数值冲突与合规缺项，支持定位原文单点修订与逐项销号",
            (217, 119, 6),
            2400,
        ),
        (
            DOCS_IMAGES / "step5_export.png",
            "Step 5 / 5 · 成果导出：跨章指标自洽核验与 Word 交付",
            "自动换算单位拦截 1.2 亿元 vs 10,500 万元冲突，按 GB/T 7714 编号参考文献",
            (220, 38, 38),
            2800,
        ),
        (
            DOCS_IMAGES / "before_after_docx.png",
            "成果对比 · 通用 AI 粘贴 VS FairyReport 规范 Word 导出",
            "正式封面、自动目录、规范技术经济表格与参考文献一步到位",
            (15, 23, 42),
            2800,
        ),
    ]

    f_head = _load_font(26, bold=True)
    f_sub = _load_font(17, bold=False)
    out_w, out_h = 1280, 760
    bar_h = 74
    img_h = out_h - bar_h

    quantized_frames: list[Image.Image] = []
    durations_ms: list[int] = []
    for img_path, title, sub, color, duration_ms in slides_spec:
        if not img_path.exists():
            raise FileNotFoundError(f"缺少动图素材截图: {img_path}")
        src = Image.open(img_path).convert("RGB")
        # before_after_docx.png 自带顶部 102px 深色标题栏，嵌进动图时裁掉自带顶栏避免双顶栏叠压
        if img_path.name == "before_after_docx.png" and src.height > 200:
            src = src.crop((0, 104, src.width, src.height))
            frame = Image.new("RGB", (out_w, out_h), (248, 250, 252))
            scale = min(out_w / src.width, img_h / src.height)
            tw, th = int(src.width * scale), int(src.height * scale)
            resized = src.resize((tw, th), Image.Resampling.LANCZOS)
            paste_x = (out_w - tw) // 2
            paste_y = bar_h + (img_h - th) // 2
        else:
            frame = Image.new("RGB", (out_w, out_h), (255, 255, 255))
            resized = src.resize((out_w, img_h), Image.Resampling.LANCZOS)
            paste_x, paste_y = 0, bar_h

        draw = ImageDraw.Draw(frame)
        draw.rectangle([0, 0, out_w, bar_h], fill=color)
        draw.text((28, 10), title, fill=(255, 255, 255), font=f_head)
        draw.text((28, 44), sub + "  |  功能演示模拟样稿", fill=(226, 232, 240), font=f_sub)
        frame.paste(resized, (paste_x, paste_y))

        # 每帧独立自适应 256 色调色板（无抖动噪点，UI 文字与表格线条更锐利）
        q_frame = frame.quantize(
            colors=256,
            method=Image.Quantize.MEDIANCUT,
            dither=Image.Dither.NONE,
        )
        quantized_frames.append(q_frame)
        durations_ms.append(duration_ms)

    out_gif = DOCS_IMAGES / "demo_highlight.gif"
    quantized_frames[0].save(
        str(out_gif),
        save_all=True,
        append_images=quantized_frames[1:],
        duration=durations_ms,
        loop=0,
        disposal=2,
        optimize=True,
    )
    size_kb = out_gif.stat().st_size // 1024
    print(f"[OK] Generated crisp 6-slide highlight GIF: {out_gif} ({size_kb} KB, {len(quantized_frames)} frames)")


def _terminate_tree(proc: subprocess.Popen | None) -> None:
    if not proc or proc.poll() is not None:
        return
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass


def run_capture() -> None:
    edge_exe = _find_edge()
    cdp_port = _find_free_port(9222)
    ui_port = _find_free_port(1420)

    engine_proc = None
    vite_proc = None
    edge_proc = None

    with tempfile.TemporaryDirectory(prefix="fairyreport_capture_") as tmp_root:
        tmp_path = Path(tmp_root)
        isolated_data = tmp_path / "data"
        isolated_data.mkdir(parents=True, exist_ok=True)
        edge_profile = tmp_path / "edge_profile"
        edge_profile.mkdir(parents=True, exist_ok=True)

        seed_isolated_demo_data(isolated_data)

        env = os.environ.copy()
        env["ENGINE_DATA_DIR"] = str(isolated_data)

        try:
            print("[1/4] Starting isolated backend engine on 127.0.0.1:8001...")
            engine_proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "engine.app.main:app", "--host", "127.0.0.1", "--port", "8001"],
                cwd=str(REPO_ROOT),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            _wait_http("http://127.0.0.1:8001/health", timeout=25)

            print(f"[2/4] Starting frontend preview server on 127.0.0.1:{ui_port}...")
            vite_proc = subprocess.Popen(
                f"npx vite preview --host 127.0.0.1 --port {ui_port}",
                cwd=str(REPO_ROOT / "desktop"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=True,
            )
            _wait_http(f"http://127.0.0.1:{ui_port}", timeout=20)

            print(f"[3/4] Launching headless Edge (CDP port {cdp_port})...")
            edge_proc = subprocess.Popen(
                [
                    edge_exe,
                    "--headless=new",
                    "--disable-gpu",
                    "--no-first-run",
                    "--no-default-browser-check",
                    f"--user-data-dir={edge_profile}",
                    f"--remote-debugging-port={cdp_port}",
                    "--window-size=1920,1080",
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            _wait_http(f"http://127.0.0.1:{cdp_port}/json", timeout=15)

            asyncio.run(capture_all_steps(cdp_port, f"http://127.0.0.1:{ui_port}"))

            print("[4/4] Building crisp highlight GIF with ffmpeg...")
            build_highlight_gif()
            print("ALL DONE! User local data was completely untouched.")
        finally:
            _terminate_tree(edge_proc)
            _terminate_tree(vite_proc)
            _terminate_tree(engine_proc)


if __name__ == "__main__":
    run_capture()
