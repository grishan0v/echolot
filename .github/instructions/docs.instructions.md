---
applyTo: "docs/**/*.md,README*.md,mkdocs.yml"
paths:
  - "docs/**/*.md"
  - "README*.md"
  - "mkdocs.yml"
---

# Documentation

These rules come from [CONTRIBUTING.md](../../CONTRIBUTING.md#the-documentation-site).
`tests/test_docs.py` and `tests/test_docs_site.py` enforce them.

- An English page `docs/<page>.md` and its translation `docs/ru/<page>.md`
  change in the same commit. They keep the same shape: the same headings at
  the same levels, the same tables with the same rows, the same fenced
  blocks, in the same order. A fix that adds one paragraph to the English
  page adds it to the translation too.
- A new page goes into a group in `docs/README.md` and into the nav in
  `mkdocs.yml`, and its translation goes in beside it.
- Use only what renders both on GitHub and on the site. GitHub callouts
  (`> [!NOTE]`) work. Admonitions (`!!! note`) and content tabs do not.
- A link to a heading (`page.md#a-heading`) must name a heading that exists.
  When you rename a heading, fix every link to it.
- Do not state a count that grows, such as the number of shipped detectors.
  The tests fail on a stale one.
- Text that copies what the pinned trace_processor prints, byte for byte, has
  a test marked `@pytest.mark.pinned_output`
  ([docs/determinism.md](../../docs/determinism.md#notice-before-the-bump)).
