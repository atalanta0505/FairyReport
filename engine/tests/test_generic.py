"""行业标准离线通用知识包本地安装、SHA-256 校验与检索测试（纯本地离线，零网络请求）。"""
from pathlib import Path

import pytest

from engine.app.config import settings
from engine.app.generic.store import GenericStore
from engine.tools.build_generic_pack import build_pack

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
GENERIC_SOURCE = str(FIXTURES_DIR / "generic_source")


def _build_local_pack(tmp_path: Path, corrupt: bool = False) -> tuple[Path, dict]:
    out = tmp_path / "pack_out"
    manifest = build_pack(str(out), source=GENERIC_SOURCE, stub=True)
    zip_path = out / "pack.zip"
    if corrupt:
        b = bytearray(zip_path.read_bytes())
        b[len(b) // 2] ^= 0xFF
        zip_path.write_bytes(bytes(b))
    return zip_path, manifest


def test_local_install_status_and_query(client, tmp_path):
    """本地离线安装 → status 显示版本 → query 返回匹配标准条款段落。"""
    zip_path, manifest = _build_local_pack(tmp_path)
    resp = client.post(
        "/generic/install",
        json={
            "pack_path": str(zip_path),
            "version": manifest["version"],
            "expected_sha256": manifest["sha256"],
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "installed"
    assert resp.json()["version"] == manifest["version"]

    s = client.get("/generic/status").json()
    assert s["installed"] is True
    assert s["version"] == manifest["version"]

    q = client.get("/generic/query", params={"text": "可行性研究", "n": 5})
    assert q.status_code == 200, q.text
    assert len(q.json()["results"]) > 0
    r0 = q.json()["results"][0]
    assert "text" in r0 and "source" in r0


def test_not_installed_query_404(client):
    """未安装知识包时发起检索返回 404。"""
    resp = client.get("/generic/query", params={"text": "x"})
    assert resp.status_code == 404
    assert "未安装" in resp.json()["detail"]


def test_tamper_rejected_no_half_install(client, tmp_path):
    """SHA-256 校验不一致时拒绝安装且不留半安装残余目录。"""
    zip_path, manifest = _build_local_pack(tmp_path, corrupt=True)
    resp = client.post(
        "/generic/install",
        json={
            "pack_path": str(zip_path),
            "version": manifest["version"],
            "expected_sha256": manifest["sha256"],
        },
    )
    assert resp.status_code == 422
    assert "sha256" in resp.json()["detail"]
    assert client.get("/generic/status").json()["installed"] is False
    versions = Path(settings.engine_data_dir) / "generic" / "versions"
    assert not versions.exists() or not any(versions.iterdir())


def test_install_idempotent(client, tmp_path):
    """同版本号重复离线安装保持幂等。"""
    zip_path, manifest = _build_local_pack(tmp_path)
    payload = {
        "pack_path": str(zip_path),
        "version": manifest["version"],
        "expected_sha256": manifest["sha256"],
    }
    r1 = client.post("/generic/install", json=payload)
    assert r1.json()["status"] == "installed"

    r2 = client.post("/generic/install", json=payload)
    assert r2.status_code == 200
    assert r2.json()["status"] == "already_installed"


def test_missing_local_file_returns_404(client, tmp_path):
    """指定的本地知识包路径不存在时返回 404。"""
    resp = client.post(
        "/generic/install",
        json={"pack_path": str(tmp_path / "nonexistent.zip"), "version": "v1.0"},
    )
    assert resp.status_code == 404


def test_status_not_installed_initially(client):
    """初始状态为未安装。"""
    assert client.get("/generic/status").json() == {"installed": False}


@pytest.fixture(autouse=True)
def _reset_generic_state():
    yield
    GenericStore.close()
