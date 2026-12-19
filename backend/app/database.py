import asyncio
import json
from collections.abc import AsyncGenerator

from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from .base import Base
from .config import settings


engine = create_async_engine(
    settings.database_url,
    echo=False,
    json_serializer=lambda value: json.dumps(value, ensure_ascii=False),
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine.sync_engine, "connect")
    def enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.fetchall()
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()


async def commit_with_retry(session: AsyncSession, attempts: int = 6) -> None:
    for attempt in range(attempts):
        try:
            await session.commit()
            return
        except OperationalError as error:
            await session.rollback()
            if "database is locked" not in str(error).lower() or attempt == attempts - 1:
                raise
            await asyncio.sleep(0.25 * (2 ** attempt))


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with SessionLocal() as session:
        yield session
