"""
全仓版本号与指南同步守卫脚本：
以 desktop/package.json 为版本号唯一真源，校验所有代码清单、文档与指南版本完全一致。

用法：python scripts/check_guides.py（不一致时退出码 1）
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STRICT_GUIDES = (
    "docs/USER_GUIDE.md",
    "docs/BEGINNER_GUIDE.md",
    "docs/MCP_GUIDE.md",
    "docs/DEV_SETUP.md",
)
README_DOCS = ("README.md", "README_EN.md")


def _extract_toml_version(path: Path) -> str | None:
    text = path.read_text(encoding="utf-8")
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else None


def main() -> int:
    version = json.loads((REPO_ROOT / "desktop" / "package.json").read_text(encoding="utf-8"))["version"]
    problems: list[str] = []

    # 1. 校验代码与发布清单版本号
    tauri_conf = json.loads((REPO_ROOT / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    if tauri_conf.get("version") != version:
        problems.append(f"desktop/src-tauri/tauri.conf.json：version={tauri_conf.get('version')} != {version}")

    cargo_ver = _extract_toml_version(REPO_ROOT / "desktop" / "src-tauri" / "Cargo.toml")
    if cargo_ver != version:
        problems.append(f"desktop/src-tauri/Cargo.toml：version={cargo_ver} != {version}")

    pyproj_ver = _extract_toml_version(REPO_ROOT / "pyproject.toml")
    if pyproj_ver != version:
        problems.append(f"pyproject.toml：version={pyproj_ver} != {version}")

    server_json = json.loads((REPO_ROOT / "server.json").read_text(encoding="utf-8"))
    if server_json.get("version_detail", {}).get("version") != version:
        problems.append(f"server.json：version_detail.version != {version}")
    for idx, pkg in enumerate(server_json.get("packages", [])):
        if pkg.get("version") != version:
            problems.append(f"server.json：packages[{idx}].version={pkg.get('version')} != {version}")

    main_py = (REPO_ROOT / "engine" / "app" / "main.py").read_text(encoding="utf-8")
    m_main = re.search(r'version\s*=\s*"([^"]+)"', main_py)
    if not m_main or m_main.group(1) != version:
        problems.append(f"engine/app/main.py：FastAPI version={m_main.group(1) if m_main else None} != {version}")

    # 2. 校验 CHANGELOG.md 包含当前版本章节
    changelog_path = REPO_ROOT / "CHANGELOG.md"
    if not changelog_path.exists():
        problems.append("CHANGELOG.md：文件不存在")
    else:
        cl_text = changelog_path.read_text(encoding="utf-8")
        if f"## v{version}" not in cl_text:
            problems.append(f"CHANGELOG.md：缺少 ## v{version} 更新记录章节")

    # 3. 校验指南与 README 文档版本号同步
    for rel in (*STRICT_GUIDES, *README_DOCS):
        path = REPO_ROOT / rel
        if not path.exists():
            problems.append(f"{rel}：文件不存在")
            continue
        text = path.read_text(encoding="utf-8")
        found = sorted(set(re.findall(r"(?<![A-Za-z0-9_])v(\d+\.\d+\.\d+)", text)))
        # 允许引用无关第三方版本号（如 bge-small-zh-v1.5 只有两段，此处三段仅限软件版本）
        stale = [v for v in found if v != version]
        if stale:
            problems.append(
                f"{rel}：仍引用旧版本 " + "、".join("v" + v for v in stale) + f"（当前 v{version}）"
            )
        if f"v{version}" not in text:
            problems.append(f"{rel}：未标注当前版本 v{version}")

    if problems:
        print(f"版本与文档同步校验失败（目标 v{version}）：")
        for item in problems:
            print("  - " + item)
        return 1

    print(f"全仓版本与文档校验通过：全部清单与文档均同步为 v{version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
