"""Document understanding: classify each upload and pull out the fields the rules need.

Three engines, same output shape (first one configured wins):
  * gemini  - Gemini reads the PDF/image directly (GEMINI_API_KEY set; free tier at aistudio.google.com)
  * claude  - Claude reads the PDF/image directly (ANTHROPIC_API_KEY set)
  * offline - a label-based text parser for the synthetic sample PDFs, so the demo never depends on the network.
The rules engine never sees which engine ran except through `engine` and `confidence`.
"""
import base64
import concurrent.futures as cf
import json
import os
import re
import threading
import time

from pypdf import PdfReader

DOC_TYPES = ["gst_certificate", "bank_proof", "incorporation_certificate", "insurance_certificate",
             "invoice", "other", "unreadable"]
FIELDS = ["legal_name", "gstin", "pan", "cin", "account_holder", "account_number", "ifsc", "bank_name",
          "address", "state", "issue_date", "valid_from", "valid_to"]

CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
GEMINI_TIMEOUT = float(os.environ.get("GEMINI_TIMEOUT", "20"))      # seconds per document, hard limit
GEMINI_THINKING = os.environ.get("GEMINI_THINKING", "low")          # low thinking = faster; "" to use the model default
_rate_limited_until = 0.0  # after a 429, skip Gemini for a minute instead of waiting on it again

SCHEMA = {
    "type": "object",
    "properties": {
        "doc_type": {"type": "string", "enum": DOC_TYPES},
        "confidence": {"type": "number"},
        "summary": {"type": "string"},
        **{f: {"type": "string"} for f in FIELDS},
    },
    "required": ["doc_type", "confidence", "summary", *FIELDS],
    "additionalProperties": False,
}

PROMPT = """You are reading one document uploaded by a vendor during supplier onboarding at an Indian company.

1. Classify it as exactly one of: gst_certificate (GST registration certificate, Form REG-06), bank_proof
   (cancelled cheque or bank letter), incorporation_certificate, insurance_certificate, invoice, other,
   or unreadable (too blurry or empty to read). Classify by what the document actually is, not by its file name.
2. Extract these fields exactly as printed (empty string if the document does not show it):
   legal_name (the registered entity named as owner/subject of the document; for a cheque use the account holder),
   gstin, pan, cin, account_holder, account_number (digits only), ifsc, bank_name, address, state,
   issue_date, valid_from, valid_to (dates as YYYY-MM-DD).
3. confidence: 0 to 1, how sure you are that the classification and the key identifiers are read correctly.
   Use below 0.6 if any key identifier is partly illegible. Never guess a digit.
4. summary: one short sentence describing the document.
The upload was submitted in the slot for: {slot}."""

_client = None
_gclient = None
MIME = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def engine_name() -> str:
    forced = os.environ.get("EXTRACTOR", "").lower()
    if forced == "offline":
        return "offline"
    has_gemini = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    has_claude = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
    if forced == "claude" and has_claude:
        return "claude"
    if has_gemini:
        return "gemini"
    if has_claude:
        return "claude"
    return "offline"


def model_name() -> str:
    return {"gemini": GEMINI_MODEL, "claude": CLAUDE_MODEL}.get(engine_name(), "")


def _get_client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic()
    return _client


_pool = cf.ThreadPoolExecutor(max_workers=8)
_lock = threading.Lock()


def _fallback(path, slot, note):
    out = _extract_offline(path, slot)
    out["engine"] = "offline (fallback)"
    out["engine_note"] = note
    return out


def extract(path: str, slot: str) -> dict:
    global _rate_limited_until
    eng = engine_name()
    if eng == "offline":
        return _extract_offline(path, slot)
    if eng == "gemini" and time.time() < _rate_limited_until:
        return _fallback(path, slot, f"Gemini free-tier rate limit hit recently; skipping it for "
                                     f"{int(_rate_limited_until - time.time())}s more")
    fn = _extract_gemini if eng == "gemini" else _extract_claude
    fut = _pool.submit(fn, path, slot)
    try:
        return fut.result(timeout=GEMINI_TIMEOUT + 2)   # hard wall-clock cap, whatever the SDK does
    except cf.TimeoutError:
        return _fallback(path, slot, f"{eng.title()} did not answer within {GEMINI_TIMEOUT:.0f}s")
    except Exception as e:  # network, auth, quota, refusal: fall back rather than break a live run
        msg = str(e)
        if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
            with _lock:
                _rate_limited_until = time.time() + 60
            return _fallback(path, slot, "Gemini free-tier rate limit hit (429); read offline instead")
        if "timed out" in msg.lower() or "timeout" in type(e).__name__.lower():
            return _fallback(path, slot, f"{eng.title()} did not answer within {GEMINI_TIMEOUT:.0f}s")
        return _fallback(path, slot, f"{eng.title()} call failed: {type(e).__name__}: {msg[:160]}")


def _clean(out: dict) -> dict:
    for k in FIELDS:
        out[k] = str(out.get(k) or "").strip()
    out["account_number"] = re.sub(r"\D", "", out["account_number"])
    out["gstin"], out["pan"], out["ifsc"] = out["gstin"].upper(), out["pan"].upper(), out["ifsc"].upper()
    if out.get("doc_type") not in DOC_TYPES:
        out["doc_type"] = "other"
    try:
        out["confidence"] = round(float(out.get("confidence", 0)), 2)
    except (TypeError, ValueError):
        out["confidence"] = 0.0
    return out


def _extract_gemini(path: str, slot: str) -> dict:
    global _gclient
    from google import genai
    from google.genai import types
    if _gclient is None:
        _gclient = genai.Client(
            api_key=os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"),
            # one attempt, bounded time: a live demo should fall back fast, not sit in retry backoff
            http_options=types.HttpOptions(timeout=int(GEMINI_TIMEOUT * 1000),
                                           retry_options=types.HttpRetryOptions(attempts=1)))
    ext = os.path.splitext(path)[1].lower()
    with open(path, "rb") as f:
        part = types.Part.from_bytes(data=f.read(), mime_type=MIME.get(ext, "application/pdf"))
    kw = dict(response_mime_type="application/json", response_json_schema=SCHEMA)
    if GEMINI_THINKING:
        kw["thinking_config"] = types.ThinkingConfig(thinking_level=GEMINI_THINKING)
    try:
        resp = _gclient.models.generate_content(model=GEMINI_MODEL, contents=[part, PROMPT.format(slot=slot)],
                                                config=types.GenerateContentConfig(**kw))
    except Exception as e:
        if "thinking" not in str(e).lower() or "thinking_config" not in kw:
            raise
        kw.pop("thinking_config")  # model doesn't accept thinking_level: retry once without it
        resp = _gclient.models.generate_content(model=GEMINI_MODEL, contents=[part, PROMPT.format(slot=slot)],
                                                config=types.GenerateContentConfig(**kw))
    if not resp.text:
        raise RuntimeError("empty response (possibly blocked)")
    out = _clean(json.loads(resp.text))
    out["engine"] = "gemini"
    out["model"] = GEMINI_MODEL
    return out


def _extract_claude(path: str, slot: str) -> dict:
    with open(path, "rb") as f:
        data = base64.standard_b64encode(f.read()).decode()
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        block = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": data}}
    else:
        mt = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(ext, "image/png")
        block = {"type": "image", "source": {"type": "base64", "media_type": mt, "data": data}}
    resp = _get_client().beta.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=4000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": [block, {"type": "text", "text": PROMPT.format(slot=slot)}]}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("model declined to read the document")
    text = next(b.text for b in resp.content if b.type == "text")
    out = _clean(json.loads(text))
    out["engine"] = "claude"
    out["model"] = resp.model
    return out


# ---------------------------------------------------------------- offline parser
def _pdf_text(path):
    try:
        return "\n".join((p.extract_text() or "") for p in PdfReader(path).pages)
    except Exception:
        return ""


def _grab(text, label, pattern=r"(.+)"):
    m = re.search(rf"{label}\s*:?\s*{pattern}", text, re.I)
    return m.group(1).strip() if m else ""


def _extract_offline(path, slot):
    out = {f: "" for f in FIELDS}
    out.update(engine="offline", confidence=0.0, summary="")
    if not path.lower().endswith(".pdf"):
        out.update(doc_type="unreadable", summary="Image upload: the offline parser cannot read images (Claude can).")
        return out
    t = _pdf_text(path)
    if len(t.strip()) < 20:
        out.update(doc_type="unreadable", summary="No machine-readable text found (likely a scan).")
        return out
    up = t.upper()
    if "REGISTRATION CERTIFICATE" in up and "GST" in up:
        dt = "gst_certificate"
        out.update(gstin=_grab(t, r"\(GSTIN\)", r"([0-9A-Z]{15})"), legal_name=_grab(t, "Legal Name"),
                   address=_grab(t, "Address of Principal Place"), state=_grab(t, r"\nState"),
                   issue_date=_grab(t, "Date of Liability", r"(\d{4}-\d{2}-\d{2})"))
        out["pan"] = out["gstin"][2:12] if len(out["gstin"]) == 15 else ""
    elif "CANCELLED" in up and ("A/C NO" in up or "IFSC" in up):
        dt = "bank_proof"
        lines = [l.strip() for l in t.splitlines() if l.strip()]
        holder = ""
        for i, l in enumerate(lines):
            if l.lower().startswith("account holder") and i + 1 < len(lines):
                holder = lines[i + 1]
        out.update(bank_name=lines[0] if lines else "", ifsc=_grab(t, "IFSC", r"([A-Z]{4}0[A-Z0-9]{6})"),
                   account_number=re.sub(r"\D", "", _grab(t, "A/c No", r"([\d ]+)")), account_holder=holder,
                   legal_name=holder)
    elif "CERTIFICATE OF INCORPORATION" in up:
        dt = "incorporation_certificate"
        out.update(legal_name=_grab(t, "Name of Company"), cin=_grab(t, r"\(CIN\)", r"(\S+)"),
                   issue_date=_grab(t, "Date of Incorporation", r"(\d{4}-\d{2}-\d{2})"), pan=_grab(t, r"\nPAN", r"([A-Z0-9]{10})"))
    elif "CERTIFICATE OF INSURANCE" in up:
        dt = "insurance_certificate"
        out.update(legal_name=_grab(t, "Insured"), valid_from=_grab(t, "Valid From", r"(\d{4}-\d{2}-\d{2})"),
                   valid_to=_grab(t, "Valid To", r"(\d{4}-\d{2}-\d{2})"))
    elif "INVOICE" in up:
        dt = "invoice"
        out.update(legal_name=t.splitlines()[0].strip(), gstin=_grab(t, "Supplier GSTIN", r"([0-9A-Z]{15})"),
                   issue_date=_grab(t, "Invoice Date", r"(\d{4}-\d{2}-\d{2})"))
    else:
        dt = "other"
    out["doc_type"] = dt
    out["confidence"] = 0.95 if dt not in ("other",) else 0.5
    out["summary"] = {"gst_certificate": "GST registration certificate", "bank_proof": "Cancelled cheque",
                      "incorporation_certificate": "Certificate of incorporation",
                      "insurance_certificate": "Insurance certificate", "invoice": "A tax invoice, not a registration document",
                      "other": "Unrecognised document"}[dt]
    return out
