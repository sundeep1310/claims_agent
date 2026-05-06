"""
extractor.py — PDF text extraction + regex-based field parsing.

Strategy:
  1. Use pdfplumber to extract raw text from every page.
  2. Apply labelled-anchor regex patterns against known ACORD form field labels.
  3. Return a populated ExtractedFields instance (None for anything not found).

Design decisions:
  - All patterns use re.IGNORECASE so casing differences don't matter.
  - Multi-line text blocks (e.g. description) are capped at 500 chars to avoid
    capturing unrelated content below the field.
  - Damage/estimate values are sanitised (remove $, commas) before float conversion.
  - Claim type is inferred from LINE OF BUSINESS or description keywords when not
    explicitly present — this is intentional for ACORD forms which don't have a
    dedicated "claim type" label.
"""

import re
import logging
from pathlib import Path

import pdfplumber

from app.models import ExtractedFields

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Regex pattern helpers
# ---------------------------------------------------------------------------

def _after_label(label: str, text: str, multiline: bool = False) -> str | None:
    """
    Extract the value appearing after a known field label on the same line,
    or on the next non-empty line(s) if multiline=True.

    Args:
        label:      The field label to anchor on (regex-safe string).
        text:       Full page text.
        multiline:  If True, capture up to 3 subsequent lines.

    Returns:
        Stripped string or None if not found / blank form.
    """
    if multiline:
        pattern = rf"{label}[:\s]*\n((?:(?!\n\s*\n).+\n?){{1,3}})"
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            value = match.group(1).strip()
            value = re.sub(r"\s{2,}", " ", value)
            return value if value and not _is_label_noise(value) else None
        return None

    pattern = rf"{label}[:\s]*([^\n]+)"
    match = re.search(pattern, text, re.IGNORECASE)
    if match:
        value = match.group(1).strip()
        return value if value and not _is_label_noise(value) else None
    return None


# Known ACORD label fragments that appear as "values" on blank template forms.
# If extracted text matches one of these, it's form noise — not a real value.
_LABEL_NOISE_PATTERNS: list[str] = [
    r"^CONTACT",
    r"^INSURED",
    r"^MAILING\s*ADDRESS",
    r"^CITY,?\s*STATE",
    r"^REPORT\s*NUMBER",
    r"^HOME\s+BUS\s+CELL",
    r"^PRIMARY\s*(?:E-MAIL|PHONE)",
    r"^SECONDARY\s*(?:E-MAIL|PHONE)",
    r"^CHECK\s*IF\s*SAME",
    r"^WHEN\s*TO\s*CONTACT",
    r"^DESCRIBE",
    r"^WHERE\s*CAN",
    r"^ACORD\s*\d+",
    r"^\d{4}/\d{2}",        # version stamps like "2016/10"
    r"^PAGE\s*\d+",
    r"^AM$|^PM$",
]


def _is_label_noise(value: str) -> bool:
    """Return True if the value looks like an ACORD form label rather than real data."""
    for pattern in _LABEL_NOISE_PATTERNS:
        if re.match(pattern, value.strip(), re.IGNORECASE):
            return True
    return False


def _extract_currency(text: str, label: str) -> float | None:
    """
    Find a currency amount after a label.
    Handles formats: $8,500.00  |  8500  |  Rs. 24,999
    """
    pattern = rf"{label}[:\s]*[₹$Rs.\s]*([0-9][0-9,]*(?:\.[0-9]{{1,2}})?)"
    match = re.search(pattern, text, re.IGNORECASE)
    if match:
        raw = match.group(1).replace(",", "")
        try:
            return float(raw)
        except ValueError:
            return None
    return None


def _infer_claim_type(text: str, line_of_business: str | None) -> str | None:
    """
    Infer claim type from LINE OF BUSINESS field or description keywords.
    ACORD forms use codes like 'AUTO', 'PROP', 'GL', 'WC'.
    """
    if line_of_business:
        lob = line_of_business.upper()
        if any(k in lob for k in ["AUTO", "AUTOMOBILE", "VEHICLE", "CAR"]):
            return "automobile"
        if any(k in lob for k in ["PROP", "PROPERTY", "HOME"]):
            return "property"
        if any(k in lob for k in ["WC", "WORKER", "COMP"]):
            return "workers_compensation"
        if any(k in lob for k in ["GL", "GENERAL", "LIABILITY"]):
            return "liability"
        if any(k in lob for k in ["INJURY", "BODILY", "MEDICAL", "MED"]):
            return "injury"

    # Fallback: keyword scan on full text
    text_lower = text.lower()
    if any(k in text_lower for k in ["injury", "bodily harm", "medical", "hurt", "wounded"]):
        return "injury"
    if any(k in text_lower for k in ["vehicle", "automobile", "car", "truck", "collision"]):
        return "automobile"
    if any(k in text_lower for k in ["property", "building", "structure", "fire", "flood"]):
        return "property"

    return None


def _clean(value: str | None) -> str | None:
    """Strip form noise like checkboxes, repeated whitespace, dashes."""
    if not value:
        return None
    # Strip trailing section headers e.g. "| INVOLVED PARTIES NAME OF..."
    value = re.sub(r"\s*\|.*$", "", value)
    # Remove checkbox artifacts and lone dashes
    value = re.sub(r"[\[\]()□■●○]", "", value)
    # Treat placeholder text as missing
    if re.match(r"^(NOT\s+PROVIDED|FIELD\s+LEFT\s+BLANK.*)$", value.strip(), re.IGNORECASE):
        return None
    value = re.sub(r"\s{2,}", " ", value)
    value = value.strip(" -_/")
    return value if value else None


# ---------------------------------------------------------------------------
# Main extractor
# ---------------------------------------------------------------------------

class FNOLExtractor:
    """
    Extracts structured FNOL fields from a PDF file.

    Usage:
        extractor = FNOLExtractor()
        fields = extractor.extract(pdf_path)
    """

    def extract(self, pdf_path: str | Path) -> ExtractedFields:
        """
        Parse the PDF and return a populated ExtractedFields object.

        Args:
            pdf_path: Absolute or relative path to the PDF file.

        Returns:
            ExtractedFields with all discoverable fields populated.

        Raises:
            FileNotFoundError: If the file does not exist.
            ValueError: If pdfplumber fails to open the file.
        """
        path = Path(pdf_path)
        if not path.exists():
            raise FileNotFoundError(f"PDF not found: {path}")

        logger.info("Extracting text from: %s", path.name)
        if path.suffix.lower() == ".txt":
            text = path.read_text(encoding="utf-8", errors="ignore")
        else:
            text = self._read_pdf(path)
        logger.debug("Extracted %d characters from %s", len(text), path.suffix)
        return self._parse(text)

    def extract_from_bytes(self, content: bytes, filename: str = "") -> ExtractedFields:
        """
        Parse PDF or TXT from in-memory bytes (used by FastAPI file upload endpoint).

        Args:
            content:  Raw file bytes.
            filename: Original filename — used to detect .txt files.

        Returns:
            ExtractedFields with all discoverable fields populated.
        """
        import io
        logger.info("Extracting from uploaded file (%d bytes, name=%s)", len(content), filename)

        if filename.lower().endswith(".txt"):
            text = content.decode("utf-8", errors="ignore")
        else:
            text = self._read_pdf_bytes(content)

        logger.debug("Extracted %d characters", len(text))
        return self._parse(text)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _read_pdf(self, path: Path) -> str:
        """Extract and concatenate text from all pages."""
        pages: list[str] = []
        with pdfplumber.open(path) as pdf:
            for i, page in enumerate(pdf.pages):
                page_text = page.extract_text() or ""
                pages.append(page_text)
                logger.debug("Page %d: %d chars", i + 1, len(page_text))
        return "\n".join(pages)

    def _read_pdf_bytes(self, content: bytes) -> str:
        import io
        pages: list[str] = []
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            for i, page in enumerate(pdf.pages):
                page_text = page.extract_text() or ""
                pages.append(page_text)
        return "\n".join(pages)

    def _extract_table_fields(self, text: str) -> dict:
        """
        Parse our custom PDF layout where labels and values appear as consecutive lines.
        Uses label character positions to split value lines into columns positionally.

        e.g.:
          'POLICY NUMBER   POLICYHOLDER NAME   EFFECTIVE DATE START   EFFECTIVE DATE END'
          'POL-123         John Doe             01/01/2026             12/31/2026'
        """
        result = {}
        lines = [l for l in text.split("\n") if l.strip()]

        # Known label tokens — exact strings that appear as column headers in our PDF
        KNOWN_LABELS = {
            "POLICY NUMBER", "POLICYHOLDER NAME", "EFFECTIVE DATE START", "EFFECTIVE DATE END",
            "DATE OF LOSS", "TIME OF LOSS", "LINE OF BUSINESS", "CARRIER NAIC CODE",
            "STREET", "CITY, STATE, ZIP", "COUNTRY", "REPORT NUMBER",
            "DESCRIPTION OF ACCIDENT",
            "CLAIMANT", "CONTACT DETAILS", "THIRD PARTY", "THIRD PARTY CONTACT",
            "YEAR", "MAKE", "MODEL", "BODY TYPE",
            "V.I.N.", "PLATE NUMBER", "STATE", "PURPOSE OF USE",
            "DESCRIBE DAMAGE", "ESTIMATE AMOUNT", "INITIAL ESTIMATE", "WHERE CAN VEHICLE BE SEEN?",
            "OWNER NAME", "DRIVER NAME", "DRIVER LICENSE NO.", "RELATION TO INSURED",
        }

        def detect_labels_in_line(line: str) -> list[tuple[str, int]]:
            """Find which known labels appear in this line and at what char position."""
            found = []
            for label in KNOWN_LABELS:
                idx = line.find(label)
                if idx != -1:
                    found.append((label, idx))
            found.sort(key=lambda x: x[1])
            return found

        for i, line in enumerate(lines):
            label_hits = detect_labels_in_line(line)
            if not label_hits or i + 1 >= len(lines):
                continue

            value_line = lines[i + 1]

            # Skip if next line is also a label line
            if detect_labels_in_line(value_line):
                continue

            # For each label, extract the value starting at that column position
            for j, (label, start_pos) in enumerate(label_hits):
                # End position = start of next label (or end of line)
                end_pos = label_hits[j + 1][1] if j + 1 < len(label_hits) else len(value_line)
                # Slice value line at same character positions
                value_slice = value_line[start_pos:end_pos].strip() if start_pos < len(value_line) else ""
                # Clean up trailing noise
                value_slice = value_slice.strip(" ,")
                if value_slice and not _is_label_noise(value_slice) and value_slice != "—":
                    result[label.lower()] = value_slice

            # Handle DESCRIPTION OF ACCIDENT — value is on next line(s), not same line
            if any(label == "DESCRIPTION OF ACCIDENT" for label, _ in label_hits):
                desc_lines = []
                for k in range(i + 1, min(i + 5, len(lines))):
                    next_l = lines[k].strip()
                    if detect_labels_in_line(next_l) or next_l.startswith("n "):
                        break
                    desc_lines.append(next_l)
                if desc_lines:
                    result["description of accident"] = " ".join(desc_lines)

        return result

    def _parse(self, text: str) -> ExtractedFields:
        """Apply all extraction patterns to the raw text."""

        # Pre-parse all table-layout label→value pairs from our custom PDF format
        tf = self._extract_table_fields(text)

        def tv(key: str) -> str | None:
            """Get value from table fields by lowercase key, clean it."""
            return _clean(tf.get(key.lower()))

        def pick(*values) -> str | None:
            for v in values:
                c = _clean(v)
                if c:
                    return c
            return None

        # --- Policy Information ---
        policy_number = pick(
            _after_label(r"POLICY\s*NUMBER", text),
            tv("policy number"),
        )
        policyholder_name = pick(
            _after_label(r"NAME\s*OF\s*INSURED\s*\(First,?\s*Middle,?\s*Last\)", text),
            tv("policyholder name"),
        )

        eff_raw = _after_label(r"EFFECTIVE\s*DATE", text)
        effective_start, effective_end = self._parse_date_range(eff_raw)
        if not effective_start:
            effective_start = _clean(_after_label(r"EFFECTIVE\s*DATE\s*START", text))
        if not effective_end:
            raw_end = _clean(_after_label(r"EFFECTIVE\s*DATE\s*END", text))
            if not raw_end:
                raw_end = tv("effective date end")
            # Strip section header noise like "| INCIDENT INFORMATION"
            if raw_end:
                raw_end = re.sub(r"\s*\|.*$", "", raw_end).strip()
            effective_end = raw_end if raw_end else None

        # --- Incident Information ---
        date_of_loss_raw = _after_label(r"DATE\s*OF\s*LOSS\s*AND\s*TIME", text)
        date_of_loss, time_of_loss = self._split_date_time(date_of_loss_raw)
        if not date_of_loss:
            dol_tv = tv("date of loss")
            date_of_loss, time_of_loss = self._split_date_time(dol_tv) if dol_tv else (None, None)
            if not date_of_loss:
                date_of_loss = dol_tv
        if not time_of_loss:
            time_of_loss = tv("time of loss")

        street = pick(_after_label(r"STREET:", text), tv("street"))
        city_state_zip = pick(_after_label(r"CITY,?\s*STATE,?\s*ZIP:", text), tv("city, state, zip"))
        incident_location = self._build_location(street, city_state_zip)

        description = _clean(_after_label(r"DESCRIPTION\s*OF\s*ACCIDENT", text, multiline=True))
        if not description:
            description = tv("description of accident")
        if not description:
            # Inline: DESCRIPTION OF ACCIDENT: value ... (continuation on next line)
            desc_match = re.search(r"DESCRIPTION\s*OF\s*ACCIDENT[:\s]+(.+)", text, re.IGNORECASE)
            if desc_match:
                desc_start = desc_match.group(1).strip()
                pos = desc_match.end()
                rest = text[pos:]
                next_line = re.match(r"\s*\n([^\n]+)", rest)
                if next_line:
                    cont = next_line.group(1).strip()
                    if cont and not _is_label_noise(cont) and not cont.startswith("|"):
                        desc_start = desc_start + " " + cont
                # Strip any trailing section headers e.g. "| INVOLVED PARTIES NAME OF..."
                desc_start = re.sub(r"\s*\|.*$", "", desc_start).strip()
                description = _clean(desc_start)
        if description:
            description = description[:500]

        # --- Involved Parties ---
        claimant = pick(
            _after_label(r"NAME\s*OF\s*CONTACT\s*\(First,?\s*Middle,?\s*Last\)", text),
            tv("claimant"),
            policyholder_name,
        )

        driver_name = pick(
            _after_label(r"DRIVER'S\s*NAME\s*AND\s*ADDRESS", text),
            tv("driver name"),
        )
        if driver_name and (len(driver_name) > 60 or re.search(r"HOME\s+BUS|CELL|#Y", driver_name)):
            driver_name = None
        third_parties = [tp for tp in [driver_name] if tp and tp != claimant]

        contact_details = pick(
            _after_label(r"PRIMARY\s*(?:E-MAIL\s*ADDRESS|PHONE\s*#)", text),
            tv("contact details"),
        )

        # --- Asset Details ---
        asset_type = pick(
            _after_label(r"BODY\s*TYPE[:\s]*", text),
            _after_label(r"\bTYPE:", text),
            tv("body type"),
        )

        vin_raw = pick(
            _after_label(r"V\.I\.N\.", text),
            tv("v.i.n."),
            tv("v.i.n"),
        )
        vin = vin_raw if vin_raw and re.match(r"^[A-Z0-9]{10,17}$", vin_raw, re.IGNORECASE) else None
        asset_id = vin

        estimated_damage = _extract_currency(text, r"ESTIMATE\s*AMOUNT")
        if estimated_damage is None:
            raw_est = tv("estimate amount")
            if raw_est:
                try:
                    estimated_damage = float(re.sub(r"[^\d.]", "", raw_est))
                except (ValueError, TypeError):
                    pass

        # Extract initial estimate independently — may differ from estimated_damage
        initial_estimate = _extract_currency(text, r"INITIAL\s*ESTIMATE")
        if initial_estimate is None:
            raw_init = tv("initial estimate")
            if raw_init:
                try:
                    initial_estimate = float(re.sub(r"[^\d.]", "", raw_init))
                except (ValueError, TypeError):
                    pass
        # Fall back to mirroring estimated_damage only if still not found
        if initial_estimate is None:
            initial_estimate = estimated_damage

        # --- Claim Type ---
        line_of_business = pick(
            _after_label(r"LINE\s*OF\s*BUSINESS", text),
            tv("line of business"),
        )
        claim_type = _infer_claim_type(text, line_of_business)

        # --- Attachments ---
        attachments: list[str] = []
        if re.search(r"ACORD\s*101", text, re.IGNORECASE):
            attachments.append("ACORD 101 Additional Remarks")
        # Parse explicit ATTACHMENT N: value lines from TXT/structured documents
        for att_match in re.finditer(r"^ATTACHMENT\s*\d*[:\s]+(.+)$", text, re.IGNORECASE | re.MULTILINE):
            att_value = _clean(att_match.group(1))
            if att_value and att_value not in attachments:
                attachments.append(att_value)

        logger.info(
            "Extraction complete — policy=%s, claimant=%s, damage=%s, route_hint=%s",
            policy_number, claimant, estimated_damage, claim_type
        )

        return ExtractedFields(
            policyNumber=policy_number,
            policyholderName=policyholder_name,
            effectiveDateStart=effective_start,
            effectiveDateEnd=effective_end,
            dateOfLoss=date_of_loss,
            timeOfLoss=time_of_loss,
            incidentLocation=incident_location,
            description=description,
            claimant=claimant,
            thirdParties=third_parties,
            contactDetails=contact_details,
            assetType=asset_type,
            assetId=asset_id,
            estimatedDamage=estimated_damage,
            claimType=claim_type,
            attachments=attachments,
            initialEstimate=initial_estimate,
        )

    # ------------------------------------------------------------------
    # Date / location helpers
    # ------------------------------------------------------------------

    def _parse_date_range(self, raw: str | None) -> tuple[str | None, str | None]:
        """Parse 'MM/DD/YYYY - MM/DD/YYYY' style ranges."""
        if not raw:
            return None, None
        dates = re.findall(r"\d{1,2}/\d{1,2}/\d{4}", raw)
        start = dates[0] if len(dates) > 0 else None
        end = dates[1] if len(dates) > 1 else None
        return start, end

    def _split_date_time(self, raw: str | None) -> tuple[str | None, str | None]:
        """
        Split a combined date+time string.
        e.g. '01/15/2024 02:30 PM' → ('01/15/2024', '02:30 PM')
        """
        if not raw:
            return None, None
        date_match = re.search(r"\d{1,2}/\d{1,2}/\d{4}", raw)
        time_match = re.search(r"\d{1,2}:\d{2}\s*(?:AM|PM)?", raw, re.IGNORECASE)
        date_str = date_match.group(0) if date_match else None
        time_str = time_match.group(0).strip() if time_match else None
        return date_str, time_str

    def _build_location(self, street: str | None, city_state_zip: str | None) -> str | None:
        """Combine street + city/state/zip into a single location string."""
        parts = [p for p in [street, city_state_zip] if p]
        return ", ".join(parts) if parts else None
