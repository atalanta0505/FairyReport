"""
下载并整理 FairyReport 离线语义向量模型至 data/fastembed_models/（仅保留必需平铺文件，零冗余缓存）。

用法：
    python scripts/stage_offline_model.py
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
REQUIRED_MODEL_FILES = (
    "model_optimized.onnx",
    "config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
)
MAX_MODEL_DIR_MB = 280.0


def _verify_clean_model_dir(model_dir: Path) -> float:
    subdirs = [p.name for p in model_dir.iterdir() if p.is_dir()]
    if subdirs:
        raise RuntimeError(
            f"模型目录 {model_dir} 存在不允许的冗余子目录：{', '.join(subdirs)}"
        )
    missing = [name for name in REQUIRED_MODEL_FILES if not (model_dir / name).is_file()]
    if missing:
        raise RuntimeError(f"模型目录 {model_dir} 缺少必需文件：{', '.join(missing)}")

    files = [p for p in model_dir.iterdir() if p.is_file()]
    total_mb = sum(p.stat().st_size for p in files) / (1024 * 1024)
    if total_mb > MAX_MODEL_DIR_MB:
        raise RuntimeError(
            f"模型目录体积异常过大（{total_mb:.2f} MB > {MAX_MODEL_DIR_MB:.0f} MB），疑似混入重复缓存！"
        )
    return total_mb


def stage_offline_model(model_dir: Path, *, download_fn=None) -> float:
    """确保 model_dir 仅包含 5 个纯净平铺模型文件；缺失时下载到独立临时目录后提取并清理缓存。"""
    already_complete = model_dir.is_dir() and all(
        (model_dir / name).is_file() for name in REQUIRED_MODEL_FILES
    )
    if already_complete:
        # 若既有目录中混入历史嵌套子目录（如旧缓存残留），清理子目录保留 5 个必需文件
        for child in list(model_dir.iterdir()):
            if child.is_dir():
                shutil.rmtree(child)
        return _verify_clean_model_dir(model_dir)

    with tempfile.TemporaryDirectory(prefix="fairyreport_fastembed_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        if download_fn is not None:
            download_fn(MODEL_NAME, str(tmp_path))
        else:
            from fastembed import TextEmbedding

            TextEmbedding(MODEL_NAME, cache_dir=str(tmp_path))

        onnx_candidates = list(tmp_path.rglob("model_optimized.onnx"))
        if not onnx_candidates:
            raise RuntimeError(f"在临时下载目录 {tmp_path} 中未找到 model_optimized.onnx")

        snapshot_dir = onnx_candidates[0].parent
        if model_dir.exists():
            shutil.rmtree(model_dir)
        model_dir.mkdir(parents=True, exist_ok=True)

        for name in REQUIRED_MODEL_FILES:
            src = snapshot_dir / name
            if not src.is_file():
                raise RuntimeError(f"下载产物缺少必需模型文件：{src}")
            shutil.copy2(src, model_dir / name)

    return _verify_clean_model_dir(model_dir)


def main() -> int:
    model_dir = REPO_ROOT / "data" / "fastembed_models"
    total_mb = stage_offline_model(model_dir)
    names = sorted(p.name for p in model_dir.iterdir() if p.is_file())
    print(f"离线模型已就绪（{total_mb:.2f} MB，零冗余子目录）：{', '.join(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
