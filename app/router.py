"""
router.py — Deterministic claim routing rules engine.

Priority order (highest to lowest):
  1. investigation-flag  — fraud/staged/inconsistent keywords in description
  2. specialist-queue    — claim_type == "injury"
  3. manual-review       — any mandatory field missing
  4. fast-track          — estimated_damage < 25,000 AND all mandatory fields present
  5. manual-review       — default fallback (damage >= 25,000)

Design decision: Investigation flag always wins because an under-threshold
fraudulent claim is MORE dangerous than an over-threshold clean one.
"""

import re
import logging

from app.models import ExtractedFields

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

FRAUD_KEYWORDS: list[str] = [
    "fraud",
    "fraudulent",
    "inconsistent",
    "inconsistency",
    "staged",
    "fabricated",
    "false claim",
    "suspicious",
    "misrepresent",
]

FAST_TRACK_THRESHOLD: float = 25_000.0

ROUTES = {
    "INVESTIGATION_FLAG": "investigation-flag",
    "SPECIALIST_QUEUE":   "specialist-queue",
    "MANUAL_REVIEW":      "manual-review",
    "FAST_TRACK":         "fast-track",
}


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

class ClaimRouter:
    """
    Applies business routing rules to produce a recommended route + reasoning.

    Usage:
        router = ClaimRouter()
        route, reasoning = router.route(fields, missing_fields, warnings)
    """

    def route(
        self,
        fields: ExtractedFields,
        missing_fields: list[str],
        inconsistent_fields: list[str],
        consistency_warnings: list[str],
    ) -> tuple[str, str]:
        """
        Determine the recommended route for the claim.

        Args:
            fields:                 Extracted FNOL fields.
            missing_fields:         List of camelCase names of absent mandatory fields.
            inconsistent_fields:    List of camelCase names of logically conflicting fields.
            consistency_warnings:   Human-readable descriptions of each inconsistency.

        Returns:
            Tuple of (recommended_route, reasoning_string).
        """
        # --- Rule 1: Investigation Flag ---
        fraud_hit = self._check_fraud_keywords(fields.description)
        if fraud_hit:
            route = ROUTES["INVESTIGATION_FLAG"]
            reasoning = (
                f"Description contains fraud/investigation indicator keyword(s): "
                f"{fraud_hit}. Claim flagged for investigation regardless of other fields."
            )
            logger.info("Route: %s | Reason: fraud keywords %s", route, fraud_hit)
            return route, reasoning

        # --- Rule 2: Specialist Queue ---
        if fields.claim_type and fields.claim_type.lower() == "injury":
            route = ROUTES["SPECIALIST_QUEUE"]
            reasoning = (
                "Claim type is 'injury'. Routed to specialist queue for "
                "medical and legal review."
            )
            logger.info("Route: %s | Reason: injury claim type", route)
            return route, reasoning

        # --- Rule 3: Manual Review (missing fields) ---
        if missing_fields:
            route = ROUTES["MANUAL_REVIEW"]
            field_list = ", ".join(missing_fields)
            reasoning = (
                f"The following mandatory field(s) are missing: {field_list}. "
                f"Manual review required before processing."
            )
            if consistency_warnings:
                reasoning += f" Consistency warnings: {'; '.join(consistency_warnings)}."
            logger.info("Route: %s | Missing: %s", route, field_list)
            return route, reasoning

        # --- Rule 4: Fast-Track ---
        damage = fields.estimated_damage or 0.0
        if damage < FAST_TRACK_THRESHOLD:
            route = ROUTES["FAST_TRACK"]
            reasoning = (
                f"All mandatory fields are present. "
                f"Estimated damage ₹{damage:,.2f} is below the ₹{FAST_TRACK_THRESHOLD:,.0f} threshold. "
                f"No fraud indicators detected. "
                f"Claim type '{fields.claim_type}' does not require specialist review. "
                f"Approved for fast-track processing."
            )
            if consistency_warnings:
                reasoning += f" Note — consistency warnings flagged: {'; '.join(consistency_warnings)}."
            logger.info("Route: %s | Damage: %.2f", route, damage)
            return route, reasoning

        # --- Rule 5: Manual Review (default — damage >= threshold) ---
        route = ROUTES["MANUAL_REVIEW"]
        reasoning = (
            f"All mandatory fields are present but estimated damage "
            f"₹{damage:,.2f} meets or exceeds the ₹{FAST_TRACK_THRESHOLD:,.0f} threshold. "
            f"Routed to manual review for senior adjuster assessment."
        )
        if consistency_warnings:
            reasoning += f" Consistency warnings: {'; '.join(consistency_warnings)}."
        logger.info("Route: %s | Damage >= threshold: %.2f", route, damage)
        return route, reasoning

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _check_fraud_keywords(self, description: str | None) -> list[str]:
        """
        Scan the description for fraud indicator keywords.

        Returns:
            List of matched keywords (empty list = no fraud indicators).
        """
        if not description:
            return []

        text_lower = description.lower()
        hits: list[str] = []

        for keyword in FRAUD_KEYWORDS:
            # Use word-boundary matching to avoid partial hits (e.g. "staging")
            pattern = rf"\b{re.escape(keyword)}\b"
            if re.search(pattern, text_lower):
                hits.append(keyword)

        return hits
