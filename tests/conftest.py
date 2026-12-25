import os
import socket
import tempfile
import threading
import time
from datetime import datetime

# Use a throwaway database unless TEST_DATABASE_URL points at Postgres.
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/test.db")

import pytest

from app import auth, rules
from app.db import Base, engine
from app.seed import seed

Base.metadata.drop_all(engine)
seed()


@pytest.fixture(autouse=True)
def no_backup_flags_from_env(monkeypatch):
    """The app loads .env, so a developer's GROQ_API_KEY or GEMINI_FORCE_FAIL would leak into
    the tests (and could even call the real Groq). Every test starts without them; the
    fallback tests set them themselves."""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_FORCE_FAIL", raising=False)


@pytest.fixture(autouse=True)
def midday(monkeypatch):
    """Freeze opening-hours checks at 1 pm IST so tests pass at any time of day."""
    real = rules.is_open
    noon = datetime(2026, 12, 21, 13, 0, tzinfo=rules.IST)
    monkeypatch.setattr(rules, "is_open", lambda r, now=None: real(r, now or noon))
    monkeypatch.setattr(rules, "now_ist", lambda: noon)  # city_closed passes "now" to is_open itself


@pytest.fixture(autouse=True)
def no_real_weather(monkeypatch):
    """Tests never call Open-Meteo: the weather is unknown unless a test fakes it."""
    from app import weather

    async def unavailable(city):
        raise OSError("no network in tests")
    monkeypatch.setattr(weather, "_fetch", unavailable)
    weather._cache.clear()


@pytest.fixture(scope="session")
def base_url():
    """The real app on a free port in a background thread, for tests that use HTTP."""
    import uvicorn

    from app.main import app
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join()


@pytest.fixture
def make_user():
    def make(diet="nonveg", allergens=(), city="Bengaluru", budget=500):
        token = auth.create_user(dict(diet=diet, allergens=list(allergens), city=city, budget=budget))
        return auth.user_id_for(f"Bearer {token}")
    return make
