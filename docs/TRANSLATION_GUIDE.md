# Translation Guide

This guide explains how Cable Modem Monitor handles internationalization (i18n) with AI-assisted translations and community contributions.

## Supported Languages

| Code | Language | Status |
|------|----------|--------|
| en | English (US) | Source |
| de | German | ✓ |
| nl | Dutch | ✓ |
| fr | French | ✓ |
| zh-Hans | Chinese (Simplified) | ✓ |
| it | Italian | ✓ |
| es | Spanish | ✓ |
| pl | Polish | ✓ |
| sv | Swedish | ✓ |
| ru | Russian | ✓ |
| pt-BR | Portuguese (Brazil) | ✓ |
| uk | Ukrainian | ✓ |

Languages are selected based on [Home Assistant user demographics](https://analytics.home-assistant.io/).

## File Structure

```text
custom_components/cable_modem_monitor/
├── strings.json             # English source: edit this one
└── translations/
    ├── en.json              # Exact copy of strings.json: the English Home Assistant reads
    ├── de.json              # German
    ├── nl.json              # Dutch
    ├── fr.json              # French
    ├── zh-Hans.json         # Chinese (Simplified)
    ├── it.json              # Italian
    ├── es.json              # Spanish
    ├── pl.json              # Polish
    ├── sv.json              # Swedish
    ├── ru.json              # Russian
    ├── pt-BR.json           # Portuguese (Brazil)
    └── uk.json              # Ukrainian
```

Each file is named with a code from Home Assistant's own list,
`homeassistant/generated/languages.py`; it loads no other name. Any BCP 47
code, which its docs ask for, is not enough: `zh-CN.json` never loaded
from v3.9.0 until it was renamed `zh-Hans.json`.
`tests/components/test_translation_files.py` rejects any other name.

## How It Fits Together

**In the code.** Code refers to text by key: a `translation_key` on
selectors, raised exceptions and repair issues, plus
`description_placeholders` or `translation_placeholders` for values known
only at runtime. The variant dropdown's labels, the persistent
notifications and the dashboard card's layout are built in code from
translated strings (see
[Translating Selector Options](#translating-selector-options),
[Translating Persistent Notifications](#translating-persistent-notifications)
and [Translating the Card's Layout](#translating-the-cards-layout)).

**In the files.** `strings.json` holds the English and is copied
verbatim to `translations/en.json`. Each other language carries only the
translated sections, written by LLM passes over changed keys and
corrected by contributors, both using the
[glossary](#translation-glossary) terms.

**Before a commit.** `scripts/dev/check-translations-sync.py` runs as a
pre-commit hook and in CI and enforces the rules under
[Adding or Changing Strings](#adding-or-changing-strings). Tests in
`tests/components/` cover the code side: no English dropdown labels in
code (`test_selector_translations.py`), placeholders passed match those
the strings use (`test_translation_placeholders.py`), and every file name
is one Home Assistant loads (`test_translation_files.py`). hassfest is
the authority on the structure and key format of `strings.json`; see
[Validating with hassfest](#validating-with-hassfest).

**At runtime.** Home Assistant loads `en.json`, then lays the user's
language over it, key by key:

- a missing key shows the English
- a translation whose placeholders differ from the English is dropped
  and the English shown, with an error logged. Current Home Assistant
  also drops one it cannot parse (2025.1 keeps it); the checker fails
  both
- a missing language file is logged only at DEBUG, and the whole
  integration shows English

The translated sections are:

- **Config flow**: setup titles, descriptions, field labels and errors
- **Options flow**: the Configure page
- **Selector options**: fixed choices in setup dropdowns and radio lists,
  and the dashboard card's settings form labels
- **Exception messages**: errors an action or setup raises
- **Repair issues**: the issue and its fix flow
- **Services (actions)**: names, descriptions and fields in the action
  editor
- **Persistent notifications**: in `common`, see
  [Translating Persistent Notifications](#translating-persistent-notifications)
- **Dashboard card layout**: in `common`, see
  [Translating the Card's Layout](#translating-the-cards-layout)

### Translated Scope

Every user-facing surface is translated except entity names and icons.
The dashboard card's titles, row names and restart confirmation are
translated; they are the card's own text, set with `name:`, so the
entities underneath keep their English names and IDs. Protocol names
(Ping, TCP, HTTP), the DS and US abbreviations and channel types stay as
they are. Rows for a modem's pass-through fields are named from the
field and stay English. Home Assistant gives the card-picker name and
description and the editor's setup errors no translation lookup.

Entity names stay English because in 8 of our 11 other languages, those
in `NATIVE_ENTITY_IDS` (`homeassistant/generated/languages.py`), Home
Assistant builds a new entity's ID from its translated name. A German
install would get German IDs instead of the ones
[ENTITY_MODEL_SPEC.md § Entity Prefix](../custom_components/cable_modem_monitor/docs/ENTITY_MODEL_SPEC.md#entity-prefix)
defines, such as `sensor.cable_modem_status`, breaking examples,
blueprints and dashboards that use them.

Entity icons follow from this. Home Assistant's `icons.json` keys
entity icons by translation key, and untranslated entities have none,
so icons are set in Python with `_attr_icon`.

Every section of `strings.json` is translated. A new section stays in
the English files only until it joins `_TRANSLATED_SCOPE` in the
checker.

## For Translators

### Correcting a Translation

If you find an error in a translation:

1. Fork the repository
2. Edit the translation file directly (e.g., `translations/de.json`)
3. Only change the string values that need correction
4. Submit a PR with your correction

**Example**: Fixing a German error message

```json
// Before
"invalid_auth": "Authentifizierung fehlgeschlagen..."

// After (corrected)
"invalid_auth": "Anmeldung fehlgeschlagen..."
```

### What NOT to Translate

Keep these terms unchanged:

- Cable Modem Monitor
- Home Assistant
- DOCSIS
- IP address formats (192.168.100.1)
- Technical terms: ping, HTTP, VPN, WiFi
- Login scheme and protocol names: HNAP, JSON-RPC, URL Token, Basic,
  CBN, Nonce, PBKDF2, SJCL, and the `WWW-Authenticate` header
- File names: `modem.yaml`
- Text the user must find on an English-only surface, such as the log:
  "custom config report". The English quotes it, so it reads as literal

The checker fails a translation that drops a term its English string
uses, case-insensitively. It leaves out IP address formats and Basic
and Nonce, which are also everyday English words, so review keeps
those. A new term goes in this list and in `_KEEP_ENGLISH`; a term that
can be a whole string, such as an option label, also goes in
`_ALLOW_IDENTICAL`.

## Translation Glossary

Ratified terms, and the record of corrections. **Read this before
translating anything.** When a user reports a bad translation, fix the
string and add the ruling here — that is what stops the same mistake
being made again on the next pass.

Entries are added when a choice has actually been contested or is easy
to get wrong. An empty section means no ruling has been needed yet.

| Language | English | Use | Note |
| -------- | ------- | --- | ---- |
| de | Channel Naming | Kanalbenennung | |
| es | modem | módem | Accented; `modem` is a common de-accenting error |
| fr | modem | modem | Unaccented in French, unlike Spanish |
| it | is (as in "is correct") | è | `e` means "and" — dropping the accent inverts the meaning |
| pt-BR | Channel Number | Número do canal | Option name set in #240; help text names it exactly |
| pt-BR | Channel ID | ID do canal | Option name set in #240 |
| pt-BR | Auto-detect | Detectar automaticamente | Option name set in #240 |

### Accent Integrity

`check-translations-sync.py` enforces a minimum diacritic density per
language, because stripped accents are a real and recurring failure mode
here, not a cosmetic one. If a legitimate change lowers a language's
density, update the floor in that script deliberately rather than
working around the check.

**Dutch** uses no diacritics in this content, so it has no floor, and
**Italian** uses so few that its floor is weak. Damage to those two is
only visible by reading the diff.

### Translation Quality Guidelines

- Use formal but approachable tone
- Match Home Assistant's existing terminology for your language
- When a string names a Home Assistant button or menu, quote that
  language's Home Assistant label exactly. A string that quotes a card
  title quotes that language's `common.card_*` title
- Keep error messages helpful and actionable
- Preserve placeholders like `{manufacturer}`, `{variant}` and `{error}`,
  spelled exactly; the checker fails on any difference
- Run `python3 scripts/dev/check-translations-sync.py` before submitting;
  it also fails on a file that is not valid JSON

## For Developers

### Adding or Changing Strings

This is the common case, and the one that previously had no process —
four services shipped with English text sitting in every language file
because adding keys to satisfy the sync check was easier than
translating them.

1. Add the string to `strings.json`
2. Copy `strings.json` over `translations/en.json` — they must match exactly
3. If its section is in the checker's `_TRANSLATED_SCOPE`, translate it
   in all other language files; otherwise keep it in the English files
   only
4. Run `python3 scripts/dev/check-translations-sync.py`. It lists every
   in-scope English string added, changed or removed since the languages
   were last translated, with the old and new text
5. When every language is updated, run it with `--refresh` and commit
   `scripts/dev/translations-source.json` with the translations. The
   refresh writes nothing while another check fails. An English edit
   needing no translation change, such as punctuation, still needs a
   refresh, which the snapshot diff shows in review

For a changed English string, edit each language's existing translation
only as far as the English changed. Keep its wording and the glossary
terms: contributors' corrections live in those strings, and a fresh
translation would overwrite them.

> **Translate only the keys that changed. Never regenerate a whole language
> file.** This is the single most important rule here, and it is written in
> blood: commit `cd0376a1` regenerated all twelve locales while restructuring
> the config flow. French lost 80 accented characters, Italian's "è corretto"
> ("is correct") became "e corretto" ("and correct"), a six-step troubleshooting
> message was deleted outright, and four services shipped in English for four
> months. Regeneration is how good translations get silently replaced by worse
> ones. Touch the deltas.

Translations are produced with LLM assistance (see [Translation
Glossary](#translation-glossary) for terms that must be used). When a user
reports a bad translation, fix the string **and** add a glossary entry, so the
correction survives the next translation pass instead of being overwritten.

The checker enforces these rules: `en.json` matches `strings.json`;
every language covers the in-scope keys and carries no others; no
language holds a value identical to English; every translation keeps
the English string's placeholders and its
[What NOT to Translate](#what-not-to-translate) terms; the English
matches the snapshot it was last translated from; and no language falls below its accent floor
(see [Accent Integrity](#accent-integrity)).

The identical-to-English check is what catches an untranslated string.
A key holding English text is worse than a missing key — a missing key
falls back to English cleanly, while an English value inside `de.json`
is presented to the user *as German*, and nothing downstream can tell
it is wrong.

If a string is genuinely identical in a target language — a product name,
or a loanword like `Password` in Italian or `Variant` in Dutch — add it to
`_ALLOW_IDENTICAL` in the checker rather than inventing a translation.

### Translating Selector Options

For a setup select field with fixed choices, set `translation_key` on its
`SelectSelectorConfig` and put each label under
`selector.<translation_key>.options.<value>` in `strings.json` and the
language files. Keep the option values used by the flow stable. If the
field also contains manufacturer names from the catalog, pass each name
as its label and let Home Assistant use it directly. Use the exact
translated option names when the field's help text refers to them.

The variant dropdown's options are catalog entries, so no key can name
them. The flow builds each label itself, taking the login type from
`selector.auth_strategy` through `async_auth_strategy_labels` and falling
back to Core's English. Home Assistant does not tell a flow the viewer's
language, so these labels follow the server's language.

### Translating Persistent Notifications

Each notification `<key>` has `<key>_title` and `<key>_message` strings
in `common`. Code creates it with
`async_notify(hass, "<key>", notification_id=..., placeholders={...})`
from `notifications.py`, passing the placeholders as a literal dict so
`test_translation_placeholders.py` can check them. Home Assistant stores a
notification as created and never learns the viewer's language, so the
text follows the server's language.

### Translating the Card's Settings Form

The dashboard card's form labels are `selector.card_field.options.<field>`,
one per field in the card's `getConfigForm` schema. The card's
`computeLabel` reads them through Home Assistant's `localize` and falls
back to its `LABELS`, which must equal the English in `strings.json`
(`test_editor_label_fallbacks_match_the_translated_labels`). A new field
needs both.

### Translating the Card's Layout

The layout's text is `common.card_*`. `async_card_text` in `dev_tools.py`
loads it and the builders take it as an argument. The card sends the
viewer's `hass.language` with its request and reloads when it changes;
the action's YAML follows the server's language.

A channel graph title carries `{type}`, the channel type (QAM, OFDM) when
the graph shows one. Otherwise `{type}` and its space are dropped, so
place it as a separate word, never inside a hyphenated compound.

The card's load-failure message is `common.card_load_failed`; its English
fallback, `LOAD_FAILED` in the card module, must equal it
(`test_load_failure_fallback_matches_the_translated_message`).

### Adding a New Language

1. Copy `en.json` to a file named with the language's Home Assistant
   code (see [File Structure](#file-structure)), such as `pt-BR.json` or
   `zh-Hans.json`
2. Remove any section not in the checker's `_TRANSLATED_SCOPE`
3. Translate every remaining string, using Home Assistant's own terms
   for that language
4. Add the language to `_MIN_DIACRITIC_DENSITY` in the checker, at about
   half its density: non-ASCII characters per 1000 characters of its
   translated strings, as `_check_diacritics` counts them. Skip this for
   a language with no diacritics in this content, as Dutch has none
5. Add it to [Supported Languages](#supported-languages), and add
   glossary rows for terms that are easy to get wrong. A loanword spelled
   as in English goes in `_ALLOW_IDENTICAL`
6. Run `python3 scripts/dev/check-translations-sync.py`. A new language
   changes no English, so the snapshot needs no refresh
7. Set Home Assistant to the language and walk through
   [Testing Translations](#testing-translations), then submit a PR

### Validating with hassfest

hassfest is Home Assistant's validator and runs in CI. To run it locally
with Docker, from the repository root:

```bash
docker run --rm -v "$PWD"://github/workspace ghcr.io/home-assistant/hassfest
```

It reports `Invalid integrations: 0` when the files pass.

### JSON Structure

The files follow Home Assistant's
[translation format](https://contributors.home-assistant.io/core/integrations/translations/).
The translated sections look like this:

```json
{
  "config": {
    "step": {
      "connection": {
        "title": "...",
        "description": "...",
        "data": { ... },
        "data_description": { ... }
      }
    },
    "error": { ... },
    "abort": { ... }
  },
  "options": {
    "step": {
      "init": { ... }
    }
  },
  "issues": {
    "<issue_key>": {
      "title": "...",
      "fix_flow": { "step": { ... }, "error": { ... } }
    }
  },
  "selector": {
    "<translation_key>": {
      "options": { "<value>": "..." }
    }
  },
  "exceptions": {
    "<translation_key>": { "message": "..." }
  },
  "common": {
    "<key>_title": "...",
    "<key>_message": "..."
  }
}
```

## Testing Translations

1. Install the integration in Home Assistant
2. Change your HA language setting to the target language
3. Add a new Cable Modem Monitor instance
4. Verify all strings display correctly in the config flow
5. Check the options page for the integration

## Questions?

Open an issue or reach out on [GitHub](https://github.com/solentlabs/cable_modem_monitor).
