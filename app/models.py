"""
Pydantic v2 schemas for the FNOL Claims Processing Agent.
Defines input/output contracts for extraction, validation, and routing.
"""

from typing import Any
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Extracted Fields Schema
# ---------------------------------------------------------------------------

class ExtractedFields(BaseModel):
    """All fields expected to be extracted from an FNOL document."""

    # Policy Information
    policy_number: str | None = Field(None, alias="policyNumber")
    policyholder_name: str | None = Field(None, alias="policyholderName")
    effective_date_start: str | None = Field(None, alias="effectiveDateStart")
    effective_date_end: str | None = Field(None, alias="effectiveDateEnd")

    # Incident Information
    date_of_loss: str | None = Field(None, alias="dateOfLoss")
    time_of_loss: str | None = Field(None, alias="timeOfLoss")
    incident_location: str | None = Field(None, alias="incidentLocation")
    description: str | None = Field(None, alias="description")

    # Involved Parties
    claimant: str | None = Field(None, alias="claimant")
    third_parties: list[str] = Field(default_factory=list, alias="thirdParties")
    contact_details: str | None = Field(None, alias="contactDetails")

    # Asset Details
    asset_type: str | None = Field(None, alias="assetType")
    asset_id: str | None = Field(None, alias="assetId")
    estimated_damage: float | None = Field(None, alias="estimatedDamage")

    # Other Mandatory Fields
    claim_type: str | None = Field(None, alias="claimType")
    attachments: list[str] = Field(default_factory=list, alias="attachments")
    initial_estimate: float | None = Field(None, alias="initialEstimate")

    model_config = {"populate_by_name": True}

    def to_api_dict(self) -> dict[str, Any]:
        """Serialize using camelCase aliases for the API response."""
        return self.model_dump(by_alias=True)


# ---------------------------------------------------------------------------
# Claim Processing Response Schema
# ---------------------------------------------------------------------------

class ClaimProcessingResponse(BaseModel):
    """Final output schema matching the assessment brief specification."""

    extracted_fields: dict[str, Any] = Field(alias="extractedFields")
    missing_fields: list[str] = Field(alias="missingFields")
    inconsistent_fields: list[str] = Field(alias="inconsistentFields")
    recommended_route: str = Field(alias="recommendedRoute")
    reasoning: str = Field(alias="reasoning")

    model_config = {"populate_by_name": True}

    def to_api_dict(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True)


# ---------------------------------------------------------------------------
# Health Check Schema
# ---------------------------------------------------------------------------

class HealthResponse(BaseModel):
    status: str
    version: str
