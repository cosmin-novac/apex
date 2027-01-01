"""The window in which a rule is described, adjusted and then applied.

Runs the callbacks over HTTP, the way the browser calls them.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main
from components import rule_builder
from components.rule_builder import add_condition, empty_strategy, rules_for_engine

WRITTEN = ("current('rsi_14') < 30", "buy", "RSI(14) liegt unter 30")


def _press(button, values, prop="n_clicks"):
    """Trigger the callback of `button` that also reads the ids in `values`."""
    for spec in main.app._callback_list:
        ids = [i["id"] for i in spec["inputs"]]
        states = [s["id"] for s in spec["state"]]
        if button in ids and set(values) <= set(states):
            break
    else:
        raise AssertionError(f"no callback for {button}")
    values = {"lang-store": "de", **values}
    clean = spec["output"].strip(".").split("...")
    outputs = [dict(zip(("id", "property"), o.rsplit(".", 1))) for o in clean]
    body = {
        "output": spec["output"],
        "outputs": outputs if spec["output"].startswith("..") else outputs[0],
        "inputs": [dict(i, value=1 if i["id"] == button else None) for i in spec["inputs"]],
        "state": [dict(s, value=values.get(s["id"])) for s in spec["state"]],
        "changedPropIds": [f"{button}.{prop}"],
    }
    answer = main.server.test_client().post("/_dash-update-component", json=body)
    if answer.status_code == 204:
        return {}
    assert answer.status_code == 200, answer.get_data(as_text=True)
    return answer.get_json()["response"]


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(rule_builder, "generate_rule", lambda prompt, key: WRITTEN)


def _apply(side, text, expr, strategy):
    return _press("apply-modal-button", {
        "rule-draft-side": side, "rule-draft-text": text,
        "rule-draft-expr": expr, "strategy-store": strategy})


def test_a_described_rule_is_shown_and_not_applied_yet(model):
    answer = _press("generate-rule-button", {"input-generate-rule": "kaufen wenn RSI unter 30"})
    assert answer["rule-draft-expr"]["value"] == WRITTEN[0]
    assert answer["rule-draft-side"]["value"] == "buy"
    assert answer["rule-draft-text"]["value"] == WRITTEN[2]
    assert answer["rule-draft"]["style"] == {"display": "block"}
    assert answer["apply-modal-button"]["disabled"] is False
    assert "strategy-store" not in answer


def test_the_adjusted_rule_is_the_one_the_backtest_gets():
    before = add_condition(empty_strategy(), "buy", "x", "current('price') < 100")
    answer = _apply("sell", "RSI über 75", "current('rsi_14') > 75", before)
    assert answer["rule-modal"]["is_open"] is False
    strategy = answer["strategy-store"]["data"]
    assert strategy["sell"]["conds"] == [
        {"text": "RSI über 75", "expr": "current('rsi_14') > 75"}]
    assert rules_for_engine(strategy) == ("current('price') < 100", "current('rsi_14') > 75")


def test_a_rule_that_cannot_run_keeps_the_window_open():
    answer = _apply("buy", "x", "current('nonsense') > 1", empty_strategy())
    assert set(answer) == {"rule-draft-status"}
    assert "nonsense" in str(answer)


def test_a_failed_request_shows_the_error_and_keeps_the_draft(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(rule_builder, "generate_rule",
                        lambda prompt, key: ("timeout", "GPT Error", ""))
    answer = _press("generate-rule-button", {"input-generate-rule": "kaufen"})
    assert set(answer) == {"rule-error"}
    assert "timeout" in str(answer)
