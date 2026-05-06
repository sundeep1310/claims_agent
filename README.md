# Autonomous Insurance Claims Processing Agent

A lightweight, rule-based agent that processes FNOL (First Notice of Loss) documents — extracting structured fields, detecting missing or inconsistent data, classifying the claim, and routing it to the correct workflow.

---

## Approach

### Pipeline Overview

```
PDF Upload
    ↓
pdfplumber  →  raw text extraction (layout-aware)
    ↓
Regex extractor  →  structured field parsing (ACORD label-anchor patterns)
    ↓
Pydantic validator  →  missing field detection + consistency checks
    ↓
Rules engine  →  deterministic routing with reasoning
    ↓
JSON response
```

### Why Rule-Based Extraction?

The ACORD 2 Loss Notice is a **highly structured standardised form** — every instance uses the same field labels (`POLICY NUMBER`, `DATE OF LOSS AND TIME`, `V.I.N.`, etc.) in the same positions. A deterministic regex approach against known label anchors is:

- **Reproducible** — same input always produces same output
- **Auditable** — every extracted value traces back to a specific pattern
- **Zero cost at runtime** — no API calls, no model latency
- **Appropriate for the task** — structured forms don't need LLM flexibility

### Routing Priority

Rules are evaluated in strict priority order:

| Priority | Condition | Route |
|---|---|---|
| 1 (highest) | Description contains `fraud`, `staged`, `inconsistent`, etc. | `investigation-flag` |
| 2 | `claimType == "injury"` | `specialist-queue` |
| 3 | Any mandatory field is missing | `manual-review` |
| 4 | `estimatedDamage < ₹25,000` | `fast-track` |
| 5 (default) | Damage ≥ threshold | `manual-review` |

Investigation flag always wins — a low-value fraudulent claim is more dangerous than a high-value clean one.

---

## Project Structure

```
claims-agent/
├── app/
│   ├── __init__.py
│   ├── main.py           # FastAPI app — /health + /api/v1/claims/process
│   ├── agent.py          # Pipeline orchestrator
│   ├── extractor.py      # pdfplumber + regex field extraction (PDF + TXT)
│   ├── validator.py      # Missing + inconsistent field detection
│   ├── router.py         # Deterministic routing rules engine
│   └── models.py         # Pydantic v2 schemas
├── sample_docs/
│   └── acord_loss_notice.pdf
├── tests/
│   └── test_router.py    # 20 unit tests covering all routing + validation rules
├── .env.example
├── requirements.txt
└── README.md
```

---

## Setup & Run

### Prerequisites

- Python 3.11 or higher
- pip

### 1. Clone the repository

```bash
git clone <your-repo-url>
cd claims-agent
```

### 2. Create and activate a virtual environment

```bash
python -m venv venv

# macOS / Linux
source venv/bin/activate

# Windows
venv\Scripts\activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment

```bash
cp .env.example .env
# Edit .env if needed (defaults work out of the box)
```

### 5. Run the API server

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

The server will be live at `http://localhost:8000`.  
Interactive API docs (Swagger UI) available at `http://localhost:8000/docs`.

---

## API Usage

### Health Check

```bash
curl http://localhost:8000/health
```

```json
{ "status": "ok", "version": "1.0.0" }
```

### Process an FNOL Document (PDF or TXT)

```bash
# PDF
curl -X POST http://localhost:8000/api/v1/claims/process \
  -F "file=@sample_docs/fast_track_claim.pdf"

# TXT
curl -X POST http://localhost:8000/api/v1/claims/process \
  -F "file=@sample_docs/inconsistent_fields_claim.txt"
```

#### Response Schema

```json
{
  "extractedFields": {
    "policyNumber": "POL-123456",
    "policyholderName": "John Doe",
    "effectiveDateStart": "01/01/2024",
    "effectiveDateEnd": "12/31/2024",
    "dateOfLoss": "03/15/2024",
    "timeOfLoss": "02:30 PM",
    "incidentLocation": "123 Main St, Austin, TX 78701",
    "description": "Vehicle rear-ended at a traffic stop.",
    "claimant": "John Doe",
    "thirdParties": ["Jane Driver"],
    "contactDetails": "555-123-4567",
    "assetType": "Sedan",
    "assetId": "1HGBH41JXMN109186",
    "estimatedDamage": 8500.00,
    "claimType": "automobile",
    "attachments": ["ACORD 101 Additional Remarks"],
    "initialEstimate": 8500.00
  },
  "missingFields": [],
  "inconsistentFields": [],
  "recommendedRoute": "fast-track",
  "reasoning": "All mandatory fields are present. Estimated damage ₹8,500.00 is below the ₹25,000 threshold. No fraud indicators detected. Claim type 'automobile' does not require specialist review. Approved for fast-track processing."
}
```

---

## Running Tests

```bash
pytest tests/ -v
```

Expected output: **20 passed**.

Tests cover:
- All 5 routing paths (fast-track, manual-review, specialist-queue, investigation-flag)
- Priority ordering (investigation flag beats all other routes)
- Boundary conditions (damage at exactly ₹25,000)
- Missing and empty field detection
- Consistency warnings (negative damage, mismatched estimates)

---

## Mandatory Fields

The following fields are required for a claim to avoid `manual-review`:

`policyNumber`, `policyholderName`, `dateOfLoss`, `incidentLocation`, `description`, `claimant`, `assetType`, `assetId`, `estimatedDamage`, `claimType`, `initialEstimate`

---

## Supported Document Types

Accepts **PDF** and **TXT** formats. Tuned for ACORD 2 Automobile Loss Notice forms using label-anchor regex patterns that work across all versions. Plain text FNOL documents using `LABEL: value` format are also supported natively.

---

## Tech Stack

| Component | Library | Version |
|---|---|---|
| API Framework | FastAPI | 0.115.6 |
| ASGI Server | Uvicorn | 0.32.1 |
| PDF Extraction | pdfplumber | 0.11.4 |
| Schema Validation | Pydantic v2 | 2.10.3 |
| Testing | pytest | 8.3.4 |
