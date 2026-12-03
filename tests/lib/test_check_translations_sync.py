"""Tests for scripts/dev/check-translations-sync.py.

strings.json is the source of truth for a HA custom component and
translations/*.json is what the UI renders. Drift shows users raw key
names. Six distinct failures are gated: structural drift, values left
identical to English, placeholders that differ from English, kept-English
terms translated, English changed since the languages were translated,
and silent de-accenting.

That last one is why this script matters most. In cd0376a1, regenerating
the locale files stripped accents wholesale — French diacritic density
fell from 30.5 per 1000 to 0.6, Spanish from 24.4 to 1.0 — and nothing
caught it. It is not cosmetic: Italian "e corretto" means "and correct"
rather than "is correct". The density floors exist to catch exactly that
collapse, and until now nothing proved they still fire.

Coverage breakdown per docs/CODE_REVIEW.md § Test File Standards:
- The eight pure checkers — table-driven and behavioural on small dicts.
- ``main`` — behavioural, with the module's path constants pointed at a
  tmp_path tree.
- Guard cases (_ALLOW_IDENTICAL, out-of-scope keys, unlisted locales)
  each carry a live counterpart per § Gate Scripts Require Tests.
"""

# cspell:ignore Vérifiez Verifiez réessayez reessayez adresse tard Configurer
# cspell:ignore Saisissez utiliser Redémarrer immédiatement ééééééééé
# cspell:ignore Choisissez puis Utilisez accolades modele modèle hote

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.fixture_helpers import load_script

_mod = load_script("scripts/dev/check-translations-sync.py")


# ---------------------------------------------------------------------------
# Key and string extraction
# ---------------------------------------------------------------------------


def test_extract_keys_returns_every_path_including_intermediates() -> None:
    data = {"config": {"step": {"user": {"title": "T"}}}}
    assert _mod._extract_keys(data) == {
        "config",
        "config.step",
        "config.step.user",
        "config.step.user.title",
    }


def test_extract_strings_returns_only_leaf_values() -> None:
    data = {"config": {"step": {"title": "Set up", "count": 3}}}
    assert _mod._extract_strings(data) == {"config.step.title": "Set up"}


# fmt: off
SCOPE = [
    pytest.param("config.step.user.title",  True,  id="config-in-scope"),
    pytest.param("options.step.init.data",  True,  id="options-in-scope"),
    pytest.param("selector.confirm.options.yes", True, id="selector-in-scope"),
    pytest.param("issues.catalog_changed.title", True, id="issues-in-scope"),
    pytest.param("services.restart.name",   True,  id="services-in-scope"),
    pytest.param("entity.sensor.name",      False, id="entity-out-of-scope"),
]
# fmt: on


@pytest.mark.parametrize(("path", "expected"), SCOPE)
def test_in_scope(path: str, expected: bool) -> None:
    """Only the declared scope is translated."""
    assert _mod._in_scope(path) is expected


# ---------------------------------------------------------------------------
# en.json must mirror strings.json exactly
# ---------------------------------------------------------------------------


def test_identical_en_passes() -> None:
    data = {"config": {"title": "Set up"}}
    assert _mod._check_en_exact(data, dict(data), "en.json") is None


def test_diverged_en_is_reported() -> None:
    """Live counterpart: a single changed value is caught."""
    strings = {"config": {"title": "Set up"}}
    problem = _mod._check_en_exact(strings, {"config": {"title": "Set  up"}}, "en.json")
    assert problem is not None
    assert "differs from strings.json" in problem


# ---------------------------------------------------------------------------
# Scope coverage
# ---------------------------------------------------------------------------


def test_complete_language_file_passes() -> None:
    keys = _mod._extract_keys({"config": {"step": {"title": "T"}}, "entity": {"sensor": {"status": {"name": "R"}}}})
    assert _mod._check_scope(keys, {"config": {"step": {"title": "Titre"}}}, "fr.json") == []


def test_missing_in_scope_keys_are_reported() -> None:
    keys = _mod._extract_keys({"config": {"step": {"title": "T", "description": "D"}}})
    errors = _mod._check_scope(keys, {"config": {"step": {"title": "Titre"}}}, "fr.json")
    assert any("missing" in e for e in errors)


def test_leftover_in_scope_keys_are_reported() -> None:
    """A key removed from English but left in a language would otherwise pass a refresh."""
    keys = _mod._extract_keys({"config": {"step": {"user": {"title": "T"}}}})
    trans = {"config": {"step": {"user": {"title": "Titre"}, "gone": {"title": "Ancien"}}}}
    errors = _mod._check_scope(keys, trans, "fr.json")
    assert any("no longer has" in e and "config.step.gone" in e for e in errors)


def test_out_of_scope_keys_are_reported() -> None:
    """A language file carrying entity/ defeats HA's per-key fallback."""
    keys = _mod._extract_keys({"config": {"step": {"title": "T"}}})
    trans = {"config": {"step": {"title": "Titre"}}, "entity": {"sensor": {"status": {"name": "Redémarrer"}}}}
    errors = _mod._check_scope(keys, trans, "fr.json")
    assert any("outside the translated scope" in e for e in errors)


# ---------------------------------------------------------------------------
# Untranslated values
# ---------------------------------------------------------------------------


def test_value_identical_to_english_is_reported() -> None:
    """The signature of a key added to satisfy the hook, never translated."""
    en = {"config.step.title": "Set up"}
    errors = _mod._check_translated(en, {"config": {"step": {"title": "Set up"}}}, "fr.json")
    assert errors and "identical to English" in errors[0]


def test_allowlisted_identical_value_is_not_reported() -> None:
    """Loanwords and the product name are legitimately the same."""
    en = {"config.step.title": "Password"}
    assert _mod._check_translated(en, {"config": {"step": {"title": "Password"}}}, "fr.json") == []


def test_allowlist_does_not_swallow_other_identical_values() -> None:
    """Live counterpart: only the listed strings are exempt."""
    en = {"config.step.title": "Password", "config.step.description": "Enter it"}
    trans = {"config": {"step": {"title": "Password", "description": "Enter it"}}}
    errors = _mod._check_translated(en, trans, "fr.json")
    assert errors and "config.step.description" in errors[0]


def test_out_of_scope_identical_values_are_ignored() -> None:
    """Sections outside the translated scope stay English, so matching English is correct there."""
    en = {"entity.sensor.status.name": "Restart"}
    assert _mod._check_translated(en, {"entity": {"sensor": {"status": {"name": "Restart"}}}}, "fr.json") == []


# ---------------------------------------------------------------------------
# Placeholders — Home Assistant drops a translation whose set differs
# ---------------------------------------------------------------------------


# fmt: off
PLACEHOLDERS = [
    pytest.param("Choose a {model}",    "Choisissez un {model}",    True,  id="same-placeholder"),
    pytest.param("{a} then {b}",        "{b} puis {a}",             True,  id="reordered"),
    pytest.param("Use {{braces}}",      "Utilisez {{accolades}}",   True,  id="escaped-braces"),
    pytest.param("Choose a {model}",    "Choisissez un {modele}",   False, id="renamed"),
    pytest.param("Choose a {model}",    "Choisissez un modèle",     False, id="dropped"),
    pytest.param("Choose a model",      "Choisissez un {model}",    False, id="added"),
    pytest.param("Choose a {model}",    "Choisissez un {model",     False, id="unparseable"),
]
# fmt: on


@pytest.mark.parametrize(("english", "translated", "passes"), PLACEHOLDERS)
def test_check_placeholders(english: str, translated: str, passes: bool) -> None:
    """Same comparison as Home Assistant's _validate_placeholders; unparseable fails, as current HA drops it."""
    errors = _mod._check_placeholders(
        {"config.step.title": english}, {"config": {"step": {"title": translated}}}, "fr.json"
    )
    assert (errors == []) is passes


def test_out_of_scope_placeholders_are_ignored() -> None:
    """Out-of-scope keys are not in language files, so they are not compared."""
    en = {"entity.sensor.status.name": "Restart {host}"}
    assert _mod._check_placeholders(en, {"entity": {"sensor": {"status": {"name": "Redémarrer"}}}}, "fr.json") == []


# ---------------------------------------------------------------------------
# Kept English — names and log text a translation must not translate
# ---------------------------------------------------------------------------


# fmt: off
KEPT_ENGLISH = [
    pytest.param('Find "custom config report"', 'Cherchez "custom config report"', True,  id="kept"),
    pytest.param("Ping and HTTP",               "ping et HTTP",                    True,  id="case-differs"),
    pytest.param("Home Assistant network",      "Home Assistants nätverk",         True,  id="inflected"),
    pytest.param("No terms here",               "Aucun terme ici",                 True,  id="english-uses-none"),
    pytest.param("In the mapping",              "Dans la table",                   True,  id="en-term-in-word"),
    pytest.param("Home Assistant log",          "打开Home Assistant日志",            True,  id="kept-next-to-cjk"),
    pytest.param("Ping times",                  "Temps du mapping",                False, id="tr-term-in-word"),
    pytest.param("Basic settings",              "Paramètres de base",              True,  id="everyday-word"),
    pytest.param("The custom config report",    "Le rapport de configuration",     False, id="report-translated"),
    pytest.param("Cable Modem Monitor",         "Moniteur de Modem Câble",         False, id="product-translated"),
]
# fmt: on


@pytest.mark.parametrize(("english", "translated", "passes"), KEPT_ENGLISH)
def test_check_kept_english(english: str, translated: str, passes: bool) -> None:
    """A term the English uses must survive translation; matched case-insensitively from a word start."""
    errors = _mod._check_kept_english(
        {"config.step.title": english}, {"config": {"step": {"title": translated}}}, "fr.json"
    )
    assert (errors == []) is passes


def test_out_of_scope_kept_english_is_ignored() -> None:
    """Out-of-scope keys are not in language files, so they are not compared."""
    en = {"entity.sensor.status.name": "Cable Modem Monitor"}
    assert _mod._check_kept_english(en, {"entity": {"sensor": {"status": {"name": "Moniteur"}}}}, "fr.json") == []


# ---------------------------------------------------------------------------
# English snapshot — a changed English string must reach every language
# ---------------------------------------------------------------------------


_SNAP = {"config.step.title": "Set up", "config.step.description": "Enter the address"}

# fmt: off
SNAPSHOT_DRIFT = [
    pytest.param({**_SNAP, "config.step.title": "Set up the modem"},  "changed", id="changed"),
    pytest.param({**_SNAP, "config.error.timeout": "Timed out"},      "added",   id="added"),
    pytest.param({"config.step.title": "Set up"},                     "removed", id="removed"),
]
# fmt: on


def test_unchanged_english_passes_the_snapshot() -> None:
    assert _mod._check_snapshot(dict(_SNAP), dict(_SNAP)) == []


@pytest.mark.parametrize(("english", "kind"), SNAPSHOT_DRIFT)
def test_english_drift_from_the_snapshot_is_reported(english: dict[str, str], kind: str) -> None:
    """Live counterpart: any difference names the key and how it moved."""
    errors = _mod._check_snapshot(english, dict(_SNAP))
    assert errors and kind in errors[0]


def test_changed_english_shows_old_and_new_text() -> None:
    """The translator needs both to update the existing wording, not replace it."""
    errors = _mod._check_snapshot({**_SNAP, "config.step.title": "Set up the modem"}, dict(_SNAP))
    assert "was: 'Set up'" in errors[0] and "now: 'Set up the modem'" in errors[0]


def test_missing_snapshot_is_reported() -> None:
    assert _mod._check_snapshot(dict(_SNAP), None) != []


def test_english_in_scope_excludes_untranslated_sections() -> None:
    """English outside the translated scope is not snapshotted, so editing it asks for no translations."""
    en = {"config.step.title": "Set up", "entity.sensor.status.name": "Restart"}
    assert _mod._english_in_scope(en) == {"config.step.title": "Set up"}


# ---------------------------------------------------------------------------
# Diacritic density — the cd0376a1 regression
# ---------------------------------------------------------------------------


_WITH_ACCENTS = {"config": {"step": {"title": "Vérifiez l'adresse et réessayez plus tard"}}}
_WITHOUT_ACCENTS = {"config": {"step": {"title": "Verifiez l'adresse et reessayez plus tard"}}}


def test_accented_language_passes() -> None:
    assert _mod._check_diacritics(_WITH_ACCENTS, "fr", "fr.json") == []


def test_de_accented_language_is_reported() -> None:
    """Live counterpart, and the exact regression this floor exists for."""
    errors = _mod._check_diacritics(_WITHOUT_ACCENTS, "fr", "fr.json")
    assert errors and "diacritic density" in errors[0]


def test_locale_without_a_floor_is_skipped() -> None:
    """Dutch has no diacritics in this content — a documented blind spot."""
    assert _mod._check_diacritics(_WITHOUT_ACCENTS, "nl", "nl.json") == []


def test_empty_in_scope_text_is_not_a_density_failure() -> None:
    """No in-scope strings means no denominator, not a zero-density fail."""
    assert _mod._check_diacritics({"entity": {"a": {"name": "x"}}}, "fr", "fr.json") == []


def test_out_of_scope_text_does_not_prop_up_density() -> None:
    """Accents outside the translated scope must not mask a de-accented body.

    Counting them would let a stripped config/ section hide behind an
    accented entity/ section.
    """
    mixed = {
        "config": {"step": {"title": "Verifiez l'adresse et reessayez plus tard"}},
        "entity": {"sensor": {"status": {"name": "Redémarrer immédiatement ééééééééé"}}},
    }
    assert _mod._check_diacritics(mixed, "fr", "fr.json") != []


# ---------------------------------------------------------------------------
# main — the gate itself
# ---------------------------------------------------------------------------


@pytest.fixture
def gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point the module's path constants at a throwaway component tree."""

    def _build(
        strings: dict, languages: dict[str, dict], snapshot: dict | None = None, argv: list[str] | None = None
    ) -> int:
        strings_path = tmp_path / "strings.json"
        strings_path.write_text(json.dumps(strings), encoding="utf-8")
        trans_dir = tmp_path / "translations"
        trans_dir.mkdir()
        for locale, body in languages.items():
            (trans_dir / f"{locale}.json").write_text(json.dumps(body), encoding="utf-8")
        monkeypatch.setattr(_mod, "_STRINGS", strings_path)
        monkeypatch.setattr(_mod, "_TRANSLATIONS_DIR", trans_dir)
        snapshot_path = tmp_path / "translations-source.json"
        if snapshot is None:
            snapshot = _mod._english_in_scope(_mod._extract_strings(strings))
        snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        monkeypatch.setattr(_mod, "_SNAPSHOT", snapshot_path)
        return _mod.main(argv)

    return _build


_STRINGS_FIXTURE = {
    "config": {"step": {"user": {"title": "Set up", "description": "Enter the address"}}},
    "entity": {"sensor": {"status": {"name": "Restart"}}},
}
_FR_GOOD = {"config": {"step": {"user": {"title": "Configurer", "description": "Saisissez l'adresse à utiliser"}}}}


def test_gate_passes_on_a_consistent_tree(gate) -> None:
    assert gate(_STRINGS_FIXTURE, {"en": _STRINGS_FIXTURE, "fr": _FR_GOOD}) == 0


def test_gate_fails_when_en_diverges(gate, capsys: pytest.CaptureFixture[str]) -> None:
    diverged = {"config": {"step": {"user": {"title": "Set up!", "description": "Enter the address"}}}}
    assert gate(_STRINGS_FIXTURE, {"en": diverged, "fr": _FR_GOOD}) == 1
    assert "out of sync" in capsys.readouterr().out


def test_gate_fails_on_a_de_accented_language(gate, capsys: pytest.CaptureFixture[str]) -> None:
    stripped = {"config": {"step": {"user": {"title": "Configurer", "description": "Saisissez l'adresse a utiliser"}}}}
    assert gate(_STRINGS_FIXTURE, {"en": _STRINGS_FIXTURE, "fr": stripped}) == 1
    assert "diacritic density" in capsys.readouterr().out


def test_gate_fails_on_a_changed_placeholder(gate, capsys: pytest.CaptureFixture[str]) -> None:
    strings = {"config": {"step": {"user": {"title": "Set up", "description": "Enter the {host}"}}}}
    fr = {"config": {"step": {"user": {"title": "Configurer", "description": "Saisissez l'adresse {hote}"}}}}
    assert gate(strings, {"en": strings, "fr": fr}) == 1
    assert "placeholders differ from English" in capsys.readouterr().out


def test_gate_fails_on_a_translated_kept_term(gate, capsys: pytest.CaptureFixture[str]) -> None:
    strings = {"config": {"step": {"user": {"title": "Set up", "description": 'Search for "custom config report"'}}}}
    fr = {
        "config": {"step": {"user": {"title": "Configurer", "description": "Recherchez le rapport de configuration"}}}
    }
    assert gate(strings, {"en": strings, "fr": fr}) == 1
    assert "translated that stay in English" in capsys.readouterr().out


_STRINGS_EDITED = {
    "config": {"step": {"user": {"title": "Set up", "description": "Enter the modem address"}}},
    "entity": {"sensor": {"status": {"name": "Restart"}}},
}
_OLD_ENGLISH = {"config.step.user.title": "Set up", "config.step.user.description": "Enter the address"}


def test_gate_fails_when_english_changed_since_translation(gate, capsys: pytest.CaptureFixture[str]) -> None:
    """The 7407d11f shape: English edited, every language left on the old text."""
    assert gate(_STRINGS_EDITED, {"en": _STRINGS_EDITED, "fr": _FR_GOOD}, snapshot=_OLD_ENGLISH) == 1
    assert "English changed since the languages were translated" in capsys.readouterr().out


def test_refresh_records_english_when_everything_else_passes(gate, tmp_path: Path) -> None:
    assert (
        gate(_STRINGS_EDITED, {"en": _STRINGS_EDITED, "fr": _FR_GOOD}, snapshot=_OLD_ENGLISH, argv=["--refresh"]) == 0
    )
    recorded = json.loads((tmp_path / "translations-source.json").read_text(encoding="utf-8"))
    assert recorded["config.step.user.description"] == "Enter the modem address"
    assert "entity.sensor.status.name" not in recorded


def test_refresh_refuses_while_another_check_fails(gate, tmp_path: Path) -> None:
    """A refresh means every language is complete, so a failing tree is not recorded."""
    untranslated = {"config": {"step": {"user": {"title": "Configurer", "description": "Enter the modem address"}}}}
    assert (
        gate(_STRINGS_EDITED, {"en": _STRINGS_EDITED, "fr": untranslated}, snapshot=_OLD_ENGLISH, argv=["--refresh"])
        == 1
    )
    assert json.loads((tmp_path / "translations-source.json").read_text(encoding="utf-8")) == _OLD_ENGLISH


def test_absent_strings_file_fails_loudly(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A missing strings.json means the gate verified nothing, so exit 2."""
    monkeypatch.setattr(_mod, "_STRINGS", tmp_path / "absent.json")
    assert _mod.main() == 2


def test_absent_translations_dir_fails_loudly(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Same for the translations directory."""
    strings = tmp_path / "strings.json"
    strings.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(_mod, "_STRINGS", strings)
    monkeypatch.setattr(_mod, "_TRANSLATIONS_DIR", tmp_path / "absent")
    assert _mod.main() == 2


def test_component_paths_are_anchored_to_the_repo_root() -> None:
    """The gate must not depend on the process cwd.

    With a relative component path the hook found nothing — and returned
    success — whenever it ran from anywhere but the repo root.
    """
    assert _mod._STRINGS.is_absolute()
    assert _mod._STRINGS.is_file()
    assert _mod._TRANSLATIONS_DIR.is_dir()
    assert _mod._SNAPSHOT.is_absolute()
    assert _mod._SNAPSHOT.is_file()


# ---------------------------------------------------------------------------
# Real-repo regression
# ---------------------------------------------------------------------------


def test_committed_translations_are_in_sync() -> None:
    """What the pre-commit hook runs, against the real component."""
    assert _mod.main() == 0


@pytest.mark.parametrize("path", sorted(_mod._TRANSLATIONS_DIR.glob("*.json")), ids=lambda path: path.stem)
def test_selector_help_uses_displayed_option_labels(path: Path) -> None:
    catalog = json.loads(path.read_text(encoding="utf-8"))
    steps = catalog["config"]["step"]
    selectors = catalog["selector"]
    assert all(label in steps["manufacturer"]["description"] for label in selectors["manufacturer"]["options"].values())
    for step in ("model", "detect_confirm", "detect_pick"):
        description = steps[step]["data_description"]["channel_identity"]
        assert all(label in description for label in selectors["channel_identity"]["options"].values())


@pytest.mark.parametrize("path", sorted(_mod._TRANSLATIONS_DIR.glob("*.json")), ids=lambda path: path.stem)
def test_no_match_page_names_auto_detect_as_its_dropdown_shows(path: Path) -> None:
    """The no-match page opens by naming the Auto-detect option, so it must use the dropdown's label."""
    catalog = json.loads(path.read_text(encoding="utf-8"))
    label = catalog["selector"]["manufacturer"]["options"]["auto_detect"]
    assert label in catalog["config"]["step"]["no_match"]["description"]
