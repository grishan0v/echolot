#!/usr/bin/env python3
"""The numbers the documentation states about the tool, checked against it.

Prose goes stale silently. Over one afternoon the self-check tally in the
README read 46, then 49, then 51, then 53, then 65, while `doctor` answered
something else each time and every build stayed green — the count is written in
four places and grows whenever a check is added, which is the point of adding
one. The detector total drifted the same way: a detector landed, the sentence
above the diagram was updated, the label inside the diagram was not.

Neither number is hard to keep current. What was missing is anything that
notices, and the same argument the workflow makes about the Python range
applies here: claiming a number without running it is how the claim goes stale.

So the counts are read out of the documents and compared against the things
they describe. The detector files are what the pipeline runs. A claim in a
shape none of these patterns match is not checked, which is why a failure
prints the pattern that found nothing.

The self-check tally is the exception: no document states it (#827). It grew
on almost every pull request, so two branches that each added a check passed
on their own and broke main once both were merged (#696, #797). The number
lives in `selftest.CHECKS` alone; the docs print `N` in its place, and the
tests here hold the shape of `doctor`'s lines and that no number came back.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

from echolot import selftest

ROOT = Path(__file__).resolve().parent.parent

# The prose spells small numbers out, so the patterns have to read them. The
# list ended at ten and the eleventh document went in as a claim nothing
# checked — a counter whose vocabulary runs out is a counter that stops
# counting, quietly.
WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20,
}


def _numbers(document: str, pattern: str) -> list[int]:
    """Every number a pattern finds, digits or spelled out."""
    found = []
    for match in re.finditer(pattern, (ROOT / document).read_text(encoding="utf-8")):
        for group in match.groups():
            found.append(int(group) if group.isdigit() else WORDS[group.lower()])
    return found


NUMBER = r"(\d+|" + "|".join(WORDS) + r")"

# The ways a document could state how many checks `doctor` runs. None may
# match anywhere: the count changes with almost every pull request, and a copy
# of it kept by hand in prose is what broke main when two of them met (#827).
CHECK_TALLIES = [
    NUMBER + r" checks inside",
    r"All " + NUMBER + r" checks passed",
    r"self-check: " + NUMBER + r" of " + NUMBER + r" passed",
    r"\d+ провер\w* внутри",
]

# The lines of `doctor` output that determinism.md, in both languages, shows
# with `N` where the count goes.
CHECK_SAMPLE_LINES = [
    "All N checks passed — the pipeline computes correctly.",
    "self-check: N of N passed",
]

# Every place a document states how many detectors there are: the sentence
# over the README's table of detectors and the sample report's own tally, in
# docs/analysing.md since the README became a walk through the page (#1393).
#
# That last one is the reason this list grew. The sentence was kept current
# through two detectors being added; the sample report went on saying "5 of 8"
# because no pattern looked at it. A number inside an example is a claim about
# the tool exactly like a number in a sentence — and the example is the part
# people read first.
#
# Only the second number counts. The first is how many fired on the run that
# produced the sample, which is a fact about that run and not about the tool.
#
# The README's table of detectors states no count: it lists every detector,
# drawn by docs/assets/render.py from the files, and test_readme_pictures.py
# fails when a committed picture differs from what the script draws now.
DETECTOR_TALLIES = [
    ("README.md", r"runs " + NUMBER + r" SQL detectors"),
    ("README.ru.md", r"запускает (\d+) SQL-детекторов"),
]
# A sample report is an ordinary round's, which leaves out the detectors of a
# recording made for debugging (#1387): it runs the rest.
SAMPLE_TALLIES = [
    ("docs/analysing.md", r"Detectors fired: \*\*\d+ of " + NUMBER + r"\*\*"),
    ("docs/ru/analysing.md", r"Detectors fired: \*\*\d+ of " + NUMBER + r"\*\*"),
]


def _ordinary() -> int:
    """How many detectors an ordinary round runs: the shipped ones, less
    those of a recording made for debugging."""
    from echolot.analyze import DETECTOR_DIR
    from echolot.needs import debugging_only
    from echolot.tp import load_detectors
    detectors = load_detectors(DETECTOR_DIR)
    return len(detectors) - len(debugging_only(detectors))

# The shapes in which a comment, a docstring or a page states how many
# detectors ship, wherever it sits. The last number each one captures is the
# total. A count of some of them ("three of the detectors") is not matched: it
# is a claim about a property, and only the total has a file count to check.
DETECTOR_TOTALS = [
    r"\b" + NUMBER + r" of the " + NUMBER + r" (?:shipped |built-in |SQL )?detectors\b",
    r"\b(?:the|all) " + NUMBER + r" (?:shipped|built-in) detectors\b",
]


def _markdown() -> list[Path]:
    """Every Markdown file the project ships or shows: docs, READMEs, skills."""
    found = set(ROOT.glob("*.md"))
    for folder in ("docs", "echolot", "plugins", ".github"):
        found.update((ROOT / folder).rglob("*.md"))
    return sorted(found)


def test_no_document_states_the_check_count():
    """A pull request that adds a self-check has no number in the docs to change."""
    stated = [
        f"{path.relative_to(ROOT)}: {match.group(0)}"
        for path in _markdown()
        for pattern in CHECK_TALLIES
        for match in re.finditer(pattern, path.read_text(encoding="utf-8"))
    ]
    assert not stated, (
        "these state how many checks doctor runs; write N, or leave the number out "
        "(#827):\n" + "\n".join(stated)
    )


@pytest.mark.parametrize("document", ["docs/determinism.md", "docs/ru/determinism.md"])
def test_sample_doctor_output_has_the_form_doctor_prints(document):
    """The sample keeps `doctor`'s lines, with `N` for the count.

    The form is read from the f-strings in main.py, each `{...}` read as `N`, so
    a change to what `doctor` prints fails here rather than leaving the sample
    showing a line no version prints.
    """
    source = (ROOT / "echolot/main.py").read_text(encoding="utf-8")
    printed = {re.sub(r"\{[^{}]*\}", "N", line)
               for line in re.findall(r'f"([^"\n]*)"', source)}
    text = (ROOT / document).read_text(encoding="utf-8")
    for line in CHECK_SAMPLE_LINES:
        assert line in printed, f"doctor no longer prints {line!r}"
        assert line in text, f"{document} lost the sample line {line!r}"


def test_the_documentation_index_counts_the_documents_it_lists():
    """The third count, and it had been wrong for longer than the other two.

    `docs/README.md` opens by saying how many documents there are. It said
    eight with nine on disk, then nine with ten — the number is updated when
    somebody remembers, and forgetting produces a sentence nobody re-reads.
    """
    index = ROOT / "docs/README.md"
    text = index.read_text(encoding="utf-8")
    on_disk = sorted(p.name for p in (ROOT / "docs").glob("*.md")
                     if p.name != "README.md")
    # Sentence-initial, so the alternation in NUMBER has to be case-blind.
    stated = _numbers("docs/README.md", r"(?i)" + NUMBER + r" documents")
    assert stated, "docs/README.md: nothing matched /N documents/"
    assert set(stated) == {len(on_disk)}, (
        f"the index says {sorted(set(stated))} documents, {len(on_disk)} are in docs/"
    )

    # The count going stale is the visible failure. The one that costs a reader
    # something is a document written and never linked from anywhere.
    linked = set(re.findall(r"\]\((?!https?://|#)([a-z-]+\.md)", text))
    assert not set(on_disk) - linked, (
        f"in docs/ and not linked from the index: {sorted(set(on_disk) - linked)}"
    )


def _languages() -> tuple[str, dict[str, dict]]:
    data = yaml.safe_load((ROOT / "docs" / "languages.yml").read_text(encoding="utf-8"))
    return data["default"], data["languages"]


def test_translations_mirror_every_doc_and_link_between_languages():
    """Every non-default language in docs/languages.yml ships its README, its
    docs/<lang>/ mirror of all docs/*.md, and a language switcher in both."""
    default, langs = _languages()
    expected_pages = sorted(p.name for p in (ROOT / "docs").glob("*.md") if p.name != "README.md")
    default_readme = (ROOT / langs[default]["readme"]).read_text(encoding="utf-8")

    for code, info in langs.items():
        if code == default:
            continue
        readme_path = ROOT / info["readme"]
        assert readme_path.is_file(), f"missing translated README: {info['readme']}"
        assert info["readme"] in default_readme, (
            f"{langs[default]['readme']} does not link to {info['readme']}"
        )
        readme_text = readme_path.read_text(encoding="utf-8")
        assert f"/blob/main/{langs[default]['readme']}" in readme_text, (
            f"{info['readme']} does not link back to {langs[default]['readme']}"
        )

        lang_dir = ROOT / "docs" / info["docs_dir"]
        assert (lang_dir / "README.md").is_file(), f"missing index: docs/{info['docs_dir']}/README.md"
        actual_pages = sorted(p.name for p in lang_dir.glob("*.md") if p.name != "README.md")
        assert actual_pages == expected_pages, (
            f"docs/{info['docs_dir']}/ pages differ from docs/: "
            f"missing={sorted(set(expected_pages) - set(actual_pages))}, "
            f"extra={sorted(set(actual_pages) - set(expected_pages))}"
        )

        index_text = (lang_dir / "README.md").read_text(encoding="utf-8")
        linked = set(re.findall(r"\]\((?!https?://|#)([a-z-]+\.md)", index_text))
        assert not set(expected_pages) - linked, (
            f"in docs/{info['docs_dir']}/ and not linked from its index: "
            f"{sorted(set(expected_pages) - linked)}"
        )

        for page_name in ["README.md", *expected_pages]:
            en_text = (ROOT / "docs" / page_name).read_text(encoding="utf-8")
            tr_text = (lang_dir / page_name).read_text(encoding="utf-8")
            assert f"{info['docs_dir']}/{page_name}" in en_text, (
                f"docs/{page_name} does not link to {info['docs_dir']}/{page_name}"
            )
            assert f"../{page_name}" in tr_text, (
                f"docs/{info['docs_dir']}/{page_name} does not link back to ../{page_name}"
            )


# --- translations, held to the shape of their English page ------------------

# A translation that is shorter than its English page on purpose, with the
# reason. The rule is in docs/languages.yml: a translated page carries every
# section, table and code block its English page has. An entry goes when its
# page is in step, and the test fails on one whose page already is.
SHORTER_ON_PURPOSE: dict[str, str] = {}

_FENCE = re.compile(r"\s*(`{3,}|~{3,})")


def _shape(path: Path) -> list[tuple[str, int, str]]:
    """What a page is built from, in order: (kind, line, heading text).

    The kind is `#` repeated to the heading's level, `table of N rows` (the
    header row counts, the line of dashes under it does not) or `fenced
    block`. Nothing inside a fence is read, so a `# comment` in a shell block
    is not a heading and a `|` in a query is not a table. The text of a
    heading is kept for the message only; translations differ there.
    """
    shape: list[list] = []
    fence = ""
    rows = None
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        opening = _FENCE.match(line)
        if fence:
            closing = line.strip()
            if set(closing) == {fence[0]} and len(closing) >= len(fence):
                fence = ""
            continue
        if opening:
            fence = opening.group(1)
            shape.append(["fenced block", number, ""])
            rows = None
        elif line.lstrip().startswith("|"):
            if rows is None:
                rows = ["table", number, "", 0]
                shape.append(rows)
            if not re.fullmatch(r"[\s|:-]+", line):
                rows[3] += 1
        else:
            rows = None
            heading = re.match(r"(#{1,6})\s+(.+?)\s*$", line)
            if heading:
                shape.append([heading.group(1), number, heading.group(2)])
    return [(f"table of {item[3]} rows" if item[0] == "table" else item[0], item[1], item[2])
            for item in shape]


def _seen(item: tuple[str, int, str] | None) -> str:
    if item is None:
        return "nothing more"
    kind, line, text = item
    return f"“{kind} {text}” at line {line}" if text else f"a {kind} at line {line}"


def _departure(english: str, translation: str) -> str | None:
    """Where a translation first stops following its English page, said so a
    person can find the spot in both, or None if it never does."""
    theirs, ours = _shape(ROOT / english), _shape(ROOT / translation)
    for at in range(max(len(theirs), len(ours))):
        a = theirs[at] if at < len(theirs) else None
        b = ours[at] if at < len(ours) else None
        if a is None or b is None or a[0] != b[0]:
            break
    else:
        return None
    above = [item for item in theirs[:at] if item[2]]
    where = (f"under “{above[-1][0]} {above[-1][2]}” (line {above[-1][1]})"
             if above else "before its first heading")
    return (f"{translation} stops following {english} {where}: "
            f"the English page has {_seen(a)}, the translation has {_seen(b)} instead")


def _translated_pages() -> list:
    default, langs = _languages()
    pages = []
    for code, info in langs.items():
        if code == default:
            continue
        pages.append(pytest.param(langs[default]["readme"], info["readme"], id=info["readme"]))
        for page in sorted((ROOT / "docs").glob("*.md")):
            translation = f"docs/{info['docs_dir']}/{page.name}"
            pages.append(pytest.param(f"docs/{page.name}", translation, id=translation))
    return pages


@pytest.mark.parametrize("english,translation", _translated_pages())
def test_a_translation_has_every_section_table_and_code_block_of_its_page(english, translation):
    """The Russian `compare.md` had no section for "The order", "Markers"
    and six more of the English page's headings, and nothing said so (#1060).
    docs/languages.yml called each translation a mirror of docs/, and the test
    above holds exactly that: the file names and the switcher. Most pull
    requests that changed an English page changed its translation in the same
    commit; the `fix:` ones that did not left it a section behind, and every
    build stayed green.

    So a translation is held to its English page by shape: its headings in
    order with their levels, each table with its rows, each fenced block, none
    of them read inside a fence. Text is not compared: headings and prose are
    translated, and so are comments in code where a page chooses to. A pull
    request that adds a section, a table or a block on one side fails on that
    page, at the first spot where the two part.
    """
    departure = _departure(english, translation)
    if translation in SHORTER_ON_PURPOSE:
        assert departure, (f"{translation} now follows {english} all the way; "
                           f"take it out of SHORTER_ON_PURPOSE")
        pytest.skip(f"shorter on purpose: {SHORTER_ON_PURPOSE[translation]}")
    assert departure is None, departure


def test_the_shape_of_a_page_is_read_outside_its_fences(tmp_path):
    page = tmp_path / "page.md"
    page.write_text(textwrap.dedent("""\
        # Title

        | a | b |
        |---|---|
        | 1 | 2 |

        ````markdown
        ```bash
        # not a heading
        ```
        | not | a table |
        ````

        - a step

          ~~~sql
          SELECT 1 | 2
          ~~~

        ## Next
        """), encoding="utf-8")
    assert [kind for kind, _, _ in _shape(page)] == [
        "#", "table of 2 rows", "fenced block", "fenced block", "##"]
    known = {param.values[1] for param in _translated_pages()}
    assert set(SHORTER_ON_PURPOSE) <= known, set(SHORTER_ON_PURPOSE) - known
    assert all(reason.strip() for reason in SHORTER_ON_PURPOSE.values())


def test_russian_docs_keep_counts_and_compare_columns_current():
    """Translated docs state the same counts and compare headers as the tool."""
    from echolot.compare import MOVED_COLUMNS, MOVED_HEADERS

    shipped = len(list((ROOT / "echolot/sql/detectors").glob("*.sql")))
    ru_readme = (ROOT / "README.ru.md").read_text(encoding="utf-8")
    m_det = re.search(r"(\d+)\s+SQL-детектор", ru_readme)
    assert m_det and int(m_det.group(1)) == shipped, m_det
    ru_sample = (ROOT / "docs/ru/analysing.md").read_text(encoding="utf-8")
    assert re.search(rf"Detectors fired: \*\*\d+ of {_ordinary()}\*\*", ru_sample)

    ru_det = (ROOT / "docs/ru/determinism.md").read_text(encoding="utf-8")
    assert f"{_ordinary() - len(selftest.SILENT_ON_FIXTURE)} находок" in ru_det

    want = [MOVED_HEADERS[c] for c in MOVED_COLUMNS]
    ru_cmp = (ROOT / "docs/ru/compare.md").read_text(encoding="utf-8")
    outside = re.sub(r"^```.*?^```", "", ru_cmp, flags=re.S | re.M)
    rows = ([cell.strip() for cell in line.strip().strip("|").split("|")]
            for line in outside.splitlines() if line.startswith("|"))
    headers = [cells for cells in rows if "Detector" in cells]
    assert headers and all(got == want for got in headers), headers


@pytest.mark.parametrize("document,pattern", DETECTOR_TALLIES, ids=lambda v: v[:34])
def test_documented_detector_count_is_current(document, pattern):
    shipped = len(list((ROOT / "echolot/sql/detectors").glob("*.sql")))
    stated = _numbers(document, pattern)
    assert stated, f"{document}: nothing matched /{pattern}/ — the claim moved or went away"
    assert set(stated) == {shipped}, (
        f"{document} says {sorted(set(stated))} detectors, {shipped} are shipped"
    )


@pytest.mark.parametrize("document,pattern", SAMPLE_TALLIES, ids=lambda v: v[:34])
def test_a_sample_report_counts_the_detectors_an_ordinary_round_runs(document, pattern):
    stated = _numbers(document, pattern)
    assert stated, f"{document}: nothing matched /{pattern}/ — the claim moved or went away"
    assert set(stated) == {_ordinary()}, (
        f"{document} says {sorted(set(stated))} detectors, an ordinary round runs {_ordinary()}"
    )


def _sources() -> list[Path]:
    """Every file whose comments, docstrings or prose a reader takes as true."""
    found = set(_markdown())
    for folder in ("echolot", "tests", "docs", "action"):
        for suffix in ("*.py", "*.sql"):
            found.update((ROOT / folder).rglob(suffix))
    found.add(ROOT / "echolot.yml.example")
    return sorted(found)


def _stated_totals(text: str) -> list[tuple[str, int]]:
    """Each claim of how many detectors ship, with the total it states.

    Lines are joined first, with the `#` or `--` that starts a comment line,
    so a sentence wrapped across a comment still reads as one. A sentence two
    shapes match is one claim, kept once by where it ends.
    """
    flat = re.sub(r"[ \t]*\n[ \t]*(?:#+|--)?[ \t]*", " ", text)
    found = {}
    for pattern in DETECTOR_TOTALS:
        for match in re.finditer(pattern, flat, flags=re.IGNORECASE):
            total = match.groups()[-1]
            found.setdefault(match.end(), (
                match.group(0), int(total) if total.isdigit() else WORDS[total.lower()]))
    return [found[end] for end in sorted(found)]


def test_the_totals_are_found_in_wrapped_comments():
    """The shapes the stale counts had, wrapped the way the code wraps them (#993)."""
    stale = ("# Four of the\n# fifteen detectors know\n"
             "-- Three of the thirteen\n-- detectors know\n"
             '"""Seven of the fifteen shipped\n    detectors group\n'
             "and so do all 16 built-in\n detectors")
    assert [n for _, n in _stated_totals(stale)] == [15, 13, 15, 16]
    assert not _stated_totals("three of the detectors find; all six detectors of the time")


def test_no_comment_or_page_states_a_stale_detector_total():
    """A comment that says how many detectors ship says what `sql/detectors/` holds.

    Two docstrings said "of the fifteen" and a detector header "of the
    thirteen" while sixteen shipped (#993). The way to keep one current is to
    leave the number out; this catches the one somebody writes anyway.
    """
    shipped = len(list((ROOT / "echolot/sql/detectors").glob("*.sql")))
    stale = [
        f"{path.relative_to(ROOT)}: {said!r}"
        for path in _sources()
        for said, total in _stated_totals(path.read_text(encoding="utf-8"))
        if total != shipped
    ]
    assert not stale, (
        f"{shipped} detectors ship; these say otherwise. Leave the number out, "
        "or name the detectors the sentence is about:\n" + "\n".join(stale)
    )


def test_the_fixture_s_findings_are_the_detectors_that_fire_on_it():
    """determinism.md says how many findings a report on the fixture would
    show: every shipped detector but the ones `SILENT_ON_FIXTURE` names. It
    said eleven while twelve fired (#248)."""
    stated = _numbers("docs/determinism.md", r"show the reader " + NUMBER + r" findings")
    assert stated, "docs/determinism.md: the fixture's findings are no longer counted"
    assert set(stated) == {_ordinary() - len(selftest.SILENT_ON_FIXTURE)}, stated


# --- the sample output, which is a claim like any other ---------------------

# The comparison table is the one sample in the set that a reader is invited
# to match against their own output column by column. This holds it to what
# compare prints.
COMPARE_SAMPLES = ["docs/compare.md"]


@pytest.mark.parametrize("document", COMPARE_SAMPLES)
def test_the_sample_comparison_has_the_columns_compare_prints(document):
    """A column moved and the examples went on showing the old shape.

    Adding `Evidence` to the comparison changed every table the tool prints
    and nothing looked at the two in the documentation, which is the same
    hole the tallies above were written for: a number in an example is a
    claim about the tool, and so is a heading.

    Rendered as a table rather than fenced, so this reads the page as GitHub
    and PyPI do — and a fence would put the check back to sleep.
    """
    from echolot.compare import MOVED_COLUMNS, MOVED_HEADERS

    want = [MOVED_HEADERS[c] for c in MOVED_COLUMNS]
    text = (ROOT / document).read_text(encoding="utf-8")
    # Not inside a fence: a fenced table is source on the page, not a table.
    outside = re.sub(r"^```.*?^```", "", text, flags=re.S | re.M)
    # A cell that IS "Detector", not a line that mentions it — the index
    # table in the README links to `docs/detectors.md` and matched the
    # looser rule.
    rows = ([cell.strip() for cell in line.strip().strip("|").split("|")]
            for line in outside.splitlines() if line.startswith("|"))
    headers = [cells for cells in rows if "Detector" in cells]
    assert headers, (
        f"{document} has no rendered comparison table — either it moved, or "
        f"it is inside a ``` fence, where it shows as source instead"
    )
    for got in headers:
        assert got == want, f"{document} shows {got}, compare prints {want}"


# --- anchors, which a heading can stop answering ----------------------------

def _translation_docs() -> list[str]:
    default, langs = _languages()
    out: list[str] = []
    for code, info in langs.items():
        if code == default:
            continue
        readme = ROOT / info["readme"]
        if readme.is_file():
            out.append(info["readme"])
        lang_dir = ROOT / "docs" / info["docs_dir"]
        if lang_dir.is_dir():
            out.extend(sorted(f"docs/{info['docs_dir']}/{p.name}" for p in lang_dir.glob("*.md")))
    return out


# The documents a link inside the repository may point into.
LINKING = [
    "README.md",
    "CONTRIBUTING.md",
    *sorted(f"docs/{p.name}" for p in (ROOT / "docs").glob("*.md")),
    *_translation_docs(),
]


def _unfenced(path: Path) -> str:
    return re.sub(r"^```.*?^```", "", path.read_text(encoding="utf-8"),
                  flags=re.S | re.M)


def _slug(heading: str) -> str:
    """A heading's anchor, made the way GitHub and the link checker make it.

    Lower case; letters, digits, `-` and `_` kept; whitespace to `-`;
    everything else dropped. The text of inline code counts, and so does the
    label of a link — the markup around them does not.
    """
    text = re.sub(r"`([^`]*)`", r"\1", heading)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("*", "")
    return "".join("-" if ch.isspace() else ch
                   for ch in text.strip().lower()
                   if ch.isalnum() or ch in "-_" or ch.isspace())


def _anchors(path: Path) -> set[str]:
    """Every anchor the headings of one document make, repeats numbered."""
    seen: dict[str, int] = {}
    out: set[str] = set()
    for heading in re.findall(r"^#{1,6}\s+(.+?)\s*$", _unfenced(path), re.M):
        slug = _slug(heading)
        out.add(slug if slug not in seen else f"{slug}-{seen[slug]}")
        seen[slug] = seen.get(slug, 0) + 1
    return out


@pytest.mark.parametrize("document", LINKING)
def test_every_anchor_a_link_names_is_a_heading_there(document):
    """A link into a heading outlives the heading, and nothing says so.

    `docs/compare.md` sent readers to `../README.md#there-is-no-ci-gate-on-purpose`
    for weeks after the heading it named had been renamed. GitHub opens such
    a link at the top of the page without a word, the link checker ran with
    fragments off, and the reader lands somewhere unrelated to the sentence
    that sent them.

    Links inside the repository only, the in-page ones and the ones into
    another document here. An absolute URL is the link checker's business.
    """
    here = ROOT / document
    broken = []
    for target in re.findall(r'(?:\]\(|href=")([^)"\s]*#[^)"\s]+)', _unfenced(here)):
        if re.match(r"[a-z]+:", target):
            continue
        name, fragment = target.split("#", 1)
        page = (here.parent / name).resolve() if name else here
        if page.suffix != ".md" or not page.is_file():
            continue
        if fragment not in _anchors(page):
            broken.append(target)
    assert not broken, (
        f"{document} links to anchors no heading makes: {', '.join(broken)}")


# --- addresses into this repository, on main --------------------------------

# The README names the documents and the licence by their full address on
# `main`, since PyPI resolves nothing relative. The link checker leaves them
# out (lychee.toml): GitHub answered a burst of them from a runner with 503 on
# five runs in a row, and a document a pull request adds is not on `main` until
# it merges (#343). They are held to the tree the pull request brings instead,
# as the README's pictures are in test_readme_pictures.py.
_OWN = re.compile(r"https://github\.com/grishan0v/echolot/(blob|tree)/main/"
                  r"([^)\s\"'#>]*)(?:#([^)\s\"'>]+))?")


@pytest.mark.parametrize("document", ["SECURITY.md", *LINKING])
def test_every_address_into_this_repository_is_in_its_tree(document):
    """What a link to `blob/main/…` names is here, and so is its heading.

    The tree is the pull request's, so a document renamed without its link
    fails the pull request that renames it, and one added with its link
    passes. An anchor is checked against the headings, which the link
    checker could never do for a page GitHub renders in the browser.
    """
    broken = []
    for kind, rel, fragment in _OWN.findall(_unfenced(ROOT / document)):
        target = ROOT / rel
        if not (target.is_file() if kind == "blob" else target.is_dir()):
            broken.append(f"{kind}/main/{rel}")
        elif fragment and target.suffix == ".md" and fragment not in _anchors(target):
            broken.append(f"{kind}/main/{rel}#{fragment}")
    assert not broken, (
        f"{document} links to what this tree does not have: {', '.join(broken)}")


def test_the_readme_links_into_this_repository_at_all():
    """The check above found the README's links, and did not pass on none."""
    found = _OWN.findall(_unfenced(ROOT / "README.md"))
    assert len(found) >= 5, found


# --- addresses on the documentation site --------------------------------------

# The READMEs send a reader to a document's page on the site, which has a
# search and a sidebar, rather than to the Markdown on GitHub (#406). The link
# checker follows these addresses, but on the site `main` last built: a page
# a pull request renames is still up until that pull request merges, and the
# README's link to it breaks the run after. So they are held to the tree the
# pull request brings too: a page docs/site.py publishes for that language,
# and a heading there for the anchor.
_SITE = re.compile(r"https://grishan0v\.github\.io/echolot/([^)\s\"'#>]*)(?:#([^)\s\"'>]+))?")


def _site_source(path: str) -> Path | None:
    """The Markdown a page of the site is built from, or None if none is."""
    _, langs = _languages()
    parts = [p for p in path.split("/") if p]
    docs = ROOT / "docs"
    for info in langs.values():
        if info["site_prefix"] and parts[:1] == [info["site_prefix"]]:
            docs, parts = docs / info["docs_dir"], parts[1:]
            break
    if len(parts) > 1 or not path.endswith("/") and parts:
        return None
    page = docs / (f"{parts[0]}.md" if parts else "README.md")
    return page if page.is_file() else None


@pytest.mark.parametrize("document", ["SECURITY.md", *LINKING])
def test_every_address_on_the_site_is_a_page_this_tree_publishes(document):
    """What a link to the site names is a page of it, and so is its heading."""
    broken = []
    for path, fragment in _SITE.findall(_unfenced(ROOT / document)):
        page = _site_source(path)
        if page is None:
            broken.append(path or "/")
        elif fragment and fragment not in _anchors(page):
            broken.append(f"{path}#{fragment}")
    assert not broken, (
        f"{document} links to pages the site does not have: {', '.join(broken)}")


@pytest.mark.parametrize("readme", ["README.md", "README.ru.md"])
def test_the_readme_sends_its_documents_to_the_site(readme):
    """The check above found the README's links to the site, and each of the
    documents it lists goes there rather than to the Markdown on GitHub."""
    text = _unfenced(ROOT / readme)
    found = _SITE.findall(text)
    assert len(found) >= 10, found
    on_github = re.findall(r"https://github\.com/grishan0v/echolot/blob/main/docs/[^)\s\"'>]+", text)
    assert not on_github, f"{readme} sends these documents to GitHub, not the site: {on_github}"


# --- the version, which is also a claim about the tool ----------------------

def test_the_version_comes_from_the_code_and_only_from_there():
    """`doctor` printed 0.1.0 against a pyproject that said 0.4.0.

    `importlib.metadata` answers from whatever dist-info exists, and an
    editable install keeps the one written when it was created. That number is
    not decoration: it goes into every line of `runs.jsonl`, into the
    `.claude/` layer manifest, and into the first line `doctor` prints — so a
    run log can record a version that has not existed for three releases.

    The fix is to have one source. This holds it there: a literal `version =`
    back in `pyproject.toml` is how the two start disagreeing again.
    """
    import echolot
    from echolot import recorder

    assert recorder.version() == echolot.__version__, (
        f"recorder says {recorder.version()}, the package says "
        f"{echolot.__version__}"
    )

    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'dynamic = ["version"]' in text, "pyproject stopped declaring it dynamic"
    assert 'attr = "echolot.__version__"' in text, "pyproject stopped reading the package"
    # A quoted literal, which is what a static version looks like. The
    # dynamic declaration below it is `version = { attr = … }` and must not
    # match — the first draft of this check caught its own fix.
    assert not re.search(r'^version = "', text, re.M), (
        "a literal `version =` is back in pyproject.toml — that is how the two "
        "started disagreeing"
    )


def _tag_check_program() -> str:
    """The python the publish workflow runs to compare the tag and the version.

    Read out of the workflow rather than copied here. A copy would pass while
    the workflow it describes was failing, which is the whole failure this
    test exists to end.
    """
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "publish.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["build"]["steps"]
    named = [s for s in steps if "tag matches" in (s.get("name") or "")]
    assert len(named) == 1, (
        f"publish.yml has {len(named)} steps checking the tag against the "
        f"version; this test knows how to read exactly one"
    )
    body = re.search(r"<<'PY'\n(.*?)\n *PY\s*$", named[0]["run"], re.S)
    assert body, "the tag check is no longer a `python - <<'PY'` heredoc"
    return textwrap.dedent(body.group(1))


def _run_tag_check(tag: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-"], input=_tag_check_program(), cwd=ROOT,
        env={**os.environ, "GITHUB_REF_NAME": tag},
        capture_output=True, text=True,
    )


def test_the_publish_workflow_can_read_the_version():
    """The release gate, run here instead of on a tag that cannot be taken back.

    Nothing exercises a workflow until a tag is pushed, and a tag is
    irreversible. That gap swallowed a whole release: #33 moved the version
    out of `pyproject.toml` into the package, and the publish workflow went on
    asking `tomllib` for `project.version`. The key no longer existed, the
    step raised KeyError, `build` failed, and `publish` and `release` never
    ran — so a tag would have created nothing at all.

    The two halves are held apart by the test above, which requires the
    version to be dynamic. So this one runs the workflow's own program against
    the real checkout: the same source, the same tag, the same exit code.
    """
    import echolot

    good = _run_tag_check(f"v{echolot.__version__}")
    assert good.returncode == 0, (
        f"the publish workflow cannot read the version it is about to "
        f"release:\n{good.stdout}{good.stderr}"
    )

    # And it has to be a check rather than a formality: a tag naming another
    # version must stop the release.
    bad = _run_tag_check("v0.0.0-not-this-one")
    assert bad.returncode != 0, (
        "the publish workflow accepted a tag that does not match the version"
    )


# --- the trace config, written down twice -----------------------------------

# The runner builds it, and `references/collect.md` prints it verbatim so that
# a capture by hand records the same thing. Two copies of one fact, and the one
# in prose has no way of noticing when the other moves.
RECIPE = "echolot/claude/skills/echolot/references/collect.md"


def test_the_documented_capture_records_what_the_runner_records():
    """Every source the runner asks for is named in the copy-paste recipe.

    A capture by hand that leaves one out produces a trace that analyses
    cleanly and answers a narrower question than the reader thinks — a missing
    `power/cpu_frequency` costs no detector and quietly turns `compare` back
    into something that cannot tell a slower machine from a slower app. The
    difference never surfaces as an error, which is exactly the kind of drift
    this file exists for.
    """
    from echolot import runner

    text = (ROOT / RECIPE).read_text(encoding="utf-8")
    wanted = re.findall(r'ftrace_events: "([^"]+)"', runner.TRACE_CONFIG)
    wanted += runner.ENVIRONMENT_EVENTS
    wanted += re.findall(r'name: "([^"]+)"', runner.TRACE_CONFIG)
    wanted += re.findall(r'name: "([^"]+)"', runner.SYS_STATS_SOURCE)
    wanted += runner.DEFAULT_CATEGORIES

    absent = sorted({w for w in wanted if w not in text})
    assert not absent, (
        f"{RECIPE} does not mention what the runner records: "
        f"{', '.join(absent)}"
    )


def test_the_prose_names_the_platform_state_it_explains():
    """`docs/collecting.md` argues for these four events; it has to name them.

    Narrower than the recipe above on purpose: this document is prose about
    what a config must contain rather than a config to paste, and holding it
    to every line of the template would make it one.
    """
    from echolot import runner

    text = (ROOT / "docs/collecting.md").read_text(encoding="utf-8")
    absent = [e for e in runner.ENVIRONMENT_EVENTS if e not in text]
    assert not absent, (
        f"docs/collecting.md explains the platform state without naming: "
        f"{', '.join(absent)}"
    )
