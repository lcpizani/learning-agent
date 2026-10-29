"""FastAPI routes, /healthz and static files.

Endpoints are plain `def` so FastAPI runs them in a worker thread; graphs and
model calls are synchronous. The service is created on the first API call, so
readiness never bootstraps, calls a model or reaches an external source.
"""

from __future__ import annotations

import re
import sys
import threading
import traceback
import datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from app.config import APP_ROOT, ConfigError, Mode, Settings, load_settings
from app.service import LearningService, ServiceError
from app.tools import youtube

STATIC_DIR = APP_ROOT / "static"
URL_KEY = re.compile(r"((?:key|token)=)[^&\s'\"]+", re.IGNORECASE)  # an API key in a URL, whoever's it is


class RevalidatedStaticFiles(StaticFiles):
    """Browsers must check for a newer file on every load (a 304 when unchanged). Without it a browser can keep an
    old app.js after an update, and the new page then runs the old script: a new tab falls back to the home page."""

    def file_response(self, *args: Any, **kwargs: Any):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


class NewProject(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ChatBody(BaseModel):
    project_id: str
    message: str = Field(min_length=1, max_length=4000)


class ProjectRef(BaseModel):
    project_id: str


class OpsBody(BaseModel):
    ops: list[dict[str, Any]] = Field(min_length=1)


class ReasonBody(BaseModel):
    reason: str = ""


class UpdatesBody(BaseModel):
    wants_updates: bool


class DoneBody(BaseModel):
    done: bool


class RenameBody(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class ExtendBody(BaseModel):
    weeks: int = Field(default=2, ge=1, le=26)


class DeriveBody(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ReadBody(BaseModel):
    project_id: str
    ids: list[str] | None = None


class ClockBody(BaseModel):
    date: datetime.date | None = None  # None goes back to the real today


def build_service(settings: Settings) -> LearningService:
    if settings.mode is Mode.HOSTED:
        from app.broker import BrokerClient
        from app.store.broker_store import BrokerStore

        broker = BrokerClient(settings)
        boot = broker.bootstrap()
        store = BrokerStore(broker.http, schema=boot.storage_schema, limit_bytes=boot.visitor_bytes)
        return LearningService(settings, store, broker=broker, echo_log=True)
    from app.store.sqlite_store import SqliteStore

    store = SqliteStore(settings.local_data_dir / "records.sqlite")
    broker = None
    if settings.mode is Mode.DEVELOPMENT:
        from app.broker import BrokerClient

        broker = BrokerClient(settings)
    return LearningService(settings, store, broker=broker, echo_log=True)


def create_app(settings: Settings, service: LearningService | None = None) -> FastAPI:
    app = FastAPI(title="Learning Agent", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.service = service
    lock = threading.Lock()

    def svc() -> LearningService:
        with lock:
            if app.state.service is None:
                app.state.service = build_service(settings)
            return app.state.service

    @app.middleware("http")
    async def visitor_youtube_key(request: Request, call_next):
        # The visitor's key lives in their browser and comes with each request; it is used for that request only.
        token = youtube.VISITOR_KEY.set(youtube.visitor_key(request.headers.get(youtube.KEY_HEADER)))
        try:
            return await call_next(request)
        except Exception as error:
            # Answered here, while the visitor's key is still known, so it can be redacted.
            return unexpected_error(request, error)
        finally:
            youtube.VISITOR_KEY.reset(token)

    @app.exception_handler(ServiceError)
    def service_error(_request: Request, error: ServiceError) -> JSONResponse:
        return JSONResponse({"error": str(error)}, status_code=error.status)

    @app.exception_handler(Exception)
    def unexpected_error(request: Request, error: Exception) -> JSONResponse:
        # Say what broke instead of a bare "Internal Server Error", with every credential removed.
        try:
            detail = redacted(f"{type(error).__name__}: {error}")[:500]  # redact first: a cut secret no longer matches
        except Exception:
            detail = type(error).__name__
        try:
            traceback.print_exception(error)
            if app.state.service is not None:
                app.state.service.trace.record("server_error", path=request.url.path, error=detail)
        except Exception:
            pass  # reporting must never replace the answer with a bare 500
        # The visitor sees only the kind of error; the details are in the trace and the server log.
        return JSONResponse({"error": f"The server hit an unexpected error ({type(error).__name__})."}, status_code=500)

    def redacted(text: str) -> str:
        for secret in (settings.token, settings.youtube_api_key, youtube.VISITOR_KEY.get()):
            if secret:
                text = text.replace(secret, "[redacted]")
        return URL_KEY.sub(r"\1[redacted]", text)

    @app.exception_handler(ValidationError)
    def validation_error(_request: Request, error: ValidationError) -> JSONResponse:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()[:5])
        return JSONResponse({"error": f"Invalid request: {problems}"}, status_code=400)

    @app.exception_handler(RequestValidationError)
    def request_error(_request: Request, error: RequestValidationError) -> JSONResponse:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'][1:])) or 'body'}: {e['msg']}" for e in error.errors()[:5])
        return JSONResponse({"error": f"Invalid request: {problems}"}, status_code=400)

    @app.get("/healthz", response_class=PlainTextResponse)
    def healthz() -> str:
        # Readiness never calls a model or an external source.
        return "ok"

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/state")
    def state(project_id: str | None = None) -> dict:
        return svc().state(project_id)

    @app.post("/api/projects")
    def create_project(body: NewProject) -> dict:
        return svc().create_project(body.message)

    @app.post("/api/projects/{project_id}/intake")
    def intake(project_id: str, body: dict[str, Any]) -> dict:
        return svc().submit_intake(project_id, body)

    @app.post("/api/chat")
    def chat(body: ChatBody) -> dict:
        return svc().chat(body.project_id, body.message)

    @app.post("/api/projects/{project_id}/plan/edit")
    def edit_plan(project_id: str, body: OpsBody) -> dict:
        return svc().edit_plan(project_id, body.ops)

    @app.get("/api/projects/{project_id}/calendar.ics")
    def calendar(project_id: str, request: Request) -> Response:
        # Only a link that still opens later: https, or this computer. Behind a proxy the address may be internal.
        base = str(request.base_url)
        public = base.startswith("https://") or request.url.hostname in ("localhost", "127.0.0.1")
        name, text = svc().calendar(project_id, app_url=base if public else "")
        return Response(text, media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    @app.get("/api/projects/{project_id}/history")
    def history(project_id: str) -> dict:
        return svc().history(project_id)

    @app.post("/api/projects/{project_id}/history/{number}/restore")
    def restore(project_id: str, number: int) -> dict:
        return svc().restore(project_id, number)

    @app.post("/api/proposals/{proposal_id}/accept")
    def accept(proposal_id: str) -> dict:
        return svc().accept(proposal_id)

    @app.post("/api/proposals/{proposal_id}/edit")
    def edit(proposal_id: str, body: OpsBody) -> dict:
        return svc().accept(proposal_id, body.ops)

    @app.post("/api/proposals/{proposal_id}/dismiss")
    def dismiss(proposal_id: str, body: ReasonBody) -> dict:
        return svc().dismiss(proposal_id, body.reason)

    @app.post("/api/projects/{project_id}/plan/reject")
    def reject(project_id: str, body: ReasonBody) -> dict:
        return svc().reject_first_plan(project_id, body.reason)

    @app.get("/api/settings")
    def get_settings() -> dict:
        return svc().get_settings()

    @app.put("/api/settings")
    def put_settings(body: dict[str, Any]) -> dict:
        return svc().put_settings(body)

    @app.post("/api/videos/check")
    def check_video_key() -> dict:
        """Check the visitor's key with one cheap YouTube request; it needs no service, so no model is called."""
        key = youtube.VISITOR_KEY.get()
        if not key:
            return {"ok": False, "error": "No valid key reached the server. Paste the whole key and try again."}
        if settings.scripted:
            return {"ok": True}
        from app.tools.http import source_client

        with source_client(settings) as http:
            problem = youtube.check_key(http, key)
        return {"ok": problem is None, "error": problem}

    @app.post("/api/projects/{project_id}/modules/{module_id}/done")
    def module_done(project_id: str, module_id: str, body: DoneBody) -> dict:
        return svc().set_module_done(project_id, module_id, body.done)

    @app.post("/api/projects/{project_id}/rename")
    def rename(project_id: str, body: RenameBody) -> dict:
        return svc().rename(project_id, body.title)

    @app.post("/api/chat/retry")
    def retry(body: ProjectRef) -> dict:
        return svc().retry(body.project_id)

    @app.post("/api/projects/{project_id}/confident")
    def confident(project_id: str) -> dict:
        return svc().confident(project_id)

    @app.post("/api/projects/{project_id}/updates")
    def updates(project_id: str, body: UpdatesBody) -> dict:
        return svc().updates(project_id, body.wants_updates)

    @app.post("/api/projects/{project_id}/archive")
    def archive(project_id: str) -> dict:
        return svc().archive(project_id)

    @app.post("/api/projects/{project_id}/restart")
    def restart(project_id: str) -> dict:
        return svc().restart(project_id)

    @app.post("/api/projects/{project_id}/extend")
    def extend(project_id: str, body: ExtendBody | None = None) -> dict:
        return svc().extend(project_id, body.weeks if body else 2)

    @app.post("/api/projects/{project_id}/derive")
    def derive(project_id: str, body: DeriveBody) -> dict:
        return svc().derive(project_id, body.message)

    @app.post("/api/projects/{project_id}/radar")
    def radar(project_id: str) -> dict:
        return svc().radar(project_id)

    @app.post("/api/chat/end")
    def end_chat(body: ProjectRef) -> dict:
        return svc().end_session(body.project_id)

    @app.get("/api/projects/{project_id}/journal")
    def journal(project_id: str) -> dict:
        return svc().journal(project_id)

    @app.post("/api/notifications/read")
    def read_notifications(body: ReadBody) -> dict:
        return svc().mark_read(body.project_id, body.ids)

    @app.post("/api/clock/next-day")
    def next_day() -> dict:
        return svc().next_day()

    @app.post("/api/clock/set")
    def set_date(body: ClockBody) -> dict:
        return svc().set_date(body.date)

    @app.get("/api/trace")
    def trace(since: int = 0, project_id: str | None = None) -> dict:
        service = svc()
        return {"events": service.trace.since(since, project_id), "last_seq": service.trace.last_seq}

    app.mount("/static", RevalidatedStaticFiles(directory=STATIC_DIR), name="static")
    return app


def main() -> None:
    import uvicorn

    try:
        settings = load_settings()
    except ConfigError as error:
        sys.exit(f"Learning Agent: {error}")
    print(f"Learning Agent in {settings.mode} mode on http://0.0.0.0:{settings.port}", flush=True)
    if settings.mode is not Mode.HOSTED:
        print(f"Model calls, tool calls and errors print below; full detail goes to {settings.local_data_dir / 'logs' / 'trace.jsonl'}", flush=True)
    uvicorn.run(create_app(settings), host="0.0.0.0", port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
