"""The fast-path decision engine with a mocked provider: routes, clamping, edits, Settings.

No live calls: litellm.acompletion is scripted and the generator registry comes from tests/generators_registry.json
(a dump of the real registry, so parameter schemas are the generators' own).
"""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import litellm
import pytest
from fastapi.testclient import TestClient

import fast_path
import generator_bridge
import settings
import understand
import understand_eval
from main import app

REGISTRY = json.loads((Path(__file__).with_name("generators_registry.json")).read_text(encoding="utf-8"))
ENTRIES = {e["id"]: e for e in REGISTRY["entries"]}
GOLDEN = understand_eval.load_golden()
HAIKU = {"model": "anthropic/claude-haiku-5-5", "api_key": "test-not-a-key"}
HOUSE = {"generator": "house", "params": ENTRIES["house"]["defaults"]}
CAR = {"generator": "grand-tourer", "params": {**ENTRIES["grand-tourer"]["defaults"]}}
ROUTES = {"generator", "edit", "needs_ai", "clarify"}


def reply(spec, **usage):
    use = {"prompt_tokens": 2400, "completion_tokens": 250, "cache_read_input_tokens": 2300, "cache_creation_input_tokens": 0, **usage}
    call = SimpleNamespace(function=SimpleNamespace(name="emit_spec", arguments=spec if isinstance(spec, str) else json.dumps(spec)))
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=[call], content=None))],
                           usage=SimpleNamespace(**use))


@pytest.fixture(autouse=True)
def registry(monkeypatch):
    generator_bridge.set_registry(REGISTRY)
    yield
    generator_bridge.set_registry(None)


@pytest.fixture
def provider(monkeypatch):
    """Scripted acompletion: .specs maps the request text to the spec the 'model' returns; .calls records every call."""
    class Script:
        def __init__(self):
            self.specs, self.calls = {}, []

        async def __call__(self, **kwargs):
            self.calls.append(kwargs)
            text = kwargs["messages"][1]["content"].rsplit("REQUEST: ", 1)[1].split("\n")[0]
            return reply(self.specs[text])
    script = Script()
    monkeypatch.setattr(litellm, "acompletion", script)

    monkeypatch.setattr(understand, "model_params", lambda: HAIKU)
    return script


def describe(text, current=None, previous=None):
    return asyncio.run(fast_path.describe(text, current=current, previous_text=previous))


def valid(decision):
    entry = ENTRIES[decision["generator"]]
    jsonschema.Draft202012Validator(entry["params"]).validate(decision["params"])


# ------------------------------------------------------------------ rules path: no model call, no cost

def test_home_presets_route_without_any_call(provider):
    car = describe("Build a small red car with four black wheels")
    assert car["route"] == "generator" and car["generator"] == "grand-tourer" and car["cost_eur"] == 0.0
    assert car["params"]["body"] == "red" and car["params"]["wheels"] == "black" and car["understanding_cost_eur"] == 0.0
    assert car["params"]["length"] == ENTRIES["grand-tourer"]["defaults"]["length"]          # "small" = the compact default
    valid(car)
    cottage = describe("A 6 x 8 cottage with a door, two windows and a sloped roof")
    assert cottage["generator"] == "building" and cottage["preset"] == "cottage"           # the grammar answers houses now
    assert cottage["params"]["width"] == 6 and cottage["params"]["depth"] == 8
    assert cottage["params"]["windows"] == 2 and cottage["params"]["door_side"] != "none"
    assert any("studs" in n for n in cottage["notes"])                      # the unit assumption is stated, not asked
    valid(cottage)
    assert describe("Build a spiral staircase around a tall stone tower")["route"] == "needs_ai"
    crane = describe("Design a harbour crane with a long boom and a cargo dock")
    assert crane["route"] == "needs_ai" and crane["reason"]
    assert provider.calls == []


def test_every_rules_golden_prompt_decides_for_free(provider):
    rules = [g for g in GOLDEN if g.get("rules")]
    assert len(rules) >= 8
    for g in rules:
        current = HOUSE if g["expected"]["intent"] == "edit" else None
        decision = describe(g["prompt"], current, previous="make the roof blue")
        assert decision["route"] in ROUTES and decision["understanding_cost_eur"] == 0.0, g["id"]
        if decision["route"] in ("generator", "edit"):
            valid(decision)
    assert provider.calls == []


def test_rules_recolour_is_an_edit_of_the_current_build(provider):
    decision = describe("make the roof blue", HOUSE)
    assert decision["route"] == "edit" and decision["generator"] == "house"
    assert decision["changes"] == [{"param": "roof_colour", "label": "roof colour", "from": "dark red", "to": "blue"}]
    assert decision["params"]["roof_colour"] == "blue" and decision["params"]["wall_colour"] == HOUSE["params"]["wall_colour"]
    assert provider.calls == []
    assert describe("paint the body green", CAR)["params"]["body"] == "green"


def test_undo_returns_the_history_action_and_no_param_change(provider):
    decision = describe("undo", HOUSE)
    assert decision["route"] == "edit" and decision["history"] == "undo" and decision["changes"] == []
    assert describe("undo")["route"] == "clarify"                            # nothing to undo without a build


# ------------------------------------------------------------------ the whole golden set through the mocked model

def test_every_golden_prompt_gets_a_valid_decision(provider):
    for g in GOLDEN:
        provider.specs[g["prompt"]] = g["expected"]
    seen = set()
    for g in GOLDEN:
        edit = g["expected"]["intent"] == "edit"
        decision = describe(g["prompt"], HOUSE if edit and g["expected"].get("subject", {}).get("family") != "car" else CAR if edit else None)
        assert decision["route"] in ROUTES, g["id"]
        assert decision["understanding_cost_eur"] is not None and decision["understanding_cost_eur"] >= 0
        seen.add(decision["route"])
        if decision["route"] in ("generator", "edit"):
            valid(decision)
        if decision["route"] == "needs_ai":
            assert decision["spec"] and decision["reason"]
        if decision["route"] == "clarify":
            assert decision["question"]
    assert seen == ROUTES


def test_real_world_requests_pick_the_right_generator(provider):
    cases = {"a truck": "tipper-truck", "build a green pickup": "pickup", "yellow delivery van please": "delivery-van",
             "a black touring motorbike": "touring-motorcycle", "a small blue harbour launch": "harbour-launch",
             "white courier jet with red accents": "courier-jet", "Build a small white and blue starship": "starfighter",
             "a house with a red roof and a chimney": "building",
             "a steam train": "toy-train", "a cargo ship": "cargo-ship",
             "a dining table": "dining-table", "a double bed": "bed", "a blue sofa": "sofa", "a bookcase": "bookshelf"}
    for g in GOLDEN:
        provider.specs[g["prompt"]] = g["expected"]
    for text, generator in cases.items():
        decision = describe(text)
        assert decision["route"] == "generator" and decision["generator"] == generator, (text, decision)
    house = describe("a house 12 studs wide and 10 deep, 8 courses tall")
    assert (house["params"]["width"], house["params"]["depth"], house["params"]["courses"]) == (12, 10, 8)
    assert describe("a house with a red roof and a chimney")["params"]["chimney"] == "right"
    for text in ("Build the Millennium Falcon", "a big grey space freighter", "a helicopter", "technic gearbox", "a space shuttle", "build a red car using only parts I own"):
        assert describe(text)["route"] == "needs_ai", text
    assert describe("hello")["route"] == "clarify" and describe("build something cool")["route"] == "clarify"


# ------------------------------------------------------------------ clamping and validation

def test_out_of_range_values_are_clamped_with_notes():
    house = ENTRIES["house"]
    params, notes = fast_path.clamp(house, {"width": 40, "depth": 9, "windows": -3, "roof_style": "pyramid", "wall_colour": "Light Bluish Gray",
                                            "roof_colour": "plaid", "bogus": 1})
    assert params["width"] == 24 and params["depth"] == 10 and params["windows"] == 0 and params["roof_style"] == "gable"
    assert params["wall_colour"] == "light bluish grey" and params["roof_colour"] == house["defaults"]["roof_colour"]
    assert len(notes) == 6 and any("width 40 adjusted to 24" in n for n in notes) and any("bogus" in n for n in notes)
    jsonschema.Draft202012Validator(house["params"]).validate(params)


def test_a_spec_with_extreme_numbers_still_yields_valid_params(provider):
    spec = {"intent": "new_model", "subject": {"family": "house", "kind": "cottage"},
            "size": {"studs": {"width": 99, "depth": 3, "height_courses": 40}}, "colours": {"roof": "Flat Silver", "body": "Dark Bluish Gray"},
            "features": [{"name": "windows", "count": 20}]}
    provider.specs["huge cottage"] = spec
    decision = describe("huge cottage")
    assert decision["route"] == "generator" and decision["params"]["width"] == 24 and decision["params"]["depth"] == 6
    assert decision["params"]["courses"] == 14 and decision["params"]["windows"] == 8 and decision["params"]["roof_colour"] == "silver"
    assert any("adjusted" in n for n in decision["notes"])
    valid(decision)


def test_scale_words_move_size_params_around_the_default():
    notes = []
    sizes = {s: fast_path._size_params(ENTRIES["grand-tourer"], {"size": {"scale": s}}, notes)["length"]
             for s in ("micro", "mini", "small", "medium", "large")}
    assert sizes["micro"] == 14 and sizes["small"] == 18 and sizes["micro"] < sizes["mini"] <= sizes["small"] < sizes["medium"] < sizes["large"] <= 32


# ------------------------------------------------------------------ edit route: param diffs

def test_edit_scale_param_from_the_model(provider):
    provider.specs["stretch it by four studs"] = {"intent": "edit", "subject": {"family": "car"},
                                                  "edits": [{"op": "scale_param", "target": "whole", "delta": "longer", "amount": 4, "unit": "studs"}]}
    decision = describe("stretch it by four studs", CAR)
    assert decision["route"] == "edit"
    assert decision["changes"] == [{"param": "length", "label": "length", "from": 18, "to": 22}]
    assert provider.calls and decision["understanding_cost_eur"] > 0
    provider.specs["much longer"] = {"intent": "edit", "subject": {"family": "car"},
                                     "edits": [{"op": "scale_param", "target": "whole", "delta": "longer", "amount": 100, "unit": "studs"}]}
    clamped = describe("much longer", CAR)
    assert clamped["params"]["length"] == 32 and any("adjusted to 32" in n for n in clamped["notes"])


def test_edit_features_colours_and_unmappable_changes(provider):
    provider.specs["add chimney and remove porch and stairs"] = {"intent": "edit", "subject": {"family": "house"}, "edits": [
        {"op": "add_feature", "target": "chimney"}, {"op": "remove_feature", "target": "porch"}, {"op": "add_feature", "target": "spiral staircase"}]}
    decision = describe("add chimney and remove porch and stairs", {"generator": "house", "params": {"porch": True}})
    assert decision["route"] == "edit"
    assert {c["param"]: (c["from"], c["to"]) for c in decision["changes"]} == {"chimney": ("none", "right"), "porch": (True, False)}
    assert any("staircase" in n for n in decision["notes"])                   # applied what maps, said what did not
    provider.specs["swap the cab for a flatbed"] = {"intent": "edit", "subject": {"family": "house"}, "edits": [{"op": "swap_part", "target": "cab", "value": "flatbed"}]}
    assert describe("swap the cab for a flatbed", HOUSE)["route"] == "needs_ai"
    provider.specs["two more windows"] = {"intent": "edit", "subject": {"family": "house"}, "edits": [{"op": "add_feature", "target": "window", "count": 2}]}
    assert describe("two more windows", HOUSE)["changes"][0]["to"] == HOUSE["params"]["windows"] + 2


def test_edit_replace_model_switches_generator_and_keeps_colours(provider):
    provider.specs["make it a truck instead"] = {"intent": "edit", "subject": {"family": "car"}, "edits": [{"op": "replace_model", "target": "whole", "value": "tipper truck"}]}
    current = {"generator": "grand-tourer", "params": {**CAR["params"], "body": "red"}}
    decision = describe("make it a truck instead", current)
    assert decision["route"] == "generator" and decision["generator"] == "tipper-truck" and decision["params"]["body"] == "red"


# ------------------------------------------------------------------ Settings: which model reads a quick change

@pytest.fixture
def client():
    (settings.CONFIG_DIR / "models.json").unlink(missing_ok=True)
    with TestClient(app) as c:
        yield c
    (settings.CONFIG_DIR / "models.json").unlink(missing_ok=True)


def test_the_model_for_quick_changes(client, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-key")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert understand.model_params() is None and client.get("/api/llm-models").json() == {"models": [], "current_id": None}

    def make(model, env):
        made = client.post("/api/llm-models", json={"model": model, "api_key": f"os.environ/{env}"})
        assert made.status_code == 200, made.text
        return made.json()["id"]
    gpt = make("openai/gpt-6-luna", "OPENAI_API_KEY")
    assert client.get("/api/llm-models").json()["current_id"] == gpt
    assert understand.model_params() == {"model": "openai/responses/gpt-6-luna", "api_key": "not-a-key"}
    haiku = make("anthropic/claude-haiku-5-5", "ANTHROPIC_API_KEY")
    assert client.get("/api/llm-models").json()["current_id"] == haiku              # the cheap one before the first one
    assert understand.model_params() is None                                       # its key is not set: rules only
    assert client.put("/api/llm-models/current", json={"id": gpt}).json() == {"current_id": gpt}
    assert client.get("/api/llm-models").json()["current_id"] == gpt
    assert client.put("/api/llm-models/current", json={"id": "nope"}).status_code == 400
    assert client.post("/api/llm-models", json={"model": "openai/gpt-6-luna", "api_key": "sk-typed-key"}).status_code == 400
    assert (settings.CONFIG_DIR / "models.json").stat().st_mode & 0o077 == 0        # 0600


def test_without_any_model_keywords_decide(monkeypatch):
    monkeypatch.setattr(understand, "model_params", lambda: None)
    body = describe("I want a yellow pickup")
    assert body["route"] == "generator" and body["generator"] == "pickup" and body["understood_by"] == "rules_fallback"
    assert body["understanding_cost_eur"] == 0.0 and body["confidence"] <= 0.5 and "keywords" in body["notes"][0]


def test_registry_dump_matches_the_toolkit_when_available():
    """The fixture is a dump of the real registry; with a toolkit interpreter, check that it is still current."""
    import settings
    if not Path(settings.TOOLKIT_PYTHON).exists():
        pytest.skip("no toolkit interpreter")
    generator_bridge.set_registry(None)
    fresh = asyncio.run(generator_bridge.ensure())
    if fresh is None:
        pytest.skip("toolkit cannot be imported here")
    generator_bridge._cache_path().unlink(missing_ok=True)
    generators = [e for e in fresh["entries"] if e.get("kind") != "template"]      # templates: data, tested below
    assert {e["id"]: e["params"] for e in generators} == {k: v["params"] for k, v in ENTRIES.items()}


def test_a_template_wins_only_a_kind_no_generator_owns():
    """Templates (docs/plans/active/build-templates) sit next to the generators as "template:<id>"; a generator wins a tie."""
    flatbed = {"id": "template:flatbed-truck", "kind": "template", "title": "Flatbed truck", "families": ["truck"],
               "kinds": ["flatbed truck", "flatbed"], "quality": "Derived from a model", "defaults": {"z_delta": 0},
               "params": {"type": "object", "properties": {
                   "colour_body": {"type": ["string", "integer"], "x-colour": True, "default": 14},
                   "z_delta": {"enum": [0, 2, 4], "default": 0}}}}
    cottage = dict(flatbed, id="template:willowbank-cottage", families=["house", "building"], kinds=["cottage"])
    generator_bridge.set_registry(dict(REGISTRY, entries=REGISTRY["entries"] + [flatbed, cottage]))
    try:
        entry, _ = fast_path.choose({"intent": "new_model", "subject": {"family": "truck", "kind": "flatbed truck"}})
        assert entry["id"] == "template:flatbed-truck"
        entry, _ = fast_path.choose({"intent": "new_model", "subject": {"family": "house", "kind": "cottage"}})
        assert entry["id"] in ("house", "building")      # a generator before a template (the grammar, which has presets, first)
        params, notes = fast_path.params_from_spec(flatbed, {"subject": {"family": "truck"}, "colours": {"body": "red"}})
        assert params["colour_body"] == "red" and params["z_delta"] == 0
    finally:
        generator_bridge.set_registry(REGISTRY)


# ------------------------------------------------------------------ wave 2: broader rules, steps, preview, asking

def test_rules_read_several_edits_in_order_without_a_call(provider):
    decision = describe("make the roof red and the door white, then add a chimney", HOUSE)
    assert decision["route"] == "edit" and decision["understanding_cost_eur"] == 0.0
    changed = {c["param"] for c in decision["changes"]}
    assert "chimney" in changed
    valid(decision)
    assert provider.calls == []


def test_rules_resize_and_feature_phrases(provider):
    longer = describe("make it 4 studs longer", CAR)
    assert longer["route"] == "edit" and longer["changes"] == [{"param": "length", "label": "length", "from": 18, "to": 22}]
    assert describe("two more windows", HOUSE)["changes"][0]["to"] == HOUSE["params"]["windows"] + 2
    assert describe("remove the porch", {"generator": "house", "params": {"porch": True}})["changes"][0]["to"] is False
    assert provider.calls == []


def test_rules_read_italian_spanish_and_french_keywords(provider):
    for text in ("rendi il tetto rosso", "haz el techo rojo", "peins le toit en rouge"):
        decision = describe(text, HOUSE)
        assert decision["route"] == "edit" and decision["changes"][0]["to"] == "red", text
    assert describe("più lungo", CAR)["changes"][0]["to"] > CAR["params"]["length"]
    assert provider.calls == []


def test_a_clause_the_rules_cannot_read_goes_to_the_model_whole(provider):
    provider.specs["make the roof red and fast"] = {"intent": "edit", "subject": {"family": "house"},
                                                    "edits": [{"op": "set_colour", "target": "roof", "value": "Red"}], "confidence": 0.9}
    describe("make the roof red and fast", HOUSE)
    assert len(provider.calls) == 1


def test_new_model_then_edit_runs_as_ordered_steps(provider):
    decision = describe("a red car and make it longer")
    assert decision["route"] == "generator" and decision["generator"] == "grand-tourer"
    assert decision["params"]["body"] == "red" and decision["params"]["length"] > ENTRIES["grand-tourer"]["defaults"]["length"]
    assert [s["route"] for s in decision["steps"]] == ["generator", "edit"]
    assert decision["steps"][1]["changes"][0]["param"] == "length"
    valid(decision)


def test_low_confidence_or_ambiguity_asks_with_chips_instead_of_applying(provider):
    ambiguity = {"field": "size", "question": "Studs or bricks?", "options": ["6x8 studs", "6x8 bricks"]}
    provider.specs["a 6 x 8 shed please"] = {"intent": "new_model", "subject": {"family": "house", "kind": "cottage"},
                                             "size": {"studs": {"width": 6, "depth": 8}, "unit_ambiguous": True}, "ambiguities": [ambiguity]}
    asked = describe("a 6 x 8 shed please")
    assert asked["route"] == "clarify" and asked["choices"] == ["6x8 studs", "6x8 bricks"] and "params" not in asked
    provider.specs["something nice"] = {"intent": "new_model", "subject": {"family": "car"}, "confidence": 0.3}
    assert describe("something nice")["route"] == "clarify"


# ---- the building grammar's own text addressing (#99) ----------------------------------------------------------------

BUILDING = {"generator": "building", "params": {"roof": {"colour": "dark red"}, "roof_colour": "blue", "storeys": {"count": 1}}}


def test_grammar_text_edits_the_building_without_a_model_call(provider):
    result = asyncio.run(fast_path.describe("three storeys with arched windows", current=BUILDING))
    assert result["route"] == "edit" and result["generator"] == "building" and result["understood_by"] == "grammar"
    assert result["params"]["storeys"]["count"] == 3 and result["params"]["openings"]["upper_windows"] == "arch"
    assert {"param": "storeys.count", "label": "storeys count", "from": 1, "to": 3} in result["changes"]
    assert result["cost_eur"] == 0.0 and not provider.calls


def test_grammar_text_drops_a_flat_value_it_would_be_overridden_by(provider):
    result = asyncio.run(fast_path.describe("a stone wall and a hip roof", current=BUILDING))
    assert result["route"] == "edit" and result["params"]["roof"]["style"] == "hip"
    flat = {"generator": "building", "params": {"roof_style": "flat"}}
    out = asyncio.run(fast_path.describe("hip roof", current=flat))
    assert "roof_style" not in out["params"] and out["params"]["roof"]["style"] == "hip"      # the flat one would have won


def test_grammar_text_that_is_only_partly_understood_goes_to_the_understanding_step(provider):
    provider.specs["three storeys and sing a song"] = {"intent": "other", "subject": {"family": "other"}}
    result = asyncio.run(fast_path.describe("three storeys and sing a song", current=BUILDING))
    assert result.get("understood_by") != "grammar" and result.get("params", {}).get("storeys", {}).get("count") != 3


def test_grammar_text_is_for_the_building_generator_only(provider):
    assert asyncio.run(fast_path.grammar_decision("three storeys", HOUSE)) is None
    assert asyncio.run(fast_path.grammar_decision("three storeys?", BUILDING)) is None
