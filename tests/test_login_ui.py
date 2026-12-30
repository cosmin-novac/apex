"""The two login windows: every text exists in German, and a tr_api message
reaches a German reader in German."""

import json
import re
from pathlib import Path

import pytest

from components.i18n import _TR_MESSAGES_DE, _TRANSLATIONS, t, tr_message

ROOT = Path(__file__).resolve().parents[1]


def _texts(component):
    """Every string a Dash component tree shows."""
    data = json.loads(json.dumps(component, default=lambda c: c.to_plotly_json()))
    found = []

    def walk(node):
        if isinstance(node, str):
            found.append(node)
        elif isinstance(node, list):
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            props = node.get("props", {})
            walk(props.get("children"))
            walk(props.get("placeholder"))

    walk(data)
    return found


def test_trade_republic_window_shows_no_english_in_german():
    from components.tr_connector import create_tr_connector_card

    german, english = (_texts(create_tr_connector_card(lang)) for lang in ("de", "en"))
    assert "Code anfordern" in german and "Request code" in english
    # What reads the same in both languages is an example value, never a text.
    assert set(german) & set(english) <= {"+49 151 23456789", "0000", ""}


@pytest.mark.parametrize("path", ["components/auth_modal.py", "components/tr_connector.py"])
def test_every_text_key_exists_in_both_languages(path):
    keys = re.findall(r'\bt\(\s*"([a-z]+\.[a-z0-9_]+)"', (ROOT / path).read_text())
    assert keys
    for key in keys:
        assert set(_TRANSLATIONS[key]) == {"en", "de"}, key


def test_error_messages_from_tr_api_have_a_german_version():
    from components.tr_api import friendly_tr_error

    for raw in ("405 method not allowed", "expecting value", "number_invalid",
                "too_many", "401 unauthorized", "client_version_outdated",
                "waf", "browsertype.launch", "bad_subscription_type", ""):
        message = friendly_tr_error(RuntimeError(raw))
        assert message in _TR_MESSAGES_DE, message
        assert tr_message(message, "de") != message
        assert tr_message(message, "en") == message


def test_progress_lines_are_translated_with_their_numbers():
    source = (ROOT / "components/tr_api.py").read_text()
    calls = re.findall(r'_write_progress\(\s*\d+, "([^"]+)", "([^"]+)"\)', source)
    assert len(calls) > 5
    for text in {part for call in calls for part in call}:
        assert text in _TR_MESSAGES_DE, text
    assert tr_message("3/39 positions", "de") == "3/39 Positionen"
    assert tr_message("3 of 39", "de") == "3 von 39"


def test_a_message_nobody_translated_is_still_shown():
    assert tr_message("something new", "de") == "something new"
    assert t("auth.err_mismatch", "de") != t("auth.err_mismatch", "en")
