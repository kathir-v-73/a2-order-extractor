"""Image validation, EXIF correction, denoising/CLAHE/deskew, compression, and smart chunk splitting."""

from __future__ import annotations

import hashlib
import io
import math
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:
    pass

ALLOWED_FORMATS = {"JPEG", "JPG", "PNG", "WEBP", "HEIF", "HEIC"}


class ImageValidationError(ValueError):
    """Raised when an uploaded image fails format, emptiness, or size validation."""


@dataclass
class PreprocessOptions:
    """Configurable preprocessing options (hashed into extraction_cache key)."""

    max_image_side: int = 2000
    max_image_bytes: int = 15_728_640
    jpeg_quality: int = 85
    denoise: bool = True
    clahe: bool = True
    deskew: bool = True
    binarise: bool = False
    lines_per_chunk: int = 40
    overlap_ratio: float = 0.10

    def opts_hash(self) -> str:
        payload = (
            f"{self.max_image_side}:{self.jpeg_quality}:{self.denoise}:"
            f"{self.clahe}:{self.deskew}:{self.binarise}:{self.lines_per_chunk}:{self.overlap_ratio}"
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class CompressedImageResult:
    """Output of compress_image() and preprocess_image()."""

    original_name: str
    image_hash: str
    before_bytes: int
    after_bytes: int
    savings_percent: float
    estimated_tokens: int
    width: int
    height: int
    compressed_bytes: bytes
    chunks: list[bytes] = field(default_factory=list)


def validate_image_bytes(data: bytes, max_bytes: int = 15_728_640) -> Image.Image:
    """Validate non-empty, size limit, and allowed image format before any disk write."""
    if not data:
        raise ImageValidationError("Image file is empty")
    if len(data) > max_bytes:
        raise ImageValidationError(f"Image exceeds max size of {max_bytes} bytes ({len(data)} bytes)")

    try:
        img = Image.open(io.BytesIO(data))
        img.verify()
        img = Image.open(io.BytesIO(data))
    except Exception as exc:
        raise ImageValidationError(f"Invalid or corrupted image: {exc}") from exc

    fmt = (img.format or "").upper()
    if fmt not in ALLOWED_FORMATS:
        raise ImageValidationError(f"Unsupported image format: {fmt or 'unknown'}")
    return img


def estimate_image_tokens(width: int, height: int) -> int:
    """Tile-based Gemini vision token estimate (258 tokens per 768x768 tile, min 258)."""
    tiles_w = max(1, math.ceil(width / 768))
    tiles_h = max(1, math.ceil(height / 768))
    return tiles_w * tiles_h * 258


def _deskew_gray(gray: np.ndarray) -> np.ndarray:
    """Estimate small skew angle via minAreaRect on dark ink pixels and deskew if > 0.5 deg."""
    inv = cv2.bitwise_not(gray)
    _, thresh = cv2.threshold(inv, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    coords = np.column_stack(np.where(thresh > 0))
    if len(coords) < 50:
        return gray
    angle = cv2.minAreaRect(coords[:, ::-1].astype(np.float32))[-1]
    if angle < -45:
        angle = 90 + angle
    elif angle > 45:
        angle = angle - 90
    if abs(angle) < 0.5 or abs(angle) > 15.0:
        return gray
    h, w = gray.shape[:2]
    center = (w / 2.0, h / 2.0)
    mat = cv2.getRotationMatrix2D(center, angle, 1.0)
    return cv2.warpAffine(gray, mat, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def _resize_to_max_side(img_arr: np.ndarray, max_side: int) -> np.ndarray:
    h, w = img_arr.shape[:2]
    longest = max(h, w)
    if longest <= max_side:
        return img_arr
    scale = max_side / float(longest)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    return cv2.resize(img_arr, (new_w, new_h), interpolation=cv2.INTER_AREA)


def _encode_jpeg(img_arr: np.ndarray, quality: int = 85) -> bytes:
    if img_arr.ndim == 2:
        pil_img = Image.fromarray(img_arr, mode="L").convert("RGB")
    else:
        pil_img = Image.fromarray(img_arr, mode="RGB")
    buf = io.BytesIO()
    pil_img.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def split_two_columns_if_present(img_bytes: bytes, jpeg_quality: int = 85) -> list[bytes]:
    """Detect a 2-column vertical divider line (including slightly tilted pen lines) and return [left, right]."""
    pil_img = Image.open(io.BytesIO(img_bytes)).convert("L")
    arr = np.array(pil_img)
    h, w = arr.shape[:2]
    if w < 500 or h < 400:
        return [img_bytes]

    x_min = int(w * 0.35)
    x_max = int(w * 0.70)
    edges = cv2.Canny(arr, 40, 120)
    lines = cv2.HoughLinesP(
        edges,
        rho=1,
        theta=np.pi / 180,
        threshold=60,
        minLineLength=int(h * 0.45),
        maxLineGap=40,
    )
    split_x = None
    if lines is not None:
        best_len = 0.0
        for line in lines:
            x1, y1, x2, y2 = np.asarray(line).reshape(-1)[:4]
            dy = abs(y2 - y1)
            dx = abs(x2 - x1)
            mid_x = (x1 + x2) // 2
            # Near-vertical line inside the middle 35%-70% band
            if dy > h * 0.45 and dx < w * 0.08 and x_min <= mid_x <= x_max:
                length = float(np.hypot(dx, dy))
                if length > best_len:
                    best_len = length
                    split_x = mid_x

    if split_x is None:
        return [img_bytes]

    pad = max(12, int(w * 0.02))
    rgb_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    left_crop = rgb_img.crop((0, 0, min(w, split_x + pad), h))
    right_crop = rgb_img.crop((max(0, split_x - pad), 0, w, h))

    out: list[bytes] = []
    for crop in (left_crop, right_crop):
        buf = io.BytesIO()
        crop.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
        out.append(buf.getvalue())
    return out


def split_image_into_chunks(
    img_bytes: bytes,
    num_strips: int = 2,
    overlap_ratio: float = 0.10,
    jpeg_quality: int = 85,
) -> list[bytes]:
    """Split a compressed image into overlapping vertical strips."""
    if num_strips <= 1:
        return [img_bytes]

    pil_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    w, h = pil_img.size
    if h < num_strips * 100:
        return [img_bytes]

    step = h / num_strips
    overlap_px = int(round(step * overlap_ratio))
    chunks: list[bytes] = []
    for idx in range(num_strips):
        top = max(0, int(round(idx * step)) - (overlap_px if idx > 0 else 0))
        bottom = min(h, int(round((idx + 1) * step)) + (overlap_px if idx < num_strips - 1 else 0))
        crop = pil_img.crop((0, top, w, bottom))
        buf = io.BytesIO()
        crop.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
        chunks.append(buf.getvalue())
    return chunks


def crop_vertical_slice(img_bytes: bytes, y_start_ratio: float, y_end_ratio: float, jpeg_quality: int = 85) -> bytes:
    """Crop a horizontal band of an image (used for single-line repair re-reads)."""
    pil_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    w, h = pil_img.size
    top = max(0, min(h - 1, int(round(h * y_start_ratio))))
    bottom = max(top + 1, min(h, int(round(h * y_end_ratio))))
    crop = pil_img.crop((0, top, w, bottom))
    buf = io.BytesIO()
    crop.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
    return buf.getvalue()


def preprocess_image(
    data: bytes,
    original_name: str = "upload.jpg",
    options: PreprocessOptions | None = None,
    expected_lines: int | None = None,
) -> CompressedImageResult:
    """Validate, EXIF-orient, clean, resize, compress, and smart-split an image."""
    opts = options or PreprocessOptions()
    pil_img = validate_image_bytes(data, max_bytes=opts.max_image_bytes)
    image_hash = hashlib.sha256(data).hexdigest()
    before_bytes = len(data)

    # Fix EXIF orientation and convert to RGB
    pil_img = ImageOps.exif_transpose(pil_img).convert("RGB")
    rgb = np.array(pil_img)

    # Grayscale -> light denoise -> CLAHE -> optional deskew -> optional binarise
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    if opts.denoise:
        gray = cv2.fastNlMeansDenoising(gray, None, h=5, templateWindowSize=7, searchWindowSize=21)
    if opts.clahe:
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gray = clahe.apply(gray)
    if opts.deskew:
        gray = _deskew_gray(gray)
    if opts.binarise:
        gray = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 25, 11
        )

    resized = _resize_to_max_side(gray, opts.max_image_side)
    h, w = resized.shape[:2]
    compressed_bytes = _encode_jpeg(resized, quality=opts.jpeg_quality)
    after_bytes = len(compressed_bytes)
    savings_percent = round(((before_bytes - after_bytes) / before_bytes) * 100.0, 2) if before_bytes else 0.0

    # Smart split: first check for 2-column vertical layout (Left col -> Right col),
    # then split tall columns into overlapping horizontal strips if needed.
    col_parts = split_two_columns_if_present(compressed_bytes, jpeg_quality=opts.jpeg_quality)

    num_strips = 1
    if expected_lines and expected_lines > opts.lines_per_chunk:
        num_strips = math.ceil(expected_lines / opts.lines_per_chunk)
    elif h > w * 1.8 and h > 1400:
        num_strips = 2

    chunks: list[bytes] = []
    for part in col_parts:
        chunks.extend(
            split_image_into_chunks(
                part,
                num_strips=num_strips,
                overlap_ratio=opts.overlap_ratio,
                jpeg_quality=opts.jpeg_quality,
            )
        )
    est_tokens = sum(estimate_image_tokens(max(1, w // len(col_parts)), max(1, h // max(1, num_strips))) for _ in chunks)

    return CompressedImageResult(
        original_name=original_name,
        image_hash=image_hash,
        before_bytes=before_bytes,
        after_bytes=after_bytes,
        savings_percent=savings_percent,
        estimated_tokens=est_tokens,
        width=w,
        height=h,
        compressed_bytes=compressed_bytes,
        chunks=chunks,
    )


def compress_image(data: bytes, **opts: Any) -> CompressedImageResult:
    """Standalone compression helper exposed for the API and Streamlit compressor tool."""
    options = PreprocessOptions(**opts)
    return preprocess_image(data=data, original_name="compressed.jpg", options=options)
