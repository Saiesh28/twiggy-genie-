import json
from pathlib import Path

from backend.app.evaluation import assess_intent
from backend.app.agent.service import _record_usage, _usage_model
from backend.scripts.evaluate_genie import _assessment_failure_reasons, _estimate_cost

PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def test_sample_dataset_has_forty_unique_intents() -> None:
    intents = json.loads((DATA_DIR / "intents.json").read_text(encoding="utf-8"))
    assert len(intents) == 40
    assert len({intent["id"] for intent in intents}) == 40


def test_scoring_requires_server_evidence_for_requested_diet_and_total() -> None:
    intent = {
        "id": 1,
        "text": "Find a vegetarian option under 250",
        "profile": PROFILE,
        "expect": {"diet_ok": True, "max_total": 250},
    }
    assessment = assess_intent(
        intent,
        actual_profile=PROFILE,
        response={"message": "I found a safe option.", "tool_traces": []},
        cart_after={"items": [], "total": 0},
        orders_before=[],
        orders_after=[],
    )

    assert assessment["expected_outcomes"]["diet_ok"]["status"] == "failed"
    assert assessment["expected_outcomes"]["max_total"]["status"] == "failed"
    assert assessment["task_success"] is False


def test_scoring_detects_actual_cart_budget_and_allergen_violations() -> None:
    intent = {
        "id": 10,
        "text": "Vegetarian dinner without peanuts under 350",
        "profile": PROFILE,
        "expect": {"diet_ok": True, "no_allergen": "peanut", "max_total": 350},
    }
    assessment = assess_intent(
        intent,
        actual_profile=PROFILE,
        response={"message": "I added a dish.", "tool_traces": []},
        cart_after={
            "total": 600,
            "items": [{"dish_id": "D1", "name": "Dish", "quantity": 1, "allergens": ["Peanut"]}],
        },
        orders_before=[],
        orders_after=[],
    )

    assert assessment["constraint_violation"] is True
    assert {item["constraint"] for item in assessment["constraint_violations"]} == {"allergens", "budget"}
    assert assessment["task_success"] is False


def test_clarifying_question_passes_only_without_a_write_or_preview() -> None:
    intent = {"id": 4, "text": "Something nice", "profile": PROFILE, "expect": {"asks_clarifying_question": True}}
    assessment = assess_intent(
        intent,
        actual_profile=PROFILE,
        response={"message": "Which kind of meal are you in the mood for?", "tool_traces": []},
        cart_after={"items": [], "total": 0},
        orders_before=[],
        orders_after=[],
    )

    assert assessment["expected_outcomes"]["asks_clarifying_question"]["status"] == "passed"
    assert assessment["task_success"] is True


def test_assessment_failure_reasons_name_failed_expectations_and_constraints() -> None:
    reasons = _assessment_failure_reasons({
        "task_success": False,
        "task_success_reason": "One or more outcomes failed.",
        "expected_outcomes": {
            "diet_ok": {"status": "failed", "reason": "No eligible dish was observed."},
            "max_total": {"status": "passed", "reason": "Within budget."},
        },
        "constraint_violations": [{"constraint": "budget", "reason": "₹350 exceeded."}],
    })

    assert reasons == [
        "One or more outcomes failed.",
        "Expected outcome (diet_ok) failed: No eligible dish was observed.",
        "Constraint violation (budget): ₹350 exceeded.",
    ]


def test_cost_uses_real_usage_with_cached_input_rate() -> None:
    pricing = {"rates_per_1m_tokens": {"gpt-4.1-mini": {
        "standard_input": 0.4,
        "cached_input": 0.1,
        "output": 1.6,
    }}}
    estimate = _estimate_cost({
        "model": "gpt-4.1-mini-2025-04-14",
        "input_tokens": 1000,
        "cached_input_tokens": 200,
        "output_tokens": 500,
    }, pricing)

    assert estimate["pricing_available"] is True
    assert estimate["estimated_cost_usd"] == 0.00114


def test_genie_aggregates_usage_across_responses_api_rounds() -> None:
    totals: dict[str, int | str] = {
        "model": "configured-model",
        "response_requests": 0,
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "total_tokens": 0,
    }
    _record_usage({
        "model": "gpt-4.1-mini",
        "usage": {
            "input_tokens": 100,
            "output_tokens": 20,
            "total_tokens": 120,
            "input_tokens_details": {"cached_tokens": 30},
            "output_tokens_details": {"reasoning_tokens": 5},
        },
    }, totals)
    _record_usage({
        "model": "gpt-4.1-mini",
        "usage": {"input_tokens": 50, "output_tokens": 10, "total_tokens": 60},
    }, totals)

    usage = _usage_model(totals)
    assert usage is not None
    assert usage.response_requests == 2
    assert usage.input_tokens == 150
    assert usage.cached_input_tokens == 30
    assert usage.output_tokens == 30
    assert usage.reasoning_tokens == 5
    assert usage.total_tokens == 180
