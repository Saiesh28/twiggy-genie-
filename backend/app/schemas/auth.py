from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.schemas.common import canonical_city

Diet = Literal["veg", "nonveg", "jain", "eggetarian"]


class ProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list, max_length=50)
    city: str = "Bengaluru"
    budget: int | None = Field(default=None, gt=0, le=100_000)
    delivery_address: dict[str, object] | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def validate_city(cls, value: str) -> str:
        return canonical_city(value)

    @field_validator("allergens")
    @classmethod
    def normalize_allergens(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(value.strip().lower() for value in values if value.strip()))

    @model_validator(mode="after")
    def coordinates_must_be_paired(self) -> "ProfileInput":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        return self


class EvalTokenRequest(BaseModel):
    """Evaluator contract is a direct profile object with only these four keys."""

    model_config = ConfigDict(extra="forbid")

    diet: Diet
    allergens: list[str] = Field(max_length=50)
    city: str
    budget: int | None = Field(default=None, gt=0, le=100_000)

    @field_validator("city")
    @classmethod
    def validate_city(cls, value: str) -> str:
        return canonical_city(value)

    @field_validator("allergens")
    @classmethod
    def normalize_allergens(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(value.strip().lower() for value in values if value.strip()))


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=10, max_length=128)
    profile: ProfileInput = Field(default_factory=ProfileInput)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.strip().lower()
        if value.count("@") != 1 or "." not in value.rsplit("@", 1)[-1]:
            raise ValueError("a valid email address is required")
        return value


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.strip().lower()
        if value.count("@") != 1 or "." not in value.rsplit("@", 1)[-1]:
            raise ValueError("a valid email address is required")
        return value


class TokenResponse(BaseModel):
    token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class ProfileResponse(ProfileInput):
    user_id: str
