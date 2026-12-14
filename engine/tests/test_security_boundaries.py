"""Wave 1 安全边界与对抗回归测试：鉴权、DNS Rebinding、CSRF、路径穿越、Windows 别名、知识包与上传下载防护。"""
import base64
from pathlib import Path

from engine.app.config import settings
from engine.tools.build_generic_pack import build_pack


def test_engine_auth_token_required_when_configured(client, monkeypatch):
    monkeypatch.setenv("ENGINE_AUTH_TOKEN", "secret-session-token-123456")

    # /health 豁免鉴权
    assert client.get("/health").status_code == 200

    # 未携带令牌 → 401
    r_no_tok = client.get("/projects")
    assert r_no_tok.status_code == 401

    # 错误令牌 → 401
    r_bad = client.get("/projects", headers={"X-Engine-Token": "wrong"})
    assert r_bad.status_code == 401

    # 正确 X-Engine-Token 与 Bearer 均放行
    assert client.get("/projects", headers={"X-Engine-Token": "secret-session-token-123456"}).status_code == 200
    assert (
        client.get("/projects", headers={"Authorization": "Bearer secret-session-token-123456"}).status_code
        == 200
    )


def test_dns_rebinding_host_rejected(client):
    resp = client.get("/projects", headers={"Host": "evil.attacker.com:8001"})
    assert resp.status_code == 400


def test_cross_origin_simple_post_csrf_rejected(client):
    assert client.post("/projects", json={"name": "csrf_proj"}).status_code == 201
    r1 = client.post(
        "/projects/csrf_proj/materials/scan",
        headers={"Origin": "https://evil.example"},
    )
    assert r1.status_code == 403

    r2 = client.post(
        "/export/open-folder",
        json={},
        headers={"Origin": "https://evil.example"},
    )
    assert r2.status_code == 403


def test_windows_project_name_aliasing_and_traversal_blocked(client):
    assert client.post("/projects", json={"name": "alpha"}).status_code == 201
    marker = settings.files_dir("alpha") / "keep.txt"
    marker.write_text("do not wipe", encoding="utf-8")

    # 大小写别名、尾随点、三点、保留设备名、空字节均被拒绝，且已有项目文件完好
    for bad_name in ("ALPHA", "alpha.", "...", "NUL", "CON", "bad\x00name", "../escape", "C:evil"):
        r = client.post("/projects", json={"name": bad_name})
        assert r.status_code in (400, 409, 422), f"{bad_name!r} unexpectedly returned {r.status_code}"

    assert marker.is_file() and marker.read_text(encoding="utf-8") == "do not wipe"

    # writing 与 export 路由项目名穿越均被阻断
    assert client.get("/projects/.../outline").status_code == 400
    assert client.post("/projects/alpha/chapters/0", json={"text": "x"}).status_code == 422
    assert (
        client.post(
            "/export/verify-context",
            json={"project": "../../outside", "chapters": {"1": "# 测试\n内容"}},
        ).status_code
        == 400
    )


def test_generic_pack_version_escape_unc_and_missing_sha256_blocked(client, tmp_path: Path):
    fixtures_src = Path(__file__).resolve().parent / "fixtures" / "generic_source"
    out = tmp_path / "pack_out"
    manifest = build_pack(str(out), source=str(fixtures_src), stub=True)
    zip_path = out / "pack.zip"

    # 非法版本 "." 与 Windows 盘符相对路径 "C:foo" 均拒绝
    for bad_ver in (".", "..", "C:foo", "v1.", "a/b"):
        r = client.post(
            "/generic/install",
            json={
                "pack_path": str(zip_path),
                "version": bad_ver,
                "expected_sha256": manifest["sha256"],
            },
        )
        assert r.status_code == 422, f"version={bad_ver!r} returned {r.status_code}"

    # 缺少 expected_sha256 拒绝（防未校验 Chroma pickle 反序列化）
    r_no_sha = client.post(
        "/generic/install",
        json={"pack_path": str(zip_path), "version": manifest["version"]},
    )
    assert r_no_sha.status_code == 422

    # UNC 路径拒绝
    r_unc = client.post(
        "/generic/install",
        json={
            "pack_path": r"\\attacker.example\share\pack.zip",
            "version": "v1.0",
            "expected_sha256": manifest["sha256"],
        },
    )
    assert r_unc.status_code == 422


def test_materials_unc_ads_and_export_confinement(client):
    assert client.post("/projects", json={"name": "sec_mat"}).status_code == 201

    # UNC 路径与 NTFS ADS 上传均拒绝
    r_unc = client.post(
        "/projects/sec_mat/materials/ingest",
        json={"file_paths": [r"\\attacker.example\share\doc.txt"]},
    )
    assert r_unc.status_code == 400

    r_ads = client.post(
        "/projects/sec_mat/materials/upload",
        json={
            "files": [
                {
                    "filename": "legit.txt:hidden.txt",
                    "content_base64": base64.b64encode(b"hello").decode("ascii"),
                }
            ]
        },
    )
    assert r_ads.status_code == 400

    r_bad_b64 = client.post(
        "/projects/sec_mat/materials/upload",
        json={"files": [{"filename": "ok.txt", "content_base64": "!!!not-base64!!!"}]},
    )
    assert r_bad_b64.status_code == 400

    # /export/open-folder 拒绝导出目录外的路径
    r_outside = client.post("/export/open-folder", json={"path": r"C:\Windows\win.ini"})
    assert r_outside.status_code == 403

    # /export/download 拒绝非法扩展名与冒号 ADS
    assert client.get("/export/download/foo.exe").status_code == 400
    assert client.get("/export/download/foo.docx:ads").status_code == 400
