"""Pydantic v2 schemas for extraction inputs, outputs, and intermediate records."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class ExtractionOptions(BaseModel):
    """Runtime options for an extraction job."""

    output_language: Literal["en", "ta", "both"] | None = None
    binarise: bool = False
    deskew: bool = True
    max_image_side: int = 2000
    lines_per_chunk: int = 40
    two_pass_mode: bool = False
    enable_escalation: bool = False
    bare_number_meaning: Literal["quantity", "weight", "ask"] = "ask"
    job_id: str | None = None
    client_id: int | None = None


class ExtractedLineSchema(BaseModel):
    """Structured representation of a single extracted order line."""

    line_no: int = Field(..., ge=1)
    raw_line_text: str = Field(..., min_length=1)
    product_name: str | None = None
    name_en: str | None = None
    name_ta: str | None = None
    name_tanglish: str | None = None
    original_name: str | None = None
    qualifier: str | None = None
    category: str | None = None
    brand: str | None = None
    size_spec: str | None = None
    grade: str | None = None
    purity: str | None = None
    unit: str | None = None
    quantity: float | None = None
    individual_weight: float | None = None
    total_weight: float | None = None
    unit_price: float | None = None
    amount: float | None = None
    bare_number: float | None = None
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    needs_review: bool = False
    review_reason: str | None = None
    alt_reading: str | None = None


class ChunkExtractionResponse(BaseModel):
    """JSON schema enforced on Gemini extraction responses."""

    lines_detected: int = Field(..., ge=0)
    items: list[ExtractedLineSchema] = Field(default_factory=list)


class VisionLineSchema(BaseModel):
    """Compact vision-extraction schema to avoid wasted null-field output tokens."""

    line_no: int = Field(..., ge=1)
    raw_line_text: str = Field(..., min_length=1)
    name_en: str | None = None
    qualifier: str | None = None
    purity: str | None = None
    unit: str | None = None
    quantity: float | None = None
    individual_weight: float | None = None
    unit_price: float | None = None
    bare_number: float | None = None
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    needs_review: bool = False
    review_reason: str | None = None
    alt_reading: str | None = None


class VisionChunkResponse(BaseModel):
    """Compact JSON schema for primary vision extraction."""

    lines_detected: int = Field(..., ge=0)
    items: list[VisionLineSchema] = Field(default_factory=list)


class ImagePreprocessStats(BaseModel):
    """Metrics returned for each preprocessed image."""

    original_name: str
    image_hash: str
    before_bytes: int
    after_bytes: int
    savings_percent: float
    estimated_tokens: int
    chunk_count: int = 1


class ExtractionResult(BaseModel):
    """Complete result returned by run_extraction()."""

    profile_name: str
    profile_hash: str
    prompt_version: str
    status: Literal["completed", "partial", "cancelled", "failed"] = "completed"
    lines: list[ExtractedLineSchema] = Field(default_factory=list)
    image_stats: list[ImagePreprocessStats] = Field(default_factory=list)
    total_tokens: int = 0
    total_cost: float = 0.0
    cache_hits: int = 0
    repairs_made: int = 0
    error_message: str | None = None
