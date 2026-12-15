"""Tests for Phase 2 image preprocessing and standalone compressor."""

from __future__ import annotations

import io

import pytest
from PIL import Image, ImageDraw

from extraction_core.preprocess import (
    ImageValidationError,
    PreprocessOptions,
    compress_image,
    preprocess_image,
    split_image_into_chunks,
)


def _make_sample_image(width: int = 1200, height: int = 900, fmt: str = "PNG") -> bytes:
    img = Image.new("RGB", (width, height), color=(250, 248, 242))
    draw = ImageDraw.Draw(img)
    for y in range(40, height - 40, 40):
        draw.line([(40, y), (width - 40, y)], fill=(30, 30, 60), width=3)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def test_validate_rejects_empty_and_corrupt():
    with pytest.raises(ImageValidationError, match="empty"):
        preprocess_image(b"")
    with pytest.raises(ImageValidationError, match="Invalid"):
        preprocess_image(b"not-an-image")
    with pytest.raises(ImageValidationError, match="max size"):
        preprocess_image(_make_sample_image(100, 100), options=PreprocessOptions(max_image_bytes=10))


def test_compress_image_reduces_size_and_resizes():
    # Realistic camera-like image (uncompressed/noisy RGB) compresses significantly
    import numpy as np

    rng = np.random.default_rng(42)
    arr = rng.integers(180, 255, size=(1800, 2000, 3), dtype=np.uint8)
    pil_img = Image.fromarray(arr, mode="RGB")
    buf = io.BytesIO()
    pil_img.save(buf, format="PNG")
    raw = buf.getvalue()

    res = compress_image(raw, max_image_side=1600)
    assert res.before_bytes == len(raw)
    assert res.after_bytes < res.before_bytes
    assert res.savings_percent > 0
    assert max(res.width, res.height) <= 1600
    assert res.estimated_tokens >= 258
    assert len(res.image_hash) == 64


def test_exif_transpose_orientation():
    # Create portrait-ish image tagged with EXIF Orientation=6 (90 deg CW)
    img = Image.new("RGB", (400, 200), color=(255, 255, 255))
    exif = img.getexif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    res = compress_image(buf.getvalue(), deskew=False)
    assert res.height == 400
    assert res.width == 200


def test_smart_split_tall_page_creates_overlapping_chunks():
    tall = _make_sample_image(800, 2400, fmt="JPEG")
    res = preprocess_image(tall, original_name="tall.jpg")
    assert len(res.chunks) == 2

    chunks_3 = split_image_into_chunks(res.compressed_bytes, num_strips=3, overlap_ratio=0.10)
    assert len(chunks_3) == 3
    for c in chunks_3:
        opened = Image.open(io.BytesIO(c))
        assert opened.size[0] == res.width
        assert opened.size[1] > 0


def test_binarise_toggle():
    raw = _make_sample_image(400, 300, fmt="PNG")
    res_gray = compress_image(raw, binarise=False)
    res_bin = compress_image(raw, binarise=True)
    assert res_gray.after_bytes > 0
    assert res_bin.after_bytes > 0


def test_two_column_vertical_split():
    from extraction_core.preprocess import split_two_columns_if_present

    img = Image.new("RGB", (800, 1000), color=(250, 250, 248))
    draw = ImageDraw.Draw(img)
    # Center vertical divider
    draw.line([(400, 20), (400, 980)], fill=(20, 20, 40), width=4)
    # Left column lines
    for y in range(60, 900, 60):
        draw.line([(40, y), (340, y)], fill=(30, 30, 60), width=4)
    # Right column lines
    for y in range(60, 900, 60):
        draw.line([(440, y), (740, y)], fill=(30, 30, 60), width=4)
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    cols = split_two_columns_if_present(buf.getvalue())
    assert len(cols) == 2
