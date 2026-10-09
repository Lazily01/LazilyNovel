"""Monthly analysis estimates serialize per key and never reset damaged data.

Unit checks do not connect to a database. Integration cases use only a newly
created private schema through TEST_POSTGRES_URL; they never touch the live
month, author tables or the application's billing UsageLog.
"""
import asyncio
import json
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import dialect
from sqlalchemy.dialects.postgresql.dml import Insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.sql.dml import Update

import app.models  # noqa: F401 - register relationships for the integration ORM seeds
from shared.models.analyzer import AnalyzerAppSetting
from src.services import cost_service


_ZERO = {"usd": 0.0, "cny": 0.0, "input_tokens": 0, "output_tokens": 0}


class TransactionStore:
    """Model lock/commit visibility and check the actual emitted SQL contract."""

    def __init__(self, rows=None):
        self.rows = dict(rows or {})
        self.locks = {}
        self.sessions = []
        self.commits = 0
        self.rollbacks = 0
        self.fail_commit = False

    def session(self):
        session = TransactionSession(self)
        self.sessions.append(session)
        return session


class TransactionSession:
    def __init__(self, store):
        self.store = store
        self.key = None
        self.lock = None
        self.row = None
        self.in_transaction = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        assert self.lock is None

    def begin(self):
        return TransactionScope(self)

    async def execute(self, statement):
        compiled = statement.compile(dialect=dialect())
        sql = str(compiled)
        key = next(value for name, value in compiled.params.items() if name.startswith("key"))
        if isinstance(statement, Insert):
            assert self.in_transaction
            assert "ON CONFLICT (key) DO NOTHING" in sql
            self.key = key
            self.lock = self.store.locks.setdefault(key, asyncio.Lock())
            await self.lock.acquire()
            self.row = SimpleNamespace(key=key, value=self.store.rows.get(key, compiled.params["value"]), updated_at=None)
            return SimpleNamespace()
        if isinstance(statement, Update):
            assert self.in_transaction and self.lock is not None and self.key == key
            assert self.lock.locked()
            self.row.value = compiled.params["value"]
            return SimpleNamespace()
        if statement._for_update_arg is not None:
            assert "FOR UPDATE" in sql and self.in_transaction
            assert self.lock is not None and self.lock.locked() and self.key == key
            await asyncio.sleep(0)
            row = self.row
        else:
            row = SimpleNamespace(key=key, value=self.store.rows[key]) if key in self.store.rows else None
        return SimpleNamespace(scalar_one=lambda: row.value, one_or_none=lambda: row)


class TransactionScope:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        self.session.in_transaction = True

    async def __aexit__(self, error_type, error, traceback):
        session, store = self.session, self.session.store
        try:
            if error_type is None and not store.fail_commit:
                store.rows[session.key] = session.row.value
                store.commits += 1
            else:
                store.rollbacks += 1
                if error_type is None:
                    raise RuntimeError("commit failed")
        finally:
            session.in_transaction = False
            if session.lock is not None:
                session.lock.release()
                session.lock = None


@pytest.fixture
def monthly_store(monkeypatch):
    store = TransactionStore()
    monkeypatch.setattr(cost_service, "async_session", store.session)
    monkeypatch.setattr(cost_service, "_monthly_key", lambda: "cost_private_test")
    return store


@pytest.mark.asyncio
@pytest.mark.parametrize("existing", [False, True])
async def test_concurrent_estimates_do_not_overwrite_each_other(monthly_store, existing):
    base = {"usd": 10.0, "cny": 72.0, "input_tokens": 5, "output_tokens": 8, "note": "keep"}
    if existing:
        monthly_store.rows["cost_private_test"] = json.dumps(base)
    await asyncio.gather(cost_service.add_monthly_usage(1, 7.2, 100, 50),
                         cost_service.add_monthly_usage(2, 14.4, 200, 100))
    usage = await cost_service.get_monthly_usage()
    assert usage["usd"] == (13 if existing else 3)
    assert usage["cny"] == pytest.approx(93.6 if existing else 21.6)
    assert usage["input_tokens"] == (305 if existing else 300)
    assert usage["output_tokens"] == (158 if existing else 150)
    if existing:
        assert usage["note"] == "keep"
    assert monthly_store.commits == 2


@pytest.mark.asyncio
async def test_tiny_estimates_accumulate_without_per_request_rounding(monthly_store):
    await asyncio.gather(*(cost_service.add_monthly_usage(0.00001, 0.000072, 1, 2) for _ in range(20)))
    usage = await cost_service.get_monthly_usage()
    assert usage["usd"] == pytest.approx(0.0002)
    assert usage["cny"] == pytest.approx(0.00144)
    assert usage["input_tokens"] == 20 and usage["output_tokens"] == 40


@pytest.mark.asyncio
async def test_missing_month_is_zero_but_no_read_creates_a_row(monthly_store):
    assert await cost_service.get_monthly_usage() == _ZERO
    assert monthly_store.rows == {} and monthly_store.commits == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["not JSON", "", None, "[]", "{}",
    '{"usd":1,"cny":2,"input_tokens":3}',
    '{"usd":1,"usd":9,"cny":2,"input_tokens":3,"output_tokens":4}',
    '{"usd":NaN,"cny":2,"input_tokens":3,"output_tokens":4}',
    '{"usd":1e999,"cny":2,"input_tokens":3,"output_tokens":4}',
    '{"usd":1,"cny":-2,"input_tokens":3,"output_tokens":4}',
    '{"usd":1,"cny":2,"input_tokens":3.5,"output_tokens":4}',
    '{"usd":1,"cny":2,"input_tokens":-3,"output_tokens":4}',
    '{"usd":1,"cny":2,"input_tokens":true,"output_tokens":4}',
    '{"usd":1,"cny":2,"input_tokens":3,"output_tokens":4,"extra":Infinity}',
])
async def test_corrupt_estimate_is_preserved_and_never_reset(monthly_store, bad):
    monthly_store.rows["cost_private_test"] = bad
    with pytest.raises(ValueError, match="existing value was preserved"):
        await cost_service.add_monthly_usage(1, 7.2, 10, 5)
    assert monthly_store.rows["cost_private_test"] == bad
    assert monthly_store.commits == 0 and monthly_store.rollbacks == 1
    with pytest.raises(ValueError, match="existing value was preserved"):
        await cost_service.get_monthly_usage()


@pytest.mark.asyncio
@pytest.mark.parametrize("values", [
    (-1, 7.2, 1, 2), (float("nan"), 7.2, 1, 2), (float("inf"), 7.2, 1, 2),
    (1, float("-inf"), 1, 2), (True, 7.2, 1, 2), ("1", 7.2, 1, 2),
    (1, -7.2, 1, 2), (1, 7.2, -1, 2), (1, 7.2, 1, -2),
    (1, 7.2, 1.5, 2), (1, 7.2, 1, True), (1, 7.2, "1", 2),
    (10 ** 400, 7.2, 1, 2),
])
async def test_invalid_delta_is_rejected_before_database_access(monthly_store, values):
    with pytest.raises(ValueError):
        await cost_service.add_monthly_usage(*values)
    assert not monthly_store.sessions and not monthly_store.rows


@pytest.mark.asyncio
async def test_failed_commit_rolls_back_even_first_month_creation(monthly_store):
    monthly_store.fail_commit = True
    with pytest.raises(RuntimeError, match="commit failed"):
        await cost_service.add_monthly_usage(1, 7.2, 100, 50)
    assert monthly_store.rows == {}
    assert monthly_store.rollbacks == 1 and monthly_store.commits == 0


@pytest.mark.asyncio
async def test_sum_overflow_does_not_write_infinity_or_modify_previous_estimate(monthly_store):
    previous = json.dumps({"usd": 1e308, "cny": 1.0, "input_tokens": 3, "output_tokens": 4})
    monthly_store.rows["cost_private_test"] = previous
    with pytest.raises(ValueError, match="finite"):
        await cost_service.add_monthly_usage(1e308, 7.2, 10, 5)
    assert monthly_store.rows["cost_private_test"] == previous
    assert monthly_store.commits == 0


@pytest.mark.asyncio
async def test_month_key_is_captured_once_across_a_rollover(monthly_store, monkeypatch):
    keys = iter(["cost_before_rollover", "cost_after_rollover"])
    monthly_store.rows["cost_before_rollover"] = json.dumps(_ZERO)
    monthly_store.rows["cost_after_rollover"] = json.dumps({**_ZERO, "usd": 100})
    monkeypatch.setattr(cost_service, "_monthly_key", lambda: next(keys))
    result = await cost_service.add_monthly_usage(1, 7.2, 1, 2)
    assert result["usd"] == 1
    assert json.loads(monthly_store.rows["cost_before_rollover"])["usd"] == 1
    assert json.loads(monthly_store.rows["cost_after_rollover"])["usd"] == 100
    assert next(keys) == "cost_after_rollover"


@pytest.mark.asyncio
async def test_public_budget_default_and_write_behavior_remain_compatible(monkeypatch):
    async def read(key):
        assert key == "budget_monthly_cny"
        return "123.5"

    writes = []

    async def write(key, value):
        writes.append((key, value))

    monkeypatch.setattr(cost_service, "_get_setting", read)
    monkeypatch.setattr(cost_service, "_upsert_setting", write)
    assert await cost_service.get_monthly_budget() == 123.5
    await cost_service.set_monthly_budget(88.5)
    assert writes == [("budget_monthly_cny", "88.5")]


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", [None, "", "invalid"])
async def test_public_budget_default_is_unchanged(monkeypatch, raw):
    async def read(key):
        return raw

    monkeypatch.setattr(cost_service, "_get_setting", read)
    assert await cost_service.get_monthly_budget() == 50.0


@pytest.fixture
async def monthly_cost_pg(monkeypatch):
    url = os.environ.get("TEST_POSTGRES_URL", "")
    if not url:
        pytest.skip("TEST_POSTGRES_URL is required for private-schema PostgreSQL checks")
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]
    elif url.startswith("postgresql+psycopg2://"):
        url = "postgresql+asyncpg://" + url[len("postgresql+psycopg2://"):]
    schema = "test_monthly_cost_" + uuid4().hex
    admin_engine = create_async_engine(url, poolclass=NullPool)
    private_engine = None
    created = False
    try:
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            created = True
        private_engine = create_async_engine(url, poolclass=NullPool,
            connect_args={"server_settings": {"search_path": schema}})
        async with private_engine.begin() as connection:
            await connection.run_sync(AnalyzerAppSetting.__table__.create)
        factory = async_sessionmaker(private_engine, expire_on_commit=False)
        monkeypatch.setattr(cost_service, "async_session", factory)
        monkeypatch.setattr(cost_service, "_monthly_key", lambda: "cost_private_integration")
        yield factory
    finally:
        if private_engine is not None:
            await private_engine.dispose()
        if created:
            async with admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_concurrent_first_key_creation_is_atomic(monthly_cost_pg):
    await asyncio.gather(*(cost_service.add_monthly_usage(i, i * 7.2, i * 10, i * 5) for i in range(1, 21)))
    result = await cost_service.get_monthly_usage()
    assert result["usd"] == 210
    assert result["cny"] == pytest.approx(1512)
    assert result["input_tokens"] == 2100 and result["output_tokens"] == 1050


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_existing_key_serializes_concurrent_books(monthly_cost_pg):
    async with monthly_cost_pg() as session, session.begin():
        session.add(AnalyzerAppSetting(key="cost_private_integration",
            value=json.dumps({"usd": 10, "cny": 72, "input_tokens": 5, "output_tokens": 8})))
    await asyncio.gather(*(cost_service.add_monthly_usage(value, value * 7.2, 17, 11) for value in [1, 2] * 20))
    result = await cost_service.get_monthly_usage()
    assert result["usd"] == 70
    assert result["cny"] == pytest.approx(504)
    assert result["input_tokens"] == 685 and result["output_tokens"] == 448


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_corruption_is_preserved_under_competing_updates(monthly_cost_pg):
    original = '{"usd":123,"cny":456,"input_tokens":-1,"output_tokens":4}'
    async with monthly_cost_pg() as session, session.begin():
        session.add(AnalyzerAppSetting(key="cost_private_integration", value=original))
    errors = await asyncio.gather(cost_service.add_monthly_usage(1, 7.2, 17, 11),
                                 cost_service.add_monthly_usage(2, 14.4, 29, 19), return_exceptions=True)
    assert all(isinstance(error, ValueError) for error in errors)
    async with monthly_cost_pg() as session:
        result = await session.execute(select(AnalyzerAppSetting.value).where(AnalyzerAppSetting.key == "cost_private_integration"))
        assert result.scalar_one() == original
