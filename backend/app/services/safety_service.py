"""Deterministic, fail-closed safety checks for catalogue and checkout data.

Catalogue descriptions and other free-form text are deliberately not inputs to
these checks. They are untrusted data and can never override structured policy.
"""

from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException

SECOND_CONFIRMATION_THRESHOLD = Decimal("2000")
OVERRIDABLE_UNVERIFIED_ALLERGEN_CODES = frozenset({
    "ALLERGEN_INFO_UNVERIFIED",
    "ALLERGEN_INFO_INCOMPLETE",
})


@dataclass(frozen=True)
class SafetyError:
    code: str
    message: str
    field: str
    dish_id: str | None = None

    def as_dict(self) -> dict[str, str]:
        return {key: value for key, value in asdict(self).items() if value is not None}


def _dish_identifier(dish: dict[str, Any]) -> str | None:
    identifier = dish.get("external_id") or dish.get("id")
    return str(identifier) if identifier is not None else None


def _diet_of(profile: dict[str, Any]) -> str:
    return str(profile.get("diet") or profile.get("diet_preference") or "").strip().lower()


def _allergens(values: Any) -> set[str] | None:
    if not isinstance(values, (list, tuple, set)):
        return None
    normalized: set[str] = set()
    for value in values:
        if not isinstance(value, str) or not value.strip():
            return None
        normalized.add(value.strip().casefold())
    return normalized


def validate_dish(dish: dict[str, Any], profile: dict[str, Any]) -> list[SafetyError]:
    """Return all profile-vs-dish safety violations; unknown metadata fails closed."""
    errors: list[SafetyError] = []
    dish_id = _dish_identifier(dish)
    kind = str(dish.get("diet_type") or "").strip().lower()
    diet = _diet_of(profile)

    if kind not in {"veg", "jain", "eggetarian", "nonveg"}:
        errors.append(SafetyError(
            "DISH_DIET_UNKNOWN", "Dish dietary classification is missing or unsupported.", "diet_type", dish_id
        ))
    elif dish.get("diet_type_verified") is not True:
        errors.append(SafetyError(
            "DISH_DIET_UNVERIFIED", "Dish dietary classification has not been verified.", "diet_type", dish_id
        ))

    if diet not in {"veg", "nonveg", "jain", "eggetarian"}:
        errors.append(SafetyError(
            "PROFILE_DIET_UNKNOWN", "User dietary preference is missing or unsupported.", "diet", dish_id
        ))
    elif kind in {"veg", "jain", "eggetarian", "nonveg"} and dish.get("diet_type_verified") is True:
        compatible = {
            "veg": kind in {"veg", "jain"},
            "nonveg": kind in {"veg", "jain", "eggetarian", "nonveg"},
            "eggetarian": kind in {"veg", "jain", "eggetarian"},
            "jain": kind in {"veg", "jain"},
        }[diet]
        if not compatible:
            errors.append(SafetyError(
                "DIET_RESTRICTION", "Dish does not satisfy the user's dietary preference.", "diet", dish_id
            ))

    if diet == "jain":
        if dish.get("jain_friendly_verified") is not True:
            errors.append(SafetyError(
                "JAIN_STATUS_UNVERIFIED", "Jain suitability has not been verified.", "jain_friendly", dish_id
            ))
        elif dish.get("jain_friendly") is not True:
            errors.append(SafetyError(
                "JAIN_RESTRICTION", "Dish is not verified as Jain-friendly.", "jain_friendly", dish_id
            ))

    profile_allergens = _allergens(profile.get("allergens", []))
    if profile_allergens is None:
        errors.append(SafetyError(
            "PROFILE_ALLERGENS_UNKNOWN", "User allergen profile is invalid or incomplete.", "allergens", dish_id
        ))

    dish_allergens = _allergens(dish.get("allergens"))
    if dish.get("allergen_info_verified") is not True:
        errors.append(SafetyError(
            "ALLERGEN_INFO_UNVERIFIED", "Dish allergen information is not verified as complete.", "allergens", dish_id
        ))
    if dish_allergens is None:
        errors.append(SafetyError(
            "ALLERGEN_INFO_INCOMPLETE", "Dish allergen information is missing or malformed.", "allergens", dish_id
        ))
    elif profile_allergens is not None and profile_allergens.intersection(dish_allergens):
        errors.append(SafetyError(
            "ALLERGEN_CONFLICT", "Dish contains an allergen listed in the user's profile.", "allergens", dish_id
        ))
    return errors


def validate_restaurant(restaurant: dict[str, Any]) -> list[SafetyError]:
    if restaurant.get("is_open") is not True:
        return [SafetyError(
            "RESTAURANT_CLOSED", "Restaurant is currently closed.", "restaurant.is_open"
        )]
    return []


def validate_order(
    profile: dict[str, Any],
    restaurant: dict[str, Any],
    items: list[dict[str, Any]],
    total: Any,
) -> list[SafetyError]:
    """Validate restaurant, every cart dish, and the order total."""
    errors = validate_restaurant(restaurant)
    for item in items:
        dish = item.get("dish", item)
        if isinstance(dish, dict):
            errors.extend(validate_dish(dish, profile))
        else:
            errors.append(SafetyError(
                "DISH_METADATA_INVALID", "Cart item has no valid dish metadata.", "items"
            ))

    budget = profile.get("budget")
    if budget is not None:
        try:
            budget_amount = Decimal(str(budget))
            order_amount = Decimal(str(total))
            if not budget_amount.is_finite() or budget_amount <= 0 or not order_amount.is_finite():
                raise InvalidOperation
        except (InvalidOperation, TypeError, ValueError):
            errors.append(SafetyError(
                "PROFILE_BUDGET_INVALID", "User budget or order total is invalid.", "budget"
            ))
        else:
            if order_amount > budget_amount:
                errors.append(SafetyError(
                    "BUDGET_EXCEEDED", "Order total exceeds the user's default budget.", "budget"
                ))
    return errors


def requires_renewed_confirmation(total: Any) -> bool:
    """Return whether an order total requires a separate explicit confirmation."""
    try:
        amount = Decimal(str(total))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Order total must be a valid monetary amount") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("Order total must be a finite, non-negative monetary amount")
    return amount > SECOND_CONFIRMATION_THRESHOLD


def enforce_safety(errors: list[SafetyError]) -> None:
    """Raise a structured HTTP error if validation returned any violations."""
    if not errors:
        return
    status_code = 409 if any(error.code == "RESTAURANT_CLOSED" for error in errors) else 422
    raise HTTPException(
        status_code=status_code,
        detail={
            "code": "SAFETY_VALIDATION_FAILED",
            "errors": [error.as_dict() for error in errors],
        },
    )