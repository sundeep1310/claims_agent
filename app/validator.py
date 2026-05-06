"""
validator.py — Missing field detection and consistency checks.

Rules:
  - MANDATORY_FIELDS: every claim must have these populated.
  - Consistency checks flag logical contradictions (e.g. end date before start date).
  - Returns a plain list of field names (camelCase) that are absent or empty.
"""

import logging
from datetime import datetime

from app.models import ExtractedFields

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Mandatory field registry
# Maps internal Python attribute name → camelCase API name (for reporting)
# ---------------------------------------------------------------------------

MANDATORY_FIELDS: list[tuple[str, str]] = [
    ("policy_number",      "policyNumber"),
    ("policyholder_name",  "policyholderName"),
    ("date_of_loss",       "dateOfLoss"),
    ("incident_location",  "incidentLocation"),
    ("description",        "description"),
    ("claimant",           "claimant"),
    ("asset_type",         "assetType"),
    ("asset_id",           "assetId"),
    ("estimated_damage",   "estimatedDamage"),
    ("claim_type",         "claimType"),
    ("initial_estimate",   "initialEstimate"),
]


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------

class FNOLValidator:
    """
    Validates an ExtractedFields object.

    Usage:
        validator = FNOLValidator()
        missing, warnings = validator.validate(fields)
    """

    def validate(self, fields: ExtractedFields) -> tuple[list[str], list[str], list[str]]:
        """
        Run all validation checks.

        Args:
            fields: Populated ExtractedFields instance.

        Returns:
            Tuple of:
              - missing_fields:       camelCase names of absent mandatory fields
              - inconsistent_fields:  camelCase names of fields with logical conflicts
              - warnings:             human-readable description of each inconsistency
        """
        missing = self._check_mandatory(fields)
        inconsistent, warnings = self._check_consistency(fields)

        if missing:
            logger.warning("Missing mandatory fields: %s", missing)
        if inconsistent:
            logger.warning("Inconsistent fields: %s | %s", inconsistent, warnings)

        return missing, inconsistent, warnings

    # ------------------------------------------------------------------
    # Private checks
    # ------------------------------------------------------------------

    def _check_mandatory(self, fields: ExtractedFields) -> list[str]:
        """Return camelCase names of mandatory fields that are None or empty."""
        missing: list[str] = []

        for attr, camel in MANDATORY_FIELDS:
            value = getattr(fields, attr, None)

            # None, empty string, empty list → missing
            if value is None:
                missing.append(camel)
            elif isinstance(value, str) and not value.strip():
                missing.append(camel)
            elif isinstance(value, list) and len(value) == 0:
                # Lists like attachments are optional — skip
                pass

        return missing

    def _check_consistency(self, fields: ExtractedFields) -> tuple[list[str], list[str]]:
        """
        Flag logical inconsistencies.

        Returns:
            Tuple of:
              - inconsistent_fields: camelCase field names involved in conflicts
              - warnings:            human-readable description of each conflict
        """
        inconsistent: list[str] = []
        warnings: list[str] = []

        # 1. Effective date range: end must be after start
        if fields.effective_date_start and fields.effective_date_end:
            start = self._parse_date(fields.effective_date_start)
            end = self._parse_date(fields.effective_date_end)
            if start and end and end < start:
                inconsistent += ["effectiveDateStart", "effectiveDateEnd"]
                warnings.append(
                    f"Effective date end ({fields.effective_date_end}) is before "
                    f"start ({fields.effective_date_start})"
                )

        # 2. Date of loss must not be in the future
        if fields.date_of_loss:
            loss_date = self._parse_date(fields.date_of_loss)
            if loss_date and loss_date > datetime.now():
                inconsistent.append("dateOfLoss")
                warnings.append(
                    f"Date of loss ({fields.date_of_loss}) is in the future"
                )

        # 3. Estimated damage and initial estimate should match
        if (
            fields.estimated_damage is not None
            and fields.initial_estimate is not None
            and abs(fields.estimated_damage - fields.initial_estimate) > 0.01
        ):
            inconsistent += ["estimatedDamage", "initialEstimate"]
            warnings.append(
                f"Estimated damage ({fields.estimated_damage}) does not match "
                f"initial estimate ({fields.initial_estimate})"
            )

        # 4. Negative damage amount
        if fields.estimated_damage is not None and fields.estimated_damage < 0:
            if "estimatedDamage" not in inconsistent:
                inconsistent.append("estimatedDamage")
            warnings.append(
                f"Estimated damage is negative ({fields.estimated_damage})"
            )

        # Deduplicate field names while preserving order
        seen: set[str] = set()
        inconsistent = [f for f in inconsistent if not (f in seen or seen.add(f))]

        return inconsistent, warnings

    def _parse_date(self, date_str: str) -> datetime | None:
        """Try common date formats and return a datetime or None."""
        formats = ["%m/%d/%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"]
        for fmt in formats:
            try:
                return datetime.strptime(date_str.strip(), fmt)
            except ValueError:
                continue
        return None
