"""
tests/test_router.py — Unit tests for the routing rules engine and validator.

Run with:
    pytest tests/ -v
"""

import pytest
from app.models import ExtractedFields
from app.router import ClaimRouter
from app.validator import FNOLValidator


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def make_fields(**overrides) -> ExtractedFields:
    """
    Factory for ExtractedFields with sensible defaults (all mandatory fields
    populated). Override specific fields per test.
    """
    defaults = dict(
        policyNumber="POL-999",
        policyholderName="Jane Smith",
        dateOfLoss="01/10/2024",
        incidentLocation="100 Main St, Austin TX",
        description="Vehicle rear-ended at a traffic stop.",
        claimant="Jane Smith",
        assetType="Sedan",
        assetId="1HGBH41JXMN109186",
        estimatedDamage=8_000.0,
        claimType="automobile",
        initialEstimate=8_000.0,
    )
    defaults.update(overrides)
    return ExtractedFields(**defaults)


router = ClaimRouter()
validator = FNOLValidator()


# ---------------------------------------------------------------------------
# Router tests
# ---------------------------------------------------------------------------

class TestClaimRouter:

    def test_fast_track_all_fields_present_low_damage(self):
        fields = make_fields(estimatedDamage=5_000.0, initialEstimate=5_000.0)
        route, reasoning = router.route(fields, missing_fields=[], inconsistent_fields=[], consistency_warnings=[])
        assert route == "fast-track"
        assert "5,000.00" in reasoning

    def test_fast_track_at_boundary_just_below(self):
        fields = make_fields(estimatedDamage=24_999.99, initialEstimate=24_999.99)
        route, _ = router.route(fields, missing_fields=[], inconsistent_fields=[], consistency_warnings=[])
        assert route == "fast-track"

    def test_manual_review_damage_at_threshold(self):
        fields = make_fields(estimatedDamage=25_000.0, initialEstimate=25_000.0)
        route, reasoning = router.route(fields, missing_fields=[], inconsistent_fields=[], consistency_warnings=[])
        assert route == "manual-review"
        assert "threshold" in reasoning

    def test_manual_review_damage_above_threshold(self):
        fields = make_fields(estimatedDamage=50_000.0, initialEstimate=50_000.0)
        route, _ = router.route(fields, missing_fields=[], inconsistent_fields=[], consistency_warnings=[])
        assert route == "manual-review"

    def test_manual_review_missing_fields(self):
        fields = make_fields(estimatedDamage=5_000.0)
        route, reasoning = router.route(
            fields,
            missing_fields=["policyNumber", "assetId"],
            inconsistent_fields=[],
            consistency_warnings=[],
        )
        assert route == "manual-review"
        assert "policyNumber" in reasoning
        assert "assetId" in reasoning

    def test_specialist_queue_injury_claim(self):
        fields = make_fields(claimType="injury", estimatedDamage=5_000.0)
        route, reasoning = router.route(fields, missing_fields=[], inconsistent_fields=[], consistency_warnings=[])
        assert route == "specialist-queue"
        assert "specialist" in reasoning.lower()

    def test_investigation_flag_fraud_keyword(self):
        fields = make_fields(description="This appears to be a staged accident.")
        route, reasoning = router.route(fields, missing_fields=[], inconsistent_fields=[], consistency_warnings=[])
        assert route == "investigation-flag"
        assert "staged" in reasoning

    def test_investigation_flag_inconsistent_keyword(self):
        fields = make_fields(description="Evidence was inconsistent with reported damage.")
        route, reasoning = router.route(fields, missing_fields=[], inconsistent_fields=[], consistency_warnings=[])
        assert route == "investigation-flag"

    def test_investigation_flag_beats_fast_track(self):
        """Investigation flag must win even when damage is low and fields are complete."""
        fields = make_fields(
            estimatedDamage=1_000.0,
            description="Customer admitted claim is fraudulent."
        )
        route, _ = router.route(fields, missing_fields=[], inconsistent_fields=[], consistency_warnings=[])
        assert route == "investigation-flag"

    def test_investigation_flag_beats_injury(self):
        """Investigation flag must win even over specialist queue."""
        fields = make_fields(
            claimType="injury",
            description="This appears to be a staged accident."
        )
        route, _ = router.route(fields, missing_fields=[], inconsistent_fields=[], consistency_warnings=[])
        assert route == "investigation-flag"

    def test_reasoning_includes_consistency_warnings_on_fast_track(self):
        fields = make_fields(estimatedDamage=5_000.0)
        route, reasoning = router.route(
            fields,
            missing_fields=[],
            inconsistent_fields=["dateOfLoss"],
            consistency_warnings=["Date of loss is in the future"],
        )
        assert route == "fast-track"
        assert "Date of loss is in the future" in reasoning

    def test_zero_damage_fast_track(self):
        """Zero damage should still fast-track (it's below the threshold)."""
        fields = make_fields(estimatedDamage=0.0, initialEstimate=0.0)
        route, _ = router.route(fields, missing_fields=[], inconsistent_fields=[], consistency_warnings=[])
        assert route == "fast-track"


# ---------------------------------------------------------------------------
# Validator tests
# ---------------------------------------------------------------------------

class TestFNOLValidator:

    def test_all_mandatory_fields_present(self):
        fields = make_fields()
        missing, inconsistent, warnings = validator.validate(fields)
        assert missing == []

    def test_detects_missing_policy_number(self):
        fields = make_fields(policyNumber=None)
        missing, _, _ = validator.validate(fields)
        assert "policyNumber" in missing

    def test_detects_missing_description(self):
        fields = make_fields(description=None)
        missing, _, _ = validator.validate(fields)
        assert "description" in missing

    def test_detects_multiple_missing_fields(self):
        fields = make_fields(policyNumber=None, assetId=None, claimType=None)
        missing, _, _ = validator.validate(fields)
        assert "policyNumber" in missing
        assert "assetId" in missing
        assert "claimType" in missing

    def test_empty_string_counts_as_missing(self):
        fields = make_fields(policyholderName="   ")
        missing, _, _ = validator.validate(fields)
        assert "policyholderName" in missing

    def test_consistency_warning_negative_damage(self):
        fields = make_fields(estimatedDamage=-500.0)
        _, inconsistent, warnings = validator.validate(fields)
        assert "estimatedDamage" in inconsistent
        assert any("negative" in w.lower() for w in warnings)

    def test_consistency_warning_mismatched_estimates(self):
        fields = make_fields(estimatedDamage=5_000.0, initialEstimate=3_000.0)
        _, inconsistent, warnings = validator.validate(fields)
        assert "estimatedDamage" in inconsistent
        assert "initialEstimate" in inconsistent
        assert any("does not match" in w for w in warnings)

    def test_no_warning_when_estimates_match(self):
        fields = make_fields(estimatedDamage=5_000.0, initialEstimate=5_000.0)
        _, inconsistent, warnings = validator.validate(fields)
        mismatch = [w for w in warnings if "does not match" in w]
        assert mismatch == []
