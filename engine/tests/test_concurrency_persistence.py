"""Wave 2 数据完整性、并发原子持久化与 Chroma 句柄释放回归测试。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from engine.app.config import settings
from engine.app.generic.store import GenericStore
from engine.app.materials.vectorstore import ProjectVectorStore, _sanitize_collection_name
from engine.tools.build_generic_pack import build_pack


def test_corrupt_chapters_json_backed_up_instead_of_silently_wiped(client):
    assert client.post("/projects", json={"name": "corrupt_guard"}).status_code == 201
    chapters_file = settings.project_dir("corrupt_guard") / "chapters.json"
    chapters_file.write_text("{corrupt-json-content", encoding="utf-8")

    r = client.post("/projects/corrupt_guard/chapters/1", json={"text": "# 第一章\n新内容"})
    assert r.status_code == 500
    assert "损坏" in r.json()["detail"]

    # 坏文件已被备份，未静默覆盖丢失
    backups = list(settings.project_dir("corrupt_guard").glob("chapters.json.corrupt.*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{corrupt-json-content"


def test_concurrent_chapter_saves_preserve_all_chapters(client):
    assert client.post("/projects", json={"name": "concurrent_ch"}).status_code == 201

    def _save(seq: int) -> int:
        resp = client.post(
            f"/projects/concurrent_ch/chapters/{seq}",
            json={"text": f"# 第{seq}章 测试\n\n这是第 {seq} 章的独立正文内容。"},
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(_save, range(1, 9)))
    assert all(c == 200 for c in codes)

    got = client.get("/projects/concurrent_ch/chapters").json()["chapters"]
    assert set(got.keys()) == {str(i) for i in range(1, 9)}


def test_generic_store_query_then_upgrade_releases_windows_handles(client, tmp_path: Path):
    src = Path(__file__).resolve().parent / "fixtures" / "generic_source"
    out1 = tmp_path / "p1"
    m1 = build_pack(str(out1), source=str(src), stub=True)

    r1 = client.post(
        "/generic/install",
        json={"pack_path": str(out1 / "pack.zip"), "version": "v1.0.0", "expected_sha256": m1["sha256"]},
    )
    assert r1.status_code == 200
    assert len(GenericStore.query("可行性研究", n=3)) > 0

    # 查询后再升级至 v2.0.0，旧版本 v1.0.0 应彻底释放锁并被清理
    r2 = client.post(
        "/generic/install",
        json={"pack_path": str(out1 / "pack.zip"), "version": "v2.0.0", "expected_sha256": m1["sha256"]},
    )
    assert r2.status_code == 200
    versions_dir = Path(settings.engine_data_dir) / "generic" / "versions"
    remaining = [d.name for d in versions_dir.iterdir() if d.is_dir()]
    assert remaining == ["v2.0.0"]


def test_chroma_collection_name_sanitizes_double_dot_and_ipv4(tmp_path: Path):
    for tricky in ("a..b", "192.168.1.1"):
        sanitized = _sanitize_collection_name(tricky)
        assert sanitized.startswith("proj_")
        store = ProjectVectorStore.get(tricky, tmp_path / f"vec_{sanitized}")
        assert store.count() == 0
    ProjectVectorStore.close_all()


def test_vectorstore_cache_separates_different_vector_dirs(tmp_path: Path):
    s1 = ProjectVectorStore.get("same_name", tmp_path / "dir1")
    s2 = ProjectVectorStore.get("same_name", tmp_path / "dir2")
    assert s1 is not s2
    assert s1.vector_dir != s2.vector_dir
    ProjectVectorStore.close_all()


def test_build_pack_version_changes_when_template_content_changes(tmp_path: Path):
    src = tmp_path / "src"
    (src / "templates").mkdir(parents=True)
    (src / "standards").mkdir(parents=True)
    (src / "standards" / "s1.md").write_text("# 标准条款\n\n基本要求。", encoding="utf-8")
    tpl = src / "templates" / "demo.json"
    tpl.write_text('{"report_type": "测试", "chapters": [{"seq": 1, "title": "A"}]}', encoding="utf-8")

    m1 = build_pack(str(tmp_path / "out1"), source=str(src), stub=True)
    tpl.write_text('{"report_type": "测试", "chapters": [{"seq": 1, "title": "B"}]}', encoding="utf-8")
    m2 = build_pack(str(tmp_path / "out2"), source=str(src), stub=True)
    assert m1["version"] != m2["version"]
