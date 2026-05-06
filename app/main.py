"""
main.py — FastAPI application entry point.

Endpoints:
  GET  /health                    — liveness check
  POST /api/v1/claims/process     — upload FNOL PDF, receive structured JSON

Run with:
  uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
"""

import logging
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, UploadFile, HTTPException, status
from fastapi.responses import JSONResponse

from app.models import HealthResponse, ClaimProcessingResponse
from app.agent import process_claim_from_bytes

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# App lifecycle
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Claims Processing Agent starting up...")
    yield
    logger.info("Claims Processing Agent shutting down.")


# ---------------------------------------------------------------------------
# App instance
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Autonomous Insurance Claims Processing Agent",
    description=(
        "Extracts key fields from FNOL (First Notice of Loss) documents, "
        "identifies missing or inconsistent fields, classifies the claim, "
        "and routes it to the correct workflow."
    ),
    version="1.0.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get(
    "/health",
    response_model=HealthResponse,
    summary="Health check",
    tags=["Health"],
)
async def health_check() -> HealthResponse:
    """Returns service liveness status."""
    return HealthResponse(status="ok", version="1.0.0")


@app.post(
    "/api/v1/claims/process",
    response_model=None,  # We return raw dict for exact JSON shape control
    summary="Process an FNOL document",
    tags=["Claims"],
    responses={
        200: {
            "description": "Claim processed successfully",
            "content": {
                "application/json": {
                    "example": {
                        "extractedFields": {
                            "policyNumber": "POL-123456",
                            "policyholderName": "John Doe",
                        },
                        "missingFields": ["assetId"],
                        "recommendedRoute": "manual-review",
                        "reasoning": "Mandatory field assetId is missing.",
                    }
                }
            },
        },
        400: {"description": "File is not a valid PDF"},
        422: {"description": "No file provided"},
        500: {"description": "Internal processing error"},
    },
)
async def process_claim(
    file: UploadFile = File(..., description="FNOL document in PDF format"),
) -> JSONResponse:
    """
    Upload a FNOL PDF document to extract fields, validate, and route the claim.

    - Accepts **multipart/form-data** with a single `file` field.
    - Returns a JSON object with `extractedFields`, `missingFields`,
      `recommendedRoute`, and `reasoning`.
    """

    # Validate content type
    if file.content_type not in ("application/pdf", "application/octet-stream", "text/plain"):
        fname = (file.filename or "").lower()
        if not (fname.endswith(".pdf") or fname.endswith(".txt")):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Expected a PDF or TXT file, got content-type: {file.content_type}",
            )

    logger.info("Received file: %s (%s)", file.filename, file.content_type)

    try:
        pdf_bytes = await file.read()

        if len(pdf_bytes) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded file is empty.",
            )

        result: ClaimProcessingResponse = process_claim_from_bytes(
            pdf_bytes, filename=file.filename or ""
        )
        return JSONResponse(content=result.to_api_dict(), status_code=status.HTTP_200_OK)

    except FileNotFoundError as exc:
        logger.error("File error: %s", exc)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    except Exception as exc:
        logger.exception("Unexpected error processing claim: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An internal error occurred while processing the claim. Check server logs.",
        )
