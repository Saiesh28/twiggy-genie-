import pytest
from pydantic import ValidationError
from unittest.mock import Mock
from fastapi import HTTPException

from api.eval import TOKEN_TTL_SECONDS, evaluator_token
from core.config import Settings
from schemas.auth import EvalTokenRequest, ProfileInput, SignupRequest
from schemas.commerce import CartItemInput
from services.eta_service import estimate_delivery_eta, haversine_km
from services.restaurant_service import is_diet_compatible, is_dish_compatible


def test_evaluator_profile_contract_requires_core_fields_and_normalizes_city() -> None:
    profile = EvalTokenRequest.model_validate({
        "diet": "veg",
        "allergens": [" Peanut ", "peanut", "dairy"],
        "city": "Bangalore",
        "budget": 500,
    })
    assert profile.city == "Bengaluru"
    assert profile.allergens == ["peanut", "dairy"]
    assert profile.budget == 500


def test_evaluator_contract_rejects_missing_or_extra_fields() -> None:
    with pytest.raises(ValidationError):
        EvalTokenRequest.model_validate({"diet": "veg", "allergens": []})
    with pytest.raises(ValidationError):
        EvalTokenRequest.model_validate({
            "diet": "veg", "allergens": [], "city": "Pune", "user_id": "forged"
        })


def test_profile_requires_coordinate_pair() -> None:
    with pytest.raises(ValidationError):
        ProfileInput.model_validate({"latitude": 12.9})


def test_supabase_project_url_strips_rest_endpoint_suffix() -> None:
    settings = Settings(
        supabase_url="https://project.supabase.co/rest/v1/",
        _env_file=None,
    )

    assert settings.supabase_url == "https://project.supabase.co"


def test_settings_accept_current_supabase_and_openai_environment_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.delenv("GENIE_OPENAI_MODEL", raising=False)
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "publishable-key")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "secret-key")
    monkeypatch.setenv("OPENAI_MODEL", "test-model")

    settings = Settings(_env_file=None)

    assert settings.supabase_key == "publishable-key"
    assert settings.supabase_service_role_key == "secret-key"
    assert settings.service_key == "secret-key"
    assert settings.genie_openai_model == "test-model"


def test_settings_preserve_legacy_environment_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SUPABASE_PUBLISHABLE_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.setenv("SUPABASE_KEY", "legacy-publishable-key")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "legacy-secret-key")
    monkeypatch.setenv("GENIE_OPENAI_MODEL", "legacy-model")

    settings = Settings(_env_file=None)

    assert settings.supabase_key == "legacy-publishable-key"
    assert settings.supabase_service_role_key == "legacy-secret-key"
    assert settings.genie_openai_model == "legacy-model"


def test_signup_rate_limit_returns_actionable_429(monkeypatch: pytest.MonkeyPatch) -> None:
    import services.auth_service as auth_service

    class RateLimitError(Exception):
        status = 429
        code = "over_email_send_rate_limit"

    class AuthClient:
        class auth:
            @staticmethod
            def sign_up(_: dict[str, str]) -> None:
                raise RateLimitError("provider response")

    monkeypatch.setattr(auth_service, "get_auth_client", lambda: AuthClient())

    with pytest.raises(HTTPException) as error:
        auth_service.sign_up("user@example.com", "a-long-enough-password")

    assert error.value.status_code == 429
    assert "Wait before trying again" in error.value.detail


def test_signup_duplicate_email_suggests_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    import services.auth_service as auth_service

    class ExistingUserError(Exception):
        status = 400
        code = None

    class AuthClient:
        class auth:
            @staticmethod
            def sign_up(_: dict[str, str]) -> None:
                raise ExistingUserError("User already registered")

    monkeypatch.setattr(auth_service, "get_auth_client", lambda: AuthClient())

    with pytest.raises(HTTPException) as error:
        auth_service.sign_up("user@example.com", "a-long-enough-password")

    assert error.value.status_code == 409
    assert "Try signing in" in error.value.detail


def test_signup_profile_write_failure_returns_handled_service_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.testclient import TestClient

    import api.auth as auth_api

    monkeypatch.setattr(
        auth_api,
        "sign_up",
        lambda *_: SimpleNamespace(user=SimpleNamespace(id="test-user-id")),
    )

    def fail_profile_write(*_: object) -> None:
        raise RuntimeError("profile permission denied")

    monkeypatch.setattr(auth_api, "_save_profile", fail_profile_write)
    request = SignupRequest(
        email="user@example.com",
        password="a-long-enough-password",
        profile=ProfileInput(),
    )

    app = FastAPI()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173"],
        allow_methods=["POST"],
        allow_headers=["Content-Type"],
    )
    app.include_router(auth_api.router)

    with TestClient(app) as client:
        response = client.post(
            "/api/auth/signup",
            json={
                "email": request.email,
                "password": request.password,
                "profile": request.profile.model_dump(),
            },
            headers={"Origin": "http://localhost:5173"},
        )

    assert response.status_code == 503
    assert "account may already exist" in response.json()["detail"]
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_profile_database_failure_is_not_mislabeled_as_invalid_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    import services.auth_service as auth_service

    class AuthClient:
        class auth:
            @staticmethod
            def get_user(_: str) -> object:
                return SimpleNamespace(
                    user=SimpleNamespace(id="7f35987b-2f16-480f-a592-c59c845e6d16")
                )

    monkeypatch.setattr(auth_service, "get_auth_client", lambda: AuthClient())

    def deny_database_access() -> None:
        raise RuntimeError("permission denied for table profiles")

    monkeypatch.setattr(auth_service, "get_supabase", deny_database_access)

    with pytest.raises(HTTPException) as error:
        auth_service.authenticate_bearer("valid-supabase-access-token")

    assert error.value.status_code == 503
    assert "authentication succeeded" in error.value.detail


def test_missing_profile_row_does_not_invalidate_supabase_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    import services.auth_service as auth_service

    class AuthClient:
        class auth:
            @staticmethod
            def get_user(_: str) -> object:
                return SimpleNamespace(
                    user=SimpleNamespace(id="7f35987b-2f16-480f-a592-c59c845e6d16")
                )

    class Query:
        def select(self, *_: object) -> "Query":
            return self

        def eq(self, *_: object) -> "Query":
            return self

        def maybe_single(self) -> "Query":
            return self

        def execute(self) -> None:
            return None

    class Database:
        def table(self, *_: object) -> Query:
            return Query()

    monkeypatch.setattr(auth_service, "get_auth_client", lambda: AuthClient())
    monkeypatch.setattr(auth_service, "get_supabase", lambda: Database())

    context = auth_service.authenticate_bearer("valid-supabase-access-token")

    assert str(context.user_id) == "7f35987b-2f16-480f-a592-c59c845e6d16"
    assert context.profile["diet"] == "veg"


def test_get_profile_creates_default_profile_when_no_row_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    import api.auth as auth_api

    class Query:
        def select(self, *_: object) -> "Query":
            return self

        def eq(self, *_: object) -> "Query":
            return self

        def maybe_single(self) -> "Query":
            return self

        def execute(self) -> None:
            return None

    class Database:
        def table(self, *_: object) -> Query:
            return Query()

    row = {
        "id": "7f35987b-2f16-480f-a592-c59c845e6d16",
        "diet_preference": "veg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": None,
        "delivery_address": {},
        "latitude": None,
        "longitude": None,
    }
    save_profile = Mock(return_value=row)
    monkeypatch.setattr(auth_api, "get_supabase", lambda: Database())
    monkeypatch.setattr(auth_api, "_save_profile", save_profile)

    response = auth_api.get_profile(SimpleNamespace(user_id=row["id"]))

    save_profile.assert_called_once()
    assert response["diet"] == "veg"
    assert response["user_id"] == row["id"]


def test_cart_quantity_and_swap_contract() -> None:
    with pytest.raises(ValidationError):
        CartItemInput(dish_id="D0001", quantity=100)
    with pytest.raises(ValidationError):
        CartItemInput(dish_id="D0001", mode="swap")
    assert CartItemInput(dish_id="D0001", quantity=2).quantity == 2


def test_haversine_and_eta_use_configurable_speed() -> None:
    assert haversine_km(12.0, 77.0, 12.0, 77.0) == 0
    assert haversine_km(0.0, 0.0, 0.0, 1.0) == pytest.approx(111.2, abs=0.2)
    eta, distance = estimate_delivery_eta(12, 12.0, 77.0, 12.0, 77.0, average_speed_kmh=30)
    assert (eta, distance) == (12, 0.0)


def test_diet_and_allergen_guards() -> None:
    vegetarian = {
        "diet_type": "veg", "diet_type_verified": True,
        "jain_friendly": True, "jain_friendly_verified": True,
        "allergens": ["gluten"], "allergen_info_verified": True,
    }
    egg_dish = {
        "diet_type": "eggetarian", "diet_type_verified": True,
        "jain_friendly": False, "jain_friendly_verified": True,
        "allergens": [], "allergen_info_verified": True,
    }
    assert is_diet_compatible(vegetarian, "veg")
    assert is_diet_compatible(vegetarian, "jain")
    assert not is_diet_compatible(egg_dish, "veg")
    assert is_dish_compatible(vegetarian, {"diet": "veg", "allergens": []})
    assert not is_dish_compatible(vegetarian, {"diet": "veg", "allergens": ["gluten"]})


def test_restaurant_search_applies_city_price_rating_and_eta_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    import services.restaurant_service as restaurant_service

    source = {
        "restaurants": [
            {
                "id": "restaurant-uuid",
                "external_id": "R001",
                "name": "Dosa House",
                "city": "Bengaluru",
                "cuisine": "South Indian",
                "latitude": 12.9716,
                "longitude": 77.5946,
                "rating": 4.6,
                "price_band": 2,
                "is_open": True,
            },
            {
                "id": "other-uuid",
                "external_id": "R002",
                "name": "Mumbai Dosa",
                "city": "Mumbai",
                "cuisine": "South Indian",
                "latitude": 19.076,
                "longitude": 72.8777,
                "rating": 4.9,
                "price_band": 2,
                "is_open": True,
            },
        ],
        "dishes": [
            {
                "id": "dish-uuid",
                "external_id": "D0001",
                "restaurant_id": "restaurant-uuid",
                "name": "Masala Dosa",
                "diet_type": "veg",
                "diet_type_verified": True,
                "jain_friendly": True,
                "jain_friendly_verified": True,
                "allergens": [],
                "allergen_info_verified": True,
                "price": 150,
                "prep_minutes": 10,
                "rating": 4.5,
                "spice_level": 2,
                "is_available": True,
            },
            {
                "id": "dish-uuid-2",
                "external_id": "D0002",
                "restaurant_id": "restaurant-uuid",
                "name": "Large Dosa",
                "diet_type": "veg",
                "diet_type_verified": True,
                "jain_friendly": True,
                "jain_friendly_verified": True,
                "allergens": [],
                "allergen_info_verified": True,
                "price": 300,
                "prep_minutes": 40,
                "rating": 4.5,
                "spice_level": 2,
                "is_available": True,
            },
        ],
    }

    class Query:
        def __init__(self, table: str) -> None:
            self.table_name = table
            self.filters: dict[str, object] = {}
            self.columns = "*"
            self.order_column = ""

        def select(self, columns: str) -> "Query":
            self.columns = columns
            return self

        def eq(self, column: str, value: object) -> "Query":
            self.filters[column] = value
            return self

        def order(self, column: str) -> "Query":
            self.order_column = column
            return self

        def execute(self) -> object:
            rows = source[self.table_name]
            filtered = [row for row in rows if all(row.get(key) == value for key, value in self.filters.items())]
            return type("Response", (), {"data": filtered})()

    class Database:
        def table(self, name: str) -> Query:
            return Query(name)

    monkeypatch.setattr(restaurant_service, "get_supabase", Database)
    results = restaurant_service.search_restaurants(
        {"diet": "veg", "allergens": [], "city": "Bengaluru"},
        cuisine="South",
        min_price=100,
        max_price=200,
        min_rating=4.0,
        max_eta_minutes=20,
    )
    assert [row["id"] for row in results] == ["R001"]
    assert [row["id"] for row in results[0]["matching_dishes"]] == ["D0001"]


def test_search_query_understands_sweets_and_cuisine_names() -> None:
    from services.restaurant_service import _matches_search_query

    assert _matches_search_query(
        "sweet", dish_name="Gulab Jamun", restaurant_name="Dosa House", cuisine="South Indian"
    )
    assert _matches_search_query(
        "Indian sweets", dish_name="Rasmalai", restaurant_name="Dosa House", cuisine="South Indian"
    )
    assert not _matches_search_query(
        "Indian sweets", dish_name="Masala Dosa", restaurant_name="Dosa House", cuisine="South Indian"
    )
    assert _matches_search_query(
        "South Indian", dish_name="Masala Dosa", restaurant_name="Dosa House", cuisine="South Indian"
    )


def test_evaluator_token_endpoint_returns_expected_bearer_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    import api.eval as eval_api

    monkeypatch.setattr(
        eval_api,
        "create_evaluator_user",
        Mock(return_value="00000000-0000-0000-0000-000000000001"),
    )
    monkeypatch.setattr(eval_api, "issue_app_token", Mock(return_value="signed.test.token"))
    response = evaluator_token(EvalTokenRequest(diet="jain", allergens=[], city="Pune"))
    assert response.token == "signed.test.token"
    assert response.token_type == "bearer"
    assert response.expires_in == TOKEN_TTL_SECONDS == 86400
