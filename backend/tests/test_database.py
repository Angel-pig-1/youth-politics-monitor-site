import pytest
from sqlalchemy.exc import OperationalError

from app.database import commit_with_retry


@pytest.mark.asyncio
async def test_commit_retries_database_lock(monkeypatch):
    attempts = 0
    rollbacks = 0

    class Session:
        async def commit(self):
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise OperationalError("database is locked", None, Exception("database is locked"))

        async def rollback(self):
            nonlocal rollbacks
            rollbacks += 1

    async def no_sleep(_delay):
        pass

    monkeypatch.setattr("app.database.asyncio.sleep", no_sleep)
    await commit_with_retry(Session())
    assert attempts == 3
    assert rollbacks == 0


@pytest.mark.asyncio
async def test_commit_does_not_retry_unrelated_operational_error():
    attempts = 0

    class Session:
        async def commit(self):
            nonlocal attempts
            attempts += 1
            raise OperationalError("constraint failed", None, Exception("constraint failed"))

        async def rollback(self):
            pass

    with pytest.raises(OperationalError):
        await commit_with_retry(Session())
    assert attempts == 1
