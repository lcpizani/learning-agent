import pytest

from app.config import load_settings


@pytest.fixture
def fixture_settings(tmp_path):
    return load_settings({"LEARNING_AGENT_MODE": "fixture", "LOCAL_DATA_DIR": str(tmp_path)})
