"""
嵌入模块单元测试：FastEmbedEmbedder 本地优先加载与持久化缓存路径测试。
"""
import builtins
import math
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from engine.app.config import settings
from engine.app.embedding import (
    DeterministicStubEmbedder,
    FastEmbedEmbedder,
    LexicalHashEmbedder,
    get_embedder,
    preload_windows_ort_dlls,
    set_embedder,
)


def test_deterministic_stub_embedder():
    embedder = DeterministicStubEmbedder()
    assert embedder.dim == 384
    res = embedder.encode(["你好", "世界"])
    assert len(res) == 2
    assert len(res[0]) == 384
    assert len(res[1]) == 384


def test_fastembed_embedder_uses_local_repo_model(tmp_path):
    embedder = FastEmbedEmbedder()
    assert embedder.dim == 384

    # 触发加载时应传入 specific_model_path（本地预置模型存在）或 cache_dir（回退缓存目录）
    with patch("fastembed.TextEmbedding") as mock_cls:
        mock_instance = MagicMock()
        mock_instance.embed.return_value = [[0.1] * 384]
        mock_cls.return_value = mock_instance

        # 触发 _ensure_model
        out = embedder.encode(["测试"])
        assert len(out) == 1
        assert len(out[0]) == 384
        mock_cls.assert_called_once()
        _, kwargs = mock_cls.call_args
        # 验证是否指定了 specific_model_path 或 cache_dir
        assert "specific_model_path" in kwargs or "cache_dir" in kwargs


def test_fastembed_embedder_fallback_to_data_dir(tmp_path):
    embedder = FastEmbedEmbedder()

    # 在 engine_data_dir/models/fastembed 存在模拟模型文件时，验证 TextEmbedding 被正常触发初始化一次
    data_model_dir = tmp_path / "models" / "fastembed"
    data_model_dir.mkdir(parents=True)
    (data_model_dir / "model_optimized.onnx").write_text("fake onnx", encoding="utf-8")

    with patch("fastembed.TextEmbedding") as mock_cls:
        mock_instance = MagicMock()
        mock_instance.embed.return_value = [[0.1] * 384]
        mock_cls.return_value = mock_instance

        with patch.object(settings, "engine_data_dir", str(tmp_path)):
            embedder._ensure_model()
            mock_cls.assert_called_once()


def test_get_set_embedder():
    original = get_embedder()
    stub = DeterministicStubEmbedder()
    set_embedder(stub)
    assert get_embedder() is stub
    set_embedder(None)
    # 重置后懒加载
    new_embedder = get_embedder()
    assert isinstance(new_embedder, FastEmbedEmbedder)
    # 恢复原状
    set_embedder(original)


def test_lexical_hash_embedder_normalized_and_semantic_ranking():
    embedder = LexicalHashEmbedder()
    assert embedder.dim == 384
    assert embedder.is_degraded is True
    assert embedder.embed_mode == "lexical_hash"

    query = "智能算力中心项目估算总投资 125000 万元 PUE 指标 1.18"
    relevant = "本项目规划建设智能算力规模 42 EFLOPS，估算总投资为 125000 万元，平均设计 PUE 指标控制在 1.18 以内。"
    unrelated = "市政道路雨水排水管网清淤工程与行道树绿化养护施工组织方案。"
    empty = "   "

    vecs = embedder.encode([query, relevant, unrelated, empty])
    assert len(vecs) == 4
    for v in vecs:
        assert len(v) == 384
        norm = math.sqrt(sum(x * x for x in v))
        assert abs(norm - 1.0) < 1e-6

    sim_rel = sum(a * b for a, b in zip(vecs[0], vecs[1]))
    sim_unrel = sum(a * b for a, b in zip(vecs[0], vecs[2]))
    assert sim_rel > 0.35
    assert sim_rel > sim_unrel + 0.25


def test_fastembed_degrades_gracefully_on_onnxruntime_dll_init_error():
    embedder = FastEmbedEmbedder(allow_fallback=True)
    assert embedder.is_degraded is False
    assert embedder.embed_mode == "fastembed"

    dll_err = ImportError(
        "DLL load failed while importing onnxruntime_pybind11_state: 动态链接库(DLL)初始化例程失败。"
    )
    with patch("fastembed.TextEmbedding", side_effect=dll_err):
        vecs = embedder.encode(["长三角储能电站可行性研究总投资 50000 万元"])

    assert embedder.is_degraded is True
    assert embedder.embed_mode == "lexical_hash"
    assert "onnxruntime_pybind11_state" in (embedder.degraded_reason or "")
    assert len(vecs) == 1
    assert len(vecs[0]) == 384


def test_fastembed_preserves_missing_rag_optional_dependency_error(monkeypatch):
    embedder = FastEmbedEmbedder(allow_fallback=True)
    real_import = builtins.__import__

    def _fake_import(name, *args, **kwargs):
        if name == "fastembed" or name.startswith("fastembed."):
            raise ModuleNotFoundError("No module named 'fastembed'", name="fastembed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _fake_import)
    with pytest.raises(ImportError, match=r"fairyreport-mcp\[rag\]"):
        embedder.encode(["测试轻量环境缺少 fastembed 包"])
    assert embedder.is_degraded is False


def test_fastembed_allow_fallback_false_raises_for_pack_builder():
    embedder = FastEmbedEmbedder(allow_fallback=False)
    dll_err = ImportError(
        "DLL load failed while importing onnxruntime_pybind11_state: 动态链接库(DLL)初始化例程失败。"
    )
    with patch("fastembed.TextEmbedding", side_effect=dll_err):
        with pytest.raises(ImportError, match="onnxruntime_pybind11_state"):
            embedder.encode(["官方知识包构建必须严格报错"])


def test_preload_windows_ort_dlls_silent_on_stdout_and_build_version_check(
    capsys, monkeypatch, tmp_path
):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    (tmp_path / "onnxruntime" / "capi").mkdir(parents=True)

    preload_windows_ort_dlls(force=True)
    captured = capsys.readouterr()
    assert captured.out == ""

    if sys.platform == "win32":
        from scripts.build_engine import _MIN_MSVC_RUNTIME_VERSION, _get_windows_dll_version

        sys32_msvcp = Path(r"C:\Windows\System32\msvcp140.dll")
        if sys32_msvcp.is_file():
            ver = _get_windows_dll_version(sys32_msvcp)
            assert ver is not None
            assert ver[:2] >= _MIN_MSVC_RUNTIME_VERSION
