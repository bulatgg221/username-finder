import pytest

from database.repository import Store


@pytest.fixture
async def db(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    await store.open()
    yield store
    await store.engine.dispose()
