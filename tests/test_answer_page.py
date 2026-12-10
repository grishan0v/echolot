#!/usr/bin/env python3
"""The agent's answer as a page: `echolot hunt --show [n] --html`, `hunt --done … --html`.

`echolot/pages/answer_page.py` writes an investigation for a person as one HTML
file, from its record and the reports it filed. What is pinned here:

  - the file is its own: nothing in it names an address, and a string out of a
    verdict or a trace cannot become markup;
  - the same files give the same bytes, whatever the process and its time zone;
  - every word about a cause is the verdict's, and a cause carries no level:
    what was measured and what was estimated are worded apart;
  - "Details" shows the rows a cause cites, from the round they were measured
    in, looked up by the rule the check of a verdict uses; a report deleted
    since is said in words and the page is written all the same;
  - each state a page can be in: many causes, one, none, a text and no verdict,
    an investigation still open, one left unfinished, long names and places,
    a record edited by hand.

The commands that write it are in `tests/test_answer_commands.py`.

What the page does when it is clicked is script, and is looked at in a browser:
here the script is only held to parsing, where node is there to parse it.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import echolot  # noqa: E402
from echolot import verdict as verdict_mod  # noqa: E402
from echolot.pages import answer_page, i18n, kit, report_page  # noqa: E402
from tests import answer_fixture as fx  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import NASTY, SCHEME, _blocks, outside, own_face, read  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PAGES = Path(echolot.__file__).resolve().parent / "pages"
LEVELS = {"red", "yellow", "green", "grey"}


@pytest.fixture(scope="module")
def states(demo_report):
    """Every state of the fixture investigation: name -> (record, reports)."""
    return fx.states(demo_report)


def page_of(state, **kw):
    hunt, reports = state
    return read(answer_page.render(hunt, reports, **kw))


def rows_of(page):
    """Every cause, and every change tied to no one cause, by its key: a tile each."""
    return {t.attrs["id"]: t for t in page.all("article", "cause")}


def panel_of(page, key):
    """What a card's Details opens in place: for a cause, how it happens, how
    sure the agent is, and the measurements it stands on; for a change tied
    to no one cause, that it is one."""
    tile = rows_of(page)[key]
    found = tile.all("details", "more")
    return found[0].one("div", "more-b") if found else tile


def cell(tile, label):
    """What a cause's tile says beside `label` (Where, What to do, Expected
    back), or None where it says nothing of it."""
    pairs = [k for dl in tile.all("dl", "do") for k in dl.kids if not isinstance(k, str)]
    found = [pair.one("dd") for pair in pairs if pair.one("dt").text == label]
    return found[0] if found else None


def folds_of(page):
    """The names of the tiles that are one fold, in their order."""
    return [t.one("summary").text for t in page.all("article", "tech")]


def chart_rows(node):
    """The rows of a chart, by the name each is drawn under: the lines under
    the name, the figure, the tooltip."""
    out = {}
    for r in node.all("div", "cr"):
        if "ax" in r.attrs["class"].split():
            continue
        name = r.one("div", "cr-n").kids[0].text
        out[name] = {"subs": [s.text for s in r.all("span", "cr-s")], "figure": r.one("div", "cr-v").one("b").text,
                     "dots": len(r.all("i", "dot")), "tip": (r.attrs.get("data-tip") or "").split("\n")}
    return out


def place_of(node):
    """A place as the page shows it, put back together: the folders it is in, then the file."""
    return "".join(s.text for s in node.all("span", "at-in")) + node.one("code", "at").text


def places_of(cell):
    return [place_of(line) for line in cell.all("span", "at-l")]


def top(page):
    """The line under the head's headline, in its pieces: the state, then how
    many rounds and how long it took."""
    return page.one("header", "pg-head").one("p", "pg-sub").all("span")


def fold(page, name):
    found = [d for d in page.all("details") if d.one("summary").text == name]
    assert len(found) == 1, f"{len(found)} folds named {name!r}"
    return found[0]


def changed(state, **verdict_keys):
    """The state with keys of its verdict replaced, and the check recorded for it."""
    hunt, reports = copy.deepcopy(state)
    hunt["verdict"].update(verdict_keys)
    return hunt, reports


# --- the fixture is a real one ------------------------------------------------------------

def test_the_fixture_verdicts_are_ones_the_check_accepts(states):
    for name in ("many", "one", "nothing", "long"):
        hunt, reports = states[name]
        problems = verdict_mod.validate(hunt["verdict"], reports)
        check(f"{name}: accepted against its reports", not problems, problems)
    hunt, reports = states["gone"]
    check("and with a report gone it would be refused now", verdict_mod.validate(hunt["verdict"], reports))


def test_the_rows_shown_are_the_rows_the_check_accepts(states):
    """`rows_at` and `validate` ask the same question of a citation."""
    for name in ("many", "gone"):
        hunt, reports = states[name]
        index = verdict_mod._Index(reports)
        for cause in hunt["verdict"]["causes"]:
            for entry in cause["evidence"]:
                rows, why = verdict_mod.rows_at(reports, entry)
                refused = verdict_mod.unresolved(index, entry["report"], entry["location"], entry.get("detector"))
                check(f"{name}: {entry} is shown exactly when it resolves", bool(rows) == (refused is None)
                      and why == refused, (rows, why, refused))
                check("and every row is at the place cited", all(r["location"] == entry["location"] for _, r in rows))
    _, reports = states["many"]
    rows, _ = verdict_mod.rows_at(reports, {"report": 2, "location": "AGENTTMP_find_item"})
    check("with no detector named, a marker's own row stands for it", [d for d, _ in rows] == [None])
    rows, _ = verdict_mod.rows_at(reports, {"report": 1, "location": "inflate"})
    check("and where no marker has the name, every detector's row there",
          [d for d, _ in rows] == ["main_thread_block", "main_thread_outlier"], [d for d, _ in rows])
    rows, _ = verdict_mod.rows_at(reports, {"report": 1, "detector": "main_thread_outlier", "location": "inflate"})
    check("a detector named means that detector's row", [d for d, _ in rows] == ["main_thread_outlier"])
    for bad in ("x", None, {"report": "1", "location": "inflate"}, {"report": 1}, {"report": 0, "location": "x"},
                {"report": 1, "location": "inflate", "detector": 5}):
        rows, why = verdict_mod.rows_at(reports, bad)
        check(f"{bad!r} is no citation, and says so", not rows and "does not read as a citation" in why, why)


# --- one file, nothing fetched ------------------------------------------------------------

def test_the_page_names_no_address_of_any_kind(states):
    for name, (hunt, reports) in states.items():
        text = answer_page.render(hunt, reports, again=fx.AGAIN)
        check(f"{name}: nothing loads and nothing reaches out", not outside(text), outside(text))
        check(f"{name}: no address anywhere in the file, as text either",
              not SCHEME.search(own_face(text)) and "//www." not in text, SCHEME.findall(own_face(text))[:5])
        page = read(text)
        check(f"{name}: two scripts, both written into the file",
              [s.attrs for s in page.all("script")] == [{}, {}], [s.attrs for s in page.all("script")])
        check(f"{name}: one stylesheet, written into the file", len(page.all("style")) == 1)
        check(f"{name}: the browser is told to fetch nothing",
              "default-src 'none'" in page.one("meta", http_equiv="Content-Security-Policy").attrs["content"])


def test_a_string_out_of_a_verdict_or_a_trace_cannot_become_markup(states):
    hunt, reports = copy.deepcopy(states["many"])
    reports[2]["markers"]["rows"][0]["location"] = NASTY
    reports[2]["markers"]["rows"][0]["detail"] = NASTY
    reports[1]["window"]["process"] = NASTY
    v = hunt["verdict"]
    v["summary"] = f"{NASTY}. {NASTY}"
    v["inside"] = {"report": 2, "location": NASTY}
    cause = v["causes"][0]
    cause |= {"title": NASTY, "where": [NASTY], "mechanism": NASTY, "fix": NASTY, "cost_of": NASTY,
              "confidence_why": NASTY, "confidence": NASTY}
    cause["evidence"] = [{"report": 2, "location": NASTY}, {"report": 9, "location": NASTY}]
    v["suggestions"] = [{"fix": NASTY}]
    v["ruled_out"] = [NASTY]
    v["also_measured"] = [NASTY]
    hunt |= {"question": NASTY, "since": NASTY, "scenario": NASTY, "conclusion": NASTY}
    text = answer_page.render(hunt, reports, again=NASTY)
    page = read(text)
    check("no element came out of a string", not outside(text.replace("https:", "")), outside(text))
    check("still two scripts and no image", len(page.all("script")) == 2 and not page.all("img"))
    check("and no tile was closed early", len(rows_of(page)) == 4 and not page.all("template"))
    row = rows_of(page)["cause-1"]
    check("the title is there as text, whole", NASTY in row.one("h3").text)
    check("and so is the place, the change and the command",
          NASTY.replace("`", "") in cell(row, "What to do").text.replace("`", "")
          and places_of(cell(row, "Where")) == [NASTY] and page.one("pre", "cmd-t").text == NASTY)
    check("the row it cites is drawn under its own name", NASTY in chart_rows(panel_of(page, "cause-1")))
    check("the title of the document too", NASTY[:20] in page.one("title").text)


def test_an_address_in_a_verdict_stays_text(states):
    hunt, reports = changed(states["one"], summary="See https://example.com/issue/12 for the report.")
    text = answer_page.render(hunt, reports)
    check("it is shown", "https://example.com/issue/12" in read(text).one("main").text)
    check("and nothing points at it", not outside(text), outside(text))


# --- the same files, the same bytes -------------------------------------------------------

def test_the_same_files_give_the_same_bytes(states):
    for name, (hunt, reports) in states.items():
        first = answer_page.render(hunt, reports, again=fx.AGAIN)
        check(f"{name}: twice the same", first == answer_page.render(copy.deepcopy(hunt), copy.deepcopy(reports),
                                                                      again=fx.AGAIN))
        back = {int(k): v for k, v in json.loads(json.dumps(reports)).items()}
        check(f"{name}: and read back from JSON, the same page",
              first == answer_page.render(json.loads(json.dumps(hunt)), back, again=fx.AGAIN))


def test_the_bytes_do_not_depend_on_the_process_or_its_clock(tmp_path, states):
    """No clock, no time zone, no random number, no order a hash decides."""
    hunt, reports = states["many"]
    (tmp_path / "hunt.json").write_text(json.dumps(hunt), encoding="utf-8")
    (tmp_path / "reports.json").write_text(json.dumps(reports), encoding="utf-8")
    code = ("import hashlib, json, sys; from echolot.pages import answer_page; "
            "hunt = json.load(open(sys.argv[1], encoding='utf-8')); "
            "reports = {int(k): v for k, v in json.load(open(sys.argv[2], encoding='utf-8')).items()}; "
            "print(hashlib.sha256(answer_page.render(hunt, reports, again='x').encode()).hexdigest())")
    here = hashlib.sha256(answer_page.render(hunt, reports, again="x").encode()).hexdigest()
    for seed, zone in (("1", "UTC"), ("4242", "Asia/Tokyo"), ("7", "America/Los_Angeles")):
        out = subprocess.run([sys.executable, "-c", code, str(tmp_path / "hunt.json"), str(tmp_path / "reports.json")],
                             cwd=ROOT, env={"PYTHONHASHSEED": seed, "TZ": zone, "PATH": "", "ECHOLOT_NO_RECORD": "1"},
                             capture_output=True, text=True, check=True).stdout.strip()
        check(f"hash seed {seed}, time zone {zone}", out == here, (out, here))


def test_rendering_leaves_the_record_and_the_reports_as_they_were(states):
    for name, (hunt, reports) in states.items():
        before = copy.deepcopy((hunt, reports))
        answer_page.render(hunt, reports, again=fx.AGAIN)
        check(f"{name}: nothing was written into what it read", (hunt, reports) == before)


# --- the verdict at the top ---------------------------------------------------------------

def test_the_headline_names_the_piece_in_a_line_and_the_summary_leads_the_card(states):
    page = page_of(states["many"])
    state = top(page)
    check("the state in words, in the head, in no status colour",
          state[0].text == "Investigation finished" and not page.one("header", "pg-head").all("span", "st"))
    check("how many rounds, and how long it took", state[1].text == "2 rounds · 18 min 35 s")
    check("the headline is the piece the verdict names, and its time of the window's, short enough for a line",
          page.one("h1").text == "Cause: collection_load — 0.9 s of 1.1 s", page.one("h1").text)
    check("the summary leads the card under the head, whole, and the page adds no sentence of its own to it",
          page.one("p", "lead").text == "Most of the launch is one screen being built: collection_load takes 0.9 s "
                                        "of the 1.1 s launch. Three things inside it cost the most.",
          page.one("p", "lead").text)
    check("the title of the file is the question", page.one("title").text == f"echolot answer: {fx.QUESTION}")
    check("the top bar says the app and the scenario, and has no steps",
          page.one("span", "crumb").text == "com.example.app coldStart" and not page.all("nav"))


def test_with_no_piece_the_summarys_first_sentence_is_the_headline(states):
    hunt, reports = changed(states["many"])
    del hunt["verdict"]["inside"]
    page = read(answer_page.render(hunt, reports))
    check("the first sentence of the summary, without its full stop",
          page.one("h1").text == "Most of the launch is one screen being built: collection_load takes 0.9 s of the 1.1 s launch")
    check("the rest of it follows", page.one("p", "lead").text == "Three things inside it cost the most.")


def test_a_summary_with_no_short_first_sentence_stands_whole_under_the_pages_headline(states):
    long = "The launch is slow for many reasons at once and " + "no single one of them stands out, " * 6 + "at all."
    hunt, reports = changed(states["one"], summary=long)
    del hunt["verdict"]["inside"]
    page = read(answer_page.render(hunt, reports))
    check("the page's own headline", page.one("h1").text == "What the investigation found")
    check("and the summary whole under it", long in page.one("p", "lead").text)


def test_a_text_given_with_the_verdict_is_said_too(states):
    hunt, reports = copy.deepcopy(states["one"])
    hunt["conclusion"] = "Fixed in the 2.5 branch already."
    check("`--done \"<text>\" --verdict` keeps both, and so does the page",
          "Fixed in the 2.5 branch already." in read(answer_page.render(hunt, reports)).one("main").text)


# --- the piece that was found against the rest --------------------------------------------

def test_the_split_bar_is_the_piece_inside_against_the_rest_of_the_window(states):
    page = page_of(states["many"])
    bar = page.one("div", "split")
    parts = bar.all("i")
    check("two parts, each exactly as wide as its share of the window",
          [p.attrs["style"] for p in parts] == ["width:81.32%", "width:18.68%"], [p.attrs["style"] for p in parts])
    check("with no figure printed inside: the key has them", [p.text for p in parts] == ["", ""])
    key = page.one("p", "split-k").text
    check("the key names the piece as the report names it, and the rest in words",
          "collection_load, 0.9 s, 81%" in key and "the rest of the launch, 0.2 s, 19%" in key, key)
    check("and where it was measured", key.endswith("measured in round 1, median of 5 launches"), key)
    check("the exact figures are a tooltip away, by keyboard too",
          parts[0].attrs["tabindex"] == "0" and parts[0].attrs["data-tip"].split("\n")
          == ["collection_load", "923.80 ms", "81.3% of the launch", "median of 5 launches, round 1"])
    hero = page.one("article", "ans-h")
    check("it is drawn in the answer's own tile, under its words",
          any(b is bar for b in hero.all("div", "split")) and hero.one("div", "piece") is not None)


def marked_state(state, prefix="AGENTTMP_"):
    """The state with its piece a temporary marker of the agent's: the row
    the verdict's `inside` names carries the prefix, in the reports too."""
    hunt, reports = copy.deepcopy(state)
    hunt["verdict"]["inside"]["location"] = f"{prefix}collection_load"
    swap = json.dumps("collection_load"), json.dumps(f"{prefix}collection_load")
    return hunt, {n: json.loads(json.dumps(r).replace(*swap)) if r is not None else None for n, r in reports.items()}


@pytest.mark.parametrize("lang, head, marked", [
    ("en", "Most of the launch is one screen being built: collection_load takes 0.9 s of the 1.1 s launch",
     "what the agent marked, 0.9 s, 81%"),
    ("ru", "Most of the launch is one screen being built: collection_load takes 0.9 s of the 1.1 s launch",
     "то, что отметил агент, 0,9 с, 81 %"),
])
def test_a_temporary_marker_is_never_the_headlines_name(states, lang, head, marked):
    """#1721: the agent's own marker, put in for a round and taken out of
    the code before it closed, headed the page. No cause takes its name
    either, since a cause's own time is not the marker's: the summary heads
    the page, and the bar says what the agent marked."""
    with i18n.use(lang):
        page = page_of(marked_state(states["many"]))
    check("the summary's first sentence is the head", page.one("h1").text == head, page.one("h1").text)
    key = page.one("p", "split-k").text
    check("the bar says what the agent marked, with its time and share", key.startswith(marked), key)
    tip = page.one("div", "split").all("i")[0].attrs["data-tip"].split("\n")
    check("and so does its tooltip", marked.startswith(tip[0] + ", 0"), tip)
    causes = [c["title"] for c in states["many"][0]["verdict"]["causes"]]
    check("the marker is in neither, nor is a cause given the marker's time",
          "AGENTTMP_" not in page.one("h1").text + key + tip[0]
          and not any(where in page.one("h1").text + key for where in ("CollectionAdapter", *causes)))


def test_a_project_s_own_prefix_is_a_temporary_marker_too(states):
    hunt, reports = marked_state(states["many"], prefix="TMPMARK_")
    for r in reports.values():
        if r is not None:
            r.setdefault("markers", {})["prefix"] = "TMPMARK_"
    page = page_of((hunt, reports))
    check("the report's prefix is the one the marker carries",
          not page.one("h1").text.startswith("Cause:")
          and page.one("p", "split-k").text.startswith("what the agent marked"), page.one("h1").text)


def test_no_split_bar_without_a_piece_that_is_a_part_of_the_window(states):
    hunt, reports = changed(states["many"])
    del hunt["verdict"]["inside"]
    check("none when the verdict names no piece", not read(answer_page.render(hunt, reports)).all("div", "split"))
    check("none when its report is gone", not page_of(changed(states["gone"], inside={"report": 2, "location": "AGENTTMP_find_item"})).all("div", "split"))
    hunt, reports = changed(states["many"])
    reports[1]["markers"]["rows"][0]["total_ms"] = 5000.0
    check("none when the row is longer than the window: it is no part of it",
          not read(answer_page.render(hunt, reports)).all("div", "split"))
    hunt, reports = changed(states["many"], inside=["collection_load"])
    check("and none for an `inside` that does not read", not read(answer_page.render(hunt, reports)).all("div", "split"))


def test_a_small_part_is_as_narrow_as_its_share():
    bar = read(kit.split([{"value": 970, "figure": "1.0 s", "name_html": "<code>a</code>", "tip": ["a"]},
                          {"value": 30, "figure": "30 ms", "name_html": "the rest"}], "measured in round 1"))
    thin = bar.all("i", "s-b")[0]
    check("a part of 3% is 3% of the bar wide, with no figure to widen it",
          thin.attrs["style"] == "width:3.00%" and thin.text == "", thin.attrs)
    check("and none is focusable without exact figures to show", "tabindex" not in thin.attrs)
    check("the key still says it", "the rest, 30 ms, 3%" in bar.one("p").text, bar.one("p").text)


# --- the causes, a tile each -------------------------------------------------------------------

def test_a_cause_is_a_tile_with_where_what_to_do_and_what_to_expect(states):
    hunt, _ = states["many"]
    page = page_of(states["many"])
    section = page.one("section", id="causes")
    check("a section, named by its heading", section.one("h2").text == "What it found, and what to do"
          and section.attrs["aria-labelledby"] == section.one("h2").attrs["id"])
    rows = rows_of(page)
    check("the causes in the order the agent gave them, then what belongs to none",
          list(rows) == ["cause-1", "cause-2", "cause-3", "more-1"], list(rows))
    cause = hunt["verdict"]["causes"][1]
    row = rows["cause-2"]
    check("the title is the verdict's, and names its tile", row.one("h3").text == cause["title"]
          and row.attrs["aria-labelledby"] == row.one("h3").attrs["id"])
    check("what happens is its mechanism, a name in backticks as code",
          row.one("p", "c-said").text == cause["mechanism"].replace("`", "")
          and [c.text for c in row.one("p", "c-said").all("code")] == ["find", "update"])
    check("every place in the code, each on a line of its own, whole", places_of(cell(row, "Where")) == cause["where"])
    check("read file first: the file with its lines in ink, then the folders it is in",
          [c.text for c in cell(row, "Where").all("code")] == ["StoreRepository.kt:30", "StoreRepository.kt:61"]
          and [s.text for s in cell(row, "Where").all("span", "at-in")]
          == ["feature/collection/src/main/java/com/example/app/data/"] * 2)
    check("what to do is its fix", cell(row, "What to do").text == cause["fix"].replace("`", ""))
    check("each value is said with its name", [d.one("dt").text for d in row.one("dl", "do").all("div")]
          == ["Where", "What to do", "Expected back"])
    check("and Details opens the tile in place, with script switched off too",
          row.one("details", "more").one("summary").text == "DetailsLess")
    said = page.one("article", "ans-h").one("p", "found-said").text
    check("the line under the heading counts them and says which figures are whose",
          said == "3 causes, in the order the agent gave them. The last tile is a change that is not tied to one "
                  'cause. A figure in large type was measured. "Expected back" is the agent\'s estimate of what the '
                  "change wins.", said)


def test_a_cause_carries_no_level(states):
    """A level is worked out by the engine from measurements; a cause has the
    figures the agent gave."""
    for name in ("many", "one", "long", "gone"):
        page = page_of(states[name])
        pills = page.all("span", "st")
        check(f"{name}: no pill is in a status colour: the estimates' are plain",
              all("plain" in p.attrs["class"] and not LEVELS & set(p.attrs["class"].split()) for p in pills),
              [p.attrs for p in pills])
        for node in rows_of(page).values():
            check(f"{name}: no level's icon in a cause's tile or under its Details, and no level's tint",
                  not node.all("svg", "ico") and not {"lv-red", "lv-yellow", "lv-green", "lv-grey"}
                  & set(node.attrs["class"].split()))


def test_what_was_measured_and_what_was_estimated_never_look_the_same(states):
    page = page_of(states["many"])
    rows = rows_of(page)
    cost = rows["cause-1"].one("div", "num-row")
    check("what it costs is the figure in large type, said to be measured, with what it measures",
          cost.one("span", "n-big").text == "223 ms"
          and cost.one("span", "of").text == "measured: of the main thread's own work, as inflate measured it", cost.text)
    big = rows["cause-2"].one("span", "n-big")
    check("a range as it was given",
          big.text == "62 to 66 ms" and not big.all("span")
          and rows["cause-2"].one("span", "of").text == "measured: the main thread spent waiting")
    back = cell(rows["cause-1"], "Expected back")
    check("what is expected back is a chip of its own, called an estimate beside it, and never large",
          back.one("span", "est").text == "120 to 160 ms"
          and back.text == "120 to 160 msestimate"
          and not back.all("span", "n-big") and not back.all("b"), back.text)
    check("and that it is an estimate is said there alone, not again under the card's Details (#1632)",
          "Expected back" not in panel_of(page, "cause-1").one("div", "more-txt").text)
    check("one number of the agent's reads as an estimate",
          cell(rows["cause-2"], "Expected back").one("span", "est").text == "about 60 ms")
    bare = rows["cause-3"]
    check("a cause with neither shows neither", not bare.all("div", "num-row") and cell(bare, "Expected back") is None)
    check("and one with no fix says nothing of one", cell(bare, "What to do") is None)


@pytest.mark.parametrize("value, said", [
    (223, "223 ms"), ([120, 160], "120 to 160 ms"), (1150, "1.15 s"), ([800, 1200], "0.8 to 1.2 s"),
    ([1000, 1400], "1 to 1.4 s"), (0.4, "0.4 ms"), (60, "60 ms"), (0, "0 ms"), ([62, 62], "62 ms"), (12400, "12.4 s")])
def test_a_figure_of_the_agents_is_kept_as_exact_as_it_was_given(value, said):
    check(f"{value} reads {said}", answer_page._hum(answer_page._span(value)) == said,
          answer_page._hum(answer_page._span(value)))


@pytest.mark.parametrize("value", ["300", None, [1], [3, 2], [1, 2, 3], -1, True, float("nan"), {"low": 1}])
def test_a_figure_that_does_not_read_is_left_out(value):
    check(f"{value!r} is no figure", answer_page._span(value) is None)


def test_the_suggestions_are_the_tiles_after_the_causes(states):
    hunt, _ = states["many"]
    page = page_of(states["many"])
    row = rows_of(page)["more-1"]
    check("named by what it is", row.one("h3").text == "A change not tied to one cause"
          and row.one("p", "c-said").text == "It belongs to no single cause above. One change like this can answer "
                                             "several of them at once.")
    check("the change is the suggestion's, with what it is expected to win",
          cell(row, "What to do").text == hunt["verdict"]["suggestions"][0]["fix"]
          and cell(row, "Expected back").one("span", "est").text == "600 to 800 ms")
    check("it names no place", cell(row, "Where") is None)
    check("and, under its Details, that it stands on no measurement of its own, with no chart",
          panel_of(page, "more-1").one("div", "more-txt").text
          == "It belongs to no single cause above. One change like this can answer several of them at once."
             "It cites no measurement of its own."
          and not row.all("div", "chart") and not row.one("div", "cause-h").all("p"))
    two = page_of(changed(states["many"], suggestions=[{"fix": "One."}, {"fix": "Another.", "expected_ms": 5},
                                                       {"expected_ms": 5}, "x"]))
    check("several are told apart, and what is no suggestion is left out",
          [r.one("h3").text for k, r in rows_of(two).items() if k.startswith("more")]
          == ["A change not tied to one cause (1 of 2)", "A change not tied to one cause (2 of 2)"])
    check("and the line under the heading counts them",
          "The last 2 tiles are changes that are not tied to one cause." in two.one("p", "found-said").text)


# --- the evidence -------------------------------------------------------------------------

def test_details_shows_the_rows_a_cause_cites_from_the_round_they_were_measured_in(states):
    hunt, reports = states["many"]
    page = page_of(states["many"])
    panel = panel_of(page, "cause-1")
    check("Details is the tile's own fold, under the title that names the tile",
          rows_of(page)["cause-1"].attrs["aria-labelledby"] == "t-cause-1"
          and rows_of(page)["cause-1"].one("h3").text == hunt["verdict"]["causes"][0]["title"])
    check("how it happens, and how sure the agent is, its words a sentence of their own",
          panel.one("div", "more-txt").text
          == panel.one("p", "c-said").text + "How sureConfident. Five launches in each of two rounds, within 10% of each other.")
    check("how it happens is the card's Details, not its face",
          not rows_of(page)["cause-1"].one("div", "cause-h").all("p", "c-said"))
    rows = chart_rows(panel)
    check("one bar per row cited, in the order cited", list(rows) == ["inflate", "AGENTTMP_bind_item_cards"], list(rows))
    check("a detector's row says its round and the check it is a row of, in the report's plain words",
          rows["inflate"]["subs"] == ['round 1 · the check "Heavy work on the main thread"', "com.example.app"],
          rows["inflate"]["subs"])
    check("drawn by the column the report judges it by, with a dot per launch, launches on one spot one dot",
          rows["inflate"]["figure"] == "223 ms" and rows["inflate"]["dots"] == 5
          and len(rows["inflate"]["tip"][2].split(" · ")) == 5, rows["inflate"])
    marker = rows["AGENTTMP_bind_item_cards"]
    check("a marker's row says it is one of the agent's, from its round",
          marker["subs"][0] == "round 2 · a temporary marker", marker["subs"])
    check("and is drawn by the time between its two ends, its own work a tooltip away",
          marker["figure"] == "237 ms" and marker["dots"] == 5
          and "of that, its own work: 38.40 ms" in marker["tip"], marker)
    check("the figures are the reports', not copied into the record",
          "236.9" not in json.dumps(hunt) and reports[2]["markers"]["rows"][0]["total_ms"] == 236.9)
    check("the key under the chart", panel.one("p", "key").text == "medianeach launch")
    own = chart_rows(panel_of(page, "cause-2"))["main"]
    check("a name the project gave a marker is told from a temporary one",
          own["subs"][0] == 'round 1 · the check "Threads waiting for each other"', own["subs"])
    hunt, reports = changed(states["many"], causes=[{"title": "T", "where": ["a.kt:1"], "evidence": [
        {"report": 1, "location": "collection_load"}, {"report": 1, "location": "inflate"}]}])
    rows = chart_rows(panel_of(read(answer_page.render(hunt, reports)), "cause-1"))
    check("one of the project's own markers says so", rows["collection_load"]["subs"][0]
          == "round 1 · one of the project's own markers", rows["collection_load"]["subs"])


def test_a_report_deleted_since_says_so_in_words_and_the_page_is_still_written(states):
    page = page_of(states["gone"])
    panel = panel_of(page, "cause-1")
    check("the row whose report is there is still drawn", list(chart_rows(panel)) == ["inflate"])
    gone = [p.text for p in panel.all("p", "gone")]
    check("the other says, in words, that it cannot be shown and why",
          gone == ["Cited from round 2, AGENTTMP_bind_item_cards, and it cannot be shown any more: report 2 is not "
                   "one of this investigation's reports (it has 1)."], gone)
    trust = fold(page, "How sure the agent is")
    said = [(li.one("b").text, li.one("p").text) for li in trust.one("ul", "quiet-list").all("li")]
    check("what echolot looked at says how many are gone, and that they were there when it closed",
          said[0] == ("Some measurements it cites cannot be shown",
                      "The answer points at 6 rows of this investigation's reports. 2 of them are not in the "
                      "reports on disk any more. They were there when the investigation closed: the answer was "
                      "checked against them then."), said[0])
    rounds = fold(page, "How it got there, round by round")
    check("the rounds are the reports that are there", [li.all("b")[0].text for li in rounds.one("ol").all("li")] == ["Round 1"])
    about = dict((d.one("dt").text, d.one("dd").text) for d in fold(page, "About this investigation").one("dl").all("div"))
    check("and the record still knows how many were filed",
          about["Rounds"] == "1 round, 5 recordings in all. 2 reports were filed, and 1 of them is no longer on disk",
          about["Rounds"])
    hunt, _ = states["gone"]
    none = read(answer_page.render(hunt, {}))
    check("with every report gone the page is written all the same",
          len(rows_of(none)) == 4 and not none.all("div", "chart") and not none.all("div", "split")
          and "this investigation has no archived reports" in panel_of(none, "cause-1").text)


def test_a_report_that_does_not_read_and_a_citation_that_does_not(states):
    hunt, reports = copy.deepcopy(states["many"])
    reports[2] = None
    hunt["verdict"]["causes"][2]["evidence"] = ["inflate", {"report": 1, "location": "no such row"}]
    page = read(answer_page.render(hunt, reports))
    check("a report filed and unreadable is said as that, in the panel",
          "report 2 is filed but does not read as a report" in panel_of(page, "cause-1").text)
    rounds = fold(page, "How it got there, round by round")
    check("and in its round", rounds.one("ol").all("li")[1].text
          == "Round 2Its report is on disk and does not read as a report.")
    said = [p.text for p in panel_of(page, "cause-3").all("p", "gone")]
    check("a citation that is none, and one of a row that is not there, each in a sentence",
          said == ["A measurement this cause cites cannot be shown: it does not read as a citation.",
                   'Cited from round 1, no such row, and it cannot be shown any more: report 1 has no row at "no such '
                   'row", in any detector or among its markers.'], said)
    reports[1]["detectors"][8]["rows"][0]["spread"] = ["not", "a", "spread"]
    hunt["verdict"]["causes"][2]["evidence"] = [{"report": 1, "detector": reports[1]["detectors"][8]["id"],
                                                 "location": reports[1]["detectors"][8]["rows"][0]["location"]}]
    said = [p.text for p in panel_of(read(answer_page.render(hunt, reports)), "cause-3").all("p", "gone")]
    check("a row that is there and whose figures do not read is said as that",
          len(said) == 1 and said[0].endswith("the row is in the report and its figures do not read."), said)
    check("a detector the report does not list is named by its id", answer_page._source({}, "some_check", "x") == "some_check")
    hunt["verdict"]["causes"][2]["evidence"] = []
    check("a cause that cites nothing says so",
          "The answer cites no measurement for this cause." in panel_of(read(answer_page.render(hunt, reports)), "cause-3").text)


def test_a_russian_page_says_why_a_citation_cannot_be_shown_in_russian(states):
    """#1639: on a Russian answer page the row «Приведено из раунда 1, …»
    gave its reason in echolot's English, "report 1: monitor_contention has
    no row at "main" — it is silent in that report". The page says it
    through the catalogs; the English it stands for stays as it is."""
    from echolot.pages import i18n
    hunt, reports = copy.deepcopy(states["many"])
    silent = next(d for d in reports[1]["detectors"] if not d.get("rows"))["id"]
    hunt["verdict"]["causes"][2]["evidence"] = [{"report": 1, "detector": silent, "location": "DiskReader"},
                                                {"report": 1, "location": "no such row"}]
    with i18n.use("ru"):
        said = [p.text for p in panel_of(read(answer_page.render(hunt, reports)), "cause-3").all("p", "gone")]
    check("each reason in Russian, names as they are", said == [
        f"Приведено из раунда 1, DiskReader, и показать это больше нельзя: в отчёте 1 у проверки {silent} нет строки "
        "DiskReader "
        "— в том отчёте она ничего не нашла.",
        "Приведено из раунда 1, no such row, и показать это больше нельзя: в отчёте 1 нет строки no such row ни в "
        "одной проверке, ни среди меток."], said)
    left = [re.sub(rf"{silent}|DiskReader|no such row", "", s) for s in said]
    check("no English left in those rows", not any(re.search(r"[A-Za-z]", s) for s in left), left)
    _, why = verdict_mod.rows_at(reports, hunt["verdict"]["causes"][2]["evidence"][0])
    check("the reason itself is the English it was", why == f'report 1: {silent} has no row at "DiskReader" — it is '
          "silent in that report", why)


def test_a_citation_of_a_report_with_no_checks_says_so_in_either_language():
    """#1639: a report that lists no check at all, and a citation that names
    one: its reason says the report has none, in English and in Russian."""
    from echolot.pages import i18n
    _, why = verdict_mod.rows_at({1: {"detectors": []}}, {"report": 1, "detector": "anr", "location": "DiskReader"})
    check("in English, as the hunt's check writes it", why == "report 1 has no detector anr (it has none)"
          and i18n.said(why, "en") == why, why)
    check("in Russian, on a Russian page", i18n.said(why, "ru") == "в отчёте 1 нет проверки `anr`, как и других проверок",
          i18n.said(why, "ru"))


# --- the states -----------------------------------------------------------------------------

def test_one_cause(states):
    page = page_of(states["one"], again=fx.AGAIN)
    check("one tile", list(rows_of(page)) == ["cause-1"])
    check("said as one", page.one("p", "found-said").text.startswith(
        "One cause. A figure in large type was measured."))
    check("the summary stands under the head as the agent wrote it",
          page.one("p", "lead").text.endswith("Three things inside it cost the most."))
    check("no tile for lists the verdict does not have",
          folds_of(page) == ["How sure the agent is", "How it got there, round by round", "About this investigation"])
    check("and its Details opens it in place", rows_of(page)["cause-1"].one("details", "more") is not None
          and not page.all("dialog", "peek"))


def test_a_verdict_with_no_cause_is_a_result_and_is_said_plainly(states):
    page = page_of(states["nothing"], again=fx.AGAIN)
    main_text = page.one("main").text
    check("the summary is the headline, and a summary of one sentence has nothing under it",
          page.one("h1").text == "Nothing stands out: the launch is spread thin over many small pieces of work"
          and not page.all("p", "lead"))
    check("it is finished, like any other", top(page)[0].text == "Investigation finished")
    check("said plainly, as a result", page.one("section").one("h2").text == "No cause found"
          and "That is a result, not a failure" in main_text)
    check("what was looked at is shown at once, not under a fold",
          [h.text for h in page.one("section").all("h3")] == ["Ruled out", "Also measured"]
          and not any(d.one("summary").text.startswith("What was ruled out") for d in page.all("details")))
    check("each line as the agent wrote it", [li.text for li in page.one("section").all("li")]
          == fx.VERDICT["ruled_out"] + fx.VERDICT["also_measured"])
    check("no table, no panel, and nothing to check again",
          not page.all("div", "tb") and not page.all("dialog") and not page.all("template")
          and not page.all("div", id="check-again"))
    trust = fold(page, "What echolot looked at itself")
    check("with no cause there is nothing to be sure of: the fold is what echolot looked at, and the count is still said",
          "The agent says it added no temporary markers, and echolot found none in the sources when the "
          "investigation closed." in trust.text, trust.text)


def test_an_investigation_closed_with_a_text_shows_the_text_and_its_rounds(states):
    page = page_of(states["text"], again=fx.AGAIN)
    check("finished", top(page)[0].text == "Investigation finished")
    check("the first sentence of the text is the headline",
          page.one("h1").text == "The first screen waits for the whole collection to be built")
    check("the rest of its first paragraph under it", page.one("p", "lead").text
          == "Inflating every item card on the main thread costs about 0.2 s, and a lock in StoreRepository about 60 ms more.")
    main_text = page.one("main").text
    check("the paragraphs after it", "Build only the cards that fit the screen first." in main_text)
    check("and why there is no table", "closed with a text and no structured answer" in main_text
          and not page.all("div", "tb") and not page.all("dialog"))
    check("the rounds are there, and nothing about how sure an agent is",
          [d.one("summary").text for d in page.all("details")]
          == ["Details", "Details", "How it got there, round by round", "About this investigation"])
    check("why there is no table is the head's Details",
          "closed with a text and no structured answer" in page.one("article", "ans-h").one("details").text)
    check("the change can be checked", page.one("pre", "cmd-t").text == fx.AGAIN)


def test_an_open_investigation_shows_its_rounds_as_its_progress(states):
    from datetime import datetime, timezone

    page = page_of(states["open"], again=fx.AGAIN)
    state = top(page)
    check("in progress, with the rounds so far",
          state[0].text == "Investigation in progress" and state[1].text == "2 rounds so far")
    check("the question is the headline", page.one("h1").text == fx.QUESTION)
    check("no answer is claimed", page.one("p", "lead").text.startswith("No answer yet."))
    section = page.one("section")
    check("the rounds are on the page itself, not under a fold",
          section.one("h2").text == "The rounds so far" and [li.all("b")[0].text for li in section.one("ol").all("li")]
          == ["Round 1", "Round 2"] and not section.inside("details"))
    check("nothing to check again, nothing to open, and only the fold about it and what a round is",
          not page.all("div", id="check-again") and not page.all("dialog")
          and [d.one("summary").text for d in page.all("details")] == ["Details", "About this investigation"]
          and section.one("details").one("p").text.startswith("One round is one pass of the same loop"))
    about = dict((d.one("dt").text, d.one("dd").text) for d in page.one("dl", "props").all("div"))
    # A day as people say it, in UTC in a file, the year only where it is another (#1786).
    year = "" if datetime.now(timezone.utc).year == 2026 else " 2026"
    check("when it was last worked on, and no closing",
          about["Last worked on"] == f"2 March{year}, 09:16 UTC" and "Closed" not in about, about)
    empty = page_of(states["open-empty"])
    check("before the first round it says so", top(empty)[1].text == "no round yet"
          and "No round is on record yet." in empty.one("section").text and not empty.all("ol"))
    check("and the top bar has only what is known", empty.one("span", "crumb").text == "coldStart")


def test_rounds_it_recorded_nothing_for_are_not_called_its_work(states):
    """An agent that answers from the recordings behind the report it was
    handed files them as round 1 and records nothing; the page said "1
    round" all the same (#823). Nothing ran `collect` in it, and the page
    says that instead."""
    hunt, reports = copy.deepcopy(states["many"])
    hunt["collects"] = 0
    page = read(answer_page.render(hunt, {1: reports[1]}))
    check("beside the state, no new recording in place of a count of rounds",
          top(page)[1].text == "no new recording · 18 min 35 s", [s.text for s in top(page)])
    rounds = fold(page, "How it got there, round by round")
    said = rounds.all("p")[0].text
    check("the rounds say what they read", said.startswith(
        "Nothing was recorded in this investigation: its round read recordings made before it opened, or outside "
        "it."), said)
    check("and the round itself is still there, the evidence the answer cites",
          [li.all("b")[0].text for li in rounds.one("ol").all("li")] == ["Round 1"])
    about = dict((d.one("dt").text, d.one("dd").text) for d in fold(page, "About this investigation").one("dl").all("div"))
    check("about it, the recordings are counted and none is its own",
          about["Rounds"].startswith("1 round, 5 recordings in all, none of them recorded in this investigation: "
                                     "they were made before it opened, or outside it"), about["Rounds"])
    hunt, reports = copy.deepcopy(states["open"])
    hunt["collects"] = 0
    page = read(answer_page.render(hunt, reports))
    said = page.one("section").all("p")[0].text
    check("an open one has recorded nothing yet", top(page)[1].text == "no new recording yet"
          and said.startswith("Nothing was recorded in this investigation: its 2 rounds read"), said)
    hunt, reports = copy.deepcopy(states["many"])
    hunt["collects"] = 1
    check("one recording in it, and the rounds are counted as they were",
          top(read(answer_page.render(hunt, reports)))[1].text == "2 rounds · 18 min 35 s")
    del hunt["collects"]
    check("and a record that does not count them claims nothing",
          top(read(answer_page.render(hunt, reports)))[1].text == "2 rounds · 18 min 35 s")


def test_an_investigation_left_unfinished_says_so(states):
    page = page_of(states["left"])
    check("its state", top(page)[0].text == "Investigation left unfinished")
    check("why there is no answer", page.one("p", "lead").text
          == "It was left without an answer: the next question was opened before this one was closed.")
    check("and what it went through", page.one("section").one("h2").text == "The rounds it went through"
          and len(page.one("section").one("ol").all("li")) == 1)
    hunt, reports = copy.deepcopy(states["left"])
    hunt["status"] = "paused"
    check("a status this version does not know claims nothing",
          read(answer_page.render(hunt, reports)).one("p", "lead").text == "It has no answer on record.")


def test_long_names_and_long_places_are_kept_whole(states):
    hunt, _ = states["long"]
    cause = hunt["verdict"]["causes"][0]
    text = answer_page.render(*states["long"])
    page = read(text)
    row = rows_of(page)["cause-1"]
    check("the title whole", row.one("h3").text == cause["title"])
    check("each place whole: nothing is cut", places_of(cell(row, "Where")) == cause["where"])
    lines = cell(row, "Where").all("span", "at-l")
    check("the file is what stands first, however long its name",
          [line.one("code", "at").text for line in lines]
          == ["CollectionItemCardAdapterWithAVeryLongNameThatHasNoSlashToBreakAt.kt:41-58", "CollectionAdapter.kt:41-58"])
    check("the folders may break after every slash",
          all(len(line.one("span", "at-in").all("wbr")) == line.one("span", "at-in").text.count("/") for line in lines))
    check("a break is offered after the slash, not before it", "main/<wbr>java/<wbr>com" in text)


def test_a_record_edited_by_hand_still_gives_a_page(states):
    """A field of the wrong kind is left out; nothing fails."""
    _, reports = states["many"]
    odd = {"n": "three", "question": 7, "status": "concluded", "opened_at": "yesterday", "closed_at": 5,
           "reports": "many", "scenario": ["x"],
           "verdict": {"summary": ["no"], "inside": "collection_load", "causes": [
               "x", {"title": 5, "where": "a.kt", "mechanism": ["m"], "fix": 9, "cost_ms": "1.2 s", "cost_of": 4,
                     "expected_ms": [5, 1], "confidence": 3, "confidence_why": {}, "evidence": "inflate"},
               {"title": "A real one", "where": ["a.kt:1", 5, ""], "evidence": [{"report": 1, "location": "inflate"}]}],
               "suggestions": {"fix": "x"}, "ruled_out": "all of it", "also_measured": [5, "", "one line"]},
           "verdict_check": {"cleanup": "removed", "cited": "six"}}
    page = read(answer_page.render(odd, reports))
    rows = rows_of(page)
    check("the causes that are objects are tiles", [r.one("h3").text for r in rows.values()] == ["(no title)", "A real one"])
    check("with the places that read", [c.text for c in cell(rows["cause-2"], "Where").all("code")] == ["a.kt:1"])
    check("and what did not read is left out", not rows["cause-1"].all("div", "num-row")
          and cell(rows["cause-1"], "Expected back") is None and not page.all("div", "split"))
    check("the lists keep the lines that are text",
          [li.text for li in fold(page, "What was ruled out, and what else was measured").all("li")] == ["one line"])
    for hunt, held in (({}, {}), ({"status": "concluded"}, {}), ({"verdict": {}}, reports),
                       ({"status": "open", "question": "q"}, {1: {}, 2: {"window": 5, "markers": [], "summary": "x"}}),
                       ({"verdict": {"causes": []}, "status": "concluded"}, {1: {"detectors": None}})):
        text = answer_page.render(hunt, held)
        check(f"{str(hunt)[:40]}: a page, one headline, nothing that points outside",
              len(read(text).all("h1")) == 1 and not outside(text))


# --- the folds ------------------------------------------------------------------------------

def test_how_it_got_there_is_read_from_each_rounds_report(states):
    page = page_of(states["many"])
    rounds = fold(page, "How it got there, round by round")
    items = rounds.one("ol", "timeline").all("li")
    check("a round per report, the oldest first", [li.all("b")[0].text for li in items] == ["Round 1", "Round 2"])
    check("when its report was written, from when the investigation opened",
          [li.one("span", "when").text for li in items] == ["after 1 min 17 s", "after 7 min 37 s"])
    cards = [li.one("div", "repcard") for li in items]
    check("the window, the recordings, how many checks found something, the agent's markers",
          [c.all("p")[0].text for c in cards]
          == ["The launch takes 1.1 s · 5 launches recorded · 5 of 16 checks found something · no temporary markers in the app",
              "The launch takes 1.1 s · 5 launches recorded · 5 of 16 checks found something · 2 temporary markers in the app"],
          [c.all("p")[0].text for c in cards])
    check("how much of the main thread's window the rows name, as the report holds it",
          cards[0].one("div", "meter-h").text == "Main thread time the checks explain42%"
          and cards[0].one("div", "meter").one("i").attrs["style"] == "width:42.0%")
    check("and which of its rows the answer cites",
          [c.all("p")[1].text for c in cards]
          == ["The answer cites 4 rows of this round: collection_load, inflate, main, TextLayout:initLayout.",
              "The answer cites 2 rows of this round: AGENTTMP_bind_item_cards, AGENTTMP_find_item."],
          [c.all("p")[1].text for c in cards])
    hunt, reports = copy.deepcopy(states["open"])
    del reports[1]["generated_at"], reports[1]["window"]["main_thread"]["in_rows_pct"], reports[1]["markers"]["prefix"]
    del reports[2]["markers"]["in_trace"]
    reports[1]["runs"] = 1
    reports[1]["traces"] = reports[1]["traces"][:1]
    items = read(answer_page.render(hunt, reports)).one("ol").all("li")
    check("what a report does not hold is left out, not guessed",
          items[0].one("span", "when").text == "" and not items[0].all("div", "meter")
          and items[0].one("p").text == "The launch takes 1.1 s · 1 launch recorded · 5 of 16 checks found something")
    check("an older report's markers are counted from its rows",
          items[1].one("p").text.endswith("2 temporary markers in the app"))


def test_how_sure_is_the_agents_words_and_what_echolot_looked_at_itself(states):
    page = page_of(states["many"])
    trust = fold(page, "How sure the agent is")
    said = [(li.all("b")[0].text, li.one("p").text) for li in trust.one("ul", "sure").all("li")]
    # Nothing was recorded before the change: the agent's word is about what
    # a place costs, and that it is what changed is echolot's "not measured".
    changed = " That it is what changed: not measured, with nothing recorded to set it against."
    check("per cause, the agent's own word and why",
          said == [("Every item card is inflated on the main thread, one after another",
                    "That it costs this: Confident. Five launches in each of two rounds, within 10% of each other."
                    + changed),
                   ("The main thread waits for a lock the store holds",
                    "That it costs this: Likely. The wait is measured; that the snapshot removes all of it is "
                    "not." + changed),
                   ("Text is laid out again for every card", "That it costs this: The agent did not say."
                    + changed)], said)
    check("the agent's word has no level's icon", not trust.one("ul", "sure").all("svg"))
    seen = [(li.one("b").text, li.one("p").text) for li in trust.one("ul", "quiet-list").all("li")]
    check("then what echolot looked at: the rows cited, and the markers in the code",
          seen == [("Every measurement it cites is in the reports",
                    "The answer points at 6 rows of this investigation's reports, and all of them are there."),
                   ("Nothing was left in the code",
                    "The agent says it removed its temporary markers, and echolot found none in the sources when "
                    "the investigation closed.")], seen)
    hunt, reports = copy.deepcopy(states["one"])
    for cause in hunt["verdict"]["causes"]:
        cause.pop("confidence"), cause.pop("confidence_why")
    check("an agent that did not say is said not to have",
          "The agent did not say how sure it is of what it found." in fold(read(answer_page.render(hunt, reports)),
                                                                           "How sure the agent is").text)


def test_the_page_says_what_the_build_was_set_against(states):
    """With no reference the causes are where the build spends its time, and
    the page says so under the headline whatever the summary's words; with
    one, it names the reference; a record from before the field says neither
    (#538)."""
    def against(page):
        return [p.text for p in page.all("p") if p.text.startswith(("No reference.", "Set against"))]

    said = against(page_of(states["many"]))
    check("no reference, said under the headline in a line", said == [
        "No reference. The causes are where it spends its time; none is shown to be what changed."], said)
    check("and at length under the head's Details",
          page_of(states["many"]).one("article", "ans-h").one("details").all("p")[0].text
          == "Nothing was recorded before the change to set this build against, so the causes are "
          "where it spends its time. None of them is shown to be what changed: a set of an earlier build, "
          "recorded under the investigation, would.")
    said = against(page_of(states["nothing"]))
    check("with no cause, no reference stands alone: there are no causes to say it of",
          said == ["No reference."], said)
    hunt, reports = changed(states["many"], against={"report": 1, "what": "the release before, 4.1"})
    hunt["verdict_check"]["against"] = 1
    page = page_of((hunt, reports))
    check("a reference, named", against(page) == [
        "Set against report 1, the release before, 4.1: the causes are what changed since then."], against(page))
    sure = [li.one("p").text for li in fold(page, "How sure the agent is").one("ul", "sure").all("li")]
    check("and the agent's confidence is about the change, as it gave it",
          sure[0] == "Confident. Five launches in each of two rounds, within 10% of each other.", sure)
    # The reference in echolot's own words, which an investigation opened from
    # a page hands the agent to copy (`verdict.reference_what`): the page names
    # the report before it, and when the report says it was written, as people
    # say a day (#1722, #1736).
    from datetime import datetime, timedelta, timezone

    from echolot.pages import i18n
    hunt, reports = changed(states["many"], against={"report": 1, "what": verdict_mod.reference_what(
        "2026-12-09 08:31 CET")})
    hunt["verdict_check"]["against"] = 1
    reports[1]["generated_at"] = "2026-12-09T07:31:00+00:00"
    page = page_of((hunt, reports))
    check("in a file: the day, in UTC and named so", against(page) == [
        "Set against the report before it, report 1, from 9 December 2026, 07:31 UTC: the causes are what changed "
        "since then."] or against(page) == [
        "Set against the report before it, report 1, from 9 December, 07:31 UTC: the causes are what changed "
        "since then."], against(page))
    stamp = next(t for t in page.all("time") if t.text.startswith("9 December"))
    check("the moment itself on hover", stamp.attrs.get("title") == "2026-12-09T07:31:00+00:00", stamp.attrs)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    reports[1]["generated_at"] = now.isoformat()
    clock = now.astimezone().strftime("%H:%M")
    with i18n.use("ru"):
        said = [p.text for p in read(answer_page.render(hunt, reports, local_time=True)).all("p")
                if p.text.startswith("Сравнение")]
    check("served, in Russian: today, in local time, with no zone", said == [
        f"Сравнение с предыдущим отчётом 1, сегодня, {clock}: причины — то, что изменилось с тех пор."], said)
    reports[1]["generated_at"] = (now - timedelta(days=400)).isoformat()
    then = (now - timedelta(days=400)).astimezone()
    with i18n.use("ru"):
        said = [p.text for p in read(answer_page.render(hunt, reports, local_time=True)).all("p")
                if p.text.startswith("Сравнение")]
    check("another year's day names its year", said[0].startswith(
        f"Сравнение с предыдущим отчётом 1, от {then.day} ") and f" {then.year}, {then:%H:%M}:" in said[0], said)
    reports[1].pop("generated_at")
    check("a report that does not say when: the time the brief gave", against(page_of((hunt, reports))) == [
        "Set against the report before it, report 1, from 2026-12-09 08:31 CET: the causes are what changed since "
        "then."], against(page_of((hunt, reports))))
    hunt, reports = copy.deepcopy(states["many"])
    hunt["verdict_check"].pop("against")
    page = page_of((hunt, reports))
    check("a record from before the field says neither", against(page) == [], against(page))
    sure = [li.one("p").text for li in fold(page, "How sure the agent is").one("ul", "sure").all("li")]
    check("and its confidence reads as it did", sure[0].startswith("Confident. Five launches"), sure)


def test_after_which_change_is_said_in_the_pages_language(states):
    """#1744: the About row "After which change" held echolot's own words
    for `--since` in English on a Russian page, "what changed since the
    report before it, written 2026-12-09 08:31 CET", and "unknown" where
    there was no reference. The page says them in its language, with the day
    its reference was written as the answer's line says it; anyone else's
    words as they were written."""
    from echolot.pages import i18n

    def row(hunt, reports, code):
        with i18n.use(code):
            page = read(answer_page.render(hunt, reports))
        about = [dd.text for dt, dd in zip(page.all("dt"), page.all("dd"), strict=True)
                 if dt.text in ("After which change", "После какой правки")]
        return about[0] if about else None

    hunt, reports = copy.deepcopy(states["many"])
    hunt["since"], hunt["reference"] = verdict_mod.SINCE + verdict_mod.reference_what("2026-12-09 08:31 CET"), 1
    reports[1]["generated_at"] = "2026-12-09T07:31:00+00:00"
    check("in Russian", row(hunt, reports, "ru") in (
        "что изменилось после предыдущего отчёта, от 9 декабря, 07:31 UTC",
        "что изменилось после предыдущего отчёта, от 9 декабря 2026, 07:31 UTC"), row(hunt, reports, "ru"))
    check("and in English", row(hunt, reports, "en").startswith(
        "what changed since the report before it, from 9 December"), row(hunt, reports, "en"))
    hunt["since"] = verdict_mod.UNKNOWN
    check("no reference: unknown, in the page's words", row(hunt, reports, "ru") == "неизвестно",
          row(hunt, reports, "ru"))
    hunt["since"] = "the 2.4 release"
    check("anyone else's words as they were written", row(hunt, reports, "ru") == "the 2.4 release",
          row(hunt, reports, "ru"))

@pytest.mark.parametrize("claimed, left, title, said", [
    ("removed", {"markers": 3, "removable": 2, "lines": 2, "files": ["a.kt", "b.kt"], "prefix": "AGENTTMP_"},
     "Temporary markers are still in the code",
     "The agent says it removed its temporary markers, and echolot found 3 markers named AGENTTMP_… in 2 files when "
     "the investigation closed. The command echolot mark --remove takes out 2 of them."),
    (None, {"markers": 1, "removable": 0, "lines": 0, "files": ["a.kt"], "prefix": "PERF_"},
     "Temporary markers are still in the code",
     "Echolot found 1 marker named PERF_… in 1 file when the investigation closed."),
    ("removed", {"markers": 0, "removable": 0, "lines": 2, "files": ["a.kt"], "prefix": "AGENTTMP_"},
     "Temporary markers are still in the code",
     "The agent says it removed its temporary markers, and echolot found 2 lines tagged echolot:mark in 1 file when "
     "the investigation closed."),
    # A begin in the shape --apply writes, and its end folded onto the call it
    # wraps by hand: the press takes the begin and leaves the wrap (#703).
    ("removed", {"markers": 2, "removable": 2, "lines": 4, "files": ["a.kt"], "kept": ["a.kt:9"],
                 "prefix": "AGENTTMP_"},
     "Temporary markers are still in the code",
     "The agent says it removed its temporary markers, and echolot found 2 markers named AGENTTMP_… in 1 file when "
     "the investigation closed. The command echolot mark --remove takes out 2 of them. 1 line tagged echolot:mark "
     "has more on it than the marker, and echolot mark --remove leaves it: take the marker out by hand, at a.kt:9."),
    ("removed", {"markers": 0, "removable": 0, "lines": 0, "files": [], "kept": ["a.kt:5", "b.kt:2"],
                 "prefix": "AGENTTMP_"},
     "Temporary markers are still in the code",
     "The agent says it removed its temporary markers, and echolot found 2 lines tagged echolot:mark when the "
     "investigation closed, with more on them than the marker. The command echolot mark --remove leaves them: take "
     "the marker out by hand, at a.kt:5, b.kt:2."),
    ("left", fx.CLEAN, "The agent and echolot disagree about the markers",
     "The agent says it left temporary markers in the code, and echolot found none in the sources when the "
     "investigation closed."),
    (None, fx.CLEAN, "Nothing was left in the code",
     "echolot found no temporary markers in the sources when the investigation closed."),
])
def test_the_markers_echolot_counted_stand_beside_what_the_agent_said(states, claimed, left, title, said):
    hunt, reports = copy.deepcopy(states["one"])
    hunt["verdict"].pop("cleanup")
    if claimed:
        hunt["verdict"]["cleanup"] = claimed
    hunt["verdict_check"] = fx.check_of(hunt["verdict"], reports, left)
    last = fold(read(answer_page.render(hunt, reports)), "How sure the agent is").one("ul", "quiet-list").all("li")[-1]
    check(f"{claimed}, {left['markers']} left: {title}", (last.one("b").text, last.one("p").text) == (title, said),
          (last.one("b").text, last.one("p").text))
    check("a level of echolot's own has its icon", len(last.all("svg", "ico")) == 1)


def test_what_was_ruled_out_and_what_else_was_measured(states):
    page = page_of(states["many"])
    lists = fold(page, "What was ruled out, and what else was measured")
    check("two lists, each named", [h.text for h in lists.all("h3")] == ["Ruled out", "Also measured"])
    check("each line as the agent wrote it, in its order",
          [li.text for li in lists.all("li")] == fx.VERDICT["ruled_out"] + fx.VERDICT["also_measured"])
    only = page_of(changed(states["many"], ruled_out=[], also_measured=["a line\nand its second line"]))
    lists = fold(only, "What was ruled out, and what else was measured")
    check("an empty list is not shown, and a line break stays one",
          [h.text for h in lists.all("h3")] == ["Also measured"] and len(lists.one("li").all("br")) == 1)


def test_about_this_investigation(states):
    from datetime import datetime, timezone

    # In a file, a day as people say it, in UTC, the year only where it is another (#1758).
    YEAR = "" if datetime.now(timezone.utc).year == 2026 else " 2026"
    page = page_of(states["many"])
    about = [(d.one("dt").text, d.one("dd").text) for d in fold(page, "About this investigation").one("dl", "props").all("div")]
    check("what was asked, after which change, where and when, and where the files are",
          about == [("Asked", fx.QUESTION), ("After which change", "the 2.4 release"), ("Scenario", "coldStart"),
                    ("Opened", f"2 March{YEAR}, 09:00 UTC"), ("Closed", f"2 March{YEAR}, 09:18 UTC, after 18 min 35 s"),
                    ("Rounds", "2 rounds, 10 recordings in all"),
                    ("Files", "The reports of the rounds are in the folder reports beside this page. "
                              "echolot hunt --show 3 prints this investigation as text, and "
                              "echolot reflect --hunt 3 reports how the agent that worked in it went.")],
          about)
    check("the tiles that are one fold, in their order", folds_of(page)
          == ["How sure the agent is", "How it got there, round by round",
              "What was ruled out, and what else was measured", "About this investigation"])
    check("each closed until it is opened", all("open" not in t.one("details").attrs for t in page.all("article", "tech")))


@pytest.mark.parametrize("seconds, said", [(0, "0 s"), (45, "45 s"), (60, "1 min"), (1115, "18 min 35 s"),
                                           (3600, "1 h"), (7500, "2 h 5 min"), (172800, "2 days"), (300000, "3 days")])
def test_how_long_something_took(seconds, said):
    """The answer page says how long a thing took as every page does, from the catalogs (#1638)."""
    check(f"{seconds} s reads {said}", answer_page.kit.lasted(seconds) == said, answer_page.kit.lasted(seconds))


def test_a_moment_reads_the_same_in_every_time_zone():
    import re
    from datetime import datetime, timezone

    def said(stamp):
        return re.sub(r"<[^>]+>", "", answer_page._when(stamp, False))

    year = "" if datetime.now(timezone.utc).year == 2026 else " 2026"
    check("in the one zone that needs no clock", said("2026-03-02T10:00:00+01:00") == f"2 March{year}, 09:00 UTC")
    check("a stamp with no zone is taken as written", said("2026-03-02T09:00:00") == f"2 March{year}, 09:00 UTC")
    check("and one that does not parse is shown as it is", said("last Tuesday") == "last Tuesday")
    check("an end before its start is no span", answer_page._between("2026-03-02T09:00:00+00:00", "2026-03-01T09:00:00+00:00") is None)


# --- checking again -------------------------------------------------------------------------

def test_check_again_is_a_sentence_a_command_to_copy_and_one_place_for_a_button(states):
    page = page_of(states["many"], again=fx.AGAIN)
    block = page.one("div", id="check-again")
    check("after the table, before the folds", block.parent.kids.index(block) > block.parent.kids.index(page.one("section")))
    check("the question is its title, and what checking again does is its Details",
          block.one("h2").text == "Changed the code?"
          and block.one("details").one("p").text == "Check the app again: this records it once more "
                                                    "and shows what moved since the first round.")
    check("the command as it was given, in a box that takes focus",
          block.one("pre").text == fx.AGAIN and block.one("pre").attrs["tabindex"] == "0")
    button = block.one("button")
    check("Copy needs script and is not shown without it",
          button.text == "Copy" and "needs-js" in button.attrs["class"] and button.attrs["data-copy"] == block.one("pre").attrs["id"])
    check("what it did is said to a screen reader", page.one("span", id=button.attrs["data-said"]).attrs["role"] == "status")
    slot = page.one("div", id="check-again-action")
    check("the one place for a button that can record is there and empty in a file", slot.kids == [])
    served = page_of(states["many"], again=fx.AGAIN, action_html='<button type="button" class="btn primary">Check again</button>')
    check("a page that is served puts its button there",
          served.one("div", id="check-again-action").one("button").text == "Check again")
    bare = page_of(states["many"])
    check("with no command to give, the sentence says what to do and there is nothing to copy",
          bare.one("div", id="check-again").one("p").text == "Check the app again: record it once "
          "more and compare it with the first round." and not bare.all("pre")
          and not bare.one("div", id="check-again").all("details"))


def test_the_top_bar_takes_the_steps_and_the_crumb_of_a_page_that_is_served(states):
    plain_bytes = answer_page.render(*states["many"], again=fx.AGAIN)
    check("a file on disk passes neither, and is the bytes it was",
          plain_bytes == answer_page.render(*states["many"], again=fx.AGAIN, steps=(), crumb=None)
          and not read(plain_bytes).all("nav"))
    steps = [("start", "Overview", "/", False), ("report", "Report", "/report", False),
             ("answer", "Agent's answer", "/answer", True)]
    for name, state in states.items():
        links = page_of(state, steps=steps).one("nav", "rail").all("a", "rl")
        check(f"{name}: the pages are the rail, this page marked for a screen reader",
              [(a.text, a.attrs["href"], a.attrs.get("aria-current")) for a in links]
              == [("Overview", "/", None), ("Report", "/report", None), ("Agent's answer", "/answer", "page")])
    own = page_of(states["many"], steps=steps).one("span", "crumb").text
    check("the crumb stays the page's own unless one is given", own == "com.example.app coldStart")
    check("one given as a string takes its place",
          page_of(states["many"], crumb="My app").one("span", "crumb").text == "My app")
    check("and so do several", page_of(states["many"], crumb=["My app", None, "First launch"]).one("span", "crumb").text
          == "My app First launch")
    check("an empty one leaves the bar without it", not page_of(states["many"], crumb="").all("span", "crumb"))
    odd = page_of(states["many"], crumb="<b>x</b>").one("span", "crumb")
    check("what is given is text, never markup: the one <b> is the bar's own, around the app",
          odd.text == "<b>x</b>" and len(odd.all("b")) == 1 and not odd.one("b").all("b"))


def test_what_a_reader_gets_with_script_switched_off(states):
    page = page_of(states["many"], again=fx.AGAIN)
    check("the root says so until a script runs", page.one("html").attrs["class"] == "no-js")
    causes = [r for k, r in rows_of(page).items() if k.startswith("cause")]
    check("nothing needs a note: every cause, its place, its change and what its Details opens are in the page",
          not page.all("noscript") and not page.all("template") and all(r.one("details", "more") for r in causes))
    check("what only script can work is marked", "needs-js" in page.one("button", id="again-copy").attrs["class"])
    check("and the tiles that are one fold need no script either", len(page.all("article", "tech")) == 4
          and all(t.one("details") for t in page.all("article", "tech")))


# --- made of the shared pieces --------------------------------------------------------------

def test_the_state_of_an_investigation_is_no_level():
    for kind in kit.STATES:
        pill = read(kit.state("A word", kind, large=True)).one("span")
        check(f"{kind}: an icon and a word, as a level has", pill.text == "A word" and len(pill.all("svg")) == 1)
        check(f"{kind}: in ink, on no status colour", pill.attrs["class"] == "st plain lg"
              and not re.search(r"--(red|amber|green|grey)", kit.state("x", kind)))


def test_label_and_value_and_a_place_in_the_code():
    block = read(kit.pairs([("Where", "<code>a</code>"), ("What <to> do", "it")], "do")).one("dl")
    check("rows of a label and a value", block.attrs["class"] == "do"
          and [(d.one("dt").text, d.one("dd").text) for d in block.all("div")] == [("Where", "a"), ("What <to> do", "it")])
    check("a list of facts by default", read(kit.pairs([("a", "b")])).one("dl").attrs["class"] == "props")
    place = read(kit.place("a/b<c>/d.kt:1")).one("span", "at-p")
    check("a place reads file first: the file with its lines as code",
          place.kids[0].tag == "code" and place.one("code", "at").text == "d.kt:1")
    check("then the folders it is in, with a break offered after each slash",
          place.one("span", "at-in").text == "a/b<c>/" and len(place.one("span", "at-in").all("wbr")) == 2)
    check("nothing is cut, and read aloud it is the file in its folders",
          place_of(place) == "a/b<c>/d.kt:1" and place.text == "d.kt:1 in a/b<c>/")
    for bare in ("Store.kt:12", "the database builder", "a/b/"):
        one = read(kit.place(bare))
        check(f"{bare!r} has no file to put first and is one line, as code",
              one.one("code", "at").text == bare and not one.all("span", "at-in"))


def test_every_colour_is_a_token():
    base = kit.asset("base.css")
    light = _blocks(base, ":root {")[0]
    dark = _blocks(base, ':root:not([data-theme="light"]) {') + _blocks(base, ':root[data-theme="dark"] {')
    rest = base
    for block in [light, *dark]:
        rest = rest.replace(block, "")
    literal = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(")
    rest += kit.asset("answer.css")
    check("nothing below the tokens names a colour of its own, the answer's stylesheet included",
          not literal.search(rest), literal.findall(rest))
    used = set(re.findall(r"var\((--[a-z0-9-]+)", kit.asset("answer.css")))
    defined = set(re.findall(r"(--[a-z0-9-]+):", base))
    check("and every token the answer uses is one the page defines", used <= defined, used - defined)
    icons = "".join(kit.state("x", k) for k in kit.STATES)
    check("nor does a state's icon", not literal.search(icons), literal.findall(icons))


def test_light_and_dark_and_a_phone(states):
    page = page_of(states["many"])
    css = page.one("style").text
    check("the viewport is the device's", page.one("meta", name="viewport").attrs["content"].startswith("width=device-width"))
    check("both schemes are announced", page.one("meta", name="color-scheme").attrs["content"] == "light dark")
    check("dark by the system's choice, and by an attribute",
          '@media (prefers-color-scheme: dark)' in css and ':root[data-theme="dark"]' in css)
    check("the causes are one column on a narrow screen, a card's Details too",
          "@media (max-width: 899px) { .causes, .cause .more-b { grid-template-columns: minmax(0, 1fr); } }"
          in kit.asset("answer.css"))
    check("the language is said", page.one("html").attrs["lang"] == "en")


def test_the_pieces_ship_with_the_package(states):
    names = set(answer_page.CSS) | set(answer_page.JS)
    check("every stylesheet and script the page names is inside the package",
          all((PAGES / n).is_file() for n in names), sorted(n for n in names if not (PAGES / n).is_file()))
    check("it takes the shared ones first and its own last",
          answer_page.CSS == ("base.css", "tiles.css", "answer.css") and answer_page.JS == ("base.js", "answer.js", "rove.js"))
    text = answer_page.render(*states["many"])
    at = [text.index(kit.asset(n)) for n in answer_page.CSS + answer_page.JS]
    check("each is written in whole, in the order named", at == sorted(at))
    check("the report's page is made of the same base and the same tiles", report_page.CSS[:2] == answer_page.CSS[:2])


def test_a_cited_row_is_drawn_the_way_the_report_draws_its_own():
    check("the report's page names its chart row for the other pages", report_page.chart_row is report_page._mark)
    source = (PAGES / "answer_page.py").read_text(encoding="utf-8")
    check("and the answer calls it by that name, and nothing of the report's page by a private one",
          "report_page.chart_row(" in source and not re.search(r"\b(report_page|rp)\._", source))
    check("how many recordings a report is of: what it says, else the traces it lists, else one",
          [answer_page._runs(r) for r in ({"runs": 3, "traces": ["a"]}, {"traces": ["a", "b"]}, {},
                                          {"runs": True, "traces": "ab"}, {"runs": 0})] == [3, 2, 1, 1, 1])


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not here to parse the scripts")
@pytest.mark.parametrize("name", answer_page.JS)
def test_the_scripts_parse(name):
    done = subprocess.run(["node", "--check", str(PAGES / name)], capture_output=True, text=True)
    check(f"{name} is JavaScript", done.returncode == 0, done.stderr)


def test_ids_are_unique_and_every_cause_opens_in_place(states):
    for name, state in states.items():
        page = page_of(state, again=fx.AGAIN)
        ids = [n.attrs["id"] for n in page.walk() if "id" in n.attrs]
        check(f"{name}: no id twice", len(ids) == len(set(ids)), sorted(i for i in set(ids) if ids.count(i) > 1))
        tiles = rows_of(page)
        check(f"{name}: every card of a cause, or of a change tied to none, opens in place",
              all(r.all("details", "more") for r in tiles.values()))
        check(f"{name}: every tile is named by its own title",
              all(r.attrs["aria-labelledby"] == r.one("h3").attrs["id"] for r in tiles.values()))
        check(f"{name}: one headline", len(page.all("h1")) == 1)
        check(f"{name}: no panel and nothing kept for one", not page.all("dialog", "peek") and not page.all("template"))


# --- the page's head, as the start page's (#1492) ---------------------------------------

def test_the_answer_opens_with_a_head_of_the_answer_its_numbers_and_check_again(states):
    hunt, reports = states["many"]
    page = read(answer_page.render(hunt, reports, again=fx.AGAIN,
                                   action_html='<button type="button" class="btn primary">Check again</button>'))
    head = page.one("header", "pg-head")
    check("the head comes first, before any card", page.one("main").kids[0] is head)
    check("its h1 is the cause in a line", head.one("h1").text == "Cause: collection_load — 0.9 s of 1.1 s")
    check("the line under it is the state, the rounds and how long it took",
          [s.text for s in head.one("p", "pg-sub").all("span")] == ["Investigation finished", "2 rounds · 18 min 35 s"])
    check("its one primary action is Check again, in the place kept for it",
          head.one("div", id="check-again-action").one("button", "primary").text == "Check again")
    card = page.one("article", "ans-h")
    check("the first card keeps the rest of the answer and the piece, and no heading of its own",
          not card.all("h1") and card.one("div", "split") is not None and len(page.all("h1")) == 1)
    check("the card of the command has no button of its own", not page.one("div", id="check-again").all("button", "primary"))
    check("the causes' group is named by a meta line, not a section's heading",
          page.one("section", id="causes").one("h2", "grp-k").text == "What it found, and what to do")
    check("the estimate is the tinted pill, with no ring", page.all("span", "est")[0].attrs["class"] == "st plain est")


_ENGLISH = json.loads((Path(__file__).resolve().parent.parent / "echolot" / "pages" / "locales" / "en.json")
                      .read_text(encoding="utf-8"))


@pytest.mark.parametrize("key", sorted(k for k, v in _ENGLISH.items()
                                       if k.startswith("check.why.") and "What to do next" in str(v)))
def test_no_reason_names_what_to_do_next_on_another_page_without_a_link_to_it(key):
    from echolot.pages import start_page
    from echolot.words import Said

    def link(name, **kw):
        return {"check": "/t/check", "start": "/t/"}.get(name)
    said = read(start_page.again({"name": "coldStart"}, Said(key, _ENGLISH[key]), "hint", link, 3)).one("p", "go-hint")
    check(f"{key}: the step is the overview's, named and linked, and What to do next is not said",
          "What to do next" not in said.text and said.one("a").attrs["href"] == "/t/", said.text)


def test_check_again_on_another_page_names_the_overview_and_leads_to_it():
    from echolot.pages import start_page
    from echolot.words import Said

    def link(name, **kw):
        return {"check": "/t/check", "start": "/t/"}.get(name)
    why = Said("check.why.init", "Not yet: echolot is not set up in this project. The step under What to do next "
                                 "comes first.")
    said = read(start_page.again({"name": "coldStart"}, why, "hint", link, 3)).one("p", "go-hint")
    check("it says what is in the way in this page's words, with no section this page does not have",
          "What to do next" not in said.text and said.text.startswith("Not yet: echolot is not set up"), said.text)
    check("and leads to the overview, which has the step", said.one("a").attrs["href"] == "/t/"
          and said.one("a").text == "Overview")
    other = Said("check.why.digging", "Not now: an agent is digging into this app.")
    check("a reason that is no step of the overview's is said as it is",
          read(start_page.again({"name": "coldStart"}, other, "hint", link, 3)).one("p", "go-hint").text
          == "Not now: an agent is digging into this app.")
