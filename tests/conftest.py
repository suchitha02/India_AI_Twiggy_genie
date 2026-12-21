import os
import tempfile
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
def midday(monkeypatch):
    """Freeze opening-hours checks at 1 pm IST so tests pass at any time of day."""
    real = rules.is_open
    noon = datetime(2026, 12, 21, 13, 0, tzinfo=rules.IST)
    monkeypatch.setattr(rules, "is_open", lambda r, now=None: real(r, now or noon))


@pytest.fixture
def make_user():
    def make(diet="nonveg", allergens=(), city="Bengaluru", budget=500):
        token = auth.create_user(dict(diet=diet, allergens=list(allergens), city=city, budget=budget))
        return auth.user_id_for(f"Bearer {token}")
    return make
