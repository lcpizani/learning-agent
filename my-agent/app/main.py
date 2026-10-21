"""FastAPI routes, /healthz and static files."""

from __future__ import annotations

import sys

from fastapi import FastAPI
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.config import APP_ROOT, ConfigError, Settings, load_settings

STATIC_DIR = APP_ROOT / "static"


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Learning Agent", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings

    @app.get("/healthz", response_class=PlainTextResponse)
    def healthz() -> str:
        # Readiness never calls a model or an external source.
        return "ok"

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def main() -> None:
    import uvicorn

    try:
        settings = load_settings()
    except ConfigError as error:
        sys.exit(f"Learning Agent: {error}")
    print(f"Learning Agent in {settings.mode} mode on http://0.0.0.0:{settings.port}", flush=True)
    uvicorn.run(create_app(settings), host="0.0.0.0", port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
