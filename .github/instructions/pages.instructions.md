---
applyTo: "echolot/pages/**/*"
paths:
  - "echolot/pages/**/*"
---

# The pages of `echolot ui`

These rules come from
[CONTRIBUTING.md](../../CONTRIBUTING.md#the-words-of-the-pages).
`tests/test_ui_language.py` and `tests/test_engine_words.py` enforce them.

- Every sentence a page writes is a message in
  `echolot/pages/locales/<code>.json`. `en.json` is the source. A new
  sentence goes into every catalog in the same commit.
- A page asks for a message by its key, `t("start.refresh")`. A script asks
  with `W('kit.copied')`. Never write a sentence as a string in a page or a
  script.
- A message names its placeholders (`{n}`, `{app}`). A message that counts
  is an object of the plural forms the language's `@plural` rule names.
- Commands, flags, file names, config keys and check names stay as they are,
  in backticks, in every language.
- A new page, or a new state of a page, gets a case in
  `tests/test_ui_language.py`.
