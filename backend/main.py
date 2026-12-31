from __future__ import annotations

import asyncio
import base64
import json
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import AsyncGenerator

from fastapi import Body, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.auth import (
    SESSION_COOKIE_NAME,
    bootstrap_env_pin,
    clear_failed_attempts,
    client_rate_key,
    create_session_token,
    hash_pin,
    is_https_request,
    is_local_request,
    is_rate_limited,
    is_request_unlocked,
    record_failed_attempt,
    verify_pin,
)
from backend.automation.runner import AutomationManager
from backend.config import FRONTEND_DIST_DIR, RESUMES_DIR, SCREENSHOTS_DIR, TAILORED_DIR, ensure_directories, is_cloud_mode
from backend.database import Database
from backend.latex_engine import compile_latex_to_pdf, find_latex_compiler, strip_latex_to_text, tailor_latex_resume
from backend.llm_client import LLMClient
from backend.models import (
    AppSettings,
    AppSettingsPublic,
    AppSettingsUpdate,
    BrowserInteractRequest,
    JobCreateRequest,
    JobLogEntry,
    JobRecord,
    JobStatus,
    MasterProfile,
    PinUnlockRequest,
    PortalSignInRequest,
    QACreateRequest,
    QAEntry,
    ResumeAnswersRequest,
    TailorPreviewRequest,
    TailoredResumeData,
)
from backend.network import get_network_endpoints
from backend.resume_engine import (
    extract_text_from_resume,
    generate_resume_pdf,
    parse_resume_to_profile,
    render_resume_html,
    save_tailored_docx,
    tailor_resume,
)

ensure_directories()
db = Database()
manager = AutomationManager(db)


def _to_public_settings(settings: AppSettings) -> AppSettingsPublic:
    key = settings.api_key.strip()
    masked = ""
    if key:
        masked = f"{key[:4]}...{key[-4:]}" if len(key) > 8 else "****"
    return AppSettingsPublic(
        provider=settings.provider,
        model=settings.model,
        has_api_key=bool(key),
        api_key_masked=masked,
        headless=settings.headless,
        use_system_chrome=settings.use_system_chrome,
        slow_mo_ms=settings.slow_mo_ms,
        default_auto_submit=settings.default_auto_submit,
        default_tailor_resume=settings.default_tailor_resume,
        confidence_threshold=settings.confidence_threshold,
        pin_enabled=settings.pin_enabled,
        has_pin=bool(settings.pin_hash),
        require_pin_on_localhost=settings.require_pin_on_localhost,
    )


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    bootstrap_env_pin(db)
    db.reset_stuck_jobs_on_startup()
    manager.start()
    try:
        yield
    finally:
        await manager.shutdown()


app = FastAPI(title="AutoApply", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_PUBLIC_API_PATHS = {"/api/health", "/api/auth/status", "/api/auth/unlock", "/api/auth/logout"}


@app.middleware("http")
async def pin_auth_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in _PUBLIC_API_PATHS:
        settings = db.get_settings()
        if not is_request_unlocked(request, settings, db=db):
            return JSONResponse({"detail": "PIN unlock required"}, status_code=401)
    return await call_next(request)


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/auth/status")
async def auth_status(request: Request) -> dict[str, object]:
    settings = db.get_settings()
    unlocked = is_request_unlocked(request, settings, db=db)
    return {
        "locked": not unlocked,
        "pin_enabled": settings.pin_enabled,
        "has_pin": bool(settings.pin_hash),
        "is_localhost": is_local_request(request),
        "require_pin_on_localhost": settings.require_pin_on_localhost,
    }


@app.post("/api/auth/unlock")
async def auth_unlock(payload: PinUnlockRequest, request: Request, response: Response) -> dict[str, bool]:
    settings = db.get_settings()
    if not settings.pin_enabled or not settings.pin_hash:
        return {"unlocked": True}

    rate_key = client_rate_key(request)
    if is_rate_limited(rate_key):
        raise HTTPException(status_code=429, detail="Too many failed PIN attempts. Wait 60 seconds and try again.")

    if not verify_pin(payload.pin.strip(), settings.pin_hash):
        record_failed_attempt(rate_key)
        raise HTTPException(status_code=401, detail="Incorrect PIN.")

    clear_failed_attempts(rate_key)
    token = create_session_token(settings.pin_hash, db=db)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=is_https_request(request),
        max_age=7 * 86400,
    )
    return {"unlocked": True}


@app.post("/api/auth/logout")
async def auth_logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(key=SESSION_COOKIE_NAME)
    return {"logged_out": True}


@app.get("/api/network-info")
async def network_info(request: Request) -> dict[str, object]:
    port = request.url.port or 8000
    fwd_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip() or "http"
    public_origin: str | None = None
    if fwd_host:
        hostname_only = fwd_host.split(":")[0].lower()
        if hostname_only not in {"127.0.0.1", "localhost", "testserver", "::1"} and not hostname_only.startswith("192.168.") and not hostname_only.startswith("10."):
            public_origin = f"{proto}://{fwd_host}"
    info = get_network_endpoints(port=port, public_origin=public_origin)
    info["cloud_mode"] = is_cloud_mode()
    info["storage"] = db.storage_info()
    return info


@app.get("/api/storage-status")
async def storage_status() -> dict[str, object]:
    return db.storage_info()


@app.get("/api/events")
async def sse_events() -> StreamingResponse:
    q = manager.subscribe()

    async def event_stream() -> AsyncGenerator[str, None]:
        try:
            yield "event: connected\ndata: {}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield f"event: {msg['type']}\ndata: {json.dumps(msg['data'])}\n\n"
                except asyncio.TimeoutError:
                    yield "event: ping\ndata: {}\n\n"
        finally:
            manager.unsubscribe(q)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ---------------- Master Profile ----------------

@app.get("/api/profile", response_model=MasterProfile)
async def get_profile() -> MasterProfile:
    return db.get_profile()


@app.put("/api/profile", response_model=MasterProfile)
async def update_profile(profile: MasterProfile) -> MasterProfile:
    return db.save_profile(profile)


@app.get("/api/backup")
async def export_backup() -> dict[str, object]:
    master_pdf = db.get_master_resume_pdf()
    return {
        "version": 1,
        "profile": db.get_profile().model_dump(),
        "qa_bank": [q.model_dump() for q in db.list_qa()],
        "master_pdf_base64": base64.b64encode(master_pdf).decode("ascii") if master_pdf else "",
        "master_pdf_filename": db.get_master_resume_pdf_name() if master_pdf else "",
    }


@app.post("/api/backup")
async def restore_backup(payload: dict[str, object]) -> dict[str, object]:
    master_pdf_b64 = payload.get("master_pdf_base64")
    if isinstance(master_pdf_b64, str) and master_pdf_b64.strip():
        try:
            pdf_bytes = base64.b64decode(master_pdf_b64)
            pdf_name = Path(str(payload.get("master_pdf_filename") or "master_resume.pdf")).name
            db.save_master_resume_pdf(pdf_bytes, pdf_name)
            RESUMES_DIR.mkdir(parents=True, exist_ok=True)
            (RESUMES_DIR / pdf_name).write_bytes(pdf_bytes)
        except Exception:
            pass
    if "profile" in payload and isinstance(payload["profile"], dict):
        prof = MasterProfile.model_validate(payload["profile"])
        db.save_profile(prof)
    qa_count = 0
    if "qa_bank" in payload and isinstance(payload["qa_bank"], list):
        for item in payload["qa_bank"]:
            if isinstance(item, dict) and item.get("question_pattern") and item.get("answer"):
                db.upsert_qa(QAEntry.model_validate(item))
                qa_count += 1
    return {"restored": True, "qa_restored": qa_count, "profile": db.get_profile().model_dump()}


@app.post("/api/profile/upload-resume", response_model=MasterProfile)
async def upload_base_resume(file: UploadFile = File(...)) -> MasterProfile:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename.")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = Path(file.filename).name
    saved_path = RESUMES_DIR / safe_name
    saved_path.write_bytes(content)

    existing = db.get_profile()
    lower = safe_name.lower()

    if lower.endswith(".tex"):
        tex_src = content.decode("utf-8", errors="ignore")
        raw_text = strip_latex_to_text(tex_src)
        existing.base_resume_latex = tex_src
        llm = LLMClient(db.get_settings())
        parsed = await parse_resume_to_profile(raw_text, existing.base_resume_filename or safe_name, llm=llm, existing=existing)
        parsed.base_resume_latex = tex_src
        return db.save_profile(parsed)

    if lower.endswith(".pdf"):
        db.save_master_resume_pdf(content, safe_name)

    raw_text = extract_text_from_resume(content, safe_name)
    if not raw_text:
        if lower.endswith(".pdf"):
            existing.base_resume_filename = safe_name
            return db.save_profile(existing)
        raise HTTPException(status_code=400, detail="Could not extract readable text from resume file.")

    llm = LLMClient(db.get_settings())
    parsed = await parse_resume_to_profile(raw_text, safe_name, llm=llm, existing=existing)
    return db.save_profile(parsed)


@app.get("/api/profile/master-pdf")
async def get_master_resume_pdf() -> Response:
    profile = db.get_profile()
    pdf_bytes = db.get_master_resume_pdf()
    fname = db.get_master_resume_pdf_name() or profile.base_resume_filename or "master_resume.pdf"
    if not pdf_bytes and profile.base_resume_filename:
        cand = RESUMES_DIR / Path(profile.base_resume_filename).name
        if cand.exists() and cand.suffix.lower() == ".pdf":
            pdf_bytes = cand.read_bytes()
    if not pdf_bytes:
        raise HTTPException(status_code=404, detail="No Master Resume PDF stored yet.")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{Path(fname).name}"'},
    )


@app.post("/api/profile/upload-latex", response_model=MasterProfile)
async def upload_master_latex(file: UploadFile = File(...)) -> MasterProfile:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename.")
    content = await file.read()
    tex_src = content.decode("utf-8", errors="ignore").strip()
    if not tex_src:
        raise HTTPException(status_code=400, detail="Uploaded LaTeX file is empty.")
    profile = db.get_profile()
    profile.base_resume_latex = tex_src
    if not profile.base_resume_raw_text.strip():
        profile.base_resume_raw_text = strip_latex_to_text(tex_src)
    return db.save_profile(profile)


@app.post("/api/profile/test-latex")
async def test_compile_latex(payload: dict[str, str] = Body(default_factory=dict)) -> dict[str, object]:
    tex_src = (payload.get("latex") or "").strip() or db.get_profile().base_resume_latex
    if not tex_src.strip():
        raise HTTPException(status_code=400, detail="No LaTeX code provided.")
    with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        out_pdf = Path(tmp) / "test_resume.pdf"
        ok, err, compiler = compile_latex_to_pdf(tex_src, out_pdf)
        pdf_b64 = base64.b64encode(out_pdf.read_bytes()).decode("ascii") if ok and out_pdf.exists() else ""
    return {
        "ok": ok,
        "compiler": compiler or "",
        "compiler_available": bool(find_latex_compiler()),
        "error": err,
        "pdf_base64": pdf_b64,
    }


# ---------------- Q&A Knowledge Base ----------------

@app.get("/api/qa", response_model=list[QAEntry])
async def list_qa() -> list[QAEntry]:
    return db.list_qa()


@app.post("/api/qa", response_model=QAEntry)
async def create_or_update_qa(req: QACreateRequest) -> QAEntry:
    if not req.question_pattern.strip() or not req.answer.strip():
        raise HTTPException(status_code=400, detail="Both question pattern and answer are required.")
    return db.upsert_qa(
        QAEntry(
            question_pattern=req.question_pattern.strip(),
            answer=req.answer.strip(),
            category=req.category,
        )
    )


@app.delete("/api/qa/{qa_id}")
async def delete_qa(qa_id: str) -> dict[str, bool]:
    deleted = db.delete_qa(qa_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Q&A entry not found.")
    return {"deleted": True}


# ---------------- Settings ----------------

@app.get("/api/settings", response_model=AppSettingsPublic)
async def get_settings() -> AppSettingsPublic:
    return _to_public_settings(db.get_settings())


@app.put("/api/settings", response_model=AppSettingsPublic)
async def update_settings(payload: AppSettingsUpdate, request: Request, response: Response) -> AppSettingsPublic:
    current = db.get_settings()
    # Preserve existing key if incoming api_key is empty (user edited other settings)
    # Use "__CLEAR__" sentinel if user explicitly removes key
    new_key = payload.api_key.strip()
    if new_key == "__CLEAR__":
        resolved_key = ""
    elif new_key:
        resolved_key = new_key
    else:
        resolved_key = current.api_key

    pin_enabled = current.pin_enabled if payload.pin_enabled is None else payload.pin_enabled
    require_pin_local = (
        current.require_pin_on_localhost
        if payload.require_pin_on_localhost is None
        else payload.require_pin_on_localhost
    )

    pin_hash = current.pin_hash
    clean_new_pin = payload.new_pin.strip()
    if payload.clear_pin:
        pin_hash = ""
        pin_enabled = False
        require_pin_local = False
    elif clean_new_pin:
        if len(clean_new_pin) < 4 or len(clean_new_pin) > 24:
            raise HTTPException(status_code=400, detail="PIN must be between 4 and 24 characters.")
        pin_hash = hash_pin(clean_new_pin)

    if pin_enabled and not pin_hash:
        raise HTTPException(status_code=400, detail="Set a PIN (4+ characters) before enabling device lock.")

    merged = AppSettings(
        provider=payload.provider,
        model=payload.model,
        api_key=resolved_key,
        headless=payload.headless,
        use_system_chrome=payload.use_system_chrome,
        slow_mo_ms=payload.slow_mo_ms,
        default_auto_submit=payload.default_auto_submit,
        default_tailor_resume=payload.default_tailor_resume,
        confidence_threshold=payload.confidence_threshold,
        pin_enabled=pin_enabled,
        pin_hash=pin_hash,
        require_pin_on_localhost=require_pin_local,
    )
    saved = db.save_settings(merged)

    # Refresh host browser session cookie if PIN was just set so host stays unlocked seamlessly
    if saved.pin_enabled and saved.pin_hash and clean_new_pin:
        token = create_session_token(saved.pin_hash, db=db)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=is_https_request(request),
            max_age=7 * 86400,
        )

    return _to_public_settings(saved)


@app.post("/api/settings/test-llm")
async def test_llm_connection() -> dict[str, object]:
    client = LLMClient(db.get_settings())
    return await client.test_connection()


# ---------------- Resume Studio Preview ----------------

@app.post("/api/resumes/preview-tailor")
async def preview_tailor_resume(req: TailorPreviewRequest) -> dict[str, object]:
    profile = db.get_profile()
    llm = LLMClient(db.get_settings())
    if profile.base_resume_latex.strip():
        tailored_tex, tailored = await tailor_latex_resume(
            base_tex=profile.base_resume_latex,
            profile=profile,
            job_title=req.job_title,
            company=req.company,
            job_description=req.job_description,
            llm=llm,
        )
        with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            out_pdf = Path(tmp) / "preview_tailored.pdf"
            ok, err, compiler = compile_latex_to_pdf(tailored_tex, out_pdf)
            pdf_b64 = base64.b64encode(out_pdf.read_bytes()).decode("ascii") if ok and out_pdf.exists() else ""
        html = render_resume_html(profile, tailored)
        return {
            "tailored": tailored.model_dump(),
            "html": html,
            "latex_mode": True,
            "tailored_latex": tailored_tex,
            "compiler_available": bool(compiler or find_latex_compiler()),
            "compile_ok": ok,
            "compile_error": err,
            "pdf_base64": pdf_b64,
        }

    tailored = await tailor_resume(
        profile=profile,
        job_title=req.job_title,
        company=req.company,
        job_description=req.job_description,
        llm=llm,
    )
    html = render_resume_html(profile, tailored)
    return {
        "tailored": tailored.model_dump(),
        "html": html,
        "latex_mode": False,
        "tailored_latex": "",
        "compiler_available": bool(find_latex_compiler()),
        "compile_ok": False,
        "compile_error": "",
        "pdf_base64": "",
    }


# ---------------- Jobs & Automation ----------------

@app.get("/api/jobs", response_model=list[JobRecord])
async def list_jobs() -> list[JobRecord]:
    return db.list_jobs()


@app.get("/api/jobs/{job_id}", response_model=JobRecord)
async def get_job(job_id: str) -> JobRecord:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job


@app.post("/api/jobs", response_model=list[JobRecord])
async def create_jobs(req: JobCreateRequest) -> list[JobRecord]:
    settings = db.get_settings()
    urls = [u.strip() for u in req.urls if u.strip()]
    if not urls:
        raise HTTPException(status_code=400, detail="Provide at least one valid job URL.")

    created: list[JobRecord] = []
    for url in urls:
        if not (url.startswith("http://") or url.startswith("https://")):
            url = f"https://{url}"
        job = JobRecord(
            url=url,
            auto_submit=settings.default_auto_submit if req.auto_submit is None else req.auto_submit,
            tailor_resume=settings.default_tailor_resume if req.tailor_resume is None else req.tailor_resume,
            logs=[JobLogEntry(level="info", message="Added to application queue.")],
        )
        db.save_job(job)
        created.append(job)
        if req.run_immediately:
            await manager.enqueue_job(job.id)
    return created


@app.post("/api/jobs/{job_id}/run", response_model=JobRecord)
async def rerun_job(job_id: str) -> JobRecord:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    job.status = JobStatus.QUEUED
    job.pause_reason = ""
    job.error_message = ""
    job.pending_questions = []
    job.filled_summary = {}
    job.pre_submit_screenshot_path = None
    job.submitted_url = ""
    job.tailored_resume_pdf_path = None
    job.tailored_resume_tex_path = None
    job.resume_source_mode = ""
    job.logs.append(JobLogEntry(level="info", message="Re-queued for automation run."))
    saved = db.save_job(job)
    await manager.enqueue_job(job.id, user_answers=dict(job.saved_answers or {}))
    return saved


@app.post("/api/jobs/{job_id}/resume", response_model=JobRecord)
async def resume_job(job_id: str, req: ResumeAnswersRequest) -> JobRecord:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")

    manager.save_resume_answers_to_qa_bank(job, req.answers, req.save_to_qa_bank)
    expanded_answers = dict(job.saved_answers or {})
    expanded_answers.update({k: str(v).strip() for k, v in req.answers.items() if str(v).strip()})
    pending_by_id = {pq.field_id: pq for pq in job.pending_questions}
    for fid, val in req.answers.items():
        pq = pending_by_id.get(fid)
        if pq and str(val).strip():
            expanded_answers[pq.label] = str(val).strip()

    auto_submit_override = req.auto_submit_after_resume
    if job.status == JobStatus.READY_TO_SUBMIT and auto_submit_override is None:
        auto_submit_override = True

    job.saved_answers = expanded_answers
    job.status = JobStatus.QUEUED
    job.pause_reason = ""
    job.error_message = ""
    job.logs.append(JobLogEntry(level="info", message="Resuming automation with user confirmation/answers..."))
    saved = db.save_job(job)
    await manager.enqueue_job(job.id, user_answers=expanded_answers, auto_submit_override=auto_submit_override)
    return saved


@app.post("/api/jobs/{job_id}/cancel", response_model=JobRecord)
async def cancel_job(job_id: str) -> JobRecord:
    job = await manager.cancel_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job


@app.delete("/api/jobs/{job_id}")
async def delete_job(job_id: str) -> dict[str, bool]:
    await manager.cancel_job(job_id)
    deleted = db.delete_job(job_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Job not found.")
    return {"deleted": True}


@app.get("/api/jobs/{job_id}/browser/status")
async def browser_status(job_id: str) -> dict[str, object]:
    return await manager.get_paused_browser_status(job_id)


@app.get("/api/jobs/{job_id}/browser/live.png")
async def browser_live_png(job_id: str) -> Response:
    png = await manager.capture_paused_screenshot(job_id)
    if png is None:
        raise HTTPException(status_code=404, detail="No active paused browser session for this job.")
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/api/jobs/{job_id}/browser/interact")
async def browser_interact(job_id: str, req: BrowserInteractRequest) -> dict[str, object]:
    try:
        return await manager.interact_paused_browser(
            job_id=job_id,
            action=req.action,
            x=req.x,
            y=req.y,
            text=req.text,
            key=req.key,
            delta_y=req.delta_y,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/jobs/{job_id}/browser/signin")
async def browser_signin(job_id: str, req: PortalSignInRequest) -> dict[str, object]:
    try:
        res = await manager.signin_paused_browser(
            job_id=job_id,
            email=req.email,
            password=req.password,
            create_account=req.create_account,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    resumed = False
    if res.get("signed_in") and req.auto_resume:
        job = db.get_job(job_id)
        if job:
            job.status = JobStatus.QUEUED
            job.pause_reason = ""
            job.error_message = ""
            job.logs.append(JobLogEntry(level="info", message="Sign-in succeeded; resuming application automatically..."))
            db.save_job(job)
            await manager.enqueue_job(job.id, user_answers=dict(job.saved_answers or {}))
            resumed = True

    res["resumed"] = resumed
    return res


def _load_tailored_for_job(job: JobRecord) -> Optional[TailoredResumeData]:
    if job.tailored_resume_json_path:
        json_path = Path(job.tailored_resume_json_path)
        if json_path.exists():
            return TailoredResumeData.model_validate_json(json_path.read_text(encoding="utf-8"))
    raw_db = db.get_tailored_artifact(job.id)
    if raw_db:
        return TailoredResumeData.model_validate_json(raw_db)
    return None


def _file_disposition_response(
    content: bytes,
    media_type: str,
    filename: str,
    download: bool = False,
) -> Response:
    disposition = "attachment" if download else "inline"
    safe_name = Path(filename).name
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'{disposition}; filename="{safe_name}"'},
    )


@app.get("/api/jobs/{job_id}/resume-pdf")
async def download_tailored_pdf(job_id: str, download: bool = False) -> Response:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    path = Path(job.tailored_resume_pdf_path) if job.tailored_resume_pdf_path else (TAILORED_DIR / f"{job.id}_resume.pdf")
    if path.exists():
        return _file_disposition_response(path.read_bytes(), "application/pdf", path.name, download=download)
    pdf_bytes = db.get_job_resume_pdf(job.id)
    if pdf_bytes:
        return _file_disposition_response(pdf_bytes, "application/pdf", path.name, download=download)
    tex_src = db.get_job_resume_tex(job.id)
    if tex_src:
        ok, _err, _compiler = compile_latex_to_pdf(tex_src, path)
        if ok and path.exists():
            return _file_disposition_response(path.read_bytes(), "application/pdf", path.name, download=download)
    if job.resume_source_mode == "master_pdf":
        master_bytes = db.get_master_resume_pdf()
        if master_bytes:
            return _file_disposition_response(master_bytes, "application/pdf", path.name, download=download)
    tailored = _load_tailored_for_job(job)
    if tailored is None:
        raise HTTPException(status_code=404, detail="Resume PDF not generated yet.")
    html = render_resume_html(db.get_profile(), tailored)
    await generate_resume_pdf(html, path, use_system_chrome=db.get_settings().use_system_chrome)
    return _file_disposition_response(path.read_bytes(), "application/pdf", path.name, download=download)


@app.get("/api/jobs/{job_id}/resume-tex")
async def download_job_latex(job_id: str, download: bool = False) -> Response:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    tex_src = ""
    if job.tailored_resume_tex_path and Path(job.tailored_resume_tex_path).exists():
        tex_src = Path(job.tailored_resume_tex_path).read_text(encoding="utf-8")
    if not tex_src:
        tex_src = db.get_job_resume_tex(job.id) or ""
    if not tex_src:
        raise HTTPException(status_code=404, detail="LaTeX source was not used for this job.")
    fname = f"{job.id}_resume.tex"
    return _file_disposition_response(
        tex_src.encode("utf-8"),
        "text/plain; charset=utf-8" if not download else "application/x-tex; charset=utf-8",
        fname,
        download=download,
    )


@app.get("/api/jobs/{job_id}/resume-docx")
async def download_tailored_docx(job_id: str) -> FileResponse:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    docx_path = (
        Path(job.tailored_resume_pdf_path).with_suffix(".docx")
        if job.tailored_resume_pdf_path
        else (TAILORED_DIR / f"{job.id}_resume.docx")
    )
    if not docx_path.exists():
        tailored = _load_tailored_for_job(job)
        if tailored is None:
            raise HTTPException(status_code=404, detail="Tailored resume DOCX not generated yet.")
        save_tailored_docx(db.get_profile(), tailored, docx_path)
    return FileResponse(
        docx_path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=docx_path.name,
    )


@app.get("/api/jobs/{job_id}/resume-html", response_class=HTMLResponse)
async def preview_job_resume_html(job_id: str) -> HTMLResponse:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    tailored = _load_tailored_for_job(job)
    if tailored is None:
        raise HTTPException(status_code=404, detail="Tailored resume not generated yet.")
    html = render_resume_html(db.get_profile(), tailored)
    return HTMLResponse(content=html)


@app.get("/api/screenshots/{filename}")
async def get_screenshot(filename: str) -> Response:
    safe_name = Path(filename).name
    target = (SCREENSHOTS_DIR / safe_name).resolve()
    if str(target).startswith(str(SCREENSHOTS_DIR.resolve())) and target.exists():
        return FileResponse(target, media_type="image/png")
    png_bytes = db.get_screenshot_bytes(safe_name)
    if png_bytes:
        return Response(content=png_bytes, media_type="image/png")
    raise HTTPException(status_code=404, detail="Screenshot not found.")


# Serve built frontend SPA when available
if FRONTEND_DIST_DIR.exists():
    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str) -> FileResponse:
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = (FRONTEND_DIST_DIR / full_path).resolve()
        if full_path and str(candidate).startswith(str(FRONTEND_DIST_DIR.resolve())) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST_DIR / "index.html")
