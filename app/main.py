import asyncio
import json
import os
import shutil
import threading
import time
import uuid

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import db, extract, pipeline

BASE = db.BASE
UPLOADS = os.path.join(BASE, "data", "uploads")
SAMPLES = os.path.join(BASE, "samples")
SLOTS = list(pipeline.SLOT_LABEL)
FORM_FIELDS = ["legal_name", "trade_name", "entity_type", "country", "address", "state", "postal_code", "contact_name",
               "contact_email", "contact_phone", "gstin", "pan", "tax_id", "account_holder", "account_number", "ifsc",
               "swift", "category", "annual_spend"]

app = FastAPI(title="Vendor Onboarding Agent")
app.mount("/static", StaticFiles(directory=os.path.join(BASE, "app", "static")), name="static")
app.mount("/samples", StaticFiles(directory=SAMPLES), name="samples")
tpl = Jinja2Templates(directory=os.path.join(BASE, "app", "templates"))
tpl.env.filters["fromjson"] = lambda s: json.loads(s) if s else {}
tpl.env.filters["ts"] = lambda t: time.strftime("%d %b %Y, %H:%M:%S", time.localtime(t)) if t else ""
tpl.env.filters["ago"] = lambda t: _ago(t)


def _ago(t):
    if not t:
        return ""
    s = int(time.time() - t)
    return "just now" if s < 45 else f"{s // 60} min ago" if s < 3600 else f"{s // 3600} h ago" if s < 86400 else f"{s // 86400} d ago"


def ctx(request, **kw):
    return {"request": request, "engine": extract.engine_name(), "model": extract.model_name(), "stages": pipeline.STAGES, **kw}


def samples_index():
    with open(os.path.join(SAMPLES, "index.json")) as f:
        return json.load(f)


# ------------------------------------------------------------------ pages
@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, status: str = ""):
    cases = db.q("SELECT * FROM cases ORDER BY created_at DESC")
    counts = {k: sum(1 for c in cases if c["status"] == k) for k in ("approved", "pending", "rejected", "running", "error")}
    awaiting_vendor = sum(1 for c in cases if c["sub_status"] == "awaiting_vendor")
    internal = sum(1 for c in cases if c["sub_status"] == "internal_review")
    runs = db.q("SELECT case_id, run_no, state, started_at, finished_at, engine, result FROM runs ORDER BY started_at DESC")
    done = [r for r in runs if r["state"] == "done" and r["finished_at"]]
    avg = round(sum(r["finished_at"] - r["started_at"] for r in done) / len(done), 1) if done else None
    latest = {}
    for r in runs:
        latest.setdefault(r["case_id"], r)
    shown = [c for c in cases if not status or c["status"] == status or c["sub_status"] == status]
    vendors = db.q("SELECT * FROM vendors ORDER BY vendor_id DESC")
    return tpl.TemplateResponse(request, "dashboard.html", ctx(request, cases=shown, all_count=len(cases), counts=counts,
                                awaiting_vendor=awaiting_vendor, internal=internal, avg=avg, latest=latest,
                                filter=status, vendors=vendors, total_runs=len(runs)))


@app.get("/new", response_class=HTMLResponse)
def new(request: Request):
    return tpl.TemplateResponse(request, "new.html", ctx(request, samples=samples_index(), slots=pipeline.SLOT_LABEL))


@app.get("/runs/{run_id}", response_class=HTMLResponse)
def run_view(request: Request, run_id: str):
    run = db.q("SELECT * FROM runs WHERE id=?", (run_id,), one=True) or _404()
    case = db.q("SELECT * FROM cases WHERE id=?", (run["case_id"],), one=True)
    return tpl.TemplateResponse(request, "run.html", ctx(request, run=run, case=case, form=json.loads(run["submission"])))


@app.get("/cases/{case_id}", response_class=HTMLResponse)
def case_view(request: Request, case_id: str):
    case = db.q("SELECT * FROM cases WHERE id=?", (case_id,), one=True) or _404()
    runs = db.q("SELECT * FROM runs WHERE case_id=? ORDER BY run_no DESC", (case_id,))
    latest = runs[0]
    result = json.loads(latest["result"]) if latest["result"] else {}
    audit = []
    for r in runs[::-1]:
        for e in db.q("SELECT * FROM events WHERE run_id=? AND kind IN ('stage_end','decision','log','done','error','doc') ORDER BY id", (r["id"],)):
            audit.append((r["run_no"], e))
    for m in db.q("SELECT * FROM sent_messages WHERE case_id=? ORDER BY id", (case_id,)):
        audit.append((None, m))
    sent = {m["run_id"] for m in db.q("SELECT run_id FROM sent_messages WHERE case_id=?", (case_id,))}
    sample = next((s for s in samples_index() if s["key"] == case["scenario"]), None)
    return tpl.TemplateResponse(request, "case.html", ctx(request, case=case, runs=runs, latest=latest, result=result,
                                form=json.loads(latest["submission"]), files=json.loads(latest["files"]), audit=audit,
                                sent=sent, sample=sample, slots=pipeline.SLOT_LABEL))


def _404():
    raise HTTPException(404, "Not found")


# ------------------------------------------------------------------ API
def _next_case_id():
    n = db.q("SELECT COUNT(*) AS n FROM cases", one=True)["n"]
    while True:
        n += 1
        cid = f"VND-{n:04d}"
        if not db.q("SELECT 1 FROM cases WHERE id=?", (cid,), one=True):
            return cid


async def _save_uploads(form, case_id, run_no, carry=None):
    files = dict(carry or {})
    folder = os.path.join(UPLOADS, case_id, f"run{run_no}")
    os.makedirs(folder, exist_ok=True)
    for slot in SLOTS:
        up = form.get(slot)
        if isinstance(up, UploadFile) or (hasattr(up, "filename") and hasattr(up, "read")):
            if not up.filename:
                continue
            data = await up.read()
            if not data:
                continue
            ext = os.path.splitext(up.filename)[1].lower() or ".pdf"
            path = os.path.join(folder, slot + ext)
            with open(path, "wb") as fh:
                fh.write(data)
            files[slot] = path
    return files


def _start(case_id, run_no, submission, files):
    run_id = uuid.uuid4().hex[:10]
    db.x("INSERT INTO runs (id, case_id, run_no, state, started_at, submission, files) VALUES (?,?,?,?,?,?,?)",
         (run_id, case_id, run_no, "queued", time.time(), json.dumps(submission), json.dumps(files)))
    db.x("UPDATE cases SET status='running', headline='Running…', run_count=?, updated_at=? WHERE id=?", (run_no, time.time(), case_id))
    threading.Thread(target=pipeline.execute, args=(run_id,), daemon=True).start()
    return run_id


@app.post("/api/submit")
async def submit(request: Request):
    form = await request.form()
    submission = {k: (form.get(k) or "").strip() for k in FORM_FIELDS}
    case_id = _next_case_id()
    db.x("INSERT INTO cases (id, vendor_name, status, created_at, updated_at, scenario) VALUES (?,?,?,?,?,?)",
         (case_id, submission["legal_name"] or "(no name)", "running", time.time(), time.time(), form.get("scenario") or None))
    files = await _save_uploads(form, case_id, 1)
    run_id = _start(case_id, 1, submission, files)
    return {"case_id": case_id, "run_id": run_id, "url": f"/runs/{run_id}"}


@app.post("/api/cases/{case_id}/resubmit")
async def resubmit(request: Request, case_id: str):
    case = db.q("SELECT * FROM cases WHERE id=?", (case_id,), one=True) or _404()
    prev = db.q("SELECT * FROM runs WHERE case_id=? ORDER BY run_no DESC", (case_id,), one=True)
    form = await request.form()
    submission = json.loads(prev["submission"])
    for k in FORM_FIELDS:
        v = form.get(k)
        if isinstance(v, str) and v.strip():
            submission[k] = v.strip()
    run_no = prev["run_no"] + 1
    files = await _save_uploads(form, case_id, run_no, carry=json.loads(prev["files"]))
    run_id = _start(case_id, run_no, submission, files)
    return {"case_id": case_id, "run_id": run_id, "url": f"/runs/{run_id}"}


@app.post("/api/cases/{case_id}/runs/{run_id}/send")
def mark_sent(case_id: str, run_id: str):
    run = db.q("SELECT * FROM runs WHERE id=? AND case_id=?", (run_id, case_id), one=True) or _404()
    res = json.loads(run["result"] or "{}")
    em = res.get("email") or {}
    db.x("INSERT INTO sent_messages (case_id, run_id, ts, recipient, subject) VALUES (?,?,?,?,?)",
         (case_id, run_id, time.time(), em.get("to", ""), em.get("subject", "")))
    return {"ok": True}


@app.get("/api/runs/{run_id}/stream")
async def stream(run_id: str, request: Request):
    try:
        start = int(request.headers.get("last-event-id") or 0)
    except ValueError:
        start = 0

    async def gen():
        last, idle = start, 0
        while True:
            evs = db.events_after(run_id, last)
            for e in evs:
                last = e["id"]
                yield f"id: {e['id']}\nevent: {e['kind']}\ndata: {json.dumps({'stage': e['stage'], 'ts': e['ts'], **json.loads(e['payload'])})}\n\n"
                if e["kind"] in ("done", "error"):
                    return
            idle = 0 if evs else idle + 1
            if idle and idle % 60 == 0:
                yield ": keepalive\n\n"
            await asyncio.sleep(0.15)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/runs/{run_id}")
def run_json(run_id: str):
    run = db.q("SELECT * FROM runs WHERE id=?", (run_id,), one=True) or _404()
    return {k: (json.loads(run[k]) if k in ("submission", "files", "result") and run[k] else run[k]) for k in run.keys()}


@app.get("/api/samples")
def samples():
    out = []
    for s in samples_index():
        with open(os.path.join(SAMPLES, s["key"], "submission.json")) as f:
            out.append({**s, **json.load(f)})
    return out


@app.get("/files/{run_id}/{slot}")
def file(run_id: str, slot: str):
    run = db.q("SELECT files FROM runs WHERE id=?", (run_id,), one=True) or _404()
    path = json.loads(run["files"]).get(slot) or _404()
    return FileResponse(path, content_disposition_type="inline")


@app.post("/api/reset")
def reset():
    db.reset_all()
    shutil.rmtree(UPLOADS, ignore_errors=True)
    return RedirectResponse("/", status_code=303)


@app.get("/healthz")
def health():
    return {"ok": True, "engine": extract.engine_name()}
