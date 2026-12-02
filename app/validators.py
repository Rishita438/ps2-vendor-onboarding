"""Deterministic format validators and normalisers (Indian + a few foreign tax/bank IDs)."""
import re
from difflib import SequenceMatcher

GST_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

STATE_CODES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh",
    "05": "Uttarakhand", "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh",
    "10": "Bihar", "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha",
    "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat", "27": "Maharashtra",
    "29": "Karnataka", "30": "Goa", "32": "Kerala", "33": "Tamil Nadu", "36": "Telangana",
    "37": "Andhra Pradesh",
}
STATE_TO_CODE = {v.lower(): k for k, v in STATE_CODES.items()}

# 4th character of a PAN encodes the holder type.
PAN_HOLDER = {"C": "Company", "P": "Individual", "H": "HUF", "F": "Firm / LLP", "A": "AOP",
              "T": "Trust", "B": "BOI", "L": "Local authority", "J": "Artificial juridical person",
              "G": "Government"}
ENTITY_PAN_TYPE = {"Private Limited": "C", "Public Limited": "C", "LLP": "F",
                   "Partnership": "F", "Proprietorship": "P"}

VAT_PATTERNS = {
    "United Kingdom": r"^GB\d{9}$", "Germany": r"^DE\d{9}$", "France": r"^FR[0-9A-Z]{2}\d{9}$",
    "Netherlands": r"^NL\d{9}B\d{2}$", "Singapore": r"^(\d{8}[A-Z]|[TSR]\d{2}[A-Z]{2}\d{4}[A-Z])$",
    "United States": r"^\d{2}-\d{7}$",
}


def gstin_checksum(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        v = GST_CHARS.index(ch)
        p = v * (2 if i % 2 else 1)
        total += p // 36 + p % 36
    return GST_CHARS[(36 - total % 36) % 36]


def check_gstin(g: str):
    """Returns (ok, reason)."""
    g = (g or "").strip().upper()
    if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", g):
        return False, "does not match the 15-character GSTIN pattern (2 digits, PAN, entity no., Z, check digit)"
    if g[:2] not in STATE_CODES:
        return False, f"state code {g[:2]} is not a valid GST state code"
    expected = gstin_checksum(g[:14])
    if g[14] != expected:
        return False, f"check digit is {g[14]} but should be {expected} — likely a typo or a fabricated number"
    return True, f"valid format, state {g[:2]} ({STATE_CODES[g[:2]]}), check digit {g[14]} verified"


def check_pan(p: str):
    p = (p or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{5}\d{4}[A-Z]", p):
        return False, "does not match the PAN pattern AAAAA9999A"
    return True, f"valid format, holder type '{PAN_HOLDER.get(p[3], 'unknown')}'"


def check_ifsc(i: str):
    i = (i or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", i):
        return False, "does not match the IFSC pattern (4-letter bank code, 0, 6-character branch)"
    return True, "valid format"


def check_swift(s: str):
    s = (s or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?", s):
        return False, "does not match the SWIFT/BIC pattern"
    return True, f"valid format, country {s[4:6]}"


def check_vat(country: str, v: str):
    pat = VAT_PATTERNS.get(country)
    v = (v or "").strip().upper().replace(" ", "")
    if not pat:
        return True, f"no format rule configured for {country}; accepted as provided"
    if re.fullmatch(pat, v):
        return True, f"valid {country} format"
    # Is it valid for a *different* country? That's the interesting failure.
    for c, p in VAT_PATTERNS.items():
        if c != country and re.fullmatch(p, v):
            return False, f"this is a {c} format, but the vendor declared {country}"
    return False, f"does not match the {country} tax ID format"


_SUFFIXES = [(r"\bPRIVATE\b", "PVT"), (r"\bLIMITED\b", "LTD"), (r"\bCOMPANY\b", "CO"),
             (r"\bCORPORATION\b", "CORP"), (r"&", " AND "), (r"\bM/S\.?\s*", "")]


def norm_name(n: str) -> str:
    n = (n or "").upper()
    for pat, rep in _SUFFIXES:
        n = re.sub(pat, rep, n)
    n = re.sub(r"[^A-Z0-9 ]", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def name_similarity(a: str, b: str) -> float:
    return round(SequenceMatcher(None, norm_name(a), norm_name(b)).ratio(), 2)


def norm_acct(a: str) -> str:
    return re.sub(r"\D", "", a or "")
