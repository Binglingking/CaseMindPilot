from __future__ import annotations

from typing import Any, Optional, Sequence

from sqlalchemy import select, func, delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase

from backend.db.models_atp import get_model


class Repository:
    """Generic async CRUD repository for a single DB model."""

    def __init__(self, table_name: str, session: AsyncSession):
        self.model = get_model(table_name)
        self.session = session

    async def list(self, project_id: str | None = None, **filters: Any) -> Sequence[DeclarativeBase]:
        stmt = select(self.model)
        if project_id is not None:
            stmt = stmt.where(self.model.project_id == project_id)
        for field, value in filters.items():
            col = getattr(self.model, field, None)
            if col is not None:
                stmt = stmt.where(col == value)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def get(self, id: str, project_id: str | None = None) -> Optional[DeclarativeBase]:
        stmt = select(self.model).where(self.model.id == id)
        if project_id is not None and hasattr(self.model, "project_id"):
            stmt = stmt.where(self.model.project_id == project_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def find_by(self, **filters: Any) -> Optional[DeclarativeBase]:
        stmt = select(self.model)
        for field, value in filters.items():
            col = getattr(self.model, field, None)
            if col is not None:
                stmt = stmt.where(col == value)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(self, data: dict[str, Any]) -> DeclarativeBase:
        obj = self.model(**data)
        self.session.add(obj)
        await self.session.commit()
        await self.session.refresh(obj)
        return obj

    async def update(self, id: str, data: dict[str, Any]) -> Optional[DeclarativeBase]:
        obj = await self.get(id)
        if obj is None:
            return None
        for key, value in data.items():
            if hasattr(obj, key):
                setattr(obj, key, value)
        await self.session.commit()
        await self.session.refresh(obj)
        return obj

    async def delete(self, id: str) -> bool:
        obj = await self.get(id)
        if obj is None:
            return False
        await self.session.delete(obj)
        await self.session.commit()
        return True

    async def count(self, project_id: str | None = None, **filters: Any) -> int:
        stmt = select(func.count()).select_from(self.model)
        if project_id is not None:
            stmt = stmt.where(self.model.project_id == project_id)
        for field, value in filters.items():
            col = getattr(self.model, field, None)
            if col is not None:
                stmt = stmt.where(col == value)
        result = await self.session.execute(stmt)
        return result.scalar() or 0

    async def delete_where(self, project_id: str | None = None, **filters: Any) -> int:
        stmt = delete(self.model)
        if project_id is not None and hasattr(self.model, "project_id"):
            stmt = stmt.where(self.model.project_id == project_id)
        for field, value in filters.items():
            col = getattr(self.model, field, None)
            if col is not None:
                stmt = stmt.where(col == value)
        result = await self.session.execute(stmt)
        await self.session.commit()
        return result.rowcount
