#!/usr/bin/env python3
"""The README's pictures, held to what draws them.

The README's tables are pictures drawn by docs/assets/render.py: the
detectors' table from each detector's `@title`, the questions from the
script's own list. These checks draw every picture again and compare, so a
committed file cannot drift from its source unnoticed, and they hold each
page that shows one to the way it shows them: a wide picture and a narrow
one, each following the page's theme from inside, a one-sentence alt text,
and the words of each table folded under it. The detectors' table is in the
README; the one of what to type in the agent moved to docs/agent-layer.md,
beside the plugin's install, when the README became a walk through the page
in the browser (#1393). The README's screenshots of that page are files
in docs/assets too, held here to being there.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "docs" / "assets"
RAW = "https://raw.githubusercontent.com/grishan0v/echolot/main/"


def _render():
    spec = importlib.util.spec_from_file_location("readme_pictures", ASSETS / "render.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _readme() -> str:
    return (ROOT / "README.md").read_text(encoding="utf-8")


def test_the_committed_pictures_are_what_the_script_draws():
    render = _render()
    default, langs = render._load_languages()
    for code, info in langs.items():
        if code != default and "tables" not in info:
            continue
        out_dir = ASSETS if code == default else ASSETS / code
        drawn = render.pictures(code)
        stale = sorted(name for name, body in drawn.items()
                       if not (out_dir / name).is_file()
                       or (out_dir / name).read_text(encoding="utf-8") != body)
        assert not stale, (
            f"out of date ({code}): {stale} — run `python docs/assets/render.py` and commit "
            f"what it writes")


def _showing(render, code: str):
    """Each page that shows a table in `code`, and its text."""
    for page in sorted(set(render.SHOWN_IN.values())):
        yield page, render.page_path(code, page).read_text(encoding="utf-8")


def test_translated_pages_use_their_pictures_and_words():
    render = _render()
    default, langs = render._load_languages()
    for code, info in langs.items():
        if code == default or "tables" not in info:
            continue
        prefix = f"{RAW}docs/assets/{code}/"
        for page, text in _showing(render, code):
            assert render.with_words(text, lang=code, page=page) == text, (
                f"{code} {page}: the tables' words are out of date — "
                f"run `python docs/assets/render.py`"
            )
            assert "prefers-color-scheme" not in text
            assert "#gh-dark-mode-only" not in text and "#gh-light-mode-only" not in text
            for name in render.shown_on(page):
                assert re.search(
                    r'<source media="\(max-width: 767px\)" srcset="'
                    + re.escape(f"{prefix}{name}-narrow.svg") + '"',
                    text,
                ), (code, page, name)
                assert re.search(
                    r'<img [^>]*src="' + re.escape(f"{prefix}{name}-wide.svg") + '"',
                    text,
                ), (code, page, name)
            named = re.findall(re.escape(RAW) + r'([^"\s)]+)', text)
            missing = sorted(p for p in named if not (ROOT / p).is_file())
            assert not missing, f"{code} {page} names missing files: {missing}"


def test_every_table_is_shown_on_one_page():
    """A table drawn and shown nowhere is one the docs lost."""
    render = _render()
    assert set(render.SHOWN_IN) == set(render.tables()), render.SHOWN_IN
    assert "detectors" in render.shown_on("README"), render.SHOWN_IN


def test_nothing_in_the_folder_is_left_over_from_an_older_script():
    render = _render()
    on_disk = {p.name for p in ASSETS.glob("*.svg")}
    kept = set(render.pictures()) | set(render.RETIRED)
    assert on_disk <= kept, f"no longer drawn by render.py: {sorted(on_disk - kept)}"


def test_the_pictures_released_readmes_show_stay_in_the_tree():
    """The releases already on PyPI show their README's pictures from `main`.
    A picture the README stops showing stays, or those pages show empty
    boxes for as long as the releases are up."""
    render = _render()
    gone = sorted(name for name in render.RETIRED if not (ASSETS / name).is_file())
    assert not gone, f"pictures released READMEs show are gone from docs/assets: {gone}"
    shown = set(re.findall(re.escape(RAW) + r"docs/assets/([^\"\s)]+)", _readme()))
    assert not shown & set(render.RETIRED), (
        f"the README shows retired pictures: {sorted(shown & set(render.RETIRED))}")


def test_every_picture_the_readme_names_is_in_the_tree():
    """The link check leaves these addresses out, since a new picture is not
    on main until its pull request merges. This is the check instead, and it
    runs against the tree the pull request brings."""
    named = re.findall(re.escape(RAW) + r'([^"\s)]+)', _readme())
    assert named, "the README names none of this repository's own pictures"
    missing = sorted(p for p in named if not (ROOT / p).is_file())
    assert not missing, f"the README names files that are not in the tree: {missing}"


def test_every_table_is_shown_in_its_two_versions():
    """Wide as the <img>, which is what PyPI keeps; narrow as the <source>
    a phone gets on GitHub. A file drawn and never shown is a table the
    README lost."""
    render = _render()
    for page, text in _showing(render, "en"):
        for name in render.shown_on(page):
            assert re.search(r'<source media="\(max-width: 767px\)" srcset="'
                             + re.escape(f"{RAW}docs/assets/{name}-narrow.svg") + '"', text), name
            assert re.search(r'<img [^>]*src="'
                             + re.escape(f"{RAW}docs/assets/{name}-wide.svg") + '"', text), name


def test_the_readme_shows_its_walk_through_the_page():
    """Six screenshots of `echolot ui`, one a step, each a file in the tree,
    in English here and in Russian in README.ru.md (#1393)."""
    render = _render()
    default, langs = render._load_languages()
    for code, info in langs.items():
        readme = (ROOT / info["readme"]).read_text(encoding="utf-8")
        prefix = f"{RAW}docs/assets/" + ("" if code == default else f"{code}/")
        shots = re.findall(r'<img alt="([^"]+)" src="' + re.escape(prefix) + r'(ui-[a-z-]+\.png)"',
                           readme)
        assert [name for _, name in shots] == [
            "ui-dash-ready.png", "ui-dash-setup.png", "ui-dash-check.png", "ui-dash-report.png",
            "ui-dash-compare.png", "ui-dash-dig.png"], (info["readme"], shots)
        for said, name in shots:
            assert said.endswith(".") and len(said) <= 120, (info["readme"], said)
            path = ASSETS / ("" if code == default else code) / name
            assert path.is_file(), path
            assert path.stat().st_size < 400 * 1024, (path, path.stat().st_size)


def test_no_picture_is_chosen_by_the_system_theme():
    """A <source> for prefers-color-scheme follows the reader's system,
    while GitHub's page follows the theme picked on GitHub. When the two
    disagree, a light picture lands on a dark page and its text is gone.
    The theme is followed from inside a picture, on its own card, and the
    logo is the version on its plate, readable on either page."""
    readme = _readme()
    assert "prefers-color-scheme" not in readme
    assert "#gh-dark-mode-only" not in readme and "#gh-light-mode-only" not in readme, (
        "PyPI shows both pictures of a #gh-*-mode-only pair")


def test_each_table_says_its_words_under_it():
    """A screen reader, a search and a page with its images off get the
    table in words, folded under the picture. render.py writes them; this
    fails when a page's copy is not what it would write."""
    render = _render()
    shown = dict(_showing(render, "en"))
    for page, text in shown.items():
        assert render.with_words(text, page=page) == text, (
            f"{page}: the tables' words are out of date — run `python docs/assets/render.py`")
    assert "`/echolot why is cold start slow`" in shown[render.SHOWN_IN["ask"]]
    assert ("- `main_thread_block`: Where the main thread spent its time\n"
            in shown[render.SHOWN_IN["detectors"]])


@pytest.mark.parametrize("lang", ["en", "ru"])
def test_a_tables_alt_text_is_one_sentence(lang):
    """The alt text was the whole table: 966 characters for the detectors,
    which a screen reader says in one breath with no way to skip a row, and
    which reads as a wall of text wherever the alt is shown. It names the
    table; the rows are the text under the picture (#411)."""
    render = _render()
    alts = [said for _, text in _showing(render, lang)
            for said in re.findall(r'<img alt="([^"]*)" src="[^"]*/(?:ask|detectors)-wide\.svg"',
                                   text)]
    assert len(alts) == len(render.tables(lang)), alts
    for said in alts:
        assert len(said) <= 100 and said.count(".") == 1 and said.endswith("."), said


def test_the_detectors_table_is_every_detector_by_its_title():
    """The table's words are the detectors' own: the title its section has in
    the report, for every file in echolot/sql/detectors/."""
    from echolot.analyze import DETECTOR_DIR
    from echolot.tp import load_detectors

    drawn = _render().pictures()["detectors-wide.svg"]
    for detector in load_detectors(DETECTOR_DIR):
        assert f">{detector.id}<" in drawn, detector.id
        assert detector.title.replace("'", "&#x27;") in drawn, detector.title


def test_a_detector_the_table_does_not_place_stops_the_script(monkeypatch):
    """A new detector has to be given a place in the table's order. Placed at
    the end by default, it would land after the blind spots, wherever it
    belongs."""
    render = _render()
    monkeypatch.setattr(render, "DETECTOR_ORDER", render.DETECTOR_ORDER[1:])
    with pytest.raises(SystemExit, match="not placed: \\['main_thread_block'\\]"):
        render.pictures()


@pytest.mark.parametrize("version", ["wide", "narrow"])
def test_a_table_follows_the_theme_on_its_card(version):
    """A table is one file for both themes and repaints itself when the
    page it sits on is dark. Its card keeps it readable where it is painted
    for the other theme than the page's."""
    render = _render()
    light = render.THEMES["light"]
    for name in render.tables():
        drawn = render.pictures()[f"{name}-{version}.svg"]
        assert "@media (prefers-color-scheme:dark)" in drawn, name
        assert f'[fill="{light["ink"]}"]' in drawn, name
        first = re.search(r"</style>(<[^>]+>)", drawn).group(1)
        assert first.startswith('<rect x="0.5" y="0.5"') and f'fill="{light["page"]}"' in first, (
            f"{name}-{version}.svg: the first thing drawn is not its card: {first}")


def test_the_card_for_links_is_what_github_takes():
    """GitHub shows social-preview.png where a link to the repository is
    shared, and takes it only by hand, in the repository's settings: 1280 by
    640 is the size it asks for, and it refuses a file over 1 MB."""
    card = ASSETS / "social-preview.png"
    head = card.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n", "social-preview.png is not a PNG"
    size = int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
    assert size == (1280, 640), size
    assert card.stat().st_size < 1024 * 1024, card.stat().st_size


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("phone", [False, True])
def test_the_preview_is_the_readme(theme, phone):
    """`--preview` renders the README itself, so it cannot drift from it,
    chooses the <source> a reader on that screen would get, and sets the
    theme the way GitHub does, as the page's color-scheme."""
    page = _render().preview_page(theme, phone)
    assert "Turns a huge Android trace into 20 rows of facts" in page
    assert RAW not in page, "a picture still read from GitHub"
    assert 'src="assets/detectors-wide.svg"' in page
    assert 'src="assets/ui-dash-ready.png"' in page
    narrow = re.search(r'<source media="([^"]+)" srcset="assets/detectors-narrow\.svg"', page)
    assert narrow.group(1) == ("all" if phone else "not all")
    assert f":root{{color-scheme:{theme}}}" in page


@pytest.mark.parametrize("argv", [["--preview"], ["--preveiw", "out"],
                                  ["--preview", "out", "extra"]])
def test_an_argument_the_script_cannot_use_is_refused(argv, capsys):
    """Every argv but `--preview DIR` used to fall through: the pictures were
    drawn again, no preview was written, and nothing said why (#249)."""
    with pytest.raises(SystemExit) as stopped:
        _render().main(argv)
    assert stopped.value.code == 2
    assert "usage: render.py" in capsys.readouterr().err
