"""Bring the database schema up to date before the API starts.

A database created by the old ``create_all``/``ALTER`` startup has no Alembic
version table. It is adopted as the baseline, with the detector tables dropped
so the next migration recreates them with the current columns.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from app.core.db import engine

BASELINE = "d3f853ab48e4"
HERE = Path(__file__).resolve().parent


def main() -> None:
    cfg = Config(str(HERE / "alembic.ini"))

    tables = inspect(engine).get_table_names()
    if "alembic_version" not in tables and tables:
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS detector_channel"))
            conn.execute(text("DROP TABLE IF EXISTS detector"))
        command.stamp(cfg, BASELINE)

    command.upgrade(cfg, "head")


if __name__ == "__main__":
    main()
