"""Milestone 0: mode detection, health check, manifest and packaging."""

import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import APP_ROOT, ConfigError, Mode, load_settings
from app.main import create_app

SLUG = json.loads((APP_ROOT / "workshop-app.json").read_text())["slug"]


def test_fixture_mode(fixture_settings):
    assert fixture_settings.mode is Mode.FIXTURE
    assert fixture_settings.scripted
    assert fixture_settings.max_model_requests_per_visit == 60


def test_development_mode():
    settings = load_settings(
        {"WORKSHOP_DEVELOPMENT_URL": "https://gw.example/api/development/", "WORKSHOP_DEVELOPMENT_TOKEN": "t"}
    )
    assert settings.mode is Mode.DEVELOPMENT
    assert settings.base_url == "https://gw.example/api/development"


def test_hosted_mode():
    settings = load_settings(
        {"WORKSHOP_BROKER_URL": "https://broker", "WORKSHOP_RUN_TOKEN": "t", "WORKSHOP_RUN_ID": "r"}
    )
    assert settings.mode is Mode.HOSTED


@pytest.mark.parametrize(
    "extra",
    [{"LEARNING_AGENT_MODE": "fixture"}, {"WORKSHOP_DEVELOPMENT_URL": "https://gw", "WORKSHOP_DEVELOPMENT_TOKEN": "t"}],
)
def test_local_modes_refused_when_hosted(extra):
    env = {"WORKSHOP_BROKER_URL": "https://broker", "WORKSHOP_RUN_TOKEN": "t", "WORKSHOP_RUN_ID": "r", **extra}
    with pytest.raises(ConfigError, match="refused"):
        load_settings(env)


def test_no_mode_is_an_error():
    with pytest.raises(ConfigError):
        load_settings({})


def test_healthz_makes_no_outbound_call(fixture_settings, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("readiness made an outbound request")

    monkeypatch.setattr(httpx.Client, "send", forbidden)
    monkeypatch.setattr(httpx.AsyncClient, "send", forbidden)
    client = TestClient(create_app(fixture_settings))
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.text == "ok"
    assert client.get("/").status_code == 200


def test_manifest_matches_build_plan():
    manifest = json.loads((APP_ROOT / "workshop-app.json").read_text())
    assert manifest["runtime"]["languages"] == ["python312"]
    assert manifest["runtime"]["start"] == ["python3.12", "-m", "app.main"]
    assert manifest["runtime"]["healthPath"] == "/healthz"
    assert manifest["network"] == {
        "classServices": [],
        "publicHttpsDomains": ["api.openalex.org", "openlibrary.org", "en.wikipedia.org", "www.googleapis.com"],
        "publicWeb": False,
    }
    assert manifest["storage"] == {"visitorMiB": 1, "schema": "chat.v1"}
    [youtube] = manifest["integrations"]
    assert youtube["name"] == "youtube" and youtube["destination"] == "www.googleapis.com"
    assert youtube["environmentVariable"] == "APP_SECRET_YOUTUBE_API_KEY"


def test_the_hosted_youtube_secret_wins_over_the_local_variable():
    hosted = {"WORKSHOP_BROKER_URL": "https://broker", "WORKSHOP_RUN_TOKEN": "t", "WORKSHOP_RUN_ID": "r"}
    assert load_settings({**hosted, "APP_SECRET_YOUTUBE_API_KEY": "secret"}).youtube_api_key == "secret"
    assert load_settings({**hosted, "APP_SECRET_YOUTUBE_API_KEY": "secret", "YOUTUBE_API_KEY": "local"}).youtube_api_key == "secret"
    assert load_settings({**hosted, "YOUTUBE_API_KEY": "local"}).youtube_api_key == "local"


def test_env_example_values_are_empty():
    lines = [l for l in (APP_ROOT / ".env.example").read_text().splitlines() if l.strip()]
    assert {l.split("=", 1)[0] for l in lines} == {
        "LEARNING_AGENT_MODE", "WORKSHOP_DEVELOPMENT_URL", "WORKSHOP_DEVELOPMENT_TOKEN",
        "OPENALEX_MAILTO", "YOUTUBE_API_KEY", "LOCAL_DATA_DIR", "MAX_MODEL_REQUESTS_PER_VISIT",
    }
    assert all(l.split("=", 1)[1] == "" for l in lines)


def _copy_app(tmp_path: Path) -> Path:
    copy = tmp_path / "app-copy"
    shutil.copytree(
        APP_ROOT, copy, ignore=shutil.ignore_patterns(".venv", ".local", "__pycache__", ".pytest_cache")
    )
    return copy


def _package(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(root / "scripts" / "package.py"), *args],
        cwd=root, text=True, capture_output=True, timeout=180,
    )


def test_package_excludes_env_and_local_data(tmp_path):
    root = _copy_app(tmp_path)
    (root / ".env").write_text("WORKSHOP_DEVELOPMENT_TOKEN=secret\n")
    (root / ".local" / "data").mkdir(parents=True)
    (root / ".local" / "data" / "learning.sqlite").write_text("private")
    output = tmp_path / "out" / "learning-agent.zip"
    result = _package(root, "build", "--slug", SLUG, "--output", str(output))
    assert result.returncode == 0, result.stderr
    names = zipfile.ZipFile(output).namelist()
    assert "workshop-app.json" in names and "uv.lock" in names and "app/main.py" in names
    assert "static/fonts/OFL.txt" in names
    assert not [n for n in names if n.startswith((".env", ".local", ".venv", "tests/", "fixtures/")) and n != ".env.example"]
    assert not [n for n in names if n.endswith((".sqlite", ".pyc"))]


def test_package_refuses_wrong_slug(tmp_path):
    root = _copy_app(tmp_path)
    result = _package(root, "build", "--slug", "someone-else", "--output", str(tmp_path / "x.zip"))
    assert result.returncode != 0
    assert "My app uses" in result.stderr


def test_package_refuses_undeclared_root_file(tmp_path):
    root = _copy_app(tmp_path)
    (root / "notes.txt").write_text("private")
    result = _package(root, "build", "--slug", SLUG, "--output", str(tmp_path / "x.zip"))
    assert result.returncode != 0
    assert "Undeclared root source: notes.txt" in result.stderr


def test_package_refuses_filled_credential(tmp_path):
    root = _copy_app(tmp_path)
    (root / ".env.example").write_text("WORKSHOP_DEVELOPMENT_TOKEN=abc123\n")
    result = _package(root, "build", "--slug", SLUG, "--output", str(tmp_path / "x.zip"))
    assert result.returncode != 0
    assert "credential field" in result.stderr


def test_the_visitor_youtube_key_reaches_the_request_and_no_further(monkeypatch):
    from app.tools import youtube

    settings = load_settings({"WORKSHOP_DEVELOPMENT_URL": "https://gw.invalid", "WORKSHOP_DEVELOPMENT_TOKEN": "t"})
    seen = []
    monkeypatch.setattr(youtube, "check_key", lambda _http, key: seen.append(key) or None)
    client = TestClient(create_app(settings))
    key = "AIzaSyA-abcdefghijklmnopqrstuvwxyz0123"
    assert client.post("/api/videos/check", headers={"X-YouTube-Key": key}).json() == {"ok": True, "error": None}
    assert seen == [key]
    assert youtube.VISITOR_KEY.get() == ""
    missing = client.post("/api/videos/check").json()
    assert missing["ok"] is False and "No valid key" in missing["error"]
