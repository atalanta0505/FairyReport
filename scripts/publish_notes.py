"""
一条命令发布说明：算 SHA256 → 更新 GitHub Release 说明 → 附上校验文件。

用法：
    python scripts/publish_notes.py v1.6.5 --netdisk "https://pan.baidu.com/s/xxxx?pwd=abcd" --netdisk-code abcd

可选参数：
    --zip PATH        指定便携包路径（默认 dist/FairyReport-Local-v<版本>-Windows-x64.zip）
    --no-github       跳过更新 GitHub Release（仅生成校验与说明文件）
    --upload-zip      顺带把便携包也上传到 GitHub Release（默认只传校验文件）

约定：命令行传入版本号（若与 desktop/package.json 不一致会给出提示并按传入值继续）；说明正文取自 CHANGELOG.md 对应版本段落。
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_notes import extract as extract_changelog_section  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
OWNER = "atalanta0505"
GITHUB_REPO = "FairyReport"


def package_version() -> str:
    with open(REPO_ROOT / "desktop" / "package.json", encoding="utf-8") as fh:
        return json.load(fh)["version"]


def changelog_entry(version: str) -> str:
    text = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    extracted = extract_changelog_section(version, text).strip()
    if extracted == f"Release v{version.lstrip('v')}":
        print(f"警告：CHANGELOG.md 中没有 v{version} 段落，说明将只包含下载信息。")
        return f"## v{version}"
    return extracted


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def build_body(version: str, zip_name: str, sha: str, netdisk: str, netdisk_code: str) -> str:
    parts = ["## 下载", ""]
    if netdisk:
        parts.append("**国内（网盘，推荐）**")
        line = f"链接：{netdisk}"
        if netdisk_code:
            line += f"　提取码：`{netdisk_code}`"
        parts += [line, ""]
    parts += [
        "**GitHub（备用）**",
        f"https://github.com/{OWNER}/{GITHUB_REPO}/releases/tag/v{version}",
        "",
        "**校验值（SHA256）**",
        "```",
        f"{sha}  {zip_name}",
        "```",
        f"下载后可在 PowerShell 里核对：`Get-FileHash .\\{zip_name} -Algorithm SHA256`",
        "",
        "---",
        "",
        changelog_entry(version),
        "",
    ]
    return "\n".join(parts)


def update_github(tag: str, notes_file: Path, checksum_file: Path, zip_path: Path, upload_zip: bool) -> None:
    def run(*args):
        result = subprocess.run(args, cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout).strip()[:300])
        return (result.stdout or "").strip()

    run("gh", "release", "edit", tag, "--notes-file", str(notes_file))
    print(f"  GitHub：{tag} 说明已更新")
    files = [str(checksum_file)] + ([str(zip_path)] if upload_zip else [])
    run("gh", "release", "upload", tag, *files, "--clobber")
    print("  GitHub：附件已更新（" + "、".join(Path(f).name for f in files) + "）")


def main() -> int:
    parser = argparse.ArgumentParser(description="发布 GitHub 的版本说明与校验文件")
    parser.add_argument("version", help="版本号，如 v1.6.5 或 1.6.5")
    parser.add_argument("--netdisk", default="", help="网盘分享链接（可含提取码）")
    parser.add_argument("--netdisk-code", default="", help="网盘提取码")
    parser.add_argument("--zip", dest="zip_path", default="", help="便携包路径")
    parser.add_argument("--no-github", action="store_true")
    parser.add_argument("--upload-zip", action="store_true", help="同时上传便携包到 GitHub Release")
    args = parser.parse_args()

    version = args.version.lstrip("v")
    tag = f"v{version}"
    current = package_version()
    if version != current:
        print(f"注意：命令里的版本 v{version} 与 desktop/package.json 的 v{current} 不一致，按 v{version} 继续。")

    zip_path = Path(args.zip_path) if args.zip_path else REPO_ROOT / "dist" / f"FairyReport-Local-v{version}-Windows-x64.zip"
    if not zip_path.exists():
        print(f"错误：找不到便携包 {zip_path}")
        return 2
    sha = sha256_of(zip_path)
    checksum_file = REPO_ROOT / "dist" / "SHA256SUMS.txt"
    checksum_file.write_text(f"{sha}  {zip_path.name}\n", encoding="utf-8")
    print(f"便携包：{zip_path.name}（{zip_path.stat().st_size / 1048576:.1f} MB）")
    print(f"SHA256：{sha}")

    body = build_body(version, zip_path.name, sha, args.netdisk, args.netdisk_code)
    notes_file = REPO_ROOT / "release-notes.md"
    notes_file.write_text(body, encoding="utf-8")

    if not args.no_github:
        try:
            update_github(tag, notes_file, checksum_file, zip_path, args.upload_zip)
        except Exception as exc:  # noqa: BLE001
            print(f"  GitHub：更新失败（{exc}）")
            return 1

    print("完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
