"""
便携模式数据目录解析与入口分发（FastAPI / MCP Server）单元测试。
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

from engine.app.config import _default_engine_data_dir
from engine.entrypoint import dispatch


def test_default_engine_data_dir_prefers_env(monkeypatch, tmp_path: Path):
    custom_dir = tmp_path / "custom_data"
    monkeypatch.setenv("ENGINE_DATA_DIR", str(custom_dir))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "fairyreport-engine.exe"))
    (tmp_path / ".portable").write_text("", encoding="utf-8")

    assert _default_engine_data_dir() == str(custom_dir)


def test_default_engine_data_dir_frozen_portable_mode(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("ENGINE_DATA_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    portable_dir = tmp_path / "portable_bundle"
    portable_dir.mkdir()
    (portable_dir / ".portable").write_text("", encoding="utf-8")
    fake_exe = portable_dir / "fairyreport-engine.exe"
    fake_exe.write_text("", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))

    assert Path(_default_engine_data_dir()) == portable_dir / "data"


def test_default_engine_data_dir_frozen_without_portable_falls_back(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("ENGINE_DATA_DIR", raising=False)
    local_app = tmp_path / "localappdata"
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    non_portable_dir = tmp_path / "installed_dir"
    non_portable_dir.mkdir()
    fake_exe = non_portable_dir / "fairyreport-engine.exe"
    fake_exe.write_text("", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))

    assert Path(_default_engine_data_dir()) == local_app / "EngConsultSystem"


def test_entrypoint_dispatch_routes_to_mcp_and_strips_flag(monkeypatch):
    captured: dict[str, list[str]] = {}

    fake_mcp = types.ModuleType("engine.mcp_server")

    def _fake_mcp_main():
        captured["argv"] = list(sys.argv)

    fake_mcp.main = _fake_mcp_main  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "engine.mcp_server", fake_mcp)
    monkeypatch.setattr(sys, "argv", ["fairyreport-engine.exe"])

    dispatch(["--mcp", "--transport", "streamable-http", "--port", "8002"])

    assert captured["argv"] == [
        "fairyreport-engine.exe",
        "--transport",
        "streamable-http",
        "--port",
        "8002",
    ]


def test_entrypoint_dispatch_routes_to_fastapi_engine_by_default(monkeypatch):
    captured: dict[str, list[str]] = {}

    fake_main = types.ModuleType("engine.app.main")

    def _fake_engine_main():
        captured["argv"] = list(sys.argv)

    fake_main.main = _fake_engine_main  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "engine.app.main", fake_main)
    monkeypatch.setattr(sys, "argv", ["fairyreport-engine.exe"])

    dispatch(["--port", "8001"])

    assert captured["argv"] == ["fairyreport-engine.exe", "--port", "8001"]


def test_entrypoint_dispatch_preloads_ort_without_stdout_pollution(monkeypatch, capsys):
    preload_calls: list[bool] = []

    import engine.app.embedding as emb_mod

    def _spy_preload(*args, **kwargs):
        preload_calls.append(True)
        return []

    monkeypatch.setattr(emb_mod, "preload_windows_ort_dlls", _spy_preload)

    fake_mcp = types.ModuleType("engine.mcp_server")
    fake_mcp.main = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "engine.mcp_server", fake_mcp)
    monkeypatch.setattr(sys, "argv", ["fairyreport-engine.exe"])

    dispatch(["--mcp"])

    assert len(preload_calls) == 1
    assert capsys.readouterr().out == ""


def test_stage_clean_fastembed_model_excludes_hf_cache_subdirs(tmp_path: Path):
    import importlib.util
    import pytest

    spec = importlib.util.spec_from_file_location(
        "pack_portable",
        Path(__file__).resolve().parents[2] / "scripts" / "pack_portable.py",
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    src = tmp_path / "src_models"
    src.mkdir()
    for name in (
        "model_optimized.onnx",
        "config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "special_tokens_map.json",
    ):
        (src / name).write_bytes(b"ok-" + name.encode("utf-8"))

    # 模拟 HuggingFace 嵌套缓存冗余目录（blobs / snapshots / .locks）
    blob_dir = src / "models--qdrant--mini" / "blobs"
    blob_dir.mkdir(parents=True)
    (blob_dir / "huge_duplicate_blob").write_bytes(b"X" * 1024 * 1024)
    (src / "extra_junk.bin").write_bytes(b"junk")

    dst = tmp_path / "dst_models"
    mb = mod.stage_clean_fastembed_model(str(src), str(dst))

    assert mb < 0.01
    copied = sorted(p.name for p in dst.iterdir())
    assert copied == [
        "config.json",
        "model_optimized.onnx",
        "special_tokens_map.json",
        "tokenizer.json",
        "tokenizer_config.json",
    ]
    assert not any(p.is_dir() for p in dst.iterdir())

    # 缺失必需文件时严格报错
    (src / "tokenizer.json").unlink()
    with pytest.raises(RuntimeError, match="缺少必需文件"):
        mod.stage_clean_fastembed_model(str(src), str(tmp_path / "dst_missing"))


def test_stage_offline_model_script_extracts_flat_files_and_purges_temp_cache(tmp_path: Path):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "stage_offline_model",
        Path(__file__).resolve().parents[2] / "scripts" / "stage_offline_model.py",
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def _fake_download(_model_name: str, cache_dir: str):
        base = Path(cache_dir) / "models--qdrant--mini"
        snap = base / "snapshots" / "rev123"
        blobs = base / "blobs"
        snap.mkdir(parents=True)
        blobs.mkdir(parents=True)
        (blobs / "dup_blob").write_bytes(b"B" * 2048)
        for name in mod.REQUIRED_MODEL_FILES:
            (snap / name).write_bytes(b"clean-" + name.encode("utf-8"))

    target_dir = tmp_path / "data" / "fastembed_models"
    total_mb = mod.stage_offline_model(target_dir, download_fn=_fake_download)

    assert total_mb < 0.01
    assert sorted(p.name for p in target_dir.iterdir()) == sorted(mod.REQUIRED_MODEL_FILES)
    assert not any(p.is_dir() for p in target_dir.iterdir())
