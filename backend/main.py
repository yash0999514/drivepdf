"""FastAPI application, authentication, job lifecycle, and static asset serving."""
import asyncio
import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import time
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse, urlsplit

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.background import BackgroundTask

from . import auth, jobs, planner
from .catalog import TOOLS, Step
from .storage import BASE, MAX_UPLOAD, db, init, new_file, now, reap, run_child, space_dir, uid

API_PREFIX = "/api/v1"
BROKER = os.getenv("CELERY_BROKER_URL", "")
WORKSPACE_LIMIT_BYTES = 200 * 1024**2
MAX_DOCS_PER_ACCOUNT = 32
POST_RATE_LIMIT = 150
AUTH_RATE_LIMIT = 30
AUTH_PATHS = {f"{API_PREFIX}/auth/login", f"{API_PREFIX}/auth/signup"}

DOC_SELECT = (
    "SELECT d.id, d.name, d.active, d.created, v.pages, v.size, v.label, v.signed "
    "FROM docs d JOIN versions v ON d.active=v.id WHERE d.ws=?"
)

qstop = threading.Event()
rate_lock = threading.Lock()
rates = Counter()
auth_rates = Counter()
rate_window = 0


def housekeeping():
    while not qstop.is_set():
        try:
            with db() as conn:
                conn.sql(
                    "UPDATE jobs SET status='failed', error='Unable to process this PDF. Please try again.', touched=? "
                    "WHERE status='processing' AND touched<?",
                    (now(), now() - 140),
                )
                if BROKER:
                    waiting = conn.all("SELECT id FROM jobs WHERE status='queued' AND touched<?", (now() - 60,))
                    for row in waiting:
                        dispatch(row["id"])
                        conn.sql("UPDATE jobs SET touched=? WHERE id=?", (now(), row["id"]))
            reap()
        except Exception:
            pass
        qstop.wait(30)


def native_worker():
    while not qstop.is_set():
        try:
            with db() as conn:
                row = conn.one("SELECT id FROM jobs WHERE status='queued' ORDER BY created LIMIT 1")
            if row:
                jobs.execute(row["id"])
                continue
        except Exception:
            pass
        qstop.wait(0.25)


@asynccontextmanager
async def lifespan(_app):
    init()
    qstop.clear()
    threads = [threading.Thread(target=housekeeping, daemon=True)]
    if not BROKER:
        threads.append(threading.Thread(target=native_worker, daemon=True))
    for thread in threads:
        thread.start()
    yield
    qstop.set()
    for thread in threads:
        thread.join(timeout=2)


app = FastAPI(title="DrivePDF local API", version="1.0", lifespan=lifespan)


def _extract_host(host_header: str) -> str:
    if not host_header:
        return ""
    return (urlsplit("//" + host_header).hostname or "").lower()


@app.middleware("http")
async def boundaries(request: Request, call_next):
    global rate_window
    if request.url.path.startswith(API_PREFIX):
        host = _extract_host(request.headers.get("host", ""))
        raw_extra = os.getenv("DRIVEPDF_EXTRA_HOSTS") or os.getenv("PDFPILOT_EXTRA_HOSTS") or ""
        extra_hosts = {h.strip().lower() for h in raw_extra.split(",") if h.strip()}
        allowed = {"localhost", "127.0.0.1", "::1", "testserver", "api", "frontend"} | extra_hosts
        render_host = os.getenv("RENDER_EXTERNAL_HOSTNAME", "").strip().lower()
        if render_host:
            allowed.add(render_host)
        if host not in allowed:
            return JSONResponse({"detail": "This address is not allowed."}, status_code=403)

        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if request.headers.get("x-drivepdf") != "1" or (origin and urlparse(origin).netloc != request.headers.get("host")):
                return JSONResponse({"detail": "Open DrivePDF from its own web address."}, status_code=403)
            if int(request.headers.get("content-length") or 0) > MAX_UPLOAD + 1024**2:
                return JSONResponse({"detail": "Choose a file smaller than 24 MB."}, status_code=413)

        if request.method == "POST":
            with rate_lock:
                window = int(time.time() // 60)
                if window != rate_window:
                    rates.clear()
                    auth_rates.clear()
                    rate_window = window
                client_key = request.client.host if request.client else "local"
                rates[client_key] += 1
                if rates[client_key] > POST_RATE_LIMIT:
                    return JSONResponse({"detail": "Too many requests. Try again in a minute."}, status_code=429)
                if request.url.path in AUTH_PATHS:
                    auth_rates[client_key] += 1
                    if auth_rates[client_key] > AUTH_RATE_LIMIT:
                        return JSONResponse({"detail": "Too many login attempts. Try again in a minute."}, status_code=429)

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; object-src 'none'; frame-ancestors 'self'; "
        "base-uri 'none'; form-action 'self'"
    )
    if request.url.path.startswith(API_PREFIX):
        response.headers["Cache-Control"] = "no-store"
    elif not request.url.path.startswith("/vendor/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(ValueError)
async def handle_value_error(_request: Request, exc: ValueError):
    return JSONResponse({"detail": str(exc)[:800]}, status_code=422)


def user_session(request: Request):
    token = request.cookies.get(auth.COOKIE_NAME, "")
    if not token:
        raise HTTPException(401, "Please sign in to continue.")
    sid = auth.token_digest(token)
    with db() as conn:
        row = conn.one(
            "SELECT u.id, u.name, u.email, u.space_id FROM sessions s "
            "JOIN users u ON s.user_id=u.id WHERE s.id=? AND s.expires>?",
            (sid, now()),
        )
        if not row:
            raise HTTPException(401, "Please sign in to continue.")
        conn.sql("UPDATE spaces SET touched=? WHERE id=?", (now(), row["space_id"]))
    space_dir(row["space_id"]).mkdir(exist_ok=True, mode=0o700)
    return row["space_id"], {"id": row["id"], "name": row["name"], "email": row["email"]}


def identity(request: Request):
    return user_session(request)[0]


def _create_session(conn, user_id: str, created: float) -> str:
    raw_token = secrets.token_urlsafe(32)
    conn.sql(
        "INSERT INTO sessions VALUES(?,?,?,?)",
        (auth.token_digest(raw_token), user_id, created, created + auth.SESSION_TTL),
    )
    return raw_token


def _auth_response(request: Request, user: dict, raw_token: str) -> JSONResponse:
    res = JSONResponse({"user": user})
    res.set_cookie(
        auth.COOKIE_NAME,
        raw_token,
        httponly=True,
        samesite="strict",
        path="/",
        max_age=auth.SESSION_TTL,
        secure=request.url.scheme == "https" or bool(os.getenv("RENDER_EXTERNAL_HOSTNAME")),
    )
    return res


def require_row(row):
    if row is None:
        raise HTTPException(404, "File not found in this account.")
    return row


def docver(conn, ws: str, key: str, version_id: str | None = None):
    doc = require_row(conn.one("SELECT * FROM docs WHERE id=? AND ws=?", (key, ws)))
    ver = require_row(conn.one("SELECT * FROM versions WHERE id=? AND doc=?", (version_id or doc["active"], key)))
    return doc, ver


def dispatch(job_id: str):
    if BROKER:
        from .queue_app import celery

        celery.send_task("drivepdf.execute", args=[job_id], retry=False)


def files_used(ws: str) -> int:
    return sum(path.stat().st_size for path in space_dir(ws).iterdir() if path.is_file())


def save_input(ws: str, src: Path, name: str):
    out = new_file(ws)
    try:
        digest = hashlib.sha256(Path(src).read_bytes()).hexdigest()
        with db() as conn:
            duplicate = conn.one("SELECT id FROM docs WHERE ws=? AND digest=?", (ws, digest))
            if duplicate:
                return {"id": duplicate["id"], "duplicate": True}
            if conn.one("SELECT count(*) AS n FROM docs WHERE ws=?", (ws,))["n"] >= MAX_DOCS_PER_ACCOUNT:
                raise ValueError(f"Account limit reached ({MAX_DOCS_PER_ACCOUNT} files).")
        data = run_child("import", src=src, dst=out)
        if files_used(ws) > WORKSPACE_LIMIT_BYTES:
            raise ValueError("Storage limit reached (200 MB).")
        clean_name = re.split(r"[/\\]", name)[-1]
        clean_name = re.sub(r"[\x00-\x1f\x7f]", "", clean_name).strip()[:140] or "Document.pdf"
        if data.get("converted"):
            clean_name = Path(clean_name).stem + ".pdf"
        if not clean_name.lower().endswith(".pdf"):
            clean_name += ".pdf"
        doc_id, version_id = uid(), uid()
        with db() as conn:
            conn.sql("INSERT INTO docs VALUES(?,?,?,?,?,?)", (doc_id, ws, clean_name, version_id, now(), digest))
            conn.sql(
                "INSERT INTO versions VALUES(?,?,?,?,?,?,?,?,?)",
                (version_id, doc_id, None, "Original", out.name, data["pages"], out.stat().st_size, int(data["signed"]), now()),
            )
        return {"id": doc_id, "converted": data.get("converted", False), "signed": data["signed"], "repaired": data["repaired"]}
    except BaseException:
        out.unlink(missing_ok=True)
        raise


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DocRef(StrictModel):
    id: str = Field(min_length=1, max_length=80)
    version: str = Field(min_length=1, max_length=80)


class PlanPayload(StrictModel):
    files: list[DocRef] = Field(min_length=1, max_length=16)
    steps: list[Step] = Field(min_length=1, max_length=8)


class RunPayload(PlanPayload):
    request_id: str = Field(min_length=8, max_length=100)


class ChatPayload(StrictModel):
    text: str = Field(min_length=1, max_length=1600)
    files: list[DocRef] = Field(min_length=1, max_length=16)
    external: bool = False
    mode: str = Field(default="command", pattern="^(command|question)$")
    thread: str = Field(default="main", max_length=80)


class RenamePayload(StrictModel):
    name: str = Field(min_length=1, max_length=140)


class RecipePayload(StrictModel):
    name: str = Field(min_length=1, max_length=80)
    steps: list[Step] = Field(min_length=1, max_length=8)


class CreateDocPayload(StrictModel):
    title: str = Field(min_length=1, max_length=100)
    body: str = Field(min_length=1, max_length=16000)
    template: str = Field(pattern="^(Report|Letter|Study notes)$")


class ProtectPayload(StrictModel):
    password: str = Field(min_length=8, max_length=40)
    version: str = Field(min_length=1, max_length=80)


class SignupPayload(StrictModel):
    name: str = Field(default="", max_length=60)
    email: str = Field(default="", max_length=120)
    password: str = Field(default="", max_length=72)


class LoginPayload(StrictModel):
    email: str = Field(default="", max_length=120)
    password: str = Field(default="", max_length=72)


@app.post(f"{API_PREFIX}/documents/create")
def create_doc(data: CreateDocPayload, request: Request):
    ws = identity(request)
    tmp = new_file(ws)
    try:
        run_child("compose", out=tmp, **data.model_dump())
        return save_input(ws, tmp, data.title + ".pdf")
    finally:
        tmp.unlink(missing_ok=True)


@app.post(f"{API_PREFIX}/documents/{{key}}/protect")
def protect_doc(key: str, data: ProtectPayload, request: Request):
    ws = identity(request)
    with db() as conn:
        doc, ver = docver(conn, ws, key, data.version)
    out = new_file(ws)
    try:
        run_child("protect", src=space_dir(ws) / ver["file"], out=out, password=data.password)
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    return FileResponse(
        out,
        media_type="application/pdf",
        filename=Path(doc["name"]).stem + "-protected.pdf",
        background=BackgroundTask(out.unlink, missing_ok=True),
    )


def resolve_sources(conn, ws: str, refs: list[DocRef]):
    if len({ref.id for ref in refs}) != len(refs):
        raise ValueError("Pick each file only once.")
    resolved = []
    for ref in refs:
        doc, ver = docver(conn, ws, ref.id)
        if ver["id"] != ref.version:
            raise ValueError("This file changed. Refresh and try again.")
        resolved.append(
            {
                "id": doc["id"],
                "active": ver["id"],
                "file": ver["file"],
                "signed": ver["signed"],
                "name": doc["name"],
                "pages": ver["pages"],
            }
        )
    return resolved


@app.get(f"{API_PREFIX}/health")
def health():
    with db() as conn:
        conn.one("SELECT 1 AS ok")
    return {
        "ok": True,
        "queue": "celery" if BROKER else "local",
        "database": "postgresql" if os.getenv("DATABASE_URL") else "sqlite",
    }


@app.post(f"{API_PREFIX}/auth/signup")
def signup(data: SignupPayload, request: Request):
    name, email, password = auth.validate_signup(data.name, data.email, data.password)
    user_id, ws = uid(), uid()
    pw_hash = auth.hash_password(password)
    created = now()
    space_dir(ws).mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with db() as conn:
            if conn.one("SELECT id FROM users WHERE email=?", (email,)):
                raise ValueError("An account with this email already exists.")
            conn.sql("INSERT INTO spaces VALUES(?,?)", (ws, created))
            conn.sql("INSERT INTO users VALUES(?,?,?,?,?,?)", (user_id, name, email, pw_hash, ws, created))
            raw_token = _create_session(conn, user_id, created)
    except ValueError:
        shutil.rmtree(space_dir(ws), ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(space_dir(ws), ignore_errors=True)
        if "unique" in str(exc).lower():
            raise ValueError("An account with this email already exists.") from exc
        raise
    return _auth_response(request, {"id": user_id, "name": name, "email": email}, raw_token)


@app.post(f"{API_PREFIX}/auth/login")
def login(data: LoginPayload, request: Request):
    email = data.email.strip().lower()
    if not email or not data.password:
        raise HTTPException(401, "Enter your email and password.")
    with db() as conn:
        user = conn.one("SELECT * FROM users WHERE email=?", (email,))
        if not user or not auth.verify_password(data.password, user["password_hash"]):
            raise HTTPException(401, "Wrong email or password.")
        created = now()
        raw_token = _create_session(conn, user["id"], created)
        conn.sql("UPDATE spaces SET touched=? WHERE id=?", (created, user["space_id"]))
    space_dir(user["space_id"]).mkdir(exist_ok=True, mode=0o700)
    return _auth_response(request, {"id": user["id"], "name": user["name"], "email": user["email"]}, raw_token)


@app.post(f"{API_PREFIX}/auth/logout")
def logout(request: Request):
    token = request.cookies.get(auth.COOKIE_NAME, "")
    if token:
        with db() as conn:
            conn.sql("DELETE FROM sessions WHERE id=?", (auth.token_digest(token),))
    res = JSONResponse({"ok": True})
    res.delete_cookie(auth.COOKIE_NAME, path="/")
    return res


@app.get(f"{API_PREFIX}/auth/me")
def me(request: Request):
    _, user = user_session(request)
    return {"user": user}


@app.get(f"{API_PREFIX}/workspace")
def workspace(request: Request):
    ws, user = user_session(request)
    with db() as conn:
        return {
            "user": user,
            "files": conn.all(f"{DOC_SELECT} ORDER BY d.created DESC", (ws,)),
            "tools": list(TOOLS.values()),
            "ai": bool(os.getenv("GEMINI_API_KEY")),
            "ocr": bool(shutil.which("tesseract")),
            "recipes": conn.all("SELECT id, name, steps FROM recipes WHERE ws=? ORDER BY created DESC", (ws,)),
            "jobs": [public_job(row) for row in conn.all("SELECT * FROM jobs WHERE ws=? ORDER BY created DESC LIMIT 40", (ws,))],
            "messages": conn.all("SELECT thread, role, body, created FROM messages WHERE ws=? ORDER BY created DESC LIMIT 60", (ws,))[::-1],
        }


@app.delete(f"{API_PREFIX}/workspace")
def clear(request: Request):
    ws = identity(request)
    with db() as conn:
        conn.sql("DELETE FROM spaces WHERE id=?", (ws,))
    shutil.rmtree(space_dir(ws), ignore_errors=True)
    res = JSONResponse({"deleted": True})
    res.delete_cookie(auth.COOKIE_NAME, path="/")
    return res


@app.post(f"{API_PREFIX}/documents")
def upload(request: Request, file: UploadFile = File(...)):
    ws = identity(request)
    tmp = new_file(ws)
    try:
        size = 0
        with tmp.open("xb") as stream:
            while chunk := file.file.read(65536):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "Choose a file smaller than 24 MB.")
                stream.write(chunk)
        if not size:
            raise ValueError("This file is empty. Please choose a valid PDF or image.")
        return save_input(ws, tmp, file.filename or "Document.pdf")
    finally:
        tmp.unlink(missing_ok=True)
        file.file.close()


@app.get(f"{API_PREFIX}/documents/{{key}}/versions")
def versions(key: str, request: Request):
    ws = identity(request)
    with db() as conn:
        doc, _ = docver(conn, ws, key)
        rows = conn.all("SELECT id, parent, label, pages, size, created FROM versions WHERE doc=? ORDER BY created DESC", (key,))
        return {"active": doc["active"], "versions": rows}


@app.post(f"{API_PREFIX}/documents/{{key}}/restore/{{vid}}")
def restore(key: str, vid: str, request: Request):
    ws = identity(request)
    with db() as conn:
        docver(conn, ws, key, vid)
        conn.sql("UPDATE docs SET active=? WHERE id=?", (vid, key))
    return {"active": vid}


@app.patch(f"{API_PREFIX}/documents/{{key}}")
def rename(key: str, data: RenamePayload, request: Request):
    ws = identity(request)
    clean_name = data.name.strip()
    if not clean_name or re.search(r"[/\\\x00-\x1f]", clean_name):
        raise ValueError("Enter a valid filename without slashes.")
    if not clean_name.lower().endswith(".pdf"):
        clean_name += ".pdf"
    with db() as conn:
        docver(conn, ws, key)
        conn.sql("UPDATE docs SET name=? WHERE id=?", (clean_name, key))
    return {"name": clean_name}


@app.delete(f"{API_PREFIX}/documents/{{key}}")
def delete_doc(key: str, request: Request):
    ws = identity(request)
    with db() as conn:
        docver(conn, ws, key)
        files_to_remove = {v["file"] for v in conn.all("SELECT file FROM versions WHERE doc=?", (key,))}
        for job_row in conn.all("SELECT * FROM jobs WHERE ws=?", (ws,)):
            if any(src["id"] == key for src in json.loads(job_row["payload"])["sources"]):
                conn.sql("DELETE FROM jobs WHERE id=?", (job_row["id"],))
                for out in json.loads(job_row["result"]):
                    if not conn.one("SELECT id FROM versions WHERE file=? AND doc<>?", (out["file"], key)):
                        files_to_remove.add(out["file"])
        conn.sql("DELETE FROM docs WHERE id=?", (key,))
        # Clear cached chat excerpts so deleted document text does not persist in threads.
        conn.sql("DELETE FROM messages WHERE ws=?", (ws,))
    for filename in files_to_remove:
        (space_dir(ws) / filename).unlink(missing_ok=True)
    return {"deleted": True}


def image_response(ws: str, path: Path, page: int):
    out = new_file(ws)
    try:
        run_child("page", src=path, n=page, mode="preview", out=out, scale=1.6)
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    return FileResponse(out, media_type="image/png", background=BackgroundTask(out.unlink, missing_ok=True))


@app.get(f"{API_PREFIX}/documents/{{key}}/preview")
def preview(key: str, request: Request, page: int = 1, version: str | None = None):
    ws = identity(request)
    with db() as conn:
        _, ver = docver(conn, ws, key, version)
    return image_response(ws, space_dir(ws) / ver["file"], page)


@app.get(f"{API_PREFIX}/documents/{{key}}/spans")
def spans(key: str, request: Request, page: int = 1, version: str | None = None):
    ws = identity(request)
    with db() as conn:
        _, ver = docver(conn, ws, key, version)
    return run_child("page", src=space_dir(ws) / ver["file"], n=page, mode="spans", out=None, scale=1)


@app.get(f"{API_PREFIX}/documents/{{key}}/download")
def download(key: str, request: Request, version: str | None = None):
    ws = identity(request)
    with db() as conn:
        doc, ver = docver(conn, ws, key, version)
    return FileResponse(space_dir(ws) / ver["file"], filename=doc["name"], media_type="application/pdf")


def save_message(conn, ws: str, thread: str, role: str, body: dict):
    conn.sql("INSERT INTO messages VALUES(?,?,?,?,?,?)", (uid(), ws, thread, role, json.dumps(body), now()))


@app.post(f"{API_PREFIX}/chat")
def chat(data: ChatPayload, request: Request):
    ws = identity(request)
    with db() as conn:
        src = resolve_sources(conn, ws, data.files)

    is_question = data.mode == "question" or bool(
        re.match(r"^(what|who|when|where|which|why|how many|summari[sz]e|key points)\b", data.text.strip(), re.I)
    )
    if is_question:
        if len(src) > 5:
            raise ValueError("Pick up to 5 files for text questions.")
        matches = []
        for item in src[:5]:
            result = run_child("search", src=space_dir(ws) / item["file"], query=data.text)
            matches.extend({"id": item["id"], "version": item["active"], "name": item["name"], **hit} for hit in result["results"])
        answer = None
        if data.external and matches:
            answer, cited = planner.answer_question(data.text, matches)
            if answer:
                matches = cited
        reply = {
            "kind": "citations",
            "text": (answer or "Here is what I found:")
            if matches
            else "No matching text was found in this PDF. Try another phrase, or run text recognition if it is a scan.",
            "citations": matches[:12],
        }
    else:
        steps = planner.gemini(data.text, len(src)) if data.external else planner.local(data.text)
        plan = planner.validate_plan(steps, len(src))
        # The chat history outlives the job. Only the job card reports live progress.
        summary = " → ".join(TOOLS[step["op"]]["title"] for step in plan)
        reply = {"kind": "plan", "steps": plan, "files": [f.model_dump() for f in data.files], "text": summary}

    with db() as conn:
        save_message(conn, ws, data.thread, "user", {"text": data.text})
        save_message(conn, ws, data.thread, "assistant", reply)
    return reply


@app.post(f"{API_PREFIX}/workflows")
def save_recipe(data: RecipePayload, request: Request):
    ws = identity(request)
    steps = [step.model_dump() for step in data.steps]
    planner.validate_plan(steps, 2 if steps[0]["op"] in ("merge", "insert") else 1)
    with db() as conn:
        conn.sql("INSERT INTO recipes VALUES(?,?,?,?,?)", (uid(), ws, data.name, json.dumps(steps), now()))
    return {"saved": True}


@app.post(f"{API_PREFIX}/jobs")
def start_job(data: RunPayload, request: Request):
    ws = identity(request)
    with db() as conn:
        existing = conn.one("SELECT * FROM jobs WHERE ws=? AND req=?", (ws, data.request_id))
        if existing:
            return public_job(existing)
        if files_used(ws) > WORKSPACE_LIMIT_BYTES:
            raise ValueError("Delete older files to free up space.")
        if conn.one("SELECT count(*) AS n FROM jobs WHERE ws=? AND status IN ('queued','processing')", (ws,))["n"] >= 4:
            raise ValueError("Wait for the current task to finish.")
        src = resolve_sources(conn, ws, data.files)
        steps = planner.validate_plan([s.model_dump() for s in data.steps], len(src))
        key = uid()
        payload = json.dumps({"sources": src, "steps": steps})
        conn.sql(
            "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(ws, req) DO NOTHING",
            (key, ws, data.request_id, payload, "queued", 0, "[]", "", now(), now()),
        )
        entry = conn.one("SELECT * FROM jobs WHERE ws=? AND req=?", (ws, data.request_id))
    if entry["id"] == key:
        dispatch(key)
    return public_job(entry)


def public_job(job_row):
    payload = json.loads(job_row["payload"])
    return {
        "id": job_row["id"],
        "status": job_row["status"],
        "step": job_row["step"],
        "error": job_row["error"],
        "created": job_row["created"],
        "steps": payload["steps"],
        "files": [{"id": s["id"], "version": s["active"], "name": s["name"], "pages": s["pages"]} for s in payload["sources"]],
        "outputs": [{k: v for k, v in item.items() if k != "file"} for item in json.loads(job_row["result"])],
    }


def find_job(conn, ws: str, key: str):
    return require_row(conn.one("SELECT * FROM jobs WHERE id=? AND ws=?", (key, ws)))


@app.get(f"{API_PREFIX}/jobs/{{key}}")
def job_status(key: str, request: Request):
    ws = identity(request)
    with db() as conn:
        return public_job(find_job(conn, ws, key))


@app.get(f"{API_PREFIX}/jobs/{{key}}/events")
async def job_events(key: str, request: Request):
    ws = identity(request)
    with db() as conn:
        find_job(conn, ws, key)

    async def stream():
        previous = None
        while not await request.is_disconnected():
            with db() as conn:
                row = conn.one("SELECT * FROM jobs WHERE ws=? AND id=?", (ws, key))
            if not row:
                break
            val = public_job(row)
            serialized = json.dumps(val)
            if previous != serialized:
                yield f"data: {serialized}\n\n"
                previous = serialized
            if val["status"] not in ("queued", "processing"):
                break
            await asyncio.sleep(0.35)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})


@app.post(f"{API_PREFIX}/jobs/{{key}}/approve")
def approve_job(key: str, request: Request):
    ws = identity(request)
    with db() as conn:
        jobs.approve(conn, find_job(conn, ws, key))
    return {"approved": True}


@app.post(f"{API_PREFIX}/jobs/{{key}}/cancel")
def cancel_job(key: str, request: Request):
    ws = identity(request)
    with db() as conn:
        job_row = find_job(conn, ws, key)
        cancelled = conn.sql(
            "UPDATE jobs SET status='cancelled', result='[]', touched=? "
            "WHERE id=? AND status IN ('queued','processing','review')",
            (now(), key),
        ).rowcount
        if not cancelled:
            raise ValueError("Only running or unsaved tasks can be cancelled.")
    for item in json.loads(job_row["result"]):
        (space_dir(ws) / item["file"]).unlink(missing_ok=True)
    return {"cancelled": True}


@app.get(f"{API_PREFIX}/jobs/{{key}}/preview")
def job_preview(key: str, request: Request, page: int = 1):
    ws = identity(request)
    with db() as conn:
        job_row = find_job(conn, ws, key)
    outputs = json.loads(job_row["result"])
    if not outputs or outputs[-1]["ext"] != "pdf":
        raise ValueError("This file cannot be previewed as a PDF.")
    return image_response(ws, space_dir(ws) / outputs[-1]["file"], page)


@app.get(f"{API_PREFIX}/jobs/{{key}}/download")
def job_download(key: str, request: Request):
    ws = identity(request)
    with db() as conn:
        job_row = find_job(conn, ws, key)
    outputs = json.loads(job_row["result"])
    if not outputs:
        raise ValueError("There is no file to download.")
    out = outputs[-1]
    payload = json.loads(job_row["payload"])
    stem = Path(payload["sources"][0]["name"]).stem
    operation = payload["steps"][-1]["op"]
    media_types = {
        "pdf": "application/pdf",
        "zip": "application/zip",
        "csv": "text/csv; charset=utf-8",
        "txt": "text/plain; charset=utf-8",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    return FileResponse(
        space_dir(ws) / out["file"],
        filename=f"{stem}-{operation}.{out['ext']}",
        media_type=media_types[out["ext"]],
    )


app.mount("/", StaticFiles(directory=BASE / "frontend", html=True), name="frontend")
