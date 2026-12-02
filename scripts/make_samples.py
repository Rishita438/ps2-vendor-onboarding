"""Generate synthetic vendor submissions (JSON + PDFs) for the happy path and each edge case.

All companies, people and numbers are fictional. Every PDF carries a 'SAMPLE - FOR TESTING ONLY' mark.
Run:  python scripts/make_samples.py
"""
import json
import os
import sys

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "samples")
W, H = A4


def watermark(c, w=W, h=H, size=46):
    c.saveState()
    c.setFillColor(colors.Color(0.85, 0.2, 0.2, alpha=0.10))
    c.setFont("Helvetica-Bold", size)
    c.translate(w / 2, h / 2)
    c.rotate(35)
    c.drawCentredString(0, 0, "SAMPLE - FOR TESTING ONLY")
    c.restoreState()


def rows(c, x, y, items, gap=22, label_w=190):
    for label, value in items:
        c.setFont("Helvetica-Bold", 10.5)
        c.setFillColor(colors.HexColor("#444444"))
        c.drawString(x, y, f"{label}:")
        c.setFont("Helvetica", 10.5)
        c.setFillColor(colors.black)
        c.drawString(x + label_w, y, str(value))
        y -= gap
    return y


def gst_certificate(path, v):
    c = canvas.Canvas(path, pagesize=A4)
    c.setFont("Helvetica-Bold", 15)
    c.drawCentredString(W / 2, H - 70, "GOODS AND SERVICES TAX - REGISTRATION CERTIFICATE")
    c.setFont("Helvetica", 10)
    c.drawCentredString(W / 2, H - 88, "Form GST REG-06  |  Synthetic test document generated for a case study")
    c.line(50, H - 100, W - 50, H - 100)
    y = rows(c, 60, H - 135, [
        ("Registration Number (GSTIN)", v["gstin"]),
        ("Legal Name", v["legal_name"].upper()),
        ("Trade Name", v.get("trade_name", "") or "-"),
        ("Constitution of Business", v["entity_type"]),
        ("Address of Principal Place", v["gst_address"]),
        ("State", v["gst_state"]),
        ("Date of Liability", v.get("gst_date", "2021-04-01")),
        ("Type of Registration", "Regular"),
    ])
    c.setFont("Helvetica-Oblique", 9)
    c.drawString(60, y - 20, "This is a system generated sample. No signature is required.")
    watermark(c)
    c.save()


def cheque(path, v):
    w, h = landscape((W, H * 0.42))
    c = canvas.Canvas(path, pagesize=(w, h))
    c.setStrokeColor(colors.HexColor("#1f4e79"))
    c.setFillColor(colors.HexColor("#eef4fb"))
    c.rect(20, 20, w - 40, h - 40, fill=1)
    c.setFillColor(colors.HexColor("#1f4e79"))
    c.setFont("Helvetica-Bold", 18)
    c.drawString(40, h - 60, v["cheque_bank"])
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 78, f"Branch: {v['branch']}")
    c.drawString(40, h - 94, f"IFSC: {v['cheque_ifsc']}")
    c.setFillColor(colors.black)
    c.drawString(w - 200, h - 60, "Date: __ / __ / ____")
    c.drawString(40, h - 135, "Pay ____________________________________________________  or Bearer")
    c.drawString(40, h - 165, "Rupees __________________________________________________")
    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, h - 205, f"A/c No: {v['cheque_account']}")
    c.setFont("Helvetica", 10)
    c.drawString(w - 240, 70, "Account Holder:")
    c.setFont("Helvetica-Bold", 10)
    c.drawString(w - 240, 55, v["cheque_holder"])
    c.setFont("Helvetica", 9)
    c.drawString(w - 240, 40, "Authorised Signatory")
    c.setStrokeColor(colors.HexColor("#c00000"))
    c.setLineWidth(3)
    c.line(w * 0.40, 30, w * 0.58, h - 30)
    c.line(w * 0.44, 30, w * 0.62, h - 30)
    c.setFillColor(colors.HexColor("#c00000"))
    c.setFont("Helvetica-Bold", 30)
    c.saveState(); c.translate(w * 0.51, h / 2); c.rotate(62)
    c.drawCentredString(0, 0, "CANCELLED"); c.restoreState()
    watermark(c, w, h, size=26)
    c.save()


def incorporation(path, v):
    c = canvas.Canvas(path, pagesize=A4)
    c.setFont("Helvetica-Bold", 17)
    c.drawCentredString(W / 2, H - 80, "CERTIFICATE OF INCORPORATION")
    c.setFont("Helvetica", 10)
    c.drawCentredString(W / 2, H - 98, "Registrar of Companies (synthetic test document)")
    c.line(50, H - 110, W - 50, H - 110)
    c.setFont("Helvetica", 11)
    t = c.beginText(60, H - 150)
    t.setLeading(18)
    t.textLines(
        "I hereby certify that\n"
        f"{v['legal_name'].upper()}\n"
        f"is incorporated on {v['inc_date']} under the Companies Act, 2013 and that the\n"
        f"company is a {v['entity_type']}."
    )
    c.drawText(t)
    rows(c, 60, H - 260, [
        ("Name of Company", v["legal_name"].upper()),
        ("Corporate Identity Number (CIN)", v["cin"]),
        ("Date of Incorporation", v["inc_date"]),
        ("PAN", v["pan_on_inc"]),
    ], label_w=210)
    watermark(c)
    c.save()


def insurance(path, v):
    c = canvas.Canvas(path, pagesize=A4)
    c.setFont("Helvetica-Bold", 16)
    c.drawCentredString(W / 2, H - 80, "CERTIFICATE OF INSURANCE")
    c.setFont("Helvetica", 10)
    c.drawCentredString(W / 2, H - 98, "Suraksha General Insurance Co. Ltd. (fictional insurer)")
    c.line(50, H - 110, W - 50, H - 110)
    rows(c, 60, H - 145, [
        ("Policy Type", "Commercial General Liability"),
        ("Policy Number", v["policy_no"]),
        ("Insured", v["legal_name"].upper()),
        ("Sum Insured", "INR 2,00,00,000"),
        ("Valid From", v["ins_from"]),
        ("Valid To", v["ins_to"]),
    ])
    watermark(c)
    c.save()


def invoice(path, v):
    c = canvas.Canvas(path, pagesize=A4)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(50, H - 70, v["legal_name"].upper())
    c.setFont("Helvetica", 10)
    c.drawString(50, H - 88, v["gst_address"])
    c.setFont("Helvetica-Bold", 16)
    c.drawRightString(W - 50, H - 70, "TAX INVOICE")
    rows(c, 50, H - 130, [
        ("Invoice No", "LIT/2026/0417"),
        ("Invoice Date", "2026-11-12"),
        ("Bill To", "Harbor Retail Pvt Ltd, Bengaluru"),
        ("Supplier GSTIN", v["gstin"]),
    ], label_w=120)
    y = H - 250
    c.setFont("Helvetica-Bold", 10)
    c.drawString(50, y, "Description"); c.drawRightString(W - 50, y, "Amount (INR)")
    c.line(50, y - 6, W - 50, y - 6)
    c.setFont("Helvetica", 10)
    for desc, amt in [("Managed IT support - November 2026", "1,80,000.00"),
                      ("Laptop imaging, 24 units", "36,000.00"), ("IGST @ 18%", "38,880.00")]:
        y -= 22
        c.drawString(50, y, desc); c.drawRightString(W - 50, y, amt)
    c.line(50, y - 10, W - 50, y - 10)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(50, y - 30, "Total"); c.drawRightString(W - 50, y - 30, "2,54,880.00")
    watermark(c)
    c.save()


SCENARIOS = {
    "happy_path": {
        "title": "Happy path: Brightline Logistics",
        "blurb": "Clean submission. The cheque spells the name differently; normalisation should match it.",
        "form": {
            "legal_name": "Brightline Logistics Pvt Ltd", "trade_name": "Brightline",
            "entity_type": "Private Limited", "country": "India",
            "address": "42, 2nd Cross, Peenya Industrial Area, Bengaluru", "state": "Karnataka", "postal_code": "560058",
            "contact_name": "Ananya Rao", "contact_email": "ananya.rao@brightline-logistics.in", "contact_phone": "+91 98450 11223",
            "gstin": "29AAECB4821K1ZJ", "pan": "AAECB4821K", "tax_id": "",
            "account_holder": "Brightline Logistics Pvt Ltd", "account_number": "50200012345678", "ifsc": "HDFC0001234", "swift": "",
            "category": "Logistics", "annual_spend": 3600000,
        },
        "docs": {
            "gst_certificate": ("gst", {"gst_address": "42, 2nd Cross, Peenya Industrial Area, Bengaluru 560058", "gst_state": "Karnataka"}),
            "bank_proof": ("cheque", {"cheque_bank": "HDFC BANK", "branch": "Peenya, Bengaluru", "cheque_ifsc": "HDFC0001234",
                                       "cheque_account": "50200012345678", "cheque_holder": "BRIGHTLINE LOGISTICS PRIVATE LIMITED"}),
            "incorporation_certificate": ("inc", {"cin": "U63090KA2019PTC124577", "inc_date": "2019-06-11", "pan_on_inc": "AAECB4821K"}),
            "insurance_certificate": ("ins", {"policy_no": "SGI/CGL/2026/88213", "ins_from": "2026-04-01", "ins_to": "2027-03-31"}),
        },
    },
    "e1_hidden_pan_mismatch": {
        "title": "E1: Hidden identity mismatch (Kaveri Packaging)",
        "blurb": "Every field is well-formed on its own. The PAN inside the GSTIN is not the PAN submitted.",
        "form": {
            "legal_name": "Kaveri Packaging Pvt Ltd", "trade_name": "",
            "entity_type": "Private Limited", "country": "India",
            "address": "Plot 17, KIADB Industrial Area, Hosur Road, Bengaluru", "state": "Karnataka", "postal_code": "560100",
            "contact_name": "Rohit Gowda", "contact_email": "accounts@kaveripack.co.in", "contact_phone": "+91 99001 45566",
            "gstin": "29AAFCK7130M1Z5", "pan": "AAFCK7310M", "tax_id": "",
            "account_holder": "Kaveri Packaging Private Limited", "account_number": "1234002200456", "ifsc": "KKBK0008061", "swift": "",
            "category": "Goods", "annual_spend": 1500000,
        },
        "docs": {
            "gst_certificate": ("gst", {"gst_address": "Plot 17, KIADB Industrial Area, Hosur Road, Bengaluru 560100", "gst_state": "Karnataka"}),
            "bank_proof": ("cheque", {"cheque_bank": "KOTAK MAHINDRA BANK", "branch": "Electronic City, Bengaluru", "cheque_ifsc": "KKBK0008061",
                                       "cheque_account": "1234002200456", "cheque_holder": "KAVERI PACKAGING PRIVATE LIMITED"}),
            "incorporation_certificate": ("inc", {"cin": "U25200KA2017PTC101934", "inc_date": "2017-02-20", "pan_on_inc": "AAFCK7310M"}),
        },
    },
    "e2_plausible_but_unusual": {
        "title": "E2: Plausible but unusual (Sahyadri Engineering)",
        "blurb": "GSTIN is from Maharashtra while the office is in Karnataka, and the cheque is in the director's own name.",
        "form": {
            "legal_name": "Sahyadri Engineering Works Pvt Ltd", "trade_name": "Sahyadri Engineering",
            "entity_type": "Private Limited", "country": "India",
            "address": "88, Bommasandra Industrial Area, Bengaluru", "state": "Karnataka", "postal_code": "560099",
            "contact_name": "Vikram Deshpande", "contact_email": "vikram@sahyadri-engg.com", "contact_phone": "+91 98220 77881",
            "gstin": "27AAACS5521J1ZD", "pan": "AAACS5521J", "tax_id": "",
            "account_holder": "Vikram Deshpande", "account_number": "00981050012277", "ifsc": "ICIC0000098", "swift": "",
            "category": "Goods", "annual_spend": 2400000,
        },
        "docs": {
            "gst_certificate": ("gst", {"gst_address": "Gat No. 412, Chakan MIDC, Pune 410501", "gst_state": "Maharashtra"}),
            "bank_proof": ("cheque", {"cheque_bank": "ICICI BANK", "branch": "Chakan, Pune", "cheque_ifsc": "ICIC0000098",
                                       "cheque_account": "00981050012277", "cheque_holder": "VIKRAM DESHPANDE"}),
            "incorporation_certificate": ("inc", {"cin": "U29100MH2012PTC231870", "inc_date": "2012-09-03", "pan_on_inc": "AAACS5521J"}),
        },
    },
    "e3_wrong_and_expired_docs": {
        "title": "E3: Wrong and expired documents (Lumen IT Services)",
        "blurb": "The 'GST certificate' is actually an invoice and the insurance expired in October. Fix with the resubmission sample.",
        "form": {
            "legal_name": "Lumen IT Services Pvt Ltd", "trade_name": "Lumen IT",
            "entity_type": "Private Limited", "country": "India",
            "address": "5th Floor, Prestige Tech Park, Marathahalli, Bengaluru", "state": "Karnataka", "postal_code": "560103",
            "contact_name": "Sara Thomas", "contact_email": "vendor-desk@lumenit.in", "contact_phone": "+91 90080 33445",
            "gstin": "29AAECL6604Q1ZW", "pan": "AAECL6604Q", "tax_id": "",
            "account_holder": "Lumen IT Services Pvt Ltd", "account_number": "39120045678", "ifsc": "SBIN0040021", "swift": "",
            "category": "IT Services", "annual_spend": 2200000,
        },
        "docs": {
            "gst_certificate": ("invoice", {"gst_address": "5th Floor, Prestige Tech Park, Marathahalli, Bengaluru 560103"}),
            "bank_proof": ("cheque", {"cheque_bank": "STATE BANK OF INDIA", "branch": "Marathahalli, Bengaluru", "cheque_ifsc": "SBIN0040021",
                                       "cheque_account": "39120045678", "cheque_holder": "LUMEN IT SERVICES PVT LTD"}),
            "incorporation_certificate": ("inc", {"cin": "U72200KA2020PTC139021", "inc_date": "2020-01-15", "pan_on_inc": "AAECL6604Q"}),
            "insurance_certificate": ("ins", {"policy_no": "SGI/CGL/2025/44102", "ins_from": "2025-11-01", "ins_to": "2026-10-31"}),
        },
        "fix": {
            "gst_certificate": ("gst", {"gst_address": "5th Floor, Prestige Tech Park, Marathahalli, Bengaluru 560103", "gst_state": "Karnataka"}),
            "insurance_certificate": ("ins", {"policy_no": "SGI/CGL/2026/51877", "ins_from": "2026-11-01", "ins_to": "2027-10-31"}),
        },
    },
    "e4_duplicate_bank_account": {
        "title": "E4: Duplicate bank account (Northstar Supplies)",
        "blurb": "Looks clean, but the bank account already belongs to an approved vendor under another name.",
        "form": {
            "legal_name": "Northstar Supplies LLP", "trade_name": "Northstar",
            "entity_type": "LLP", "country": "India",
            "address": "14, Residency Road, Bengaluru", "state": "Karnataka", "postal_code": "560025",
            "contact_name": "Imran Sheikh", "contact_email": "imran@northstarsupplies.in", "contact_phone": "+91 97411 20099",
            "gstin": "29AAKFN3390R1ZB", "pan": "AAKFN3390R", "tax_id": "",
            "account_holder": "Northstar Supplies LLP", "account_number": "918020045671234", "ifsc": "UTIB0000456", "swift": "",
            "category": "Goods", "annual_spend": 4200000,
        },
        "docs": {
            "gst_certificate": ("gst", {"gst_address": "14, Residency Road, Bengaluru 560025", "gst_state": "Karnataka"}),
            "bank_proof": ("cheque", {"cheque_bank": "AXIS BANK", "branch": "Residency Road, Bengaluru", "cheque_ifsc": "UTIB0000456",
                                       "cheque_account": "918020045671234", "cheque_holder": "NORTHSTAR SUPPLIES LLP"}),
            "incorporation_certificate": ("inc", {"cin": "AAZ-4471", "inc_date": "2023-07-28", "pan_on_inc": "AAKFN3390R"}),
        },
    },
}

MAKERS = {"gst": gst_certificate, "cheque": cheque, "inc": incorporation, "ins": insurance, "invoice": invoice}


def build_docs(folder, form, docs):
    made = {}
    for slot, (kind, extra) in docs.items():
        v = {**form, **extra}
        path = os.path.join(folder, f"{slot}.pdf")
        MAKERS[kind](path, v)
        made[slot] = f"{slot}.pdf"
    return made


def main():
    index = []
    for key, s in SCENARIOS.items():
        folder = os.path.join(ROOT, key)
        os.makedirs(folder, exist_ok=True)
        files = build_docs(folder, s["form"], s["docs"])
        fix_files = {}
        if "fix" in s:
            fix_folder = os.path.join(folder, "fix")
            os.makedirs(fix_folder, exist_ok=True)
            fix_files = build_docs(fix_folder, s["form"], s["fix"])
        with open(os.path.join(folder, "submission.json"), "w") as f:
            json.dump({"form": s["form"], "files": files, "fix_files": fix_files}, f, indent=2)
        index.append({"key": key, "title": s["title"], "blurb": s["blurb"], "has_fix": bool(fix_files)})
    with open(os.path.join(ROOT, "index.json"), "w") as f:
        json.dump(index, f, indent=2)
    print(f"Wrote {len(index)} scenarios to {os.path.abspath(ROOT)}")


if __name__ == "__main__":
    sys.exit(main())
