from typing import Any

from pydantic import BaseModel, ConfigDict, Field

CITY_ALIASES = {
    "bangalore": "Bengaluru",
    "bombay": "Mumbai",
    "new delhi": "Delhi",
    "madras": "Chennai",
}
CITIES = {"Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"}


def canonical_city(value: str) -> str:
    cleaned = " ".join(value.strip().split())
    if not cleaned:
        raise ValueError("city cannot be empty")
    canonical = CITY_ALIASES.get(cleaned.casefold(), cleaned.title())
    if canonical not in CITIES:
        raise ValueError(f"city must be one of: {', '.join(sorted(CITIES))}")
    return canonical


class ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    detail: str
    code: str | None = None


class MessageResponse(BaseModel):
    message: str


class Pagination(BaseModel):
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


JsonObject = dict[str, Any]
