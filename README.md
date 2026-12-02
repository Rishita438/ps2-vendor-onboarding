# Vendor Onboarding Agent (ASA case study, PS-2)

Takes a vendor submission (form + documents) and returns **Approved**, **Pending** or **Rejected**, with every
check's evidence visible, a drafted message back to the vendor, and an audit log across runs.

**Design rule: AI reads, rules decide.** Gemini (or Claude) classifies each upload and extracts its fields. The status is
decided by 17 deterministic rules, so the same submission always gets the same answer and every outcome traces
to named checks.

## Run it locally

**Windows (PowerShell)**

```powershell
cd ps2-vendor-onboarding
python -m venv .venv
.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt
python scripts/make_samples.py
$env:GEMINI_API_KEY="paste-your-key-here"   # optional; without it the offline parser reads the PDFs
uvicorn app.main:app --reload
```

**macOS / Linux**

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/make_samples.py
export GEMINI_API_KEY=paste-your-key-here
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. The badge top-right shows which document reader is active
("Gemini extraction · gemini-3.8-flash" or "Offline document parser").

### Getting a free Gemini API key

1. Go to https://aistudio.google.com and sign in with a Google account.
2. Click **Get API key**, then **Create API key**. No billing setup is needed for the free tier.
3. Set it in the same PowerShell window you start the app from: `$env:GEMINI_API_KEY="..."`.
   `$env:` only lasts for that window; open a new one and you need to set it again.

Free-tier notes: requests are rate-limited (fine for one submission at a time, each document is one call), and
Google may use free-tier prompts to improve its products. That's fine here because every sample is fictional;
don't upload real vendor documents on the free tier.

| Env var | Default | Meaning |
| --- | --- | --- |
| `GEMINI_API_KEY` | unset | Enables Gemini document reading (PDF/image sent directly, JSON-schema output) |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Any free-tier Gemini model, e.g. `gemini-3.6-flash` if you hit rate limits |
| `GEMINI_TIMEOUT` | `20` | Max seconds per document before falling back to the offline reader (one attempt, no retries) |
| `GEMINI_THINKING` | `low` | Gemini thinking level; low keeps extraction fast. Empty = model default |
| `ANTHROPIC_API_KEY` | unset | Alternative reader: Claude (`claude-opus-5-5`). Gemini wins if both keys are set, unless `EXTRACTOR=claude` |
| `EXTRACTOR=offline` | unset | Force the offline parser even if a key is set (backup for a flaky network) |
| `PACE` | `0.25` | Seconds between checks so the live view is readable. `0` = full speed |
| `TODAY` | real date | Pin "today" (YYYY-MM-DD) for the insurance-expiry check |

Documents are read in parallel. If a Gemini call fails or is slow (network, bad key, no answer within
`GEMINI_TIMEOUT`, or a 429 free-tier rate limit), that document falls back to the offline parser and the card
shows why. After a 429 the app skips Gemini for 60 seconds, so later runs don't wait on it again.

## Deploy (live link for submission)

Render: push this folder to a GitHub repo, then New → Blueprint, pick the repo (uses `render.yaml`), and set
`GEMINI_API_KEY`. Any Docker host works too (`Dockerfile`). Storage is SQLite on local disk: fine for a demo;
data resets when the host restarts. Use "Reset demo data" on the dashboard before recording.

## The pipeline

1. **Intake**: case ID, files stored per run.
2. **Completeness** (C1, C2): required fields and documents depend on country, entity type, category and spend.
3. **Read documents** (D1–D3): classify each upload (is the "GST certificate" really one?), confidence, insurance expiry.
4. **Format** (F1–F3): GSTIN pattern + check digit, PAN pattern + holder type vs entity type, IFSC / SWIFT / VAT by country.
5. **Cross-reference** (X1–X5): PAN inside GSTIN vs PAN submitted, GSTIN state vs address, bank holder vs legal
   entity (normalised: Pvt Ltd = Private Limited), form vs every document, IFSC's bank vs bank on the cheque.
6. **Risk** (R1–R4): bank account or tax ID already used by another vendor, blocklist (mock), free-mail domain.
7. **Decide**: Critical → Rejected · else Fixable → Pending (vendor) · else Review → Pending (internal) · else Approved.
8. **Communicate**: one email listing every fix; neutral email + internal alert on rejection (doesn't tip off
   fraudsters); reviewer questions for internal review; vendor master record on approval.

## Demo scenarios (New submission → left column)

| Scenario | Expected | What it shows |
| --- | --- | --- |
| Happy path: Brightline Logistics | Approved | Cheque says "PRIVATE LIMITED", form says "Pvt Ltd": normalisation matches |
| E1: Kaveri Packaging | Rejected (X1) | Every field valid alone; the GSTIN embeds a different PAN |
| E2: Sahyadri Engineering | Pending, internal | Maharashtra GSTIN with Karnataka address (legal, so a human decides) + director's personal account |
| E3: Lumen IT Services | Pending, vendor → Approved | Invoice uploaded as GST certificate + expired insurance; resubmit on the case page |
| E4: Northstar Supplies | Rejected (R1) | Bank account already belongs to approved vendor V-1001 |

Re-running the happy path after it was approved is itself an edge case: R1/R2 now find the vendor already on file.

## Assumptions (say these in the pitch)

- Buyer is an Indian mid-size company; GST-registered domestic vendors, foreign vendors via VAT/SWIFT rules.
- No live government or bank APIs: GSTIN/PAN are checked by structure and check digit; the IFSC bank directory,
  vendor master and blocklist are small local files (`data/`). Next step: GST portal + penny-drop bank verification.
- Email sending is simulated ("Approve & mark as sent" writes to the audit log). Next step: email intake + SMTP.
- All sample companies, people and numbers are fictional; PDFs are marked "for testing only".

## Layout

```
app/pipeline.py    stages, rules, decision, message drafting
app/extract.py     Gemini / Claude extraction + offline fallback parser
app/validators.py  GSTIN checksum, PAN, IFSC, VAT, name normalisation
app/main.py        FastAPI routes, server-sent events for the live view
app/templates/     dashboard, intake, live run, case pages
data/              vendor master, IFSC bank codes, blocklist (mock registries)
scripts/make_samples.py   generates the 5 scenarios' forms and PDFs
```
