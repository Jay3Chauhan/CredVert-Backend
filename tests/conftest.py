"""
Pytest Fixtures and Test Setup.
Uses httpx.AsyncClient with ASGI transport for fast in-memory API testing.
"""

import os
import sys

# Set before the app is imported. The tests write rows, so they must never use the database
# in .env, which may be the live one. Set TEST_DATABASE_URL to run them on Postgres.
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", "sqlite+aiosqlite:///./test.db")
for _name in ("REDIS_ENABLED", "FIREBASE_ENABLED"):
    os.environ[_name] = "false"
for _name in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
    os.environ[_name] = ""

import json
from pathlib import Path

import pytest
from sqlalchemy import BigInteger, event, func, select
from sqlalchemy.ext.compiler import compiles
from httpx import ASGITransport, AsyncClient

# Add project root to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.main import app
from app.core.database import AsyncSessionLocal, engine
from app.models.bank import Bank
from app.models.base import Base
from app.models.card import CreditCard
from app.models.card_tab import CardTab
from app.models.category import SpendCategory


if engine.dialect.name == "sqlite":

    @event.listens_for(engine.sync_engine, "connect")
    def _enforce_foreign_keys(connection, _record) -> None:
        """Off by default in SQLite, so deleting a user would leave their rows behind."""
        connection.execute("PRAGMA foreign_keys=ON")


def pytest_collection_modifyitems(items):
    if engine.dialect.name == "sqlite":
        reason = "Compares timezone-aware times, which SQLite drops. Set TEST_DATABASE_URL."
        for item in items:
            if item.name == "test_sms_expense_tracking_full_lifecycle":
                item.add_marker(pytest.mark.skip(reason=reason))


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(*_args, **_kwargs) -> str:
    """SQLite numbers rows on its own only when the key is exactly INTEGER."""
    return "INTEGER"


@pytest.fixture(scope="session", autouse=True)
async def prepare_database():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSessionLocal() as db:
        if not await db.scalar(select(func.count(CreditCard.id))):
            sample = json.loads((Path(__file__).parent / "catalog_sample.json").read_text())
            for model, rows in (
                (SpendCategory, "categories"),
                (Bank, "banks"),
                (CreditCard, "cards"),
                (CardTab, "tabs"),
            ):
                db.add_all(model(**row) for row in sample[rows])
                await db.flush()
            await db.commit()
    yield


@pytest.fixture(scope="session")
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
