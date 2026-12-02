"""The onboarding pipeline: intake -> completeness -> documents -> format -> cross-reference -> risk -> decision -> communicate.

Design rule: AI reads, rules decide. Claude only turns uploads into structured fields (app/extract.py).
Every status decision below is deterministic, so the same submission always gets the same answer and
every outcome can be traced to named checks with evidence.
"""
import datetime as dt
import json
import os
import time

from . import db, extract
from .validators import (ENTITY_PAN_TYPE, PAN_HOLDER, STATE_CODES, STATE_TO_CODE, check_gstin, check_ifsc,
                         check_pan, check_swift, check_vat, name_similarity, norm_acct, norm_name)

BASE = db.BASE
PACE = float(os.environ.get("PACE", "0.25"))  # UI pacing between checks so the live view is readable; 0 = full speed
NAME_MATCH = 0.90
SERVICE_CATEGORIES = {"Logistics", "IT Services", "Services", "Facility Services", "Consulting"}
INSURANCE_SPEND_THRESHOLD = 5_000_000
FREE_MAIL = {"gmail.com", "yahoo.com", "yahoo.co.in", "hotmail.com", "outlook.com", "rediffmail.com", "proton.me"}

STAGES = [
    ("intake", "Intake", "Register the submission and its files"),
    ("completeness", "Completeness", "Required fields and documents for this vendor profile"),
    ("documents", "Read documents", "Classify each upload and extract its fields"),
    ("format", "Format checks", "GSTIN, PAN, IFSC, SWIFT and VAT formats"),
    ("cross_reference", "Cross-reference", "Form vs documents vs embedded identifiers"),
    ("risk", "Risk and fraud", "Vendor master duplicates, blocklist, contact signals"),
    ("decision", "Decide", "Worst severity wins"),
    ("communicate", "Communicate", "Vendor message, internal note, vendor record"),
]
SLOT_LABEL = {"gst_certificate": "GST registration certificate", "bank_proof": "Bank proof (cancelled cheque or bank letter)",
              "incorporation_certificate": "Certificate of incorporation", "insurance_certificate": "Insurance certificate"}
DOC_LABEL = {**SLOT_LABEL, "invoice": "an invoice", "other": "an unrecognised document", "unreadable": "an unreadable file",
             "bank_proof": "a bank proof"}
FIELD_LABEL = {"legal_name": "Legal name", "entity_type": "Entity type", "country": "Country", "address": "Registered address",
               "state": "State", "postal_code": "PIN / postal code", "contact_name": "Contact name",
               "contact_email": "Contact email", "gstin": "GSTIN", "pan": "PAN", "ifsc": "IFSC", "tax_id": "Tax ID (VAT/EIN)",
               "swift": "SWIFT/BIC", "account_holder": "Bank account holder name", "account_number": "Bank account number",
               "category": "Category"}
IFSC_BANKS = json.load(open(os.path.join(BASE, "data", "ifsc_banks.json")))
BLOCKLIST = json.load(open(os.path.join(BASE, "data", "blocklist.json")))

SEV_RANK = {"critical": 3, "fixable": 2, "review": 1, "warning": 0}


def today():
    return dt.date.fromisoformat(os.environ.get("TODAY")) if os.environ.get("TODAY") else dt.date.today()


class Run:
    def __init__(self, run_id, case_id, form, files):
        self.run_id, self.case_id, self.form, self.files = run_id, case_id, form, files
        self.checks, self.docs = [], {}

    def emit(self, stage, kind, payload):
        db.add_event(self.run_id, stage, kind, payload)

    def check(self, stage, cid, name, ok, severity, detail, evidence=None, fix=None, review_q=None, status=None):
        c = {"id": cid, "stage": stage, "name": name,
             "status": status or ("pass" if ok else ("warn" if severity == "warning" else "fail")),
             "severity": None if (ok and status is None) else severity, "detail": detail,
             "evidence": evidence or [], "fix": fix, "review_q": review_q}
        self.checks.append(c)
        self.emit(stage, "check", c)
        if PACE:
            time.sleep(PACE)
        return c

    def skip(self, stage, cid, name, why):
        return self.check(stage, cid, name, True, None, why, status="skip")

    def doc_ok(self, slot):
        d = self.docs.get(slot)
        return bool(d and d.get("usable"))


def f(form, k):
    return str(form.get(k) or "").strip()


# ------------------------------------------------------------------ stages
def required_docs(form):
    req = ["bank_proof"]
    if f(form, "country") == "India":
        req.insert(0, "gst_certificate")
    if f(form, "entity_type") in ("Private Limited", "Public Limited", "LLP"):
        req.append("incorporation_certificate")
    spend = float(form.get("annual_spend") or 0)
    if f(form, "category") in SERVICE_CATEGORIES or spend > INSURANCE_SPEND_THRESHOLD:
        req.append("insurance_certificate")
    return req


def stage_completeness(r):
    form = r.form
    india = f(form, "country") == "India"
    need = ["legal_name", "entity_type", "country", "address", "postal_code", "contact_name", "contact_email",
            "account_holder", "account_number", "category"]
    need += ["state", "gstin", "pan", "ifsc"] if india else ["tax_id", "swift"]
    missing = [k for k in need if not f(form, k)]
    r.check("completeness", "C1", "Required fields present", not missing, "fixable",
            "All {} required fields are filled".format(len(need)) if not missing else
            "Missing: " + ", ".join(FIELD_LABEL.get(k, k) for k in missing),
            fix=None if not missing else "Please complete these fields on the form: " + ", ".join(FIELD_LABEL.get(k, k) for k in missing) + ".")
    req = required_docs(form)
    why = []
    if "insurance_certificate" in req:
        why.append("insurance required because " + ("the category is a service" if f(form, "category") in SERVICE_CATEGORIES
                                                     else "annual spend exceeds INR 50 lakh"))
    missing_docs = [s for s in req if s not in r.files]
    r.check("completeness", "C2", "Required documents uploaded", not missing_docs, "fixable",
            ("All {} required documents uploaded".format(len(req)) if not missing_docs else
             "Missing: " + ", ".join(SLOT_LABEL[s] for s in missing_docs)) + (f" ({why[0]})" if why else ""),
            evidence=[{"label": "Required for this profile", "form": ", ".join(SLOT_LABEL[s] for s in req)}],
            fix=None if not missing_docs else "Please upload: " + ", ".join(SLOT_LABEL[s] for s in missing_docs) + ".")
    return req


def stage_documents(r, required):
    # Read all documents in parallel, then report them in a fixed order so runs are reproducible.
    import concurrent.futures as cf
    for slot in r.files:
        r.emit("documents", "doc_start", {"slot": slot, "label": SLOT_LABEL.get(slot, slot), "engine": extract.engine_name()})

    def read(slot, path):
        t0 = time.time()
        d = extract.extract(path, slot)
        d["seconds"] = round(time.time() - t0, 1)
        return d

    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        futures = {slot: ex.submit(read, slot, path) for slot, path in r.files.items()}
    for slot, path in r.files.items():
        d = futures[slot].result()
        d["slot"], d["file"] = slot, os.path.basename(path)
        right_type = d["doc_type"] == slot
        confident = d["doc_type"] != "unreadable" and float(d.get("confidence") or 0) >= 0.6
        d["usable"] = right_type and confident
        r.docs[slot] = d
        r.emit("documents", "doc", d)
        label = SLOT_LABEL.get(slot, slot)
        r.check("documents", "D1", f"{label}: correct document type", right_type, "fixable",
                f"Recognised as {DOC_LABEL.get(d['doc_type'], d['doc_type'])}" + ("" if right_type else f", not {label}")
                + ("" if right_type else f" · {d.get('summary', '')}"),
                evidence=[{"label": "Uploaded in slot", "form": label, "doc": d["doc_type"].replace("_", " ")}],
                fix=None if right_type else f"The file uploaded as your {label} appears to be {DOC_LABEL.get(d['doc_type'], 'a different document')}. Please upload the {label} itself.")
        if right_type:
            r.check("documents", "D2", f"{label}: legible and confidently read", confident, "fixable",
                    f"Extraction confidence {d.get('confidence')}" + ("" if confident else ": too low to rely on"),
                    fix=None if confident else f"We could not read your {label} clearly. Please upload a clearer PDF or scan.")
    ins = r.docs.get("insurance_certificate")
    if ins and r.doc_ok("insurance_certificate"):
        vt = ins.get("valid_to", "")
        try:
            exp = dt.date.fromisoformat(vt)
            ok = exp >= today()
            r.check("documents", "D3", "Insurance certificate in force", ok, "fixable",
                    f"Valid to {vt}" + (f", {(exp - today()).days} days remaining" if ok else f": expired {(today() - exp).days} days ago"),
                    evidence=[{"label": "Valid to", "doc": vt}, {"label": "Checked on", "form": today().isoformat()}],
                    fix=None if ok else f"Your insurance certificate expired on {vt}. Please upload the renewed certificate.")
        except ValueError:
            r.check("documents", "D3", "Insurance certificate in force", False, "fixable", "No validity date could be read",
                    fix="We could not find the validity period on your insurance certificate. Please upload a certificate showing it.")


def stage_format(r):
    form = r.form
    if f(form, "country") == "India":
        ok, why = check_gstin(f(form, "gstin"))
        r.check("format", "F1", "GSTIN format and check digit", ok, "fixable", f"{f(form, 'gstin') or '(blank)'}: {why}",
                fix=None if ok else f"The GSTIN you entered ({f(form, 'gstin')}) is not valid: {why}. Please check and correct it.")
        ok, why = check_pan(f(form, "pan"))
        if not ok:
            r.check("format", "F2", "PAN format and holder type", False, "fixable", f"{f(form, 'pan')}: {why}",
                    fix=f"The PAN you entered is not valid ({why}). Please correct it.")
        else:
            pan = f(form, "pan").upper()
            expect = ENTITY_PAN_TYPE.get(f(form, "entity_type"))
            match = expect is None or pan[3] == expect
            r.check("format", "F2", "PAN format and holder type", match, "critical",
                    f"{pan}: {why}" + ("" if match else f", but a {f(form, 'entity_type')} must hold a '{PAN_HOLDER[expect]}' PAN"),
                    evidence=[{"label": "Declared entity", "form": f(form, "entity_type"), "doc": f"PAN 4th char '{pan[3]}' = {PAN_HOLDER.get(pan[3])}"}])
        ok, why = check_ifsc(f(form, "ifsc"))
        r.check("format", "F3", "IFSC format", ok, "fixable", f"{f(form, 'ifsc') or '(blank)'}: {why}",
                fix=None if ok else f"The IFSC code {f(form, 'ifsc')} is not valid. Please check it against your cheque.")
    else:
        ok, why = check_vat(f(form, "country"), f(form, "tax_id"))
        r.check("format", "F3", "Tax ID format matches declared country", ok, "fixable", f"{f(form, 'tax_id')}: {why}",
                fix=None if ok else f"Your tax ID does not match the format for {f(form, 'country')} ({why}). Please confirm your country and tax ID.")
        ok, why = check_swift(f(form, "swift"))
        r.check("format", "F3", "SWIFT/BIC format", ok, "fixable", f"{f(form, 'swift')}: {why}",
                fix=None if ok else "Your SWIFT/BIC code is not valid. Please correct it.")


def _cmp_name(r, stage, cid, name, a_label, a, b_label, b, severity, fix, review_q=None):
    s = name_similarity(a, b)
    ok = s >= NAME_MATCH
    if (a or "").strip().upper() == (b or "").strip().upper():
        detail = "Exact match"
    elif ok:
        detail = f"Match after normalising ({s:.0%} similar)"
    else:
        detail = f"Mismatch ({s:.0%} similar)"
    return r.check(stage, cid, name, ok, severity, detail,
                   evidence=[{"label": a_label, "form": a}, {"label": b_label, "doc": b},
                             {"label": "Normalised", "form": norm_name(a), "doc": norm_name(b)}],
                   fix=None if ok else fix, review_q=None if ok else review_q)


def stage_cross(r):
    form, S = r.form, "cross_reference"
    india = f(form, "country") == "India"
    gstin, pan = f(form, "gstin").upper(), f(form, "pan").upper()
    gst_ok = check_gstin(gstin)[0]
    if india and gst_ok and check_pan(pan)[0]:
        emb = gstin[2:12]
        inc = r.docs.get("incorporation_certificate", {})
        ev = [{"label": "PAN inside GSTIN (chars 3 to 12)", "form": emb}, {"label": "PAN submitted", "form": pan}]
        if inc.get("pan"):
            ev.append({"label": "PAN on incorporation certificate", "doc": inc["pan"]})
        r.check(S, "X1", "PAN embedded in GSTIN equals submitted PAN", emb == pan, "critical",
                "Consistent" if emb == pan else f"GSTIN {gstin} belongs to PAN {emb}, but the vendor submitted PAN {pan}. "
                "Each value is valid on its own; together they describe two different legal entities.", evidence=ev)
        code = gstin[:2]
        addr_code = STATE_TO_CODE.get(f(form, "state").lower())
        ok = addr_code == code
        r.check(S, "X2", "GSTIN state matches registered address state", ok, "review",
                f"GSTIN state {code} ({STATE_CODES.get(code)}) " + ("matches" if ok else f"differs from the address state {f(form, 'state')}")
                + ("" if ok else ". Legal if the vendor is registered in several states, so this needs a human decision."),
                evidence=[{"label": "GSTIN state code", "form": f"{code} {STATE_CODES.get(code)}"},
                          {"label": "Address state", "form": f(form, "state")},
                          *([{"label": "Address on GST certificate", "doc": r.docs['gst_certificate'].get('address', '')}] if r.doc_ok("gst_certificate") else [])],
                review_q=None if ok else f"Vendor gave a {STATE_CODES.get(code)} GSTIN but a {f(form, 'state')} address. "
                                         f"Accept the {STATE_CODES.get(code)} registration for billing, or ask for a {f(form, 'state')} GSTIN?")
    elif india:
        r.skip(S, "X1", "PAN embedded in GSTIN equals submitted PAN", "Skipped: needs a valid GSTIN and PAN first")
        r.skip(S, "X2", "GSTIN state matches registered address state", "Skipped: needs a valid GSTIN first")

    # X3 bank account holder vs legal entity
    bank = r.docs.get("bank_proof", {})
    holder = bank.get("account_holder") if r.doc_ok("bank_proof") and bank.get("account_holder") else f(form, "account_holder")
    src = "on bank proof" if r.doc_ok("bank_proof") and bank.get("account_holder") else "on form"
    best = max(name_similarity(holder, f(form, "legal_name")), name_similarity(holder, f(form, "trade_name") or "-"))
    ok = best >= NAME_MATCH
    r.check(S, "X3", "Bank account holder is the legal entity", ok, "review",
            (f"Matches after normalising ({best:.0%} similar)" if ok else
             f"Account holder '{holder}' is not the legal entity ({best:.0%} similar). Paying a non-company account is a common payment-diversion pattern."),
            evidence=[{"label": "Legal name", "form": f(form, "legal_name")}, {"label": f"Account holder {src}", "doc": holder},
                      {"label": "Normalised", "form": norm_name(f(form, "legal_name")), "doc": norm_name(holder)}],
            review_q=None if ok else f"Bank account is held by '{holder}', not {f(form, 'legal_name')}. Ask for an account in the company's name, or approve an exception with justification?")

    # X4 form vs documents
    if r.doc_ok("gst_certificate"):
        g = r.docs["gst_certificate"]
        same = g.get("gstin", "").upper() == gstin
        r.check(S, "X4", "GSTIN on certificate equals form", same, "fixable", "Match" if same else "Mismatch",
                evidence=[{"label": "GSTIN", "form": gstin, "doc": g.get("gstin", "")}],
                fix=None if same else f"The GSTIN on your registration certificate ({g.get('gstin')}) differs from the one on the form ({gstin}). Please confirm which is correct.")
        _cmp_name(r, S, "X4", "Legal name on GST certificate equals form", "Form", f(form, "legal_name"), "GST certificate",
                  g.get("legal_name", ""), "fixable",
                  "The legal name on your GST certificate does not match the name on the form. Please submit the name exactly as registered.")
    elif "gst_certificate" in r.files:
        r.skip(S, "X4", "GST certificate fields equal form", "Skipped: GST certificate not usable (see Read documents)")
    if r.doc_ok("bank_proof"):
        same = norm_acct(bank.get("account_number")) == norm_acct(f(form, "account_number"))
        r.check(S, "X4", "Account number on bank proof equals form", same, "fixable", "Match" if same else "Mismatch",
                evidence=[{"label": "Account number", "form": f(form, "account_number"), "doc": bank.get("account_number", "")}],
                fix=None if same else "The account number on your cancelled cheque differs from the form. Please confirm the correct account.")
        same = (bank.get("ifsc") or "").upper() == f(form, "ifsc").upper()
        r.check(S, "X4", "IFSC on bank proof equals form", same, "fixable", "Match" if same else "Mismatch",
                evidence=[{"label": "IFSC", "form": f(form, "ifsc"), "doc": bank.get("ifsc", "")}],
                fix=None if same else "The IFSC on your cheque differs from the form. Please confirm the correct branch code.")
        # X5 bank named on the proof vs bank the IFSC belongs to
        ifsc = f(form, "ifsc").upper()
        reg_bank = IFSC_BANKS.get(ifsc[:4])
        if reg_bank and bank.get("bank_name"):
            ok = norm_name(reg_bank).split()[0] in norm_name(bank["bank_name"])
            r.check(S, "X5", "Bank on proof matches the IFSC's bank", ok, "critical",
                    f"IFSC prefix {ifsc[:4]} belongs to {reg_bank}" + ("" if ok else f", but the document is from {bank['bank_name']}"),
                    evidence=[{"label": "Bank from IFSC directory (mock)", "form": reg_bank}, {"label": "Bank printed on proof", "doc": bank["bank_name"]}])
    elif "bank_proof" in r.files:
        r.skip(S, "X4", "Bank proof fields equal form", "Skipped: bank proof not usable (see Read documents)")
    if r.doc_ok("incorporation_certificate"):
        _cmp_name(r, S, "X4", "Name on incorporation certificate equals form", "Form", f(form, "legal_name"),
                  "Incorporation certificate", r.docs["incorporation_certificate"].get("legal_name", ""), "fixable",
                  "The company name on your incorporation certificate does not match the form. Please check the legal name.")
    if r.doc_ok("insurance_certificate"):
        _cmp_name(r, S, "X4", "Insured name equals form", "Form", f(form, "legal_name"),
                  "Insurance certificate", r.docs["insurance_certificate"].get("legal_name", ""), "fixable",
                  "The insured party on your insurance certificate is not your company. Please upload a policy in the company's name.")


def stage_risk(r):
    form, S = r.form, "risk"
    acct = norm_acct(f(form, "account_number"))
    dupe = db.q("SELECT * FROM vendors WHERE account_number=? AND (case_id IS NULL OR case_id<>?)", (acct, r.case_id), one=True)
    r.check(S, "R1", "Bank account not used by another vendor", dupe is None, "critical",
            "No other vendor uses this account" if dupe is None else
            f"Account {acct} already belongs to approved vendor {dupe['vendor_id']} {dupe['legal_name']}. "
            "Two legal entities sharing one bank account is a classic payment-diversion pattern.",
            evidence=[{"label": "Submitted account", "form": f"{acct} · {f(form, 'ifsc')}"}] + (
                [{"label": f"Vendor master {dupe['vendor_id']}", "doc": f"{dupe['legal_name']} · {dupe['account_number']} · {dupe['ifsc']}"}] if dupe else []))
    gstin, pan = f(form, "gstin").upper(), f(form, "pan").upper()
    hit = None
    if gstin or pan:
        hit = db.q("SELECT * FROM vendors WHERE (gstin=? OR pan=?) AND (case_id IS NULL OR case_id<>?)",
                   (gstin or "-", pan or "-", r.case_id), one=True)
    r.check(S, "R2", "GSTIN / PAN not already on file", hit is None, "review",
            "Not on file" if hit is None else f"Already on file as {hit['vendor_id']} {hit['legal_name']}: possibly a duplicate registration",
            evidence=[] if hit is None else [{"label": "Vendor master", "doc": f"{hit['vendor_id']} {hit['legal_name']} · {hit['gstin']}"}],
            review_q=None if hit is None else f"This tax ID is already registered to {hit['vendor_id']} {hit['legal_name']}. Merge, update the existing record, or reject as duplicate?")
    names = [f(form, "legal_name"), f(form, "trade_name")]
    blk = next((b for b in BLOCKLIST for n in names if n and name_similarity(n, b["name"]) >= NAME_MATCH), None)
    r.check(S, "R3", "Not on blocklist or sanctions list (mock)", blk is None, "critical",
            "No match" if blk is None else f"Matches '{blk['name']}': {blk['reason']}")
    dom = f(form, "contact_email").split("@")[-1].lower()
    free = dom in FREE_MAIL and f(form, "entity_type") != "Proprietorship"
    r.check(S, "R4", "Contact email uses a company domain", not free, "warning",
            f"Domain {dom}" + (": a free-mail address for a registered company. Noted, not blocking." if free else ""))


# ------------------------------------------------------------------ decision + messages
def decide(r):
    fails = [c for c in r.checks if c["status"] in ("fail", "warn")]
    worst = max((SEV_RANK[c["severity"]] for c in fails), default=-1)
    crit = [c for c in fails if c["severity"] == "critical"]
    fix = [c for c in fails if c["severity"] == "fixable"]
    rev = [c for c in fails if c["severity"] == "review"]
    warn = [c for c in fails if c["severity"] == "warning"]
    if crit:
        status, sub, owner = "rejected", "integrity", "Procurement risk team"
        headline = f"Rejected: {len(crit)} integrity check{'s' if len(crit) > 1 else ''} failed ({', '.join(c['id'] for c in crit)})"
    elif fix:
        status, sub, owner = "pending", "awaiting_vendor", "Vendor"
        headline = f"Pending: waiting on the vendor for {len(fix)} fix{'es' if len(fix) > 1 else ''}"
    elif rev:
        status, sub, owner = "pending", "internal_review", "Procurement reviewer"
        headline = f"Pending: {len(rev)} question{'s' if len(rev) > 1 else ''} for an internal reviewer"
    else:
        status, sub, owner = "approved", "approved", "None: vendor record created"
        headline = "Approved: all checks passed" + (f" ({len(warn)} warning{'s' if len(warn) > 1 else ''} noted)" if warn else "")
    rule = ("Any Critical → Rejected" if crit else "No Critical; any Fixable → Pending (vendor)" if fix else
            "No Critical or Fixable; any Review → Pending (internal)" if rev else "Nothing blocking → Approved")
    return {"status": status, "sub_status": sub, "owner": owner, "headline": headline, "rule": rule, "worst": worst,
            "counts": {"pass": sum(c["status"] == "pass" for c in r.checks), "critical": len(crit), "fixable": len(fix),
                       "review": len(rev), "warning": len(warn), "skip": sum(c["status"] == "skip" for c in r.checks)}}


def compose(r, d):
    form = r.form
    name, contact = f(form, "legal_name"), f(form, "contact_name") or "there"
    to = f(form, "contact_email")
    ref = r.case_id
    sign = "\n\nRegards,\nVendor Onboarding, Procurement\nHarbor Retail Pvt Ltd"
    internal = None
    if d["status"] == "approved":
        subj = f"[{ref}] You're approved as a supplier"
        body = (f"Hi {contact},\n\nThanks for completing onboarding. {name} is now an approved supplier "
                f"(vendor ID {{vendor_id}}). Payments will go to the account ending {norm_acct(f(form, 'account_number'))[-4:]}.\n\n"
                "If your bank details ever change, please update them through the onboarding portal, never by email." + sign)
    elif d["sub_status"] == "awaiting_vendor":
        fixes = []
        for c in r.checks:
            if c["status"] == "fail" and c["severity"] == "fixable" and c["fix"] and c["fix"] not in fixes:
                fixes.append(c["fix"])
        subj = f"[{ref}] Action needed: {len(fixes)} item{'s' if len(fixes) > 1 else ''} to complete your onboarding"
        body = (f"Hi {contact},\n\nThanks for your submission for {name}. We can't complete onboarding yet. "
                f"Please fix the following and resubmit using the same reference ({ref}):\n\n"
                + "\n".join(f"{i}. {x}" for i, x in enumerate(fixes, 1))
                + "\n\nEverything else checked out, so you only need to send these items." + sign)
    elif d["sub_status"] == "internal_review":
        subj = f"[{ref}] Your onboarding is under review"
        body = (f"Hi {contact},\n\nThanks for your submission for {name}. Your details are with our procurement team for a final review. "
                "There's nothing you need to do right now; we'll be in touch within 2 working days." + sign)
        qs = [c["review_q"] for c in r.checks if c["status"] == "fail" and c["severity"] == "review" and c["review_q"]]
        internal = {"to": "procurement-review@harbor-retail.example", "subject": f"[{ref}] Review needed: {name}",
                    "body": "Please decide:\n\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(qs, 1))}
    else:
        subj = f"[{ref}] Update on your supplier onboarding"
        body = (f"Hi {contact},\n\nThanks for your interest in working with us. We were unable to verify the details submitted for {name}, "
                f"so we can't proceed with onboarding at this time. If you believe this is an error, please contact procurement "
                f"and quote reference {ref}." + sign)
        crit = [c for c in r.checks if c["status"] == "fail" and c["severity"] == "critical"]
        internal = {"to": "procurement-risk@harbor-retail.example", "subject": f"[{ref}] Integrity alert: {name}",
                    "body": "Onboarding was rejected automatically. Evidence:\n\n" + "\n".join(f"- {c['id']} {c['name']}: {c['detail']}" for c in crit)
                    + "\n\nThe vendor email is deliberately neutral and does not name the failed checks."}
    return {"to": to, "subject": subj, "body": body}, internal


def create_vendor(r):
    n = db.q("SELECT COUNT(*) AS n FROM vendors", one=True)["n"]
    vid = f"V-{1001 + n}"
    form = r.form
    db.x("INSERT INTO vendors VALUES (?,?,?,?,?,?,?,?)",
         (vid, f(form, "legal_name"), f(form, "gstin").upper(), f(form, "pan").upper(), norm_acct(f(form, "account_number")),
          f(form, "ifsc").upper(), today().isoformat(), r.case_id))
    return vid


# ------------------------------------------------------------------ orchestrator
def execute(run_id):
    run = db.q("SELECT * FROM runs WHERE id=?", (run_id,), one=True)
    form, files = json.loads(run["submission"]), json.loads(run["files"])
    r = Run(run_id, run["case_id"], form, files)
    db.x("UPDATE runs SET state='running', started_at=? WHERE id=?", (time.time(), run_id))
    t0 = time.time()
    try:
        def stage(key, fn, *a):
            r.emit(key, "stage_start", {"stage": key})
            out = fn(*a)
            mine = [c for c in r.checks if c["stage"] == key]
            r.emit(key, "stage_end", {"stage": key, "fails": sum(c["status"] in ("fail", "warn") for c in mine), "n": len(mine)})
            return out

        def intake():
            r.emit("intake", "log", {"text": f"Case {r.case_id}, run {run['run_no']}: {f(form, 'legal_name')} "
                                             f"({f(form, 'entity_type')}, {f(form, 'country')}), {len(files)} file(s), extractor: {extract.engine_name()}"})
            if run["run_no"] > 1:
                r.emit("intake", "log", {"text": "Resubmission: same case, files not re-uploaded are carried over from the previous run"})
            if PACE:
                time.sleep(PACE)

        stage("intake", intake)
        required = stage("completeness", stage_completeness, r)
        stage("documents", stage_documents, r, required)
        stage("format", stage_format, r)
        stage("cross_reference", stage_cross, r)
        stage("risk", stage_risk, r)
        r.emit("decision", "stage_start", {"stage": "decision"})
        d = decide(r)
        r.emit("decision", "decision", d)
        r.emit("decision", "stage_end", {"stage": "decision"})
        r.emit("communicate", "stage_start", {"stage": "communicate"})
        email, internal = compose(r, d)
        vendor_id = None
        if d["status"] == "approved":
            vendor_id = create_vendor(r)
            email["body"] = email["body"].replace("{vendor_id}", vendor_id)
            r.emit("communicate", "log", {"text": f"Vendor master record {vendor_id} created"})
        r.emit("communicate", "message", {"email": email, "internal": internal})
        r.emit("communicate", "stage_end", {"stage": "communicate"})
        result = {**d, "checks": r.checks, "documents": r.docs, "email": email, "internal": internal,
                  "vendor_id": vendor_id, "seconds": round(time.time() - t0, 1), "engine": extract.engine_name()}
        db.x("UPDATE runs SET state='done', finished_at=?, result=?, engine=? WHERE id=?",
             (time.time(), json.dumps(result), extract.engine_name(), run_id))
        db.x("UPDATE cases SET status=?, sub_status=?, headline=?, updated_at=? WHERE id=?",
             (d["status"], d["sub_status"], d["headline"], time.time(), r.case_id))
        r.emit("communicate", "done", {"status": d["status"]})
    except Exception as e:  # a crash must be visible, never a silent hang
        import traceback
        traceback.print_exc()
        db.x("UPDATE runs SET state='error', finished_at=?, result=? WHERE id=?",
             (time.time(), json.dumps({"error": f"{type(e).__name__}: {e}"}), run_id))
        db.x("UPDATE cases SET status='error', headline=?, updated_at=? WHERE id=?", (f"Run failed: {e}", time.time(), r.case_id))
        r.emit("communicate", "error", {"text": f"{type(e).__name__}: {e}"})
