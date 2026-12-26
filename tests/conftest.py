"""Isolate all backend tests with a temporary SQLite database and RAG directory."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

_TEMP_DIR = Path(tempfile.mkdtemp(prefix="vital_carebot_tests_"))
_TEST_DB = _TEMP_DIR / "test.sqlite3"
_TEST_RAG_DIR = _TEMP_DIR / "rag_data"

os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB.as_posix()}"
os.environ["SECRET_KEY"] = "test-key-long-enough-for-testing-only-123456"
os.environ["RAG_DATA_DIR"] = str(_TEST_RAG_DIR)

_BACKEND_DIR = str(Path(__file__).resolve().parents[1] / "backend")
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    from app.security import rate_limiter
    rate_limiter.reset()
    yield
    rate_limiter.reset()


def pytest_sessionfinish(session, exitstatus):
    try:
        from app.main import engine
        engine.dispose()
    except Exception:
        pass
    shutil.rmtree(_TEMP_DIR, ignore_errors=True)
