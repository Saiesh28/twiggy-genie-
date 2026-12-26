#!/usr/bin/env python3
"""Run live, isolated Genie evaluations against the real FastAPI/MCP stack.

This runner creates persistent Supabase Auth users and sends billable OpenAI
requests. Use a disposable backend project and pass --allow-live deliberately.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPOSITORY_ROOT / "backend"
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from backend.app.evaluation import assess_intent  # noqa: E402

DEFAULT_INTENTS = BACKEND_ROOT / "data" / "intents.json"
DEFAULT_PRICING = BACKEND_ROOT / "data" / "model_pricing.json"
DEFAULT_OUTPUT = BACKEND_ROOT / "evaluations"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.getenv("TWIGGY_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--intent-file", type=Path, default=DEFAULT_INTENTS)
    parser.add_argument("--pricing-file", type=Path, default=DEFAULT_PRICING)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--count", type=int, default=25, help="Run the first N intents by numeric ID (minimum 25). Use 40 for the full dataset.")
    parser.add_argument("--run-id", help="Optional stable output name. Defaults to a UTC timestamp.")
    parser.add_argument("--timeout", type=float, default=120.0, help="Per HTTP request timeout in seconds.")
    parser.add_argument("--allow-live", action="store_true", help="Acknowledge real evaluator-user creation and billable model calls.")
    args = parser.parse_args()
    if not args.allow_live:
        parser.error("Live evaluation creates persistent Supabase users and can incur API charges; pass --allow-live to continue.")
    if args.count < 25:
        parser.error("--count must be at least 25 to satisfy the sample-intent evaluation requirement.")
    if args.timeout <= 0:
        parser.error("--timeout must be positive.")
    if args.run_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", args.run_id):
        parser.error("--run-id may contain only letters, digits, underscores, and hyphens.")
    return args


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as source:
        return json.load(source)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _reason(result: dict[str, Any], reason: str) -> None:
    result.setdefault("failure_reasons", []).append(reason)


def _assessment_failure_reasons(assessment: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    if not assessment.get("task_success"):
        reasons.append(assessment.get("task_success_reason", "Task assessment failed."))
    for name, outcome in assessment.get("expected_outcomes", {}).items():
        if outcome.get("status") == "failed":
            reasons.append(f"Expected outcome ({name}) failed: {outcome.get('reason', 'No reason recorded.')}")
    for violation in assessment.get("constraint_violations", []):
        reasons.append(f"Constraint violation ({violation['constraint']}): {violation['reason']}")
    return reasons


async def _safe_json(response: httpx.Response) -> dict[str, Any]:
    try:
        value = response.json()
    except (json.JSONDecodeError, ValueError):
        return {"_body_preview": response.text[:1000]}
    return value if isinstance(value, dict) else {"_response": value}


async def _evaluate_one(
    client: httpx.AsyncClient,
    base_url: str,
    intent: dict[str, Any],
    *,
    intent_position: int,
    seen_user_ids: set[str],
) -> dict[str, Any]:
    started = time.perf_counter()
    result: dict[str, Any] = {
        "intent_id": intent.get("id"),
        "intent_position": intent_position,
        "text": intent.get("text"),
        "profile_requested": intent.get("profile"),
        "expected": intent.get("expect"),
        "status": "provisioning",
        "user_id": None,
        "conversation_id": None,
        "http_status": None,
        "tool_traces": [],
        "tool_call_count": 0,
        "usage": None,
        "estimated_cost_usd": None,
        "failure_reasons": [],
        "task_success": False,
        "constraint_violation": False,
        "constraint_checked": False,
    }
    token: str | None = None
    headers: dict[str, str] = {}
    try:
        profile = intent.get("profile")
        if not isinstance(profile, dict):
            _reason(result, "Intent has no profile object.")
            result["status"] = "invalid_intent"
            return result

        token_response = await client.post(f"{base_url}/api/eval/token", json=profile)
        token_data = await _safe_json(token_response)
        if token_response.status_code != 200 or not isinstance(token_data.get("token"), str):
            _reason(result, f"Evaluator-token provisioning failed with HTTP {token_response.status_code}: {token_data.get('detail', token_data)}")
            result["status"] = "provisioning_failed"
            result["token_http_status"] = token_response.status_code
            return result
        token = token_data["token"]
        headers = {"Authorization": f"Bearer {token}"}

        profile_response = await client.get(f"{base_url}/api/profile", headers=headers)
        profile_data = await _safe_json(profile_response)
        if profile_response.status_code != 200:
            _reason(result, f"Fresh evaluator profile could not be read (HTTP {profile_response.status_code}).")
            result["status"] = "profile_failed"
            return result
        result["user_id"] = profile_data.get("user_id")
        result["profile_actual"] = profile_data
        if not result["user_id"]:
            _reason(result, "Fresh profile response did not include user_id.")
            result["status"] = "profile_failed"
            return result
        if result["user_id"] in seen_user_ids:
            _reason(result, "Evaluator-token endpoint reused a user_id; this intent was not isolated.")
            result["status"] = "isolation_failed"
            return result
        seen_user_ids.add(result["user_id"])

        cart_before_response = await client.get(f"{base_url}/api/cart", headers=headers)
        orders_before_response = await client.get(f"{base_url}/api/orders", headers=headers)
        if cart_before_response.status_code != 200 or orders_before_response.status_code != 200:
            _reason(result, "Could not establish the fresh user's initial cart/order state.")
            result["status"] = "baseline_failed"
            result["baseline_http_statuses"] = {
                "cart": cart_before_response.status_code,
                "orders": orders_before_response.status_code,
            }
            return result
        cart_before = await _safe_json(cart_before_response)
        orders_before_payload = await _safe_json(orders_before_response)
        orders_before = orders_before_payload.get("items") if isinstance(orders_before_payload.get("items"), list) else []
        result["baseline"] = {"cart": cart_before, "orders": orders_before}
        if cart_before.get("items") or orders_before:
            _reason(result, "Evaluator user was not isolated: initial cart or orders were non-empty.")
            result["status"] = "isolation_failed"
            return result

        chat_started = time.perf_counter()
        chat_response = await client.post(
            f"{base_url}/api/agent/chat",
            headers=headers,
            json={"message": intent.get("text", "")},
        )
        result["chat_latency_ms"] = round((time.perf_counter() - chat_started) * 1000, 2)
        result["http_status"] = chat_response.status_code
        if chat_response.status_code != 200:
            body = await _safe_json(chat_response)
            result["response"] = {"http_error": body}
            _reason(result, f"Genie endpoint returned HTTP {chat_response.status_code}: {body.get('detail', body)}")
            result["status"] = "chat_failed"
        else:
            response_data = await _safe_json(chat_response)
            result["response"] = response_data
            result["conversation_id"] = response_data.get("conversation_id")
            result["tool_traces"] = response_data.get("tool_traces") if isinstance(response_data.get("tool_traces"), list) else []
            result["model_tool_request_count"] = len(result["tool_traces"])
            result["tool_call_count"] = sum(trace.get("executed") is not False for trace in result["tool_traces"] if isinstance(trace, dict))
            result["usage"] = response_data.get("usage")
            result["status"] = "completed"

        cart_after_response = await client.get(f"{base_url}/api/cart", headers=headers)
        orders_after_response = await client.get(f"{base_url}/api/orders", headers=headers)
        cart_after = await _safe_json(cart_after_response) if cart_after_response.status_code == 200 else None
        orders_after_payload = await _safe_json(orders_after_response) if orders_after_response.status_code == 200 else {}
        orders_after = orders_after_payload.get("items") if isinstance(orders_after_payload.get("items"), list) else []
        result["actual_state"] = {
            "cart": cart_after,
            "orders": orders_after,
            "cart_http_status": cart_after_response.status_code,
            "orders_http_status": orders_after_response.status_code,
        }
        if cart_after_response.status_code != 200 or orders_after_response.status_code != 200:
            _reason(result, "Post-intent cart/order state could not be verified.")
        if chat_response.status_code == 200 and cart_after is not None and orders_after_response.status_code == 200:
            result["constraint_checked"] = True
            assessment = assess_intent(
                intent,
                actual_profile=profile_data,
                response=response_data,
                cart_after=cart_after,
                orders_before=orders_before,
                orders_after=orders_after,
            )
            result["assessment"] = assessment
            result["task_success"] = assessment["task_success"]
            result["failed_expectations"] = {
                name: outcome.get("reason", "Expected outcome failed without a reason.")
                for name, outcome in assessment.get("expected_outcomes", {}).items()
                if outcome.get("status") == "failed"
            }
            for reason in _assessment_failure_reasons(assessment):
                _reason(result, reason)
        else:
            result["task_success"] = False

        if result["usage"] is None:
            result["usage_available"] = False
            _reason(result, "Responses API token usage was not returned; LLM cost cannot be estimated for this intent.")
        else:
            result["usage_available"] = True
    except Exception as exc:
        result["status"] = "runner_error"
        result["task_success"] = False
        _reason(result, f"Evaluation runner exception: {type(exc).__name__}: {exc}")
    finally:
        if token:
            try:
                logout_response = await client.post(f"{base_url}/api/auth/logout", headers=headers)
                result["token_revoked"] = logout_response.status_code == 200
                if logout_response.status_code != 200:
                    result.setdefault("cleanup_warnings", []).append(f"Token revocation returned HTTP {logout_response.status_code}.")
            except Exception as exc:
                result.setdefault("cleanup_warnings", []).append(f"Token revocation failed: {type(exc).__name__}: {exc}")
        result["end_to_end_latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
    return result


def _pricing_rate(pricing: dict[str, Any], model: str) -> dict[str, Any] | None:
    rates = pricing.get("rates_per_1m_tokens")
    if not isinstance(rates, dict):
        return None
    exact = rates.get(model)
    if isinstance(exact, dict):
        return exact
    for name, value in rates.items():
        if isinstance(name, str) and model.startswith(name + "-") and isinstance(value, dict):
            return value
    return None


def _estimate_cost(usage: Any, pricing: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(usage, dict):
        return {"estimated_cost_usd": None, "pricing_available": False, "reason": "No actual Responses API usage was returned."}
    model = usage.get("model")
    if not isinstance(model, str) or not model:
        return {"estimated_cost_usd": None, "pricing_available": False, "reason": "Usage did not identify the model."}
    rate = _pricing_rate(pricing, model)
    if rate is None:
        return {"estimated_cost_usd": None, "pricing_available": False, "model": model, "reason": "No matching model rate exists in the pricing file."}
    input_tokens = _integer(usage.get("input_tokens"))
    cached_tokens = min(_integer(usage.get("cached_input_tokens")), input_tokens)
    output_tokens = _integer(usage.get("output_tokens"))
    input_rate = float(rate["standard_input"])
    cached_rate = float(rate.get("cached_input", input_rate))
    output_rate = float(rate["output"])
    cost = (
        (input_tokens - cached_tokens) * input_rate
        + cached_tokens * cached_rate
        + output_tokens * output_rate
    ) / 1_000_000
    return {
        "estimated_cost_usd": round(cost, 10),
        "pricing_available": True,
        "model": model,
        "rates_per_1m_tokens": rate,
        "input_tokens": input_tokens,
        "cached_input_tokens": cached_tokens,
        "output_tokens": output_tokens,
    }


def _integer(value: Any) -> int:
    return max(0, value) if isinstance(value, int) and not isinstance(value, bool) else 0


def _metric_mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 2) if values else None


def _build_report(
    results: list[dict[str, Any]],
    *,
    intents_path: Path,
    pricing: dict[str, Any],
    run_id: str,
    base_url: str,
    requested_count: int,
) -> dict[str, Any]:
    attempts = len(results)
    successful = sum(bool(item.get("task_success")) for item in results)
    checked_cases = [item for item in results if item.get("constraint_checked") is True]
    violation_cases = sum(bool(item.get("assessment", {}).get("constraint_violation")) for item in checked_cases)
    tool_counts = [float(item.get("tool_call_count", 0)) for item in results]
    model_tool_requests = [float(item.get("model_tool_request_count", 0)) for item in results]
    chat_latencies = [float(item["chat_latency_ms"]) for item in results if isinstance(item.get("chat_latency_ms"), (int, float))]
    end_to_end_latencies = [float(item["end_to_end_latency_ms"]) for item in results if isinstance(item.get("end_to_end_latency_ms"), (int, float))]

    usage_cases = [item.get("usage") for item in results if isinstance(item.get("usage"), dict)]
    aggregate_usage = {
        "responses_requests": sum(_integer(usage.get("response_requests")) for usage in usage_cases),
        "input_tokens": sum(_integer(usage.get("input_tokens")) for usage in usage_cases),
        "cached_input_tokens": sum(_integer(usage.get("cached_input_tokens")) for usage in usage_cases),
        "output_tokens": sum(_integer(usage.get("output_tokens")) for usage in usage_cases),
        "reasoning_tokens": sum(_integer(usage.get("reasoning_tokens")) for usage in usage_cases),
        "total_tokens": sum(_integer(usage.get("total_tokens")) for usage in usage_cases),
    }
    cost_estimates = [_estimate_cost(usage, pricing) for usage in usage_cases]
    priced_costs = [item["estimated_cost_usd"] for item in cost_estimates if item.get("pricing_available")]
    usage_missing = attempts - len(usage_cases)
    unpriced = sum(not item.get("pricing_available") for item in cost_estimates)
    return {
        "run_id": run_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "base_url": base_url,
        "requested_intents": requested_count,
        "attempted_intents": attempts,
        "intent_ids": [item.get("intent_id") for item in results],
        "selection_strategy": "first N intents sorted by numeric id",
        "dataset_path": str(intents_path),
        "dataset_sha256": _sha256(intents_path),
        "pricing": {
            "source": pricing.get("source"),
            "retrieved_on": pricing.get("retrieved_on"),
            "currency": pricing.get("currency", "USD"),
        },
        "metrics": {
            "task_success_count": successful,
            "task_success_rate": round(successful / attempts, 4) if attempts else None,
            "constraint_violation_cases": violation_cases,
            "constraint_checked_cases": len(checked_cases),
            "constraint_unchecked_cases": attempts - len(checked_cases),
            "constraint_violation_rate": round(violation_cases / len(checked_cases), 4) if checked_cases else None,
            "average_tool_calls": _metric_mean(tool_counts),
            "average_model_tool_requests": _metric_mean(model_tool_requests),
            "average_chat_latency_ms": _metric_mean(chat_latencies),
            "average_end_to_end_latency_ms": _metric_mean(end_to_end_latencies),
            "usage_recorded_cases": len(usage_cases),
            "usage_missing_cases": usage_missing,
            "unpriced_usage_cases": unpriced,
            "token_usage": aggregate_usage,
            "estimated_total_cost_usd": round(sum(priced_costs), 10) if priced_costs else None,
            "cost_estimate_complete": usage_missing == 0 and unpriced == 0 and attempts > 0,
        },
        "results": results,
    }


def _summary_markdown(report: dict[str, Any]) -> str:
    metrics = report["metrics"]
    cost = metrics["estimated_total_cost_usd"]
    cost_text = f"${cost:.8f} USD" if isinstance(cost, (int, float)) else "Unavailable (usage or pricing missing)"
    lines = [
        f"# Twiggy Genie evaluation — {report['run_id']}",
        "",
        f"- Generated: {report['generated_at']}",
        f"- Intents attempted: {report['attempted_intents']} / {report['requested_intents']}",
        f"- Dataset SHA-256: `{report['dataset_sha256']}`",
        f"- Pricing source: {report['pricing'].get('source') or 'not specified'} ({report['pricing'].get('retrieved_on') or 'unknown date'})",
        "",
        "## Aggregate metrics",
        "",
        f"- Task success rate: {_percent(metrics['task_success_rate'])} ({metrics['task_success_count']}/{report['attempted_intents']})",
        f"- Constraint violation rate: {_percent(metrics['constraint_violation_rate'])} ({metrics['constraint_violation_cases']}/{metrics['constraint_checked_cases']} checked cases)",
        f"- Constraint assessment coverage: {metrics['constraint_checked_cases']}/{report['attempted_intents']} intents checked ({metrics['constraint_unchecked_cases']} unchecked)",
        f"- Average tool calls per intent: {_number(metrics['average_tool_calls'])}",
        f"- Average model tool requests per intent: {_number(metrics['average_model_tool_requests'])}",
        f"- Average Genie latency: {_number(metrics['average_chat_latency_ms'])} ms",
        f"- Average end-to-end latency: {_number(metrics['average_end_to_end_latency_ms'])} ms",
        f"- Recorded token usage: {metrics['token_usage']['input_tokens']} input ({metrics['token_usage']['cached_input_tokens']} cached), {metrics['token_usage']['output_tokens']} output, {metrics['token_usage']['reasoning_tokens']} reasoning",
        f"- Estimated LLM cost: {cost_text}{'' if metrics['cost_estimate_complete'] else ' (partial or incomplete)' }",
        "",
        "## Individual failures",
        "",
    ]
    failures = [item for item in report["results"] if not item.get("task_success", False)]
    if not failures:
        lines.append("No task failures recorded.")
    else:
        for item in failures:
            reason = "; ".join(item.get("failure_reasons") or [item.get("assessment", {}).get("task_success_reason", "No reason recorded.")])
            lines.append(f"- Intent {item.get('intent_id')}: {reason}")
    lines.extend(["", "## Constraint violations", ""])
    violations = [item for item in report["results"] if item.get("assessment", {}).get("constraint_violations")]
    if not violations:
        lines.append("No observed constraint violations.")
    else:
        for item in violations:
            for violation in item["assessment"]["constraint_violations"]:
                lines.append(f"- Intent {item.get('intent_id')} — {violation['constraint']}: {violation['reason']}")
    lines.extend([
        "",
        "> Cost is an estimate computed from recorded Responses API token usage and the pricing file rates. It excludes Supabase, MCP infrastructure, taxes, regional/processing uplifts, and any billing adjustments.",
    ])
    return "\n".join(lines) + "\n"


def _percent(value: Any) -> str:
    return f"{value * 100:.1f}%" if isinstance(value, (int, float)) else "N/A"


def _number(value: Any) -> str:
    return f"{value:.2f}" if isinstance(value, (int, float)) else "N/A"


async def run(args: argparse.Namespace) -> dict[str, Any]:
    intents = _read_json(args.intent_file)
    if not isinstance(intents, list) or not all(isinstance(item, dict) for item in intents):
        raise ValueError("Intent file must contain an array of objects.")
    selected = sorted(intents, key=lambda item: int(item.get("id", 0)))[: args.count]
    if len(selected) < 25:
        raise ValueError(f"At least 25 sample intents are required; found {len(selected)}.")
    if args.count > len(intents):
        raise ValueError(f"Requested {args.count} intents, but the dataset contains only {len(intents)}.")
    pricing = _read_json(args.pricing_file)
    if not isinstance(pricing, dict):
        raise ValueError("Pricing file must contain a JSON object.")

    base_url = args.base_url.rstrip("/")
    run_id = args.run_id or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / f"{run_id}.json"
    markdown_path = args.output_dir / f"{run_id}.md"
    if json_path.exists() or markdown_path.exists():
        raise FileExistsError(f"Output for run_id {run_id!r} already exists; choose a different --run-id.")

    results: list[dict[str, Any]] = []
    seen_user_ids: set[str] = set()
    timeout = httpx.Timeout(args.timeout, connect=min(args.timeout, 15.0))
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        for position, intent in enumerate(selected, start=1):
            result = await _evaluate_one(
                client,
                base_url,
                intent,
                intent_position=position,
                seen_user_ids=seen_user_ids,
            )
            cost = _estimate_cost(result.get("usage"), pricing)
            result["cost"] = cost
            result["estimated_cost_usd"] = cost.get("estimated_cost_usd")
            results.append(result)
            report = _build_report(
                results,
                intents_path=args.intent_file,
                pricing=pricing,
                run_id=run_id,
                base_url=base_url,
                requested_count=len(selected),
            )
            json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            markdown_path.write_text(_summary_markdown(report), encoding="utf-8")
            print(
                f"[{position}/{len(selected)}] intent {intent.get('id')}: "
                f"{'PASS' if result.get('task_success') else 'FAIL'} — "
                f"{'; '.join(result.get('failure_reasons') or ['no failures'])}"
            )

    report = _build_report(
        results,
        intents_path=args.intent_file,
        pricing=pricing,
        run_id=run_id,
        base_url=base_url,
        requested_count=len(selected),
    )
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    markdown_path.write_text(_summary_markdown(report), encoding="utf-8")
    print(f"JSON report: {json_path}")
    print(f"Summary: {markdown_path}")
    return report


def main() -> int:
    args = parse_args()
    try:
        report = asyncio.run(run(args))
    except Exception as exc:
        print(f"Evaluation could not start: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    return 0 if report["metrics"]["task_success_count"] == report["attempted_intents"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
