"""Every interface language: complete texts, its own number format, the menu."""

import re
from datetime import date

import pytest

from components.i18n import (_LOCALES, _TR_MESSAGES_DE, _TRANSLATIONS, LANGUAGES,
                             get_lang, get_lang_from_search, t, tr_message)
from core import utils as cu
from pages.buy_vs_rent import compute_view

NB, NNB = "\u00a0", "\u202f"
ADDED = [lang for lang in LANGUAGES if lang not in ("en", "de")]
# The page with the visit numbers has one reader and stays German and English.
KEYS = {key for key in _TRANSLATIONS if not key.startswith("stats.")}


def _placeholders(text):
    return sorted(re.findall(r"\{[^}]*\}", text))


def test_the_menu_has_every_language_under_its_own_name():
    import main

    assert list(LANGUAGES) == ["en", "de", "es", "fr", "it", "nl", "pl", "pt"]
    layout = str(main.app.layout)
    for code, name in LANGUAGES.items():
        assert f"lang-opt-{code}" in layout and name in layout
        assert main.update_lang_flag(code) == code.upper()
        assert get_lang(code) == code
        assert get_lang_from_search(f"?lang={code}") == code


@pytest.mark.parametrize("lang", ADDED)
def test_every_text_is_translated_with_its_placeholders(lang):
    texts = _LOCALES[lang]["texts"]
    assert set(texts) == KEYS
    for key, text in texts.items():
        english = _TRANSLATIONS[key]["en"]
        assert text.strip(), key
        assert _placeholders(text) == _placeholders(english), key
    assert t("nav.login", lang) != t("nav.login", "en")


@pytest.mark.parametrize("lang", ADDED)
def test_every_trade_republic_message_is_translated(lang):
    messages = _LOCALES[lang]["messages"]
    assert set(messages) == set(_TR_MESSAGES_DE)
    for english, text in messages.items():
        assert text.strip()
        assert tr_message(english, lang) == text


def test_an_unknown_language_falls_back():
    assert get_lang_from_search("?lang=xx") is None
    assert t("nav.login", "xx") == t("nav.login", "en")


# Expected values as the browser writes them (Intl.NumberFormat).
@pytest.mark.parametrize("lang, small, large, negative, percent, day", [
    ("de", "1.234,56 €", "1.234.567,80 €", "-1.234.567,80 €", "12,34 %", "31.12.2026"),
    ("en", "€1,234.56", "€1,234,567.80", "-€1,234,567.80", "12.34%", "2026-12-31"),
    ("es", f"1234,56{NB}€", f"1.234.567,80{NB}€", f"-1.234.567,80{NB}€", f"12,34{NB}%", "31/12/2026"),
    ("fr", f"1{NNB}234,56{NB}€", f"1{NNB}234{NNB}567,80{NB}€", f"-1{NNB}234{NNB}567,80{NB}€",
     f"12,34{NB}%", "31/12/2026"),
    ("it", f"1234,56{NB}€", f"1.234.567,80{NB}€", f"-1.234.567,80{NB}€", "12,34%", "31/12/2026"),
    ("nl", f"€{NB}1.234,56", f"€{NB}1.234.567,80", f"€{NB}-1.234.567,80", "12,34%", "31-12-2026"),
    ("pl", f"1234,56{NB}€", f"1{NB}234{NB}567,80{NB}€", f"-1{NB}234{NB}567,80{NB}€", "12,34%", "31.12.2026"),
    ("pt", f"1234,56{NB}€", f"1{NB}234{NB}567,80{NB}€", f"-1{NB}234{NB}567,80{NB}€", "12,34%", "31/12/2026"),
])
def test_numbers_follow_the_rules_of_the_language(lang, small, large, negative, percent, day):
    assert cu.fmt_eur(1234.56, lang) == small
    assert cu.fmt_eur(1234567.8, lang) == large
    assert cu.fmt_eur(-1234567.8, lang) == negative
    assert cu.fmt_pct(12.34, lang) == percent
    assert cu.fmt_date(date(2026, 12, 31), lang) == day


@pytest.mark.parametrize("lang, grouped", [
    ("es", "12.345"), ("it", "12.345"), ("pl", f"12{NB}345"), ("pt", f"12{NB}345"),
])
def test_grouping_starts_at_five_digits(lang, grouped):
    assert cu.fmt_num(9999, lang, 0) == "9999"
    assert cu.fmt_num(-9999, lang, 0) == "-9999"
    assert cu.fmt_num(12345, lang, 0) == grouped
    # Rounding can add the fifth digit.
    assert cu.fmt_num(9999.6, lang, 0) == cu.fmt_num(10000, lang, 0)


def _texts(node):
    if node is None:
        return []
    if isinstance(node, (str, int, float)):
        return [str(node)]
    if isinstance(node, (list, tuple)):
        return [s for child in node for s in _texts(child)]
    return _texts(getattr(node, "children", None))


@pytest.mark.parametrize("lang, equity", [
    ("es", f"80.000{NB}€"), ("fr", f"80{NNB}000{NB}€"), ("it", f"80.000{NB}€"),
    ("nl", f"€{NB}80.000"), ("pl", f"80{NB}000{NB}€"), ("pt", f"80{NB}000{NB}€"),
])
def test_buy_or_rent_end_to_end(lang, equity):
    """Same inputs, same results in every language, written its own way."""
    inputs = dict(price=400_000, equity=80_000, costs=10, interest=3.8, payment=1_740,
                  upkeep=1.5, appreciation=2, rent=1_400, rent_growth=2, ret=6,
                  tax=26.375, years=30)
    result, tiles, figure, table = compute_view(lang=lang, **inputs)
    english = compute_view(lang="en", **inputs)[0]
    assert result["owner_net"] == english["owner_net"]
    assert result["renter_net"] == english["renter_net"]

    assert t("br.k_rent_sub", lang).format(amount=equity) in _texts(tiles[1])
    # First month by hand: 360,000 x 5.8 % / 12 + 400,000 x 1.5 % / 12 = 2,240.
    assert cu.fmt_eur(2240, lang, 0) in _texts(tiles[3])
    assert cu.fmt_eur(40_000, lang, 0) in _texts(table)
    assert figure.layout.separators == cu.plotly_separators(lang)


@pytest.mark.parametrize("lang", ADDED)
def test_every_page_builds(lang):
    import main

    for key, build, _paths in main._PAGES:
        assert build(lang) is not None, key
