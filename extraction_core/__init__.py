"""Reusable extraction core package. Zero knowledge of any specific business."""

from extraction_core.profile import FieldSpec, ProjectProfile, load_profile
from extraction_core.schemas import (
    ExtractedLineSchema,
    ExtractionOptions,
    ExtractionResult,
    ChunkExtractionResponse,
)

__all__ = [
    "FieldSpec",
    "ProjectProfile",
    "load_profile",
    "ExtractedLineSchema",
    "ExtractionOptions",
    "ExtractionResult",
    "ChunkExtractionResponse",
    "run_extraction",
]


def run_extraction(images: list[bytes], profile: ProjectProfile, options: ExtractionOptions | None = None) -> ExtractionResult:
    """Public entrypoint for running extraction on a list of image bytes.

    Implemented in full when the pipeline module is wired in Phase 5.
    """
    from extraction_core.pipeline import execute_extraction_pipeline

    return execute_extraction_pipeline(images=images, profile=profile, options=options or ExtractionOptions())
