"""Token-usage capture: the per-provider shapes litellm hands us, and the totals."""
from types import SimpleNamespace

import pytest

import model_catalog
import settings
import usage


def response(**usage):
    return SimpleNamespace(usage=SimpleNamespace(**usage))


def test_anthropic_cache_counters():
    """litellm surfaces Anthropic's cache fields directly on usage."""
    record = usage.usage_record(response(prompt_tokens=1200, completion_tokens=340,
                                        cache_read_input_tokens=18000, cache_creation_input_tokens=0))
    assert record == {"prompt": 1200, "completion": 340, "cache_read": 18000, "cache_write": 0}


def test_openai_style_cached_tokens_in_details():
    """OpenAI-style providers report the cache read under prompt_tokens_details."""
    record = usage.usage_record(response(prompt_tokens=900, completion_tokens=120,
                                         prompt_tokens_details=SimpleNamespace(cached_tokens=512)))
    assert record["cache_read"] == 512
    assert record["cache_write"] == 0


def test_openrouter_cache_writes_in_details():
    """OpenRouter reports writes as prompt_tokens_details.cache_write_tokens (litellm mirrors it as cache_creation_tokens)."""
    for field in ("cache_creation_tokens", "cache_write_tokens"):
        record = usage.usage_record(response(prompt_tokens=900, completion_tokens=120,
                                             prompt_tokens_details=SimpleNamespace(cached_tokens=40, **{field: 800})))
        assert record == {"prompt": 900, "completion": 120, "cache_read": 40, "cache_write": 800}


def test_provider_reporting_nothing():
    assert usage.usage_record(SimpleNamespace()) is None
    assert usage.usage_record(SimpleNamespace(usage=None)) is None
    # All-zero is not worth a record, and would otherwise count as a step.
    assert usage.usage_record(response(prompt_tokens=0, completion_tokens=0)) is None


def test_non_numeric_fields_are_ignored():
    """A provider sending None/strings must not crash the turn."""
    record = usage.usage_record(response(prompt_tokens=10, completion_tokens=None,
                                         cache_read_input_tokens="n/a"))
    assert record == {"prompt": 10, "completion": 0, "cache_read": 0, "cache_write": 0}


def test_totals_sum_only_real_records():
    messages = [
        {"role": "user", "content": "build a car"},
        {"role": "assistant", "_usage": {"prompt": 100, "completion": 10, "cache_read": 0, "cache_write": 18000}},
        {"role": "tool", "content": "ok"},
        {"role": "assistant", "_usage": {"prompt": 150, "completion": 20, "cache_read": 18000, "cache_write": 0}},
        {"role": "assistant", "_usage": "not a dict"},
        {"role": "assistant"},
    ]
    totals = usage.usage_totals(messages)
    assert {k: totals[k] for k in ("prompt", "completion", "cache_read", "cache_write", "steps")} == {
        "prompt": 250, "completion": 30, "cache_read": 18000, "cache_write": 18000, "steps": 2}
    assert totals["cost_usd"] == 0 and totals["unpriced_steps"] == 2


def test_totals_of_an_untouched_chat():
    totals = usage.usage_totals([])
    assert {k: totals[k] for k in ("prompt", "completion", "cache_read", "cache_write", "steps")} == {
        "prompt": 0, "completion": 0, "cache_read": 0, "cache_write": 0, "steps": 0}
    assert totals["cost_usd"] == 0 and totals["cost_eur"] == 0


# --- cost

OPUS = {"input": 4, "output": 20, "currency": "USD"}


def step(prompt, completion, read=0, write=0):
    return {"prompt": prompt, "completion": completion, "cache_read": read, "cache_write": write}


def test_anthropic_step_cost_weights_cache_reads_and_writes():
    # 1000 fresh + 8000 read (0.1x) + 1000 write (1.25x) input tokens, 500 output; prompt includes the cached ones
    used = step(10_000, 500, read=8000, write=1000)
    cost = usage.step_cost_usd(used, OPUS, "anthropic/claude-opus-5-5", "5m")
    assert cost == pytest.approx((1000 + 800 + 1250) * 4 / 1e6 + 500 * 20 / 1e6)
    one_hour = usage.step_cost_usd(used, OPUS, "anthropic/claude-opus-5-5", "1h")
    assert one_hour == pytest.approx((1000 + 800 + 2000) * 4 / 1e6 + 500 * 20 / 1e6)


def test_price_book_matches_the_pricing_page_and_reaches_the_profile():
    haiku = model_catalog.profile("anthropic/claude-haiku-5-5")["pricing"]
    assert (haiku["input"], haiku["output"], haiku["currency"]) == (0.1, 0.5, "USD")
    assert haiku["tiers"] == [{"over_prompt_tokens": 100_000, "input": 0.5, "output": 2.5}]
    assert model_catalog.profile("anthropic/claude-opus-5-5")["pricing"]["cache_read_x"] == 0.05
    assert model_catalog.profile("anthropic/claude-sonnet-5-5")["pricing"]["input"] == 2
    assert model_catalog.profile("anthropic/claude-opus-5-5")["pricing"]["note"]          # the catalogue's own fields survive


def test_opus_and_sonnet_55_cache_reads_cost_a_twentieth():
    pricing = model_catalog.profile("anthropic/claude-opus-5-5")["pricing"]
    cost = usage.step_cost_usd(step(1_000_000, 0, read=1_000_000), pricing, "anthropic/claude-opus-5-5")
    assert cost == pytest.approx(0.20)                                                  # $0.20 per MTok read, per the pricing page


def test_haiku_55_prompts_over_100k_tokens_cost_five_times_more():
    pricing = model_catalog.profile("anthropic/claude-haiku-5-5")["pricing"]
    short = usage.step_cost_usd(step(100_000, 1000), pricing, "anthropic/claude-haiku-5-5")
    long = usage.step_cost_usd(step(100_001, 1000), pricing, "anthropic/claude-haiku-5-5")
    assert short == pytest.approx(100_000 * 0.1 / 1e6 + 1000 * 0.5 / 1e6)
    assert long == pytest.approx(100_001 * 0.5 / 1e6 + 1000 * 2.5 / 1e6)
    read = usage.step_cost_usd(step(200_000, 0, read=200_000), pricing, "anthropic/claude-haiku-5-5")
    assert read == pytest.approx(200_000 * 0.1 * 0.5 / 1e6)                              # $0.05 per MTok read above 100k


def test_other_providers_pay_full_price_for_cached_tokens():
    used = step(10_000, 500, read=8000)
    cost = usage.step_cost_usd(used, OPUS, "openai/gpt-6-luna")
    assert cost == pytest.approx(10_000 * 4 / 1e6 + 500 * 20 / 1e6)          # no discount assumed: never understates


def test_unknown_or_foreign_prices_give_no_cost():
    used = step(100, 10)
    assert usage.step_cost_usd(used, None, "anthropic/x") is None
    assert usage.step_cost_usd(used, {"input": None, "output": 1, "currency": "USD"}, "anthropic/x") is None
    assert usage.step_cost_usd(used, {"input": 1, "output": 1, "currency": "EUR"}, "anthropic/x") is None


def test_totals_sum_the_stored_costs_and_convert_to_euros(monkeypatch):
    monkeypatch.setenv("LDRAW_NOVA_EUR_PER_USD", "0.5")
    messages = [{"role": "assistant", "_usage": {**step(10, 1), "cost_usd": 1.5}},
                {"role": "assistant", "_usage": {**step(10, 1), "cost_usd": 0.5}},
                {"role": "assistant", "_usage": step(10, 1)}]               # a step from before prices were stored
    totals = usage.usage_totals(messages)
    assert totals["cost_usd"] == 2.0 and totals["cost_eur"] == 1.0 and totals["eur_per_usd"] == 0.5
    assert totals["unpriced_steps"] == 1


def test_exchange_rate_falls_back_on_bad_values(monkeypatch):
    for bad in ("", "abc", "-1", "0"):
        monkeypatch.setenv("LDRAW_NOVA_EUR_PER_USD", bad)
        assert settings.eur_per_usd() == 0.92
