"""Load the organisers' dataset into the database (runs once)."""
import json
from pathlib import Path

from .db import Base, Dish, Restaurant, engine, session

DATA = Path(__file__).parent.parent / "data"


def seed():
    Base.metadata.create_all(engine)
    with session() as s:
        if s.query(Restaurant).first():
            return
        for row in json.loads((DATA / "restaurants.json").read_text(encoding="utf-8")):
            columns = Restaurant.__table__.columns.keys()
            s.add(Restaurant(**{k: row[k] for k in columns}))
        s.flush()
        for row in json.loads((DATA / "dishes.json").read_text(encoding="utf-8")):
            s.add(Dish(**row))


if __name__ == "__main__":
    seed()
    print("Database ready")
