"""
agent.py — Orchestrates the full FNOL processing pipeline.

Pipeline:
  PDF bytes/path → Extractor → Validator → Router → ClaimProcessingResponse

This is the single entry point for all claim processing logic.
FastAPI endpoints call this; tests can call this directly too.
"""

import logging
from pathlib import Path

from app.extractor import FNOLExtractor
from app.validator import FNOLValidator
from app.router import ClaimRouter
from app.models import ClaimProcessingResponse

logger = logging.getLogger(__name__)

# Singletons — safe to reuse across requests (stateless)
_extractor = FNOLExtractor()
_validator = FNOLValidator()
_router = ClaimRouter()


def process_claim_from_bytes(pdf_bytes: bytes, filename: str = "") -> ClaimProcessingResponse:
    """
    Full pipeline from raw PDF bytes to a structured ClaimProcessingResponse.

    Args:
        pdf_bytes: Raw bytes of the uploaded PDF.

    Returns:
        ClaimProcessingResponse with all fields populated.
    """
    logger.info("--- Starting FNOL claim processing pipeline ---")

    # Step 1: Extract
    fields = _extractor.extract_from_bytes(pdf_bytes, filename=filename)

    # Step 2: Validate
    missing_fields, inconsistent_fields, consistency_warnings = _validator.validate(fields)

    # Step 3: Route
    recommended_route, reasoning = _router.route(
        fields, missing_fields, inconsistent_fields, consistency_warnings
    )

    logger.info(
        "Pipeline complete — route=%s, missing=%d, inconsistent=%d",
        recommended_route, len(missing_fields), len(inconsistent_fields)
    )

    return ClaimProcessingResponse(
        extractedFields=fields.to_api_dict(),
        missingFields=missing_fields,
        inconsistentFields=inconsistent_fields,
        recommendedRoute=recommended_route,
        reasoning=reasoning,
    )


def process_claim_from_path(pdf_path: str | Path) -> ClaimProcessingResponse:
    """
    Full pipeline from a local PDF file path.
    Useful for CLI usage and testing.

    Args:
        pdf_path: Path to the PDF file.

    Returns:
        ClaimProcessingResponse with all fields populated.
    """
    path = Path(pdf_path)
    logger.info("Processing claim from file: %s", path.name)
    pdf_bytes = path.read_bytes()
    return process_claim_from_bytes(pdf_bytes, filename=path.name)
