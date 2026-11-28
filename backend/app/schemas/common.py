from typing import Generic, TypeVar
from pydantic import BaseModel

T = TypeVar("T")


class ApiResponse(BaseModel, Generic[T]):
    """Standard API envelope matching the Next.js frontend contract."""

    data: T | None = None
    error: str | None = None


def ok(data: T) -> dict:
    return {"data": data, "error": None}


def err(message: str) -> dict:
    return {"data": None, "error": message}
