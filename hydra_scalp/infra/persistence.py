from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


async def build_engine(db_url: str) -> AsyncEngine:
    engine = create_async_engine(db_url, future=True)
    async with engine.begin() as conn:
        await conn.execute(text("SELECT 1"))
    return engine
