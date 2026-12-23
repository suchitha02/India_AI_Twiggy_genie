"""Ready to deploy: one DATABASE_URL, seeding on first start, Genie finds its own /mcp from
PORT, /health checks the database, and the start command and versions are pinned."""
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app import genie, main

ROOT = Path(__file__).parent.parent


# ---------- /health checks the database ----------

def test_health_says_the_database_answers(base_url):
    response = httpx.get(f"{base_url}/health")
    assert response.status_code == 200 and response.json() == {"ok": True, "database": "ok"}


def test_health_is_503_when_the_database_is_down(base_url, monkeypatch):
    def broken():
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))
    monkeypatch.setattr(main, "session", broken)
    response = httpx.get(f"{base_url}/health")
    assert response.status_code == 503
    assert response.json() == {"ok": False, "database": "unreachable"}  # no error details leak


# ---------- Genie calls its own /mcp, never the public address ----------

@pytest.mark.parametrize("env,url", [
    ({}, "http://127.0.0.1:8000/mcp"),                                    # local default
    ({"PORT": "10000"}, "http://127.0.0.1:10000/mcp"),                    # on the host
    ({"PORT": "10000", "GENIE_MCP_URL": "http://127.0.0.1:9000"}, "http://127.0.0.1:9000/mcp"),
    ({"GENIE_MCP_URL": "http://127.0.0.1:9000/mcp"}, "http://127.0.0.1:9000/mcp"),  # /mcp once
    ({"GENIE_MCP_URL": "http://127.0.0.1:9000/"}, "http://127.0.0.1:9000/mcp"),
])
def test_genie_mcp_url(env, url):
    assert genie.mcp_url(env) == url


# ---------- a new, empty database is created and loaded on first start ----------

def test_first_start_creates_tables_and_loads_the_data_once(tmp_path):
    database = f"sqlite:///{(tmp_path / 'fresh.db').as_posix()}"
    script = ("from app.seed import seed\nfrom app.db import Dish, Restaurant, session\n"
              "seed(); seed()\n"  # the second start must not load it again
              "with session() as s: print(s.query(Restaurant).count(), s.query(Dish).count())")
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True,
                            env=os.environ | {"DATABASE_URL": database}, timeout=60)
    assert result.returncode == 0, result.stderr
    restaurants = json.loads((ROOT / "data" / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((ROOT / "data" / "dishes.json").read_text(encoding="utf-8"))
    assert result.stdout.split() == [str(len(restaurants)), str(len(dishes))]


@pytest.mark.parametrize("given", ["postgres://u:p@db.example:5432/twiggy",
                                   "postgresql://u:p@db.example:5432/twiggy"])
def test_a_postgres_url_uses_the_psycopg_driver(given):
    from app.db import database_url
    assert database_url(given) == "postgresql+psycopg://u:p@db.example:5432/twiggy"


# ---------- start command and versions ----------

def test_start_command_is_one_uvicorn_worker_on_port():
    assert (ROOT / "Procfile").read_text(encoding="utf-8").strip() == (
        "web: python -m uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1")


def test_python_and_every_requirement_are_pinned():
    assert (ROOT / ".python-version").read_text(encoding="utf-8").strip().count(".") == 2  # e.g. 3.14.7
    lines = [line.split("#")[0].strip() for line in (ROOT / "requirements.txt").read_text().splitlines()]
    assert [line for line in lines if line and "==" not in line] == []
