#!/usr/bin/env python3
"""The report as a page: `echolot analyze --html`, `echolot report --html`.

`echolot/pages/report_page.py` writes a report for a person as one HTML file.
What is pinned here:

  - the file is its own: nothing in it names an address, and a name out of a
    trace cannot become markup;
  - the same report gives the same bytes;
  - every word about a check is the report's (`plain`, `attention`, `checked`,
    `reason`, `verdict`), and the page works no level out by itself;
  - each state a page can be in: every level, a check with no rows, a report
    with no budget, one from before the plain keys, a detector that failed,
    many rows, a long name, one recording;
  - the technical report under the fold holds what report.md holds;
  - the request for an agent is put together from the rows of what is ticked;
  - the one thing a page reads besides itself is its own face, written into it.

What the page does when it is clicked is script, and is looked at in a browser:
here the script is only held to parsing, where node is there to parse it.
"""

from __future__ import annotations

import base64
import contextlib
import copy
import hashlib
import importlib
import io
import json
import pkgutil
import re
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import echolot  # noqa: E402
from echolot import demo, plain, recorder, selftest  # noqa: E402
from echolot import files  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.main import main  # noqa: E402
from echolot.pages import i18n, kit, md, report_page  # noqa: E402
from tests.support import check  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PAGES = Path(echolot.__file__).resolve().parent / "pages"
MAIN = "com.example.app"


# --- a report by hand -------------------------------------------------------------------

def row(location, total, runs="3/3", **kw):
    out = {"location": location, "runs": runs, "count": kw.pop("count", 1), "total_ms": total}
    out.update(kw)
    return out


def spread(*values):
    return {"total_ms": {"min": min(values), "max": max(values), "values": list(values)}}


def entry(did, rows, **extra):
    """An entry as `analyze` writes it."""
    return {"id": did, "title": f"title of {did}", "why": "", "params": {}, "params_source": "default",
            "identity": ["location"], "rows": rows, "error": None, "checked": True, **extra}


def make(detectors, duration=2000.0, budget=None, runs=3, startup=True, **extra):
    window = {"process": MAIN, "pid": 4100, "duration_ms": duration}
    if startup:
        window["startup"] = {"type": "cold", "dur_ms": duration}
    if runs and runs > 1:
        window |= {"duration_ms_min": duration - 20, "duration_ms_max": duration + 60}
    fired = [d["id"] for d in detectors if d["rows"]]
    rep = {"schema": files.REPORT_SCHEMA, "trace": "t.perfetto-trace", "scenario": "coldStart", "budget_ms": budget,
           "window": window, "detectors": detectors,
           "summary": {"detectors_run": len(detectors), "detectors_fired": len(fired),
                       "fired_ids": fired, "absent_ids": []}}
    if runs:
        rep["runs"] = runs
        rep["traces"] = [f"t{i}.perfetto-trace" for i in range(runs)]
    return rep


WAITS = [row("worker_pool_#", 700.0, count=259, max_ms=15.2, detail="idle · 71% blocked in loadConfig",
             spread=spread(690.0, 700.0, 721.0))]
CPU = [row("worker_pool_0", 500.0, detail="99.0% of CPU outside slices", spread=spread(480.0, 500.0, 530.0)),
       row("Sync Worker", 300.0, runs="2/3", detail="97.0% of CPU outside slices", spread=spread(290.0, 310.0))]


def known(budget: float = 500.0, duration: float = 1920.0, **kw):
    """A launch of 1.9 s against 0.5 s (or `duration` against `budget`): one red, two yellow, two fine, one that
    could not look."""
    return plain.annotate(make([
        entry("gc_pressure", []),
        entry("io_wait", [], checked=False,
              reason="These recordings do not carry the phone's state. Record with it on."),
        entry("binder_txn", [row("Sync Worker", 41.0, count=15, max_ms=18.0, detail="background",
                                 spread=spread(38.0, 41.0, 47.0))],
              params={"min_txn_ms": 10, "max_total_ms": 50, "name_glob": "binder transaction*"}),
        entry("uninstrumented_cpu", copy.deepcopy(CPU), params={"min_running_ms": 50, "max_covered_pct": 50}),
        entry("monitor_contention", []),
        entry("main_thread_waits", copy.deepcopy(WAITS), params={"min_total_ms": 16, "lock_glob": "*contention*"}),
    ], duration=duration, budget=budget, **kw))


# --- the page, read back ------------------------------------------------------------------

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Node:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent, self.kids = tag, dict(attrs), parent, []

    def walk(self):
        for kid in self.kids:
            if isinstance(kid, Node):
                yield kid
                yield from kid.walk()

    def all(self, tag=None, cls=None, **attrs):
        return [n for n in self.walk()
                if (tag is None or n.tag == tag)
                and (cls is None or cls in (n.attrs.get("class") or "").split())
                and all(n.attrs.get(k.replace("_", "-")) == v for k, v in attrs.items())]

    def one(self, tag=None, cls=None, **attrs):
        found = self.all(tag, cls, **attrs)
        assert len(found) == 1, f"{len(found)} of <{tag} class={cls} {attrs}>"
        return found[0]

    def raw(self):
        return "".join(kid if isinstance(kid, str) else kid.raw() for kid in self.kids)

    @property
    def text(self):
        return re.sub(r"\s+", " ", self.raw()).strip()

    def inside(self, tag):
        p = self.parent
        while p is not None:
            if p.tag == tag:
                return True
            p = p.parent
        return False


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", [], None)
        self.at = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.at)
        self.at.kids.append(node)
        if tag not in VOID:
            self.at = node

    def handle_startendtag(self, tag, attrs):
        self.at.kids.append(Node(tag, attrs, self.at))

    def handle_endtag(self, tag):
        at = self.at
        while at is not None and at.tag != tag:
            at = at.parent
        assert at is not None, f"</{tag}> closes nothing"
        assert at is self.at, f"</{tag}> closes <{self.at.tag}> first"
        self.at = at.parent

    def handle_data(self, data):
        self.at.kids.append(data)


def read(page: str) -> Node:
    reader = _Reader()
    reader.feed(page)
    reader.close()
    assert reader.at is reader.root, f"<{reader.at.tag}> is left open"
    return reader.root


def page_of(report, **kw) -> Node:
    return read(report_page.render(report, **kw))


def rows_of(page: Node) -> dict[str, Node]:
    """Every check as the page draws it, by its key, in the page's order: the
    tile of one that found something, the row of one that is fine or did
    not run, in the tile of its group."""
    return {n.attrs["id"][len("check-"):]: n for n in page.walk()
            if n.attrs.get("id", "").startswith("check-") and "data-group" in n.attrs}


def panel_of(page: Node, did: str) -> Node:
    """What a check's Details opens: the rest of what it found, why that
    matters, and its measurements."""
    it = rows_of(page)[did]
    return it.one("div", "more-b") if it.tag == "article" else it.one("div", "grp-b")


def title_of(page: Node, did: str) -> str:
    it = rows_of(page)[did]
    return it.one("h3").text if it.tag == "article" else it.one("span", "grp-n").text


def level_of(page: Node, did: str) -> str:
    """A check's level as the page says it: the chip at the foot of its tile,
    the chip on its row, or the heading of the group its row is in."""
    it = rows_of(page)[did]
    chips = it.one("summary").all("span", "st")
    if chips:
        return chips[0].text
    return page.one("article", id=f"group-{it.attrs['data-group']}").one("h3").text.split(" · ")[0]


def said_of(page: Node, did: str) -> str:
    """What a check found, what fine means for it, or why it could not look:
    all of it, wherever the page says it."""
    it = rows_of(page)[did]
    if it.tag == "article":
        return " ".join([it.one("p", "c-said").text] + [r.text for r in it.all("p", "c-rest")])
    own = it.all(cls="grp-s")
    if own:
        return own[0].text
    return page.one("article", id=f"group-{it.attrs['data-group']}").one("div", "grp-all").text


def told(node: Node) -> str:
    """What the launch's tile holds under its Details: the rest of the
    verdict, then how the window was measured, the page's head having said
    its first sentence."""
    launch = node.one("article", "launch")
    return " ".join([p.text for p in launch.all("p", "lead")]
                    + [p.text for fold in launch.all("details", "foot") for p in fold.all("p")])


def why_of(page: Node, did: str) -> str:
    found = rows_of(page)[did].all("p", "c-why")
    return found[0].text if found else ""


@pytest.fixture(scope="module")
def fixture_report():
    """The self-check's trace, one recording: a problem planted for every detector,
    and a report as `analyze_trace` leaves it, before the plain reading."""
    with recorder.isolated():
        return selftest.build_report()


# --- one file, nothing fetched ------------------------------------------------------------

# Whatever could make a browser ask for something: an element that loads, an
# attribute that names where from, a style or a script that reaches out.
LOADING_TAGS = {"link", "img", "iframe", "frame", "object", "embed", "video", "audio", "source", "track",
                "picture", "base", "form", "image", "use", "feimage", "applet", "portal"}
ADDRESS_ATTRS = {"src", "srcset", "href", "xlink:href", "action", "formaction", "poster", "data", "background",
                 "cite", "ping", "manifest", "codebase", "longdesc", "usemap", "xmlns", "xmlns:xlink"}
REACHING_OUT = ("fetch(", "XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon", "import(", "importScripts",
                "new Image", "window.open", ".src", "location.href", "location.assign", "location.replace",
                "serviceWorker", "document.write", "eval(", "new Function", "innerHTML", "insertAdjacentHTML")
IN_A_STYLE = ("url(", "@import", "@font-face", "image-set(", "expression(", "@namespace")
# An address by its scheme. `--data:` is a colour token, not one.
SCHEME = re.compile(r"(?i)(?<![-\w])(?:https?|ftp|wss?|data|blob|file|javascript|mailto):")


FACES = re.sub(r"\s+", " ", kit.fonts()).strip()


def own_face(page_text: str) -> str:
    """A page without its face and its policy, the two places that say `data:`."""
    text = page_text.replace(kit.fonts(), "")
    return re.sub(r'<meta http-equiv="Content-Security-Policy" content="[^"]*">', "", text)


def outside(page_text: str) -> list[str]:
    """Every way the file points outside itself. Empty for a page that is its own."""
    page = read(page_text)
    found = []
    for n in page.walk():
        if n.tag in LOADING_TAGS:
            found.append(f"<{n.tag}>")
        for name, value in n.attrs.items():
            if name in ADDRESS_ATTRS and not (name == "href" and (value or "").startswith("#")):
                found.append(f"<{n.tag} {name}={value!r}>")
            if name.startswith("on"):
                found.append(f"<{n.tag} {name}>: a handler in the markup")
            if name == "style" and any(word in (value or "") for word in IN_A_STYLE):
                found.append(f"<{n.tag} style={value!r}>")
            if n.tag == "meta" and name == "http-equiv" and (value or "").lower() == "refresh":
                found.append("<meta http-equiv=refresh>")
    for style in page.all("style"):
        # The page's face is written into it from the package: the one thing a
        # style may load, held to that by its own test below.
        text = style.text.replace(FACES, "")
        found += [f"style: {word}" for word in IN_A_STYLE if word in text]
        found += [f"style: {m.group(0)}" for m in SCHEME.finditer(text)]
    for script in page.all("script"):
        found += [f"script: {word}" for word in REACHING_OUT if word in script.text]
        found += [f"script: {m.group(0)}" for m in SCHEME.finditer(script.text)]
    return found


def test_the_page_names_no_address_of_any_kind(demo_report, fixture_report):
    for name, rep in (("the demo", demo_report), ("the fixture", fixture_report), ("by hand", known())):
        text = report_page.render(rep, where=".echolot/out/report.json")
        check(f"{name}: nothing loads and nothing reaches out", not outside(text), outside(text))
        bare = own_face(text)
        check(f"{name}: no address anywhere in the file, as text either",
              not SCHEME.search(bare) and "//www." not in bare, SCHEME.findall(bare)[:5])
        page = read(text)
        check(f"{name}: two scripts, both written into the file",
              [s.attrs for s in page.all("script")] == [{}, {}], [s.attrs for s in page.all("script")])
        check(f"{name}: one stylesheet, written into the file", len(page.all("style")) == 1)


def test_the_browser_is_told_to_hold_the_page_to_it():
    page = page_of(known())
    policy = page.one("meta", http_equiv="Content-Security-Policy").attrs["content"]
    check("nothing may be fetched", "default-src 'none'" in policy, policy)
    check("a font only from the page itself", "font-src data:;" in policy and policy.count("data:") == 1, policy)
    check("only what is written into the file runs", "http" not in policy and "*" not in policy, policy)
    check("it cannot be pointed elsewhere", "base-uri 'none'" in policy and "form-action 'none'" in policy, policy)


def test_the_one_thing_a_page_reads_besides_itself_is_its_own_face():
    """Outfit, written into the page from the package (#1454): its two
    weights, each a file of `pages/fonts` as data, under the licence that
    ships beside them, whose notice every page carries."""
    faces = kit.fonts()
    sources = re.findall(r"url\(([^)]*)\)", faces)
    check("two faces, and nothing else a style loads", len(sources) == 2 and faces.count("@font-face") == 2, faces[:200])
    for source, (name, _) in zip(sources, kit.FACES, strict=True):
        check(f"{name}: written in as data", source.startswith("data:font/woff2;base64,"), source[:40])
        check(f"{name}: the package's file, byte for byte",
              base64.b64decode(source.split(",", 1)[1]) == (PAGES / "fonts" / name).read_bytes())
    check("the weights the pages use, 400 and 500, and no other",
          re.findall(r"font-weight: (\d+);", faces) == ["400", "500"] and [w for _, w in kit.FACES] == [400, 500])
    licence = (PAGES / "fonts" / "OFL.txt").read_text(encoding="utf-8")
    check("the licence ships beside the files", licence.startswith("Copyright 2021 The Outfit Project Authors")
          and "SIL OPEN FONT LICENSE Version 1.1" in licence)
    check("and every page says whose face it is", kit.FONT_NOTICE in report_page.render(known()))
    check("every figure on the page is tabular", "font-variant-numeric: tabular-nums;" in kit.asset("base.css"))


NASTY = '"><script src=https://example.com/x.js></script><img src=x onerror=alert(1)>`</template>&amp;'


def test_a_name_out_of_a_trace_cannot_become_markup():
    """A slice name is an arbitrary string chosen by whoever wrote the trace{} call."""
    rep = make([
        entry("main_thread_waits", [row(NASTY, 700.0, detail=NASTY, code=NASTY, spread=spread(690.0, 700.0, 710.0))],
              title=NASTY, params={"min_total_ms": 16}),
        entry("io_wait", [], checked=False, reason=NASTY),
        entry("anr", [], error=NASTY, checked=True),
        entry(NASTY, [row("x", 20.0)]),
    ], budget=500.0)
    rep["scenario"] = NASTY
    rep["window"]["process"] = NASTY
    rep = plain.annotate(rep)
    rep["detectors"][0]["plain"] |= {"title": NASTY, "why": NASTY, "found": f"It waited for `{NASTY}`."}
    text = report_page.render(rep, where=NASTY)
    page = read(text)
    check("no element came out of a name", not outside(text.replace("https:", "")), outside(text))
    check("still two scripts and no image", len(page.all("script")) == 2 and not page.all("img"))
    rows = rows_of(page)
    check("and no element was closed early: every check is drawn", len(rows) == 4, sorted(rows))
    check("the name is there as text, whole",
          NASTY in title_of(page, "main_thread_waits") and NASTY in why_of(page, "main_thread_waits"))
    check("an id that is no file name is not used as one", "check-3" in rows, sorted(rows))
    tick = rows["main_thread_waits"].one("input")
    check("the request carries the name as it is", NASTY in tick.attrs["data-req"], tick.attrs["data-req"])
    check("and the last line names the file as it was given", NASTY in page.one("dialog", "ask").attrs["data-tail"])
    check("the title too", NASTY in page.one("title").text)


def test_an_address_in_a_trace_stays_text():
    rep = plain.annotate(make([entry("main_thread_waits", [row("GET https://example.com/items", 700.0)])]))
    text = report_page.render(rep)
    check("it is shown", "GET https://example.com/items" in read(text).text)
    check("and nothing points at it", not outside(text), outside(text))


# --- the same report, the same bytes ------------------------------------------------------

def test_the_same_report_gives_the_same_bytes(demo_report):
    first = report_page.render(demo_report, where=".echolot/out/report.json")
    check("twice the same", first == report_page.render(copy.deepcopy(demo_report), where=".echolot/out/report.json"))
    check("and it survives the file: read back from JSON, the same page",
          first == report_page.render(json.loads(report_mod.to_json(demo_report)), where=".echolot/out/report.json"))


def test_the_bytes_do_not_depend_on_the_process(tmp_path):
    """No clock, no random number, no order a hash decides."""
    (tmp_path / "report.json").write_text(report_mod.to_json(known()), encoding="utf-8")
    code = ("import hashlib, json, sys; from echolot.pages import report_page; "
            "print(hashlib.sha256(report_page.render(json.load(open(sys.argv[1], encoding='utf-8')), "
            "where='report.json').encode()).hexdigest())")
    here = hashlib.sha256(report_page.render(known(), where="report.json").encode()).hexdigest()
    for seed in ("1", "4242"):
        out = subprocess.run([sys.executable, "-c", code, str(tmp_path / "report.json")], cwd=ROOT,
                             env={"PYTHONHASHSEED": seed, "PATH": "", "ECHOLOT_NO_RECORD": "1"},
                             capture_output=True, text=True, check=True).stdout.strip()
        check(f"hash seed {seed}", out == here, (out, here))


def test_rendering_leaves_the_report_as_it_was(fixture_report):
    for rep in (known(), fixture_report):
        before = copy.deepcopy(rep)
        report_page.render(rep)
        check("not a key touched", rep == before)


# --- the verdict --------------------------------------------------------------------------

def test_the_verdict_is_the_reports_first_sentence_and_the_rest():
    page = page_of(known())
    main_ = page.one("main")
    check("the headline is the first sentence", main_.one("h1").text == "The launch takes 1.9 s", main_.one("h1").text)
    check("the rest, then how it was measured",
          told(main_) == "You allowed 0.5 s, so it takes 3.8 times as long. "
                                         "Measured on 3 launches, from 1.9 to 2.0 s.", told(main_))
    fold = main_.one("article", "launch").one("details", "foot")
    check("how it was measured waits under Details, closed", "open" not in fold.attrs
          and fold.one("summary").text == "Details")
    check("the level in words, first in the line under the headline",
          main_.one("p", "pg-sub").all("span")[0].text == "Over the limit")
    check("the scenario names its tile", page.one("article", "launch").one("h2", "t-title").text == "coldStart")


def test_two_times_of_the_verdict_and_its_range_never_read_alike():
    """#709: 478.51 ms against 460 ms read "takes 0.5 s, you allowed 0.5 s, 4% over", and the
    range under it "from 0.5 to 0.5 s"."""
    main_ = page_of(plain.annotate(make([entry("gc_pressure", [])], duration=478.51, budget=460.0))).one("main")
    check("the window", main_.one("h1").text == "The launch takes 479 ms", main_.one("h1").text)
    check("the limit, as it was set (#868), and the range", told(main_)
          == "You allowed 460 ms, so it runs 4% over. Measured on 3 launches, from 459 to 539 ms.",
          told(main_))


def test_a_page_load_with_no_end_anchor_whose_repeats_diverged_says_what_the_cli_says():
    """The page called a page load "the launch" and dropped the CLI's
    "Repeat windows diverged" and "No end anchor" (#927). The page says
    both in its own words, the file in its own (#1546, #1560)."""
    rep = make([entry("main_thread_waits", [row("worker", 700.0)])], duration=1300.0, startup=False, runs=5)
    rep["window"] |= {"duration_ms_min": 1300.0, "duration_ms_max": 5100.0,
                      "start_anchor": {"glob": "pageLoad", "matches": 5}, "end_anchor": None}
    rep = plain.annotate(rep)
    main_ = page_of(rep).one("main")
    check("a run, not a launch", main_.one("h1").text == "The run takes 1.3 s"
          and "Measured on 5 runs" in told(main_), (main_.one("h1").text, told(main_)))
    warned = [p.text for p in main_.one("div", id="window-notes").all("p")]
    said = [p.text for p in main_.one("div", id="window-said").all("p")]
    notes = warned + said
    check("and the two notes report.md writes, near the headline: the one it marks with ⚠️ as a warning, "
          "the other as what it says (#1167); the repeats apart in the page's words (#1546)", len(notes) == 2
          and warned[0].startswith("The repeats' times differ 3.9-fold, so they are not repeats of one scenario")
          and said[0].startswith("No end mark in the scenario: the measurement runs on to the app's last event "
                                 "in the recording"), (warned, said))
    written = report_mod.to_markdown(rep)
    check("the file keeps its own words (#1560)", "Repeat windows diverged 3.9x" in written
          and "No end anchor in the scenario: the window runs" in written)
    check("a report with neither has no such note", not page_of(known()).all("div", id="window-notes"))


def test_a_report_with_no_budget_is_grey_and_says_why():
    rep = plain.annotate(make([entry("gc_pressure", [])], duration=1136.0, budget=None, runs=5))
    main_ = page_of(rep).one("main")
    check("no time limit, never fine", main_.one("p", "pg-sub").all("span")[0].text == "No time limit"
          and not main_.one("article", "launch").all("span", "st"))
    check("the launch is still said", main_.one("h1").text == "The launch takes 1.1 s")
    check("and that there is nothing to hold it against",
          told(main_).startswith("No time limit is set, so there is nothing to compare it with. "
                                                 "Measured on 5 launches"), told(main_))


def test_one_recording_and_a_stretch_that_is_no_launch():
    rep = plain.annotate(make([entry("main_thread_waits", [row("worker", 700.0, runs=None)])],
                              runs=None, startup=False, budget=4000.0))
    del rep["detectors"][0]["rows"][0]["runs"]
    page = page_of(rep)
    check("a run, and one of them", told(page).endswith("Measured on one run."), told(page))
    panel = panel_of(page, "main_thread_waits")
    check("no dot for a run that is the bar itself", not panel.all("i", "dot") and len(panel.all("i", "bar")) == 1)
    check("and the key says what the bar is", panel.one("p", "key").text == "this run", panel.one("p", "key").text)
    check("the axis is in ms, of no median", panel.one("span", "ax-u").text == "ms")


def test_a_report_with_no_window_has_a_verdict_and_no_measure():
    rep = plain.annotate(make([entry("gc_pressure", [])]))
    rep["window"] = {}
    rep = plain.annotate(rep)
    main_ = page_of(rep).one("main")
    check("one sentence, all of it the headline", main_.one("h1").text == "This recording has no measured run to judge")
    check("nothing under it", not main_.all("p", "lead"))


# --- the table: every level ---------------------------------------------------------------

def test_a_row_per_check_the_ones_that_need_the_reader_first():
    page = page_of(known())
    rows = rows_of(page)
    check("one for each detector", len(rows) == 6)
    check("red, then yellow by what it found, then the groups, one of a single row before a longer one",
          list(rows) == ["main_thread_waits", "uninstrumented_cpu", "binder_txn",
                         "io_wait", "gc_pressure", "monitor_contention"], list(rows))
    check("each with its level's group", [r.attrs["data-group"] for r in rows.values()]
          == ["red", "yellow", "yellow", "grey", "green", "green"])
    check("one that found something is a tile of its own, one that did not a row in its group's",
          [r.tag for r in rows.values()] == ["article"] * 3 + ["details"] * 3
          and rows["gc_pressure"].parent.parent.attrs["id"] == "group-green"
          and rows["io_wait"].parent.parent.attrs["id"] == "group-grey")
    for did, r in rows.items():
        check(f"{did}: its title is what the tile or the row is called",
              r.tag != "article" or r.attrs["aria-labelledby"] == f"t-{did}")


def test_every_word_in_a_row_is_the_reports():
    rep = known()
    page = page_of(rep)
    for det in rep["detectors"]:
        did, words = det["id"], det["plain"]
        said = words["found"] or (words["clean"] if det["attention"] == "fine" else words["reason"])
        if words["found"]:
            # As a tile says it: a time as its bars write it (#1612).
            said = str(i18n.said(plain.said_plain(det, rep, plain._Ctx(rep))["found"], "en", times=True))
        check(f"{did}: the title", title_of(page, did) == words["title"])
        check(f"{did}: what it found, or what clean means, or why it could not look",
              said_of(page, did) == said.replace("`", ""), (said_of(page, did), said))
        check(f"{did}: how it touches the app", why_of(page, did) == words["why"], why_of(page, did))
        check(f"{did}: the level's word", level_of(page, did) == kit.word(det["attention"]), level_of(page, did))
    waits = rows_of(page)["main_thread_waits"]
    check("a name in a sentence is code", [c.text for c in waits.one("p", "c-said").all("code")
                                           + [c for r in waits.all("p", "c-rest") for c in r.all("code")]]
          == ["worker_pool_#", "loadConfig"])


def test_a_level_is_never_colour_alone():
    page = page_of(known())
    for pill in page.all("span", "st"):
        check("an icon and a word in every pill", pill.all("svg") and pill.text, pill.attrs)
    shapes = {k: kit.icon(k) for k in kit.TONES}
    check("and each level has a shape of its own", len(set(shapes.values())) == 4)
    check("a triangle for the amber one, which is pale on white", "M8 1.7 15 14H1" in shapes["yellow"])


def test_the_overview_is_the_counts():
    tile = page_of(known()).one("article", "sum")
    levels = tile.one("div", "legend").all(cls="lgd")
    check("one line per level, with its count",
          [(n.attrs["data-view"], n.one("span").text, n.one("b").text) for n in levels]
          == [("red", "Needs attention", "1"), ("yellow", "Worth a look", "2"), ("green", "Fine", "2"),
              ("grey", "Not checked", "1")])
    check("each leads to its first check, or to its group",
          [n.attrs.get("href") for n in levels] == ["#check-main_thread_waits", "#check-uninstrumented_cpu",
                                                    "#group-green", "#group-grey"])
    check("each with the icon of its level", [len(n.all("svg")) for n in levels] == [1, 1, 1, 1])
    squares = tile.one("div", "dots").all("a")
    check("a square per check, in the page's order, in the colour of its level",
          [(a.attrs["href"], a.attrs["class"]) for a in squares]
          == [("#check-main_thread_waits", "lv-red"), ("#check-uninstrumented_cpu", "lv-yellow"),
              ("#check-binder_txn", "lv-yellow"), ("#check-gc_pressure", "lv-green"),
              ("#check-monitor_contention", "lv-green"), ("#check-io_wait", "lv-grey")])
    check("and each says what it is to a screen reader",
          squares[0].attrs["aria-label"] == "The screen waits for background work: Needs attention")
    check("the figure is how many need the reader most",
          tile.one("span", "n-big").text == "1" and "Needs attention" in tile.one("div", "num-row").text)


def test_only_a_check_that_found_something_can_be_ticked():
    page = page_of(known())
    rows = rows_of(page)
    for did, hot in (("main_thread_waits", True), ("binder_txn", True), ("gc_pressure", False), ("io_wait", False)):
        check(f"{did}: a tick in its tile", bool(rows[did].all("input")) == hot)
    tick = rows["binder_txn"].one("input")
    check("one tick a check, with its id", tick.attrs["id"] == "pick-binder_txn" and tick.attrs["data-id"] == "binder_txn")
    check("it says what it ticks", tick.attrs["aria-label"] == "Flag: Calls to the system or to other apps")
    check("the tile that leads to the agent counts what can be ticked",
          page.one("button", id="agent-start").attrs["data-n"] == "3")


def test_a_report_with_nothing_to_tick_has_no_bar_and_no_request():
    page = page_of(plain.annotate(make([entry("gc_pressure", []), entry("anr", [])], budget=4000.0)))
    check("no tile that leads to the agent, no pill, no request",
          not page.all(id="agent") and not page.all(id="pill") and not page.all("dialog", "ask"))
    check("and no advice to tick", "Dig deeper" not in page.one("main").text)
    check("every check is still there", len(rows_of(page)) == 2)


def test_no_check_at_all():
    rep = plain.annotate(make([]))
    page = page_of(rep)
    check("it says so", page.one("p", "none").text == "No check ran on these recordings.")
    check("0 checks", "0 checks, what needs attention first" in page.one("main").text)


def test_checks_switched_off_in_the_config_are_counted():
    rep = known()
    rep["summary"]["absent_ids"] = ["frame_jank", "anr"]
    check("as the terminal view counts them",
          "6 checks, what needs attention first." in page_of(rep).text
          and "2 more checks are switched off in the config." in page_of(rep).text)


def test_a_card_says_what_it_shows_and_folds_what_explains_it():
    """#1465: the page's explanations wait under each card's Details, closed,
    and stay in the page."""
    rep = known()
    rep["window"]["main_thread"] = {"on_cpu": 900.0, "sleeping": 600.0, "window_ms": 1920.0}
    page = page_of(rep)
    check("no heading of a section on the ground: the overview's card names the checks",
          not page.all("div", "sec-h") and page.one("section", "checks").attrs["aria-label"] == "What echolot checked"
          and len(page.all("h1")) == 1)
    launch = page.one("article", "launch")
    check("the main thread's well is its heading and its bar, what the main thread is under Details",
          launch.one("div", "mt").one("p", "mt-t").text == "How the main thread spent the 1.9 s"
          and launch.one("details", "foot").all("p")[-1].text.startswith("The main thread draws the screen"))
    row = rows_of(page)["gc_pressure"]
    check("a fine check's row is its name; what it said opens under it",
          row.one("summary").text == "Memory clean-up" and row.one("div", "grp-b").one("p", "grp-s").text,
          row.one("summary").text)
    agent = page.one("article", id="agent")
    fold = agent.one("details", "foot")
    check("what the agent does and the tip on where to start wait under Details",
          "open" not in fold.attrs and fold.one("p", "agent-say") and fold.one("p", "tip")
          and agent.one("button", id="agent-start") and not agent.one("button", id="agent-start").inside("details"))
    check("the squares are one list the arrow keys move along", "data-rove" in page.one("div", "dots").attrs)
    bare = plain.annotate(make([entry("gc_pressure", [])], budget=None))
    tile = page_of(bare, limit={"html": "<p></p>"}).one("article", "lim-tile")
    check("what a limit gives waits under the limit's Details",
          tile.one("details", "foot").text.endswith("With a limit, the report says whether the app opens fast enough."))


def test_a_detector_and_a_level_this_version_does_not_know():
    rep = known()
    rep["detectors"].append(entry("from_the_future", [row("x", 50.0)]) | {
        "attention": "on_fire", "plain": {"title": "Something new", "why": "", "clean": "", "found": "It found x.",
                                          "reason": None}})
    page = page_of(rep)
    r = rows_of(page)["from_the_future"]
    pill = r.one("span", "st")
    check("its word is shown as it is, in grey: not called fine, nor asked to be ticked",
          pill.text == "On fire" and "grey" in pill.attrs["class"] and r.attrs["data-group"] == "grey"
          and not r.all("input"), pill.attrs)
    check("and its rows are still drawn", len(panel_of(page, "from_the_future").all("i", "bar")) == 1)


# --- the panel: one check's measurements ---------------------------------------------------

def test_the_panel_says_the_rows_sentences_again_and_then_measures():
    page = page_of(known())
    tile = rows_of(page)["main_thread_waits"]
    det = known()["detectors"][-1]
    first, rest = str(i18n.said(plain.said_plain(det, known(), plain._Ctx(known()))["found"], "en", times=True)).replace(
        "`", "").split(". ", 1)
    check("the tile: the title, the first sentence of what was found, the level at its foot",
          tile.one("h3").text == det["plain"]["title"] and tile.one("p", "c-said").text == first + "."
          and tile.one("summary").one("span", "st").text == "Needs attention")
    check("its figure is the time its sentence says (the row is 700 ms, of which it waited 497 ms), beside the row",
          tile.one("span", "n-big").text == "497 ms" and "waited 497 ms" in first and tile.one("span", "of").text == "worker_pool_#"
          and tile.one("span", "runs-c").text == "in all 3 launches")
    panel = panel_of(page, "main_thread_waits")
    check("Details: the rest of what it found, then why it matters",
          panel.one("p", "c-rest").text == rest and panel.one("p", "c-why").text == det["plain"]["why"])
    check("then the detector by its id and its own title",
          "main_thread_waits" in [c.text for c in panel.all("code")] and "title of main_thread_waits" in panel.text)
    outside_details = tile.text.replace(tile.one("details").text, "")
    check("nothing technical is in the tile itself", "main_thread_waits" not in outside_details, outside_details)


def test_a_row_of_the_report_is_a_bar_with_a_dot_per_recording():
    panel = panel_of(page_of(known()), "uninstrumented_cpu")
    marks = [m for m in panel.all("div", "cr") if "ax" not in m.attrs["class"].split()]
    check("a row each, the largest first",
          [m.one("span", "mono").text for m in marks] == ["worker_pool_0", "Sync Worker"])
    check("the bar ends at the median, on an axis that holds every recording",
          [m.one("i", "bar").attrs["style"] for m in marks] == ["width:83.33%", "width:50.00%"],
          [m.one("i", "bar").attrs["style"] for m in marks])
    check("a dot per recording it was found in", [len(m.all("i", "dot")) for m in marks] == [3, 2])
    check("the figures in text", marks[0].one("div", "cr-v").text == "500 ms480 – 5303 of 3 launches"
          and "2 of 3 launches" in marks[1].one("div", "cr-v").text, marks[0].one("div", "cr-v").text)
    check("round ticks, and the unit said once",
          [s.text for s in panel.one("div", "ticks").all("span")] == ["0", "150", "300", "450", "600"]
          and panel.one("span", "ax-u").text == "ms, median")
    check("the evidence under the name", marks[0].one("span", "cr-s").text == "99.0% of CPU outside slices")
    tip = marks[0].attrs["data-tip"].split("\n")
    check("the exact figures for the tooltip, and the row can take focus",
          marks[0].attrs["tabindex"] == "0" and tip == [
              "worker_pool_0", "median: 500.00 ms", "each launch: 480.00 · 500.00 · 530.00",
              "found in 3 of 3 launches", "occurrences: 1"], tip)


def test_the_threshold_is_drawn_where_the_check_has_one_on_the_measure():
    page = page_of(known())
    cpu = panel_of(page, "uninstrumented_cpu")
    check("a line at the threshold", [t.attrs["style"] for t in cpu.all("i", "thr")] == ["left:8.33%"] * 2)
    check("named in the key", cpu.one("p", "key").text == "medianeach launchwhere the check fires")
    check("and in words, with the thresholds that are not on the axis",
          "fires at 50 ms in total (min_running_ms) · max_covered_pct 50 · built-in" in cpu.text, cpu.text)
    binder = panel_of(page, "binder_txn")
    check("a check that fires on either of two has no single line", not binder.all("i", "thr")
          and binder.one("p", "key").text == "medianeach launch")
    check("its numbers are said, its pattern is not",
          "min_txn_ms 10 · max_total_ms 50 · built-in" in binder.text and "name_glob" not in binder.text, binder.text)


def test_a_threshold_that_was_moved_says_from_what():
    rep = known()
    rep["detectors"][-1] |= {"params": {"min_total_ms": 83.3, "lock_glob": "*contention*"},
                             "params_source": "config+cli", "defaults": {"min_total_ms": 16}}
    text = panel_of(page_of(rep), "main_thread_waits").text
    check("where it is now, what was shipped, and who set it",
          "fires at 83.3 ms in total (min_total_ms), built-in is 16 · set in the config and set with --set" in text, text)


def test_which_checks_get_a_line_is_read_from_their_headers():
    """A detector with one calibrated threshold, on a time column, has a floor under its rows."""
    check("these, today: a new detector that joins or leaves them should be looked at",
          report_page._floors() == {
              "composables": ("min_self_ms", "self_ms"), "io_wait": ("min_io_wait_ms", "total_ms"),
              "main_thread_block": ("min_slice_ms", "self_ms"),
              "main_thread_kernel_waits": ("min_total_ms", "total_ms"),
              "main_thread_waits": ("min_total_ms", "total_ms"), "repeated_work": ("min_total_ms", "total_ms"),
              "runnable_starvation": ("min_runnable_ms", "total_ms"),
              "uninstrumented_cpu": ("min_running_ms", "total_ms")}, report_page._floors())
    rep = plain.annotate(make([entry("main_thread_outlier", [row("inflate", 86.0, max_ms=86.0)],
                                     params={"factor": 4, "min_abs_ms": 40, "min_occurrences": 5})]))
    check("a threshold on another column than the one drawn is no line",
          not panel_of(page_of(rep), "main_thread_outlier").all("i", "thr"))


def test_no_row_is_below_the_line_drawn_for_its_check(demo_report, fixture_report):
    """The line says "where the check fires": a row to the left of it would make it wrong."""
    drawn = []
    for rep in (demo_report, fixture_report):
        for det in rep["detectors"]:
            fires = report_page._fires_at(det, det["rows"])
            if fires:
                drawn.append(det["id"])
                below = [r["location"] for r in det["rows"] if r[fires[2]] < fires[1]]
                check(f"{det['id']}: every row is at or above {fires[0]} = {fires[1]}", not below, below)
    check("and the fixture has such checks to hold this on",
          {"main_thread_block", "main_thread_waits", "io_wait", "uninstrumented_cpu"} <= set(drawn), sorted(set(drawn)))


def test_a_check_with_no_rows_says_that_it_has_none_and_why():
    page = page_of(known())
    fine, blind = panel_of(page, "gc_pressure"), panel_of(page, "io_wait")
    check("fine: nothing above its limit", "No rows: the check found nothing above its limit." in fine.text, fine.text)
    check("not checked: it could not run, and the reason is the report's, on its row",
          "No rows: the check could not run." in blind.text
          and said_of(page, "io_wait") == "These recordings do not carry the phone's state. Record with it on.", blind.text)
    check("neither draws a chart", not fine.all("div", "chart") and not blind.all("div", "chart"))
    check("a check without thresholds says so", "no threshold" in fine.text)


def test_a_detector_that_failed_is_not_checked_and_shows_its_error():
    rep = plain.annotate(make([entry("gc_pressure", [], error="no such table: slice_x")], budget=500.0))
    page = page_of(rep)
    check("grey, with the reason the report gives",
          level_of(page, "gc_pressure") == "Not checked" and said_of(page, "gc_pressure") == "It failed to run on these recordings.")
    panel = panel_of(page, "gc_pressure")
    check("the error itself is in the panel, as code", "The error:" in panel.text
          and "no such table: slice_x" in [c.text for c in panel.all("code")])


def test_rows_from_a_part_of_the_recordings_say_so():
    rep = plain.annotate(make([
        entry("io_wait", [row("main", 300.0, runs="3/5")], checked=False,
              reason="The recording does not carry the phone's own state (2 of the 5 recordings)."),
        entry("gc_pressure", [row("HeapTaskDaemon", 130.0, runs="3/5")], error="boom", failed_runs="2/5"),
    ], runs=5))
    page = page_of(rep)
    check("could not look in some: the rows are drawn and the reason is under them",
          "(2 of the 5 recordings)." in panel_of(page, "io_wait").text and panel_of(page, "io_wait").all("i", "bar"))
    check("failed in some: the same",
          "Failed in 2 of 5 repeats: boom. The rows are from the others." in panel_of(page, "gc_pressure").text)


def test_many_rows_are_all_drawn_and_four_go_to_the_agent():
    many = [row(f"piece_{i:02d}", 400.0 - i, detail=f"evidence {i}") for i in range(30)]
    page = page_of(plain.annotate(make([entry("main_thread_block", many)])))
    panel = panel_of(page, "main_thread_block")
    check("every row in the panel", len(panel.all("i", "bar")) == 30)
    lines = rows_of(page)["main_thread_block"].one("input").attrs["data-req"].split("\n")
    check("the four largest, and how many more", lines == [
        "- piece_00 · main_thread_block · 400 ms, 3/3 runs · evidence 0",
        "- piece_01 · main_thread_block · 399 ms, 3/3 runs · evidence 1",
        "- piece_02 · main_thread_block · 398 ms, 3/3 runs · evidence 2",
        "- piece_03 · main_thread_block · 397 ms, 3/3 runs · evidence 3",
        "- and 26 more of main_thread_block"], lines)


def test_the_agent_gets_the_rows_every_recording_found_before_a_spike_found_once():
    """The four rows the request carries are the report's first, and over
    repeats a 500 ms spike in one recording of five counts for 100 ms: the
    page used to sort by the median again and send the spike first (#495)."""
    rows = [row("spike", 500.0, runs="1/5"), *(row(f"steady_{i}", 150.0 - i, runs="5/5")
                                                for i in range(4))]
    page = page_of(plain.annotate(make([entry("main_thread_block", rows)], runs=5)))
    lines = rows_of(page)["main_thread_block"].one("input").attrs["data-req"].split("\n")
    check("the four found every time go, the spike is the one more", [
        line.split(" · ")[0] for line in lines] == [
        "- steady_0", "- steady_1", "- steady_2", "- steady_3", "- and 1 more of main_thread_block"],
        lines)
    check("and every row is still drawn", len(panel_of(page, "main_thread_block").all("i", "bar")) == 5)


def test_a_long_name_is_kept_whole_and_a_long_evidence_is_cut():
    name = "com.example.app.feature.collection." + "VeryLongGeneratedClassName" * 9 + ".invoke"
    detail = "monitor contention with owner " + "x" * 400
    page = page_of(plain.annotate(make([entry("monitor_contention", [row(name, 62.0, detail=detail)])])))
    panel = panel_of(page, "monitor_contention")
    check("the name whole", panel.one("span", "mono").text == name)
    shown = panel.one("span", "cr-s").text
    check("the evidence cut where the panel cuts it", len(shown) == report_page.PANEL_DETAIL and shown.endswith("…"))
    line = rows_of(page)["monitor_contention"].one("input").attrs["data-req"]
    check("and shorter for the agent, who reads the report",
          line.endswith("x…") and len(line.split(" · ")[-1]) == report_page.REQUEST_DETAIL, line)
    check("all of it is under the fold", detail in page.one("div", "md").text)


def test_a_long_evidence_is_cut_before_what_the_other_thread_did():
    """What the threads that answered a call did is at the end of a binder
    row's evidence, after who answered, and is what the row means (#1023):
    the callees give way, as a lock's slice name gives way to its owner's
    state (#417)."""
    tail = " · answered: running 54%, waiting for a CPU 5%, waiting on its own lock 14%, in another call 11%"
    detail = ("main thread · to system_server 86%, vendor.qti.hardware.display.allocator-service 5%, "
              "servicemanager 4%, 3 more" + tail)
    page = page_of(plain.annotate(make([entry("binder_txn", [row("main", 142.9, detail=detail)])])))
    shown = panel_of(page, "binder_txn").one("span", "cr-s").text
    check("the panel keeps the shares", shown.endswith(tail) and "…" in shown, shown)
    line = rows_of(page)["binder_txn"].one("input").attrs["data-req"]
    check("and so does the request", line.endswith(tail), line)


# --- a report from before the keys ---------------------------------------------------------

def test_a_report_from_before_the_plain_keys_is_read_as_the_terminal_reads_it(fixture_report):
    check("the fixture is such a report", "verdict" not in fixture_report
          and "plain" not in fixture_report["detectors"][0])
    page = page_of(fixture_report)
    want = plain.annotate(copy.deepcopy(fixture_report))
    rows = rows_of(page)
    check("a row per detector", len(rows) == len(want["detectors"]) == 16)
    for det in want["detectors"]:
        check(f"{det['id']}: the level the plain reading gives", level_of(page, det["id"]) == kit.word(det["attention"]),
              level_of(page, det["id"]))
    check("and its verdict", page.one("h1").text in want["verdict"]["text"])


def test_a_report_from_before_checked_says_not_checked_and_why():
    silent = entry("gc_pressure", [])
    del silent["checked"]
    page = page_of(make([silent]))
    check("not checked, never fine", level_of(page, "gc_pressure") == "Not checked")
    check("with the reason", said_of(page, "gc_pressure").startswith("This report was written before echolot recorded"))


# --- the request for an agent --------------------------------------------------------------

def put_together(ask: dict, ticks: list) -> str:
    """The request as `picks.js` puts it together from what the page holds:
    every block before the rows, the rows of what is ticked, the last line,
    a blank line between each."""
    rows = [line for tick in ticks for line in tick.attrs["data-req"].split("\n")]
    return "\n\n".join([ask["data-head"], "\n".join([ask["data-rows-head"], *rows]), ask["data-tail"]])


def question_of(ask: dict) -> str:
    """The request's question: the first of the blocks before the rows."""
    return ask["data-head"].split("\n\n")[0]


def warned_of(ask: dict) -> list[str]:
    """The report's warnings as the request lists them, under their heading."""
    block = next((b for b in ask["data-head"].split("\n\n") if b.startswith(report_page.WARN_HEAD + "\n")), "")
    return block.split("\n")[1:]


# `picks.js`, run in node over the dialog and the ticks of a page as it holds
# them: what Copy the request copies, as the page's own script puts it together.
COPY_RUN = r"""
const fs = require('fs'), vm = require('vm');
const [script, given] = process.argv.slice(2);
const {dialog, ticks} = JSON.parse(given);
function el(props) {
  return Object.assign({
    dataset: {}, hidden: false, textContent: '', disabled: false, checked: false, open: false, className: '',
    firstElementChild: null, lastElementChild: null,
    classList: {contains: () => false, add() {}, remove() {}, toggle() {}},
    style: {setProperty() {}, removeProperty() {}},
    addEventListener() {}, focus() {}, setAttribute() {}, appendChild() {},
    closest() { return null; }, querySelector() { return null; },
  }, props);
}
const camel = name => name.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
const dataset = attrs => Object.fromEntries(Object.entries(attrs).filter(([k]) => k.startsWith('data-'))
  .map(([k, v]) => [camel(k), v]));
const ids = {};
['agent', 'agent-n', 'agent-list', 'agent-go', 'agent-why', 'agent-clear', 'agent-start', 'ask-list', 'ask-text',
 'ask-said', 'ask-close', 'ask-many'].forEach(id => { ids[id] = el(); });
ids['ask-copy'] = el({lastElementChild: el()});
ids['ask'] = el({dataset: dataset(dialog)});
const boxes = ticks.map(attrs => el({dataset: dataset(attrs), checked: true, classList: {contains: c => c === 'pick'}}));
const document = el({createElement: () => el(), createDocumentFragment: () => el(), createTextNode: () => el()});
const motion = {on: () => false, near: () => false, glide: (box, update) => update(), count() {}, wake() {},
  fly: () => false, show() {}, hide() {}};
const window = {echolot: {$: id => ids[id] || null, all: sel => sel === '.pick' ? boxes.slice() : [], onPick: [], motion}};
vm.runInNewContext(fs.readFileSync(script, 'utf8'), {window, document});
process.stdout.write(JSON.stringify(window.echolot.request()));
"""


def picks_with_words(there: Path) -> Path:
    """`picks.js` as a page runs it: after `i18n.js` with the words it asks
    for (`kit.document`), in English."""
    source = kit.asset("picks.js")
    words = kit.asset("i18n.js").replace("/* words */{}", i18n.for_scripts(i18n.script_keys([source])))
    path = there / "picks-with-words.js"
    path.write_text(words + "\n" + source, encoding="utf-8")
    return path


def copied_in_node(ask: dict, ticks: list) -> str:
    """What Copy the request copies, as `picks.js` puts it together in node
    from the dialog's attributes and the ticked checks'."""
    with tempfile.TemporaryDirectory() as there:
        runner = Path(there) / "copy.js"
        runner.write_text(COPY_RUN, encoding="utf-8")
        done = subprocess.run(["node", str(runner), str(picks_with_words(Path(there))),
                               json.dumps({"dialog": dict(ask), "ticks": [dict(t.attrs) for t in ticks]})],
                              capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_request_is_one_question_with_the_rows_as_its_evidence():
    page = page_of(known(), where=".echolot/out/report.json")
    ask = page.one("dialog", "ask").attrs
    check("it leads with one question, from the verdict and the limit",
          question_of(ask) == "/echolot-hunt `coldStart` takes 1,920 ms, the median of 3 launches, against a time "
                              "limit of 500 ms. Find what makes it slower than the limit, and where that is in the "
                              "code.", ask["data-head"])
    check("the rows come under it as what it stands on", ask["data-rows-head"] == "The rows of the report it stands on:")
    check("which traces, and after which change",
          ask["data-tail"] == "Traces: the 3 behind .echolot/out/report.json (the last report). After which change: unknown.")
    tick = rows_of(page)["main_thread_waits"].one("input")
    check("the rows of a ticked check, as the report names them",
          tick.attrs["data-req"] == "- worker_pool_# · main_thread_waits · 700 ms, 3/3 runs · idle · 71% blocked in loadConfig")
    check("the title and the level for the list in the request",
          tick.attrs["data-title"] == "The screen waits for background work" and tick.attrs["data-level"] == "red")
    check("an icon of each level to copy from", sorted(s.attrs["data-icon"] for s in page.all("span")
                                                       if "data-icon" in s.attrs) == ["green", "grey", "red", "yellow"])
    ticks = [rows_of(page)[k].one("input") for k in ("main_thread_waits", "binder_txn")]
    picked = [c for c in report_page.checks(known()) if c["key"] in ("main_thread_waits", "binder_txn")]
    served = report_page.request_text(known(), picked, ".echolot/out/report.json")
    check("the page's blocks make the request a served page puts together", put_together(ask, ticks) == served,
          put_together(ask, ticks))
    if shutil.which("node"):
        check("and so does the page's own script", copied_in_node(ask, ticks) == served)


def test_the_request_carries_the_reports_warnings_a_missed_anchor_first():
    rep = known()
    rep["window"]["end_anchor"] = {"glob": "first_frame*", "matches": 0, "missed": "3/3"}
    page = page_of(rep, where=".echolot/out/report.json")
    ask = page.one("dialog", "ask").attrs
    warned = warned_of(ask)
    check("under a heading of its own", "\n\nThe report warns, and these come first:\n- " in ask["data-head"])
    check("the missed anchor first, in the report's own words",
          warned[0].startswith("- End anchor `first_frame*` was not found in the trace"), warned)
    check("then the others the report has at its top", len(warned) == 3
          and any("startup does not overlap" in w for w in warned), warned)
    written = report_mod.to_markdown(plain.annotate(copy.deepcopy(rep)))
    check("every one is a line report.md marks", all(w[2:] in written for w in warned))
    check("a report with none has no such block", page_of(plain.annotate(make(
        [entry("main_thread_waits", [row("worker", 700.0)])], startup=False))).one("dialog", "ask").attrs["data-head"]
        .count("\n\n") == 0)


def test_the_request_of_a_report_named_by_hand_and_of_one_with_no_budget():
    rep = plain.annotate(make([entry("main_thread_waits", [row("worker", 700.0, runs=None)])], runs=None))
    ask = page_of(rep, where="/tmp/before.json", last=False).one("dialog", "ask").attrs
    check("no limit, one trace, not called the last report",
          question_of(ask) == "/echolot-hunt `coldStart` takes 2,000 ms and has no time limit set. Find what is "
                              "behind the rows below, and where that is in the code."
          and ask["data-tail"] == "Traces: the one behind /tmp/before.json. After which change: unknown.", ask)
    rep["scenario"] = None
    check("a report with no scenario names the recording",
          question_of(page_of(rep).one("dialog", "ask").attrs).startswith("/echolot-hunt The recording takes 2,000 ms"))
    within = plain.annotate(make([entry("main_thread_waits", [row("worker", 700.0)])], budget=3000))
    check("one within its limit is asked what is behind the rows",
          "and stays within its time limit of 3,000 ms. Find what is behind the rows below"
          in question_of(page_of(within).one("dialog", "ask").attrs))
    none = plain.annotate(make([entry("main_thread_waits", [row("worker", 700.0)])], duration=0))
    check("and one with no window says so",
          question_of(page_of(none).one("dialog", "ask").attrs)
          == "/echolot-hunt `coldStart` has no measurement. Find what is behind the rows below, and where that is "
             "in the code.")


def test_where_to_start_is_what_needs_attention_or_the_two_largest():
    red = known()
    page = page_of(red)
    check("with one that needs attention, that one", [c["key"] for c in report_page.where_to_start(
        report_page.checks(red))] == ["main_thread_waits"])
    check("the button says so", page.one("button", id="agent-start").text == "Flag the one that needs attention")
    check("and so does the tip beside it",
          any("Flag the one that needs attention and press Dig deeper" in c.text for c in page.all("p", "tip")))
    yellow = plain.annotate(make([entry("binder_txn", [row("Sync", 41.0)]), entry("gc_pressure", [row("gc", 90.0)]),
                                  entry("io_wait", [row("main", 60.0)])], startup=False))
    picks = report_page.where_to_start(report_page.checks(yellow))
    check("with none, the two that found the largest thing", [c["key"] for c in picks] == ["gc_pressure", "io_wait"],
          [c["key"] for c in picks])
    page = page_of(yellow)
    check("their weight is on the box for the script to choose by",
          rows_of(page)["gc_pressure"].one("input").attrs["data-weight"] == "90.000")
    check("and the button says it", page.one("button", id="agent-start").text == "Flag the two largest")
    check("more than three ticked is too much for one question: the dialog has the sentence",
          page.one("dialog", "ask").attrs["data-focus"] == "3"
          and "One investigation looks at one question. With {n} checks flagged"
          in page.one("dialog", "ask").attrs["data-many-note"]
          and "hidden" in page.one("p", id="ask-many").attrs)


RED = ("main_thread_block", "main_thread_waits", "monitor_contention", "uninstrumented_cpu")


def test_where_to_start_is_no_more_than_the_dialog_takes():
    """The page said "Tick the 4 that need attention and press Dig deeper",
    and the dialog, with those 4 ticked, said "Tick fewer" (#932). The
    advice stops at the number the dialog speaks past, `kit.FOCUS`."""
    four = plain.annotate(make([entry(d, [row("main", 300.0 + 50 * i)]) for i, d in enumerate(RED)]))
    check("four that need attention", [d["attention"] for d in four["detectors"]] == [plain.NEEDS_ATTENTION] * 4,
          [d["attention"] for d in four["detectors"]])
    picks = [c["key"] for c in report_page.where_to_start(report_page.checks(four))]
    check("of those, the three that found the largest thing",
          picks == ["uninstrumented_cpu", "monitor_contention", "main_thread_waits"] and len(picks) == kit.FOCUS, picks)
    page = page_of(four)
    check("the button says how many", page.one("button", id="agent-start").text == "Flag the 3 largest that need attention")
    check("and the tip beside it, of how many",
          any("Flag the 3 largest of the 4 that need attention and press Dig deeper" in c.text
              for c in page.all("p", "tip")), [c.text for c in page.all("p", "tip")])
    ask = page.one("dialog", "ask").attrs
    check("the dialog speaks past the same number, and names it",
          ask["data-focus"] == str(kit.FOCUS) == "3"
          and ask["data-many-note"].endswith("Flag fewer, at most 3: the ones that matter most."), ask)
    three = plain.annotate(make([entry(d, [row("main", 300.0 + 50 * i)]) for i, d in enumerate(RED[:3])]))
    check("three that need attention are all three", len(report_page.where_to_start(report_page.checks(three))) == 3)
    page = page_of(three)
    check("and are said as before", page.one("button", id="agent-start").text == "Flag the ones that need attention"
          and any("Flag the 3 that need attention and press Dig deeper" in c.text for c in page.all("p", "tip")))


# `picks.js`, run in node over the few elements it reads: the ticks, the
# tile that leads to the agent and the dialog, with motion reduced (the
# motion of `base.js` as a double that changes everything at once). It prints
# what the button that ticks where to start ticked, whether the dialog then
# says to tick fewer, and whether it does once one more is ticked.
PICKS_RUN = r"""
const fs = require('fs'), vm = require('vm');
const [script, given] = process.argv.slice(2);
const {focus, checks} = JSON.parse(given);
function el(props) {
  const on = {};
  return Object.assign({
    dataset: {}, hidden: false, textContent: '', disabled: false, checked: false, open: false, className: '',
    firstElementChild: null, lastElementChild: null,
    classList: {contains: () => false, add() {}, remove() {}, toggle() {}},
    style: {setProperty() {}, removeProperty() {}},
    addEventListener(type, f) { (on[type] = on[type] || []).push(f); },
    fire(type, ev) { (on[type] || []).forEach(f => f(ev)); },
    click() { this.fire('click', {target: this}); },
    focus() {}, setAttribute() {}, appendChild() {}, showModal() { this.open = true; }, close() { this.open = false; },
    closest() { return null; }, querySelector() { return null; },
  }, props);
}
const ids = {};
['agent', 'agent-n', 'agent-list', 'agent-go', 'agent-why', 'agent-clear', 'ask-list', 'ask-text', 'ask-said',
 'ask-close'].forEach(id => { ids[id] = el(); });
ids['agent-start'] = el({dataset: {n: String(checks.length)}});
ids['ask-copy'] = el({lastElementChild: el()});
ids['ask'] = el({dataset: {focus: String(focus)}});
ids['ask-many'] = el({hidden: true});
const boxes = checks.map(([id, level, weight]) => el({
  dataset: {id, level, weight: String(weight), title: id, req: '- ' + id},
  classList: {contains: c => c === 'pick'}}));
const document = el({createElement: () => el(), createDocumentFragment: () => el(), createTextNode: () => el(), querySelector: () => null,
                     getElementById: () => null});
const motion = {on: () => false, near: () => false, flightTime: () => 600, T: {state: 240}, E: {out: 'ease'},
  glide: (box, update) => update(), count: (to, n) => { to.textContent = String(n); }, wake() {}, fly: () => false,
  show(it) { it.hidden = false; }, hide(it) { it.hidden = true; }, openDialog(d) { d.showModal(); }, anim() {},
  closeDialog(d) { d.close(); d.fire('close', {}); }};
const window = {echolot: {$: id => ids[id] || null, all: sel => sel === '.pick' ? boxes.slice() : [], onPick: [], motion}};
vm.runInNewContext(fs.readFileSync(script, 'utf8'), {window, document});
const ticked = () => boxes.filter(b => b.checked).map(b => b.dataset.id).sort();
ids['agent-start'].click();
const out = {started: ticked(), gone: ids['agent-start'].hidden};
ids['agent-go'].click();
out.warned = !ids['ask-many'].hidden;
ids['ask'].close(); ids['ask'].fire('close', {});
const rest = boxes.find(b => !b.checked);
rest.checked = true;
document.fire('change', {target: rest});
ids['agent-go'].click();
out.more = !ids['ask-many'].hidden;
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not here to run the script")
def test_the_button_ticks_no_more_than_the_dialog_takes(tmp_path):
    runner = tmp_path / "run.js"
    runner.write_text(PICKS_RUN, encoding="utf-8")

    def run(checks):
        done = subprocess.run(["node", str(runner), str(picks_with_words(tmp_path)),
                               json.dumps({"focus": kit.FOCUS, "checks": checks})], capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    four = run([["a", "red", 300.0], ["b", "red", 450.0], ["c", "red", 350.0], ["d", "red", 400.0],
                ["y", "yellow", 900.0]])
    check("of four that need attention, the three largest", four["started"] == ["b", "c", "d"], four)
    check("the button goes: what it ticks is ticked", four["gone"] is True, four)
    check("and the dialog says nothing of ticking fewer", four["warned"] is False, four)
    check("the fourth ticked too, it does", four["more"] is True, four)
    three = run([["a", "red", 300.0], ["b", "red", 450.0], ["c", "red", 350.0], ["y", "yellow", 900.0]])
    check("three that need attention are all three, and no warning", three["started"] == ["a", "b", "c"]
          and three["warned"] is False and three["more"] is True, three)
    yellow = run([["a", "yellow", 300.0], ["b", "yellow", 450.0], ["c", "yellow", 350.0]])
    check("with none, the two largest, as before", yellow["started"] == ["b", "c"] and yellow["warned"] is False,
          yellow)


def test_the_request_in_the_guide_is_the_demos(demo_report):
    """docs/analysing.md shows the request for two ticked checks of the demo app."""
    page = page_of(demo_report, where=".echolot/out/report.json")
    ask, rows = page.one("dialog", "ask").attrs, rows_of(page)
    request = put_together(ask, [rows["frame_jank"].one("input"), rows["main_thread_block"].one("input")])
    guide = (ROOT / "docs" / "analysing.md").read_text(encoding="utf-8")
    check("the sample in the guide is what the page puts together", f"```text\n{request}\n```" in guide, request)
    check("and the two checks are called what the guide calls them",
          rows["frame_jank"].one("h3").text == "Frames that came late"
          and rows["main_thread_block"].one("h3").text == "Heavy work on the main thread")


def test_the_request_dialog_says_what_an_agent_does_and_where_to_paste():
    ask = page_of(known()).one("dialog", "ask")
    check("its heading names it", ask.attrs["aria-labelledby"] == "ask-h" and ask.one("h2").text == "Dig deeper with an agent")
    check("three sentences on what the agent does", ask.all("p")[0].text.count(". ") == 2 and ask.all("p")[0].text.endswith("."))
    check("where to paste", "Paste the request into Claude Code, Codex or Cursor opened on the project." in ask.text)
    check("the text under a fold, Copy the one button with words, and Close by its name",
          ask.one("summary").text == "The request text"
          and [b.text for b in ask.all("button")] == ["", "Copy the request"]
          and ask.one("button", id="ask-close").attrs["aria-label"] == "Close")


# --- the folds ------------------------------------------------------------------------------

def test_how_the_colours_are_chosen_says_the_rule_with_its_numbers():
    fold = page_of(known()).one("article", "sum").one("details", "foot")
    check("under the overview's Details, closed, after what every check says",
          "open" not in fold.attrs and fold.one("summary").text == "Details"
          and fold.all("p")[0].text.startswith("6 checks, what needs attention first.")
          and fold.one("h4").text == "How the colours are chosen", fold.text[:200])
    said = {li.one("b").text: li.one("p").text for li in fold.all("li")}
    check("the five levels, in order",
          list(said) == ["Needs attention", "Worth a look", "A marker to move", "Fine", "Not checked"], list(said))
    check("the numbers are the rule's own", f"{plain.SHARE:.0%}" == "15%" and plain.FLOOR_MS == 150.0
          and said["Needs attention"] == "One thing the main thread spent or lost holds at least 15% of the launch "
                                         "and at least 0.15 s, in every launch.", said["Needs attention"])
    check("green always means looked at", said["Not checked"].endswith("Green always means looked at and fine."))


def squeezed(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "", text)


def test_the_technical_report_holds_what_report_md_holds(demo_report, fixture_report):
    for name, rep in (("the demo", demo_report), ("the fixture", fixture_report), ("by hand", known())):
        page = page_of(rep)
        fold = page.one("article", id="technical")
        got = squeezed(fold.one("div", "md").text)
        text = report_mod.to_markdown(plain.annotate(copy.deepcopy(rep)))
        # A link to Perfetto UI is its words on the page, which names no
        # address outside itself (#132).
        lines = [re.sub(r"\[((?:[^\]\\]|\\.)+)\]\(https://ui\.perfetto\.dev/[^)]*\)", r"\1", line)
                 .replace("\\[", "[").replace("\\]", "]") for line in text.split("\n")]
        lines = [re.sub(r"</?sub>", "", line) for line in lines]
        missing = [line for line in lines if squeezed(line) and squeezed(line) not in got]
        check(f"{name}: every line of report.md is under the fold", not missing, missing[:3])


def test_the_technical_report_draws_the_window_and_every_row(demo_report):
    page = page_of(demo_report)
    fold = page.one("article", id="technical")
    charts = {c.one("p", "chart-h").text: c for c in fold.all("div", "chart")}
    check("two charts above report.md", list(charts) == ["Where the main thread was during the measurement",
                                                         "Every row on one axis"], list(charts))
    states = [m.one("div", "cr-n").text for m in charts["Where the main thread was during the measurement"].all("div", "cr")
              if "ax" not in m.attrs["class"].split()]
    check("the main thread by its state, in report.md's words",
          states == ["on a CPU", "waiting for a CPU", "blocked in the kernel", "sleeping"], states)
    first = charts["Where the main thread was during the measurement"].all("div", "cr")[1]
    check("with the exact figures for the tooltip",
          first.attrs["data-tip"].split("\n") == ["on a CPU", "456.08 ms", "40.1% of 1,136.05 ms"], first.attrs["data-tip"])
    every = [m for m in charts["Every row on one axis"].all("div", "cr") if "ax" not in m.attrs["class"].split()]
    total = sum(len(d["rows"]) for d in demo_report["detectors"])
    check("every row of every detector, on one axis", len(every) == total == 8, (len(every), total))
    values = [float(m.one("i", "bar").attrs["style"][6:-1]) for m in every]
    check("the largest first", values == sorted(values, reverse=True), values)
    check("each says which detector it is of", every[0].one("span", "cr-s").text == "uninstrumented_cpu")


def test_a_report_too_bare_to_write_out_still_gives_a_page():
    page = page_of({"detectors": [entry("gc_pressure", [])]})
    check("the check is there", len(rows_of(page)) == 1)
    check("and the fold says what is missing", "The technical report cannot be written out" in page.one("div", "md").text)


# --- report.md as HTML ----------------------------------------------------------------------

def test_the_markdown_of_a_report_as_html():
    got = md.to_html("\n".join([
        "# Marker Report", "", "Runs: **5**, numbers are medians", "Scenario: `coldStart`",
        "> ⚠️ The mask matched more than one process: `a`, `b`.", "",
        "## Where <the> main thread spent its time", "_measured as SELF time_", "",
        "| Where | Runs | Self, ms | Evidence |", "|---|---|---|---|",
        "| a\\|b <init> | 5/5 | 222.68 | `not code` **not bold** |", "| c | 2/5 | — | x |", "",
        "<sub>detector `main_thread_block`, params: {'min_slice_ms': 16}</sub>", "**Silent:** anr, io_wait"]))
    page = read(got)
    check("headings", page.one("h2").text == "Marker Report" and page.one("h3").text == "Where <the> main thread spent its time")
    check("a fact to a line", [p.text for p in page.all("p")][:2] == ["Runs: 5, numbers are medians", "Scenario: coldStart"])
    check("bold and code inside a line", page.all("p")[0].one("b").text == "5" and page.all("p")[1].one("code").text == "coldStart")
    note = page.one("div", "callout")
    check("a warning is a callout with its icon and the word for it",
          note.all("svg") and note.text == "Warning: The mask matched more than one process: a, b."
          and "⚠" not in got)
    cells = [[c.text for c in tr.all("td")] for tr in page.all("tr")][1:]
    check("a pipe inside a cell stays in the cell, and a cell is shown as it is",
          cells == [["a|b <init>", "5/5", "222.68", "`not code` **not bold**"], ["c", "2/5", "—", "x"]], cells)
    check("a column of figures lines up at the right",
          [th.attrs.get("class") for th in page.all("th")] == [None, None, "r", None])
    check("the table scrolls in its own box", page.one("table").parent.attrs["class"] == "tblwrap")
    check("the small print and the last line", "detector main_thread_block, params: {'min_slice_ms': 16}" in page.text
          and page.all("p")[-1].text == "Silent: anr, io_wait")
    check("everything is escaped", "<the>" not in got and "<init>" not in got)


# --- with script switched off ---------------------------------------------------------------

def test_what_a_reader_gets_with_script_switched_off():
    page = page_of(known())
    check("the page says so itself until a script runs",
          page.one("html").attrs["class"] == "no-js" and "r.className = 'js';" in page.all("script")[0].text)
    note = page.one("noscript")
    check("and tells the reader what works without it", "Script is switched off" in note.text
          and "the full technical report" in note.text and "Details" in note.text)
    for did in rows_of(page):
        check(f"{did}: in the markup with its sentences, not in a template",
              not rows_of(page)[did].inside("template") and title_of(page, did) and said_of(page, did))
    for what in page.all("label", "tick") + page.all(id="agent") + page.all(id="pill") + page.all(id="theme"):
        check("what only script can work is not shown without it", "needs-js" in what.attrs["class"].split(), what.attrs)
    check("a check's measurements open in a fold that needs no script",
          all(r.one("details") if r.tag == "article" else r.tag == "details" for r in rows_of(page).values()))
    check("and so does the full technical report", page.one("article", id="technical").one("details"))


# --- the shared pieces ----------------------------------------------------------------------

@pytest.mark.parametrize("value, top", [(0, 1.0), (0.04, 0.04), (1.0, 1.0), (61.6, 80.0), (449.0, 500.0),
                                        (541.0, 600.0), (700.0, 800.0), (801.0, 1000.0), (1214.18, 1600.0),
                                        (9000.0, 10000.0), (float("nan"), 1.0)])
def test_an_axis_ends_at_a_round_number_that_quarters_into_round_ticks(value, top):
    check(f"{value} is held by {top}", kit.nice_top(value) == top, kit.nice_top(value))


@pytest.mark.parametrize("value, said", [(1919.4, "1,919"), (427.51, "428"), (61.6, "62"), (56.5, "57"),
                                         (3.0, "3"), (0.44, "0.44"), (0.5, "0.5"), (0.0, "0")])
def test_a_figure_keeps_the_digits_that_say_something(value, said):
    check(f"{value} reads {said}", kit.ms(value) == said, kit.ms(value))


def test_a_mark_past_the_end_of_the_axis_is_not_drawn():
    marks = [{"name": "a", "value": 40.0, "figure": "40 ms"}]
    check("a threshold the axis holds is a line", "thr" in kit.chart(marks, 100.0, mark=50.0))
    check("one beyond it is left out, not pinned to the edge", "thr" not in kit.chart(marks, 100.0, mark=500.0))
    check("a row without exact figures is not a tab stop", "tabindex" not in kit.chart(marks, 100.0))


def test_the_top_bar_says_where_the_page_is_about_and_the_rail_the_pages():
    bar = read(kit.topbar(["com.example.app", None, "coldStart"],
                          [("start", "Overview", "/t/", False), ("report", "Report", "/t/report", True),
                           ("after", "Comparison", None, False)],
                          phone={"ready": True, "model": "Pixel_8", "android": "14"}))
    check("where the page is about, without what is not known", bar.one("span", "crumb").text == "com.example.app coldStart")
    check("the app's id in mono, the page's own words not", [x.text for x in bar.one("span", "crumb").all(None, "mono")]
          == ["com.example.app"], bar.one("span", "crumb").raw())
    check("the phone by its model and Android version", bar.one("span", "phone").one("b").text == "Pixel_8"
          and bar.one("span", "phone").one("small").text == "Android 14")
    icons = bar.one("nav", "rail").all("a", "rl")
    check("the pages as the rail, the current one marked for a screen reader, one with nothing to show off",
          [(a.text, a.attrs.get("href"), a.attrs.get("aria-current"), a.attrs.get("aria-disabled")) for a in icons]
          == [("Overview", "/t/", None, None), ("Report", "/t/report", "page", None), ("Comparison", None, None, "true")])
    check("each page by its own icon", len({a.one("svg").one("path").attrs["d"] for a in icons}) == 3)
    check("All settings is a place on the start page", bar.one("a", "ib").attrs["href"] == "/t/#settings")
    alone = read(kit.topbar(["com.example.app"]))
    check("and no rail, no settings and no phone where there is no other page",
          not alone.all("nav") and not alone.all("a") and not alone.all("span", "phone"))


def test_light_and_dark_and_a_phone():
    page = page_of(known())
    css = page.one("style").text
    check("the viewport is the device's", page.one("meta", name="viewport").attrs["content"].startswith("width=device-width"))
    check("both schemes are announced", page.one("meta", name="color-scheme").attrs["content"] == "light dark")
    check("dark by the system's choice, and by an attribute",
          '@media (prefers-color-scheme: dark)' in css and ':root:not([data-theme="light"])' in css
          and ':root[data-theme="dark"]' in css)
    check("the language is said", page.one("html").attrs["lang"] == "en")


def _blocks(css: str, opener: str) -> list[str]:
    out, at = [], 0
    while (start := css.find(opener, at)) >= 0:
        end = css.index("}", start)
        out.append(css[css.index("{", start) + 1:end])
        at = end
    return out


def test_every_colour_is_a_token():
    base = kit.asset("base.css")
    light = _blocks(base, ":root {")[0]
    dark = _blocks(base, ':root:not([data-theme="light"]) {') + _blocks(base, ':root[data-theme="dark"] {')
    check("dark is written twice and both say the same",
          len(dark) == 2 and dark[0].split() == dark[1].split())
    names = lambda block: set(re.findall(r"(--[a-z0-9-]+):", block))  # noqa: E731
    check("every colour dark changes is one light defines", names(dark[0]) <= names(light), names(dark[0]) - names(light))
    rest = base
    for block in [light, *dark]:
        rest = rest.replace(block, "")
    literal = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(")
    for name in sorted(p.name for p in PAGES.glob("*.css") if p.name != "base.css"):
        rest += kit.asset(name)
    check("nothing below the tokens names a colour of its own", not literal.search(rest), literal.findall(rest))
    icons = kit.MARK + "".join(kit.icon(k) for k in kit.TONES) + kit.drawn("flag") + kit.drawn("close") + kit.drawn("chev")
    check("nor does an icon", not literal.search(icons), literal.findall(icons))


def test_the_pieces_ship_with_the_package():
    names = set(report_page.CSS) | set(report_page.JS)
    check("every stylesheet and script a page names is inside the package",
          all((PAGES / n).is_file() for n in names), sorted(n for n in names if not (PAGES / n).is_file()))
    # Every page of the package names what it is made of in its `CSS` and `JS`.
    used = set()
    for info in pkgutil.iter_modules([str(PAGES)]):
        module = importlib.import_module(f"echolot.pages.{info.name}")
        used |= set(getattr(module, "CSS", ())) | set(getattr(module, "JS", ()))
    # The words of a page's scripts: `kit.document` puts it first where they ask for any (#1368).
    used.add("i18n.js")
    check("and nothing lies there unused by every page", {p.name for p in PAGES.iterdir() if p.suffix in (".css", ".js")} == used,
          {p.name for p in PAGES.iterdir() if p.suffix in (".css", ".js")} ^ used)
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    check("the wheel is told to carry them", '"pages/*.css"' in pyproject and '"pages/*.js"' in pyproject)
    check("and the face with its licence", '"pages/fonts/*.woff2"' in pyproject and '"pages/fonts/OFL.txt"' in pyproject
          and all((PAGES / "fonts" / n).is_file() for n in ("Outfit-Regular.woff2", "Outfit-Medium.woff2", "OFL.txt")))


def test_the_page_is_made_of_the_shared_pieces_in_order():
    text = report_page.render(known())
    at = [text.index(kit.asset(n)) for n in report_page.CSS + report_page.JS]
    check("each is written in whole, in the order named", at == sorted(at))


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not here to parse the scripts")
@pytest.mark.parametrize("name", report_page.JS)
def test_the_scripts_parse(name):
    done = subprocess.run(["node", "--check", str(PAGES / name)], capture_output=True, text=True)
    check(f"{name} is JavaScript", done.returncode == 0, done.stderr)


def test_ids_are_unique_outside_the_templates(demo_report):
    page = page_of(demo_report)
    ids = [n.attrs["id"] for n in page.walk() if "id" in n.attrs]
    check("no id twice", len(ids) == len(set(ids)), sorted(i for i in set(ids) if ids.count(i) > 1))
    check("every square of the overview leads to a check that is there",
          {a.attrs["href"][1:] for a in page.one("div", "dots").all("a")} == {f"check-{k}" for k in rows_of(page)})
    check("and every tick is in the tile of its check",
          all(t.attrs["id"] == f"pick-{t.attrs['data-id']}" and rows_of(page)[t.attrs["data-id"]].all("input")
              for t in page.all("input", "pick")))


# --- the commands ---------------------------------------------------------------------------

def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def project(tmp_path, monkeypatch):
    """The demo app with one recording, and a limit its launch runs far over."""
    traces = demo.write(tmp_path)
    cfg = tmp_path / "echolot.yml"
    cfg.write_text(demo.CONFIG.replace("  name: coldStart\n", "  name: coldStart\n  budget_ms: 100\n"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path, str(traces[0])


def test_analyze_html_writes_the_page_beside_the_report(project):
    root, trace = project
    code, _, err = run("analyze", trace, "--html")
    out = root / ".echolot" / "out"
    check("a launch far over its limit gates nothing", code == 0, err)
    check("three files, beside the journal of runs",
          sorted(p.name for p in out.iterdir())
          == ["history.jsonl", "report.html", "report.json", "report.md"])
    check("and the page is named with them", f"→ {out / 'report.html'}" in err, err[-400:])
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    page = (out / "report.html").read_text(encoding="utf-8")
    check("the page is that report's, and names it as the project does",
          page == report_page.render(rep, where=".echolot/out/report.json", last=True))
    check("over the limit, at the top", read(page).one("p", "pg-sub").all("span")[0].text == "Over the limit")
    check("nothing in it points outside", not outside(page), outside(page))

    code, text, err = run("report", "--html")
    check("report --html writes the same page for the last report", code == 0 and text.strip() == f"→ {out / 'report.html'}"
          and (out / "report.html").read_text(encoding="utf-8") == page, (code, text, err))


def test_a_page_that_stands_there_is_written_again_and_none_is_written_unasked(project):
    """The page beside a report is of that report, and `analyze` takes nothing away."""
    root, trace = project
    out = root / ".echolot" / "out"
    code, _, err = run("analyze", trace)
    check("no page was asked for, and none is written", code == 0 and not (out / "report.html").exists()
          and "report.html" not in err, err[-300:])
    run("analyze", trace, "--html")
    first = (out / "report.html").read_text(encoding="utf-8")

    # Another analysis of the same recording, one detector's bar set where it finds nothing.
    # Named with -o: by default a run with --set goes beside the latest (#922).
    code, _, err = run("analyze", trace, "--set", "main_thread_block.min_slice_ms=100000",
                       "-o", ".echolot/out")
    page = (out / "report.html").read_text(encoding="utf-8")
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    check("the page that stood there is written again, without --html", code == 0 and page != first, err[-300:])
    check("from the report just written",
          page == report_page.render(rep, where=".echolot/out/report.json", last=True)
          and level_of(read(page), "main_thread_block") == "Fine"
          and level_of(read(first), "main_thread_block") != "Fine")
    check("and named on stderr with the other files",
          f"→ {out / 'report.html'}  (it stood there from an earlier report: written again from this one)" in err
          and "removed" not in err, err[-400:])

    theirs = root / "elsewhere"
    code, _, err = run("analyze", trace, "-o", str(theirs))
    check("a directory with no page gets none", code == 0 and sorted(p.name for p in theirs.iterdir())
          == ["report.json", "report.md"], sorted(p.name for p in theirs.iterdir()))


def test_report_html_for_a_report_named_by_hand(project):
    root, trace = project
    code, _, err = run("analyze", trace, "-o", "elsewhere", "--html")
    check("analysed into a directory of its own", code == 0, err)
    page = read((root / "elsewhere" / "report.html").read_text(encoding="utf-8"))
    check("which is not what `echolot report` calls the last report",
          "(the last report)" not in page.one("dialog", "ask").attrs["data-tail"]
          and "behind elsewhere/report.json." in page.one("dialog", "ask").attrs["data-tail"])
    kept = root / "kept" / "003.json"
    kept.parent.mkdir()
    shutil.copy(root / "elsewhere" / "report.json", kept)
    code, text, _ = run("report", str(kept), "--html")
    check("the page goes beside the report read, under its name",
          code == 0 and text.strip() == f"→ {kept.with_suffix('.html')}" and kept.with_suffix(".html").is_file(), text)
    check("and the request names that file",
          "behind kept/003.json." in read(kept.with_suffix(".html").read_text(encoding="utf-8")).one("dialog", "ask").attrs["data-tail"])


def test_html_is_a_view_of_its_own(project):
    root, trace = project
    run("analyze", trace)
    for extra in (["--plain"], ["--json"], ["--detector", "frame_jank"], ["--window"]):
        code, out, err = run("report", "--html", *extra)
        check(f"refused with {extra[0]}", code == 2 and "is a view of its own" in err and not out, (code, err))
    check("and nothing was written", not (root / ".echolot" / "out" / "report.html").exists())
    code, _, err = run("report", "nowhere.json", "--html")
    check("a report that is not there is an error, not a page", code == 2 and "report not found" in err, err)


# --- a window that is not the scenario's (#557) -----------------------------------

def missed_report():
    rep = known()
    rep["window"]["start_anchor"] = {"glob": "bindApplication", "matches": 1}
    rep["window"]["end_anchor"] = {"glob": "app_marker", "matches": 0, "missed": "3/3"}
    return plain.annotate(rep)


def test_a_missed_anchor_heads_the_page():
    page = page_of(missed_report())
    warned = page.one("div", id="window-warning")
    check("it says what was not found", "did not find where this scenario ends" in warned.text
          and "app_marker" in warned.text, warned.text)
    check("outside the technical report's fold", not warned.inside("details"))
    raw = report_page.render(missed_report())
    check("under the page's head, above the first card and the first check",
          raw.index("<h1") < raw.index('id="window-warning"') < raw.index('class="tile launch') < raw.index('class="tile chk'))
    check("the headline judges nothing: the start page's head, what was measured and its time (#1540)",
          page.one("h1").text == "The recording — 1.9 s", page.one("h1").text)
    head = page.one("header", "pg-head").text
    check("and the callouts under it say why: no line under the head says it a third time",
          "could not find" not in head and "did not find" not in head, head)


def test_a_page_whose_anchors_matched_draws_no_warning():
    rep = known()
    rep["window"]["end_anchor"] = {"glob": "app_marker", "matches": 1}
    page = page_of(plain.annotate(rep))
    check("no warning", not page.all("div", id="window-warning"))


@pytest.mark.parametrize("code", ["en", "ru"])
def test_a_missed_end_is_one_banner_in_the_pages_language(code):
    """#1554: the red banner and a yellow one under it both said the end was
    not found, and on a Russian page the red one was English. One banner
    says it, in the page's language, the marker in code font; what the CLI
    says of the anchor is under its More. The report as the page reads it
    from its file, where the warning is the English it was written in."""
    rep = json.loads(json.dumps(missed_report()))
    with i18n.use(code):
        page = page_of(rep)
    about = [n for n in page.all("div", role="note") if "app_marker" in n.text]
    check("one banner about the missed end", len(about) == 1 and about[0].attrs.get("id") == "window-warning",
          [(n.attrs.get("id"), n.text) for n in about])
    said = about[0].all("p")[0]
    check("the marker in code font", said.one("code").text == "app_marker", said.text)
    english = "echolot did not find where this scenario ends (app_marker) in any of the 3 recordings, so"
    if code == "en":
        check("the English says it as the CLI does", english in said.text, said.text)
    else:
        check("the Russian page says it in Russian", "did not find" not in said.text
              and "не нашёл, где заканчивается этот сценарий (app_marker), ни в одной из 3 записей" in said.text, said.text)
    more = about[0].one("details")
    with i18n.use(code):
        word = i18n.t("kit.more")
    added = more.one("div", "tg-b").text
    check("its More adds the reason and the step, with the whole command", more.one("summary").text.strip() == word
          and "echolot probe" in added, added)
    check("and does not say again what the banner says", not any(again in added for again in (
        "app_marker", "not about your scenario", "не о вашем сценарии")), added)
    check("the marker's name stands in the brackets with no pill around it (#1554)",
          'class="in-p">app_marker</code>)' in report_page.render(rep) if code == "en" else True)
    check("and the yellow tile does not say it again", not page.all("div", id="window-notes")
          or "app_marker" not in page.one("div", id="window-notes").text)


def test_the_request_does_not_lead_with_a_time_of_the_whole_recording():
    q = report_page.question(missed_report())
    check("no 'takes'", "takes" not in q and "no measurement" in q, q)


# --- the small things of #556 ------------------------------------------------------

def test_a_line_break_in_a_name_keeps_its_row_one_row():
    rep = known()
    rep["detectors"][-1]["rows"][0]["detail"] = "line\nbreak #7"
    rep["detectors"][-1]["rows"][0]["location"] = "pipe | in\r\nname #4"
    written = report_mod.to_markdown(plain.annotate(copy.deepcopy(rep)))
    rows = [line for line in written.splitlines() if "break #7" in line]
    check("report.md has the row on one line, and the name with it",
          len(rows) == 1 and rows[0].startswith("|") and "pipe \\| in name #4" in rows[0], rows)
    fold = page_of(rep).one("article", id="technical")
    md_ = fold.one("div", "md")
    check("the page draws no extra table from it", "break #7" not in "".join(p.text for p in md_.all("p"))
          and not [th for th in md_.all("th") if "name #4" in th.text])


def test_a_marker_to_move_is_grey_and_cannot_be_ticked():
    near = row("AGENTTMP_app_marker", 2442.48, count=2,
               detail="near miss: entered from 2: (top level),load_state — on DefaultDispatch")
    rep = plain.annotate(make([entry("repeated_work", [near]), entry("gc_pressure", [])], duration=5700.0))
    page = page_of(rep)
    tr = rows_of(page)["repeated_work"]
    check("its own word, grey", level_of(page, "repeated_work") == "A marker to move" and tr.attrs["data-group"] == "grey",
          tr.attrs)
    check("nothing to tick", not tr.all("input"))


# --- the page's head, as the start page's (#1492) ---------------------------------------

def test_the_report_opens_with_a_head_of_its_verdict_its_numbers_and_one_action():
    page = page_of(known())
    head = page.one("header", "pg-head")
    check("the head comes first in the page, before any card",
          page.one("main").kids[0] is head)
    check("its h1 is the verdict's first sentence, the time in it",
          head.one("h1").text == "The launch takes 1.9 s" and head.one("h1").one("span", "pg-num").text == "1.9 s",
          head.one("h1").text)
    said = [s.text for s in head.one("p", "pg-sub").all("span")]
    check("the line under it is the verdict, the limit and the launches",
          said[:3] == ["Over the limit", "limit 0.5 s", "3 launches"], said)
    why = head.one("span", id="agent-head-why")
    check("and why Dig deeper is off, which a tick hides (`picks.js`)",
          why.text == "· flag a check to dig deeper" and why.one("span").attrs.get("aria-hidden") == "true", why.text)
    go = head.one("button", "primary")
    check("its one primary action is Dig deeper, the agent's tile's own, off until a check is ticked",
          go.text == "Dig deeper" and go.attrs["id"] == "agent-go" and "disabled" in go.attrs
          and go.attrs["aria-describedby"] == "agent-why" and page.one("p", id="agent-why"))
    check("no card repeats it: one Dig deeper button in the page, the head's",
          [b.text for b in page.one("main").all("button", "primary")] == ["Dig deeper"],
          [b.text for b in page.one("main").all("button", "primary")])
    launch = page.one("article", "launch")
    check("the launches' tile says nothing the head says: no figure of the time, no verdict's pill",
          len(page.all("h1")) == 1 and not launch.all("span", "st") and "The launch takes" not in launch.text
          and launch.one("div", "runs"), launch.text)
    cells = launch.one("ul", "cal").all("li")
    check("the launches are cells: fastest, the median larger, slowest, each with its time, as the head says it, "
          "to one digit more where two would read alike (#1522)",
          [(c.one("span").text, c.one("b").text) for c in cells]
          == [("fastest", "1.90 s"), ("median", "1.92 s"), ("slowest", "1.98 s")]
          and [c.attrs["class"] for c in cells] == ["cl", "cl md", "cl"],
          [(c.one("span").text, c.one("b").text, c.attrs["class"]) for c in cells])
    check("under them how many launches and the limit",
          launch.one("p", "runs-k").text == "3 launches · limit 0.5 s", launch.one("p", "runs-k").text)


def test_two_launches_are_two_cells_and_one_is_none():
    rep = known()
    rep["runs"] = 2
    launch = page_of(rep).one("article", "launch")
    check("two recordings: the fastest and the slowest, no median",
          [c.one("span").text for c in launch.one("ul", "cal").all("li")] == ["fastest", "slowest"])
    rep["runs"] = 1
    check("one recording: no spread to show", not page_of(rep).one("article", "launch").all("ul", "cal"))


def test_a_report_with_nothing_to_dig_into_offers_check_again_where_the_page_has_it():
    rep = known()
    rep["detectors"] = []
    again = ('<form class="rowf go"><button type="submit" class="btn primary">Check again</button></form>',
             '<p class="small sub go-hint" id="again-note">5 launches, about a minute.</p>')
    page = page_of(rep, again=again)
    head = page.one("header", "pg-head")
    check("Check again is the head's action, alone", head.one("button", "primary").text == "Check again"
          and not head.all("p", id="again-note"))
    check("its line is the launches' tile's", page.one("article", "launch").one("p", id="again-note").text
          == "5 launches, about a minute.")
    check("a page on disk has none", not page_of(rep).one("header", "pg-head").all("div", "pg-act"))


def test_no_limit_set_is_a_sentence_and_not_a_figure():
    rep = known()
    rep["verdict"] = {**rep.get("verdict", {}), "budget_ms": None, "level": plain.NO_LIMIT,
                      "text": "The launch takes 1.9 s. No time limit is set, so there is nothing to compare it with."}
    page = page_of(rep, limit={"html": "<form></form>"})
    tile = page.one("article", "lim-tile")
    check("the tile says it in words, in the size of text", tile.one("p", "lim-none").text == "No limit is set."
          and not tile.all("span", "n-big"), tile.text)
    check("and the head says no limit", [s.text for s in page.one("p", "pg-sub").all("span")][:1] == ["No time limit"])


_TIMES = re.compile(r"(\d+(?:[.,]\d+)?)\s?(s|ms|с|мс)\b")


@pytest.mark.parametrize("code", ["en", "ru"])
def test_the_reports_times_are_in_one_unit_and_to_one_decimal(code):
    """The head, the limit, the launches and the main thread's key say the
    launch's times as the start page does (#1530): in the limit's unit, to a
    tenth of a second (the launches to a hundredth where two would read
    alike, #1522), where the verdict's sentence says "1.005 s" to keep
    its ratio its own, and the key's small parts "under 0.1 s", not "88 ms"
    beside "0.8 s"."""
    rep = make([entry("gc_pressure", [])], duration=1005.0, budget=300.0)
    rep["window"] |= {"duration_ms_min": 990.0, "duration_ms_max": 1210.0, "main_thread": {
        "on_cpu": 800.0, "sleeping": 88.0, "waiting_for_cpu": 0.0, "in_kernel": 82.0, "window_ms": 1005.0}}
    rep = plain.annotate(rep)
    check("the verdict's sentence keeps its digits", "takes 1.005 s" in rep["verdict"]["text"], rep["verdict"]["text"])
    with i18n.use(code):
        page = read(report_page.render(rep))
    parts = [page.one("h1"), page.one("p", "pg-sub"), page.one("p", "runs-k"),
             *page.one("ul", "seg-k").all("li"), page.one("article", "lim-tile").one("div", "num-row"),
             *page.one("article", "lim-tile").all("p", "lim-k")]
    said = [m for part in parts for m in _TIMES.findall(part.text.replace("\xa0", " "))]
    check("there are the head's, the limit's and the key's", len(said) == 8, said)
    check("in one unit", {u in ("s", "с") for _, u in said} == {True}, said)
    check("to one decimal", all(len(n.replace(",", ".").partition(".")[2]) == 1 for n, _ in said), said)
    cells = [_TIMES.fullmatch(b.text.replace("\xa0", " ")).groups() for b in page.one("ul", "cal").all("b")]
    point = "." if code == "en" else ","
    check("the launches, 990, 1005 and 1210 ms, in that unit too, to one digit more: at one, two would read 1.0 s "
          "(#1522)", [n for n, _ in cells] == [x.replace(".", point) for x in ("0.99", "1.00", "1.21")]
          and {u in ("s", "с") for _, u in cells} == {True}, cells)
    check("the head says the launch as its cells do", page.one("h1").one("span", "pg-num").text.replace("\xa0", " ")
          == ("1.0 s" if code == "en" else "1,0 с"), page.one("h1").text)


@pytest.mark.parametrize("code", ["en", "ru"])
def test_a_launch_under_a_second_with_no_limit_is_said_in_whole_milliseconds(code):
    """With no limit, a launch under a second is said as the compare page and
    the notes say one: in whole milliseconds, its head, its launches and its
    main thread alike, not "0.4 s" over a median of "0.42 s"."""
    rep = make([entry("gc_pressure", [])], duration=423.0, budget=None)
    rep["window"] |= {"duration_ms_min": 413.0, "duration_ms_max": 438.0, "main_thread": {
        "on_cpu": 297.0, "sleeping": 92.0, "waiting_for_cpu": 0.0, "in_kernel": 3.0, "window_ms": 423.0}}
    rep = plain.annotate(rep)
    with i18n.use(code):
        page = read(report_page.render(rep))
    ms = "ms" if code == "en" else "мс"
    clean = lambda node: node.text.replace("\xa0", " ")  # noqa: E731
    check("the head says 423 ms", clean(page.one("h1").one("span", "pg-num")) == f"423 {ms}", page.one("h1").text)
    check("the launches, 413, 423 and 438 ms",
          [clean(b) for b in page.one("ul", "cal").all("b")] == [f"{x} {ms}" for x in (413, 423, 438)],
          [b.text for b in page.one("ul", "cal").all("b")])
    well = page.one("div", "mt")
    check("the main thread's well says the 423 ms", clean(well.one("p", "mt-t")).endswith(f"423 {ms}"), well.text)
    check("its parts, 297, 92 and 3 ms",
          [clean(b) for b in well.one("ul", "seg-k").all("b")] == [f"{x} {ms}" for x in (297, 92, 3)],
          [b.text for b in well.one("ul", "seg-k").all("b")])
    parts = [page.one("h1"), page.one("p", "pg-sub"), page.one("div", "runs"), well]
    said = [m for part in parts for m in _TIMES.findall(clean(part))]
    check("and no time under a second in seconds", said and all(u in ("ms", "мс") for _, u in said), said)



def test_a_long_name_is_said_in_full_once_on_its_tile(fixture_report):
    """#1549: the composables tile said its first row's whole name three
    times: in the headline, on the first bar and in the sentence."""
    import html as html_mod
    full = "com.example.app.ui.FeedScreen (FeedScreen.kt:24)"
    report = plain.annotate(json.loads(json.dumps(fixture_report)))
    for code in ("en", "ru"):
        with i18n.use(code):
            page = report_page.render(report)
        start = page.index('id="check-composables"')
        shown = page[start:page.index("<details", start)]
        text = html_mod.unescape(re.sub(r"<[^>]+>", " ", shown.split(">", 1)[1]))
        check(f"{code}: outside Details the tile writes the row's whole name nowhere (#1582)", full not in text, text)
        check(f"{code}: the first bar and the sentence by its short name",
              re.search(r'<span class="mb-n"[^>]*>FeedScreen</span>', shown)
              and re.search(r'<p class="c-said"><code>FeedScreen</code> ', shown), shown)
    check("the report's own sentence says the name whole",
          full in next(d for d in report["detectors"] if d["id"] == "composables")["plain"]["found"])
    check("a short name drops a file and line and a package, and keeps a name of none",
          [report_page.short_name(n) for n in (full, "com.example.app.StoreRepository.load", "StuckForever",
                                               "(no section)", "OkHttp Dispatcher", "a.b (x.kt:1) y")]
          == ["FeedScreen", "StoreRepository.load", "StuckForever", "(no section)", "OkHttp Dispatcher",
              "a.b (x.kt:1) y"])


def test_a_tiles_headline_names_its_first_row_short_and_details_in_full(fixture_report):
    """#1582: after #1557 the composables tile's bars said `FeedScreen` and
    `FeedItem`, and its headline under "23 ms" still said
    `com.example.app.ui.FeedScreen (FeedScreen.kt:24)`, over two lines."""
    full = "com.example.app.ui.FeedScreen (FeedScreen.kt:24)"
    report = plain.annotate(json.loads(json.dumps(fixture_report)))
    for code in ("en", "ru"):
        with i18n.use(code):
            tile = page_of(report).one("article", id="check-composables")
        more = tile.one("details")
        outside = " ".join(kid for n in (tile, *tile.walk()) if n.tag != "details" and not n.inside("details")
                           for kid in n.kids if isinstance(kid, str))
        check(f"{code}: outside Details the tile's text holds no whole name", full not in outside, outside)
        name = tile.one("div", "num-row").one("code")
        check(f"{code}: the headline names it short", name.text == "FeedScreen", name.text)
        check(f"{code}: with its whole name as the tooltip", name.attrs.get("title") == full, name.attrs)
        check(f"{code}: Details writes it whole", full in more.text, more.text)


def test_every_bar_on_a_tile_is_named_by_its_short_name(fixture_report):
    """#1557: after #1549 the composables tile named its first bar
    `FeedScreen` and the one under it in full, one chart named two ways."""
    report = plain.annotate(json.loads(json.dumps(fixture_report)))
    for code in ("en", "ru"):
        with i18n.use(code):
            tile = page_of(report).one("article", id="check-composables")
        bars = tile.one("div", "mb").all("span", "mb-n")
        check(f"{code}: the tile has two parts", len(bars) == 2, [b.text for b in bars])
        check(f"{code}: each bar by its short name", [b.text for b in bars] == ["FeedScreen", "FeedItem"],
              [b.text for b in bars])
        check(f"{code}: its whole name is its tooltip",
              [b.attrs.get("title") for b in bars] == ["com.example.app.ui.FeedScreen (FeedScreen.kt:24)",
                                                        "com.example.app.ui.FeedItem (FeedItem.kt:31)"],
              [b.attrs for b in bars])
        check(f"{code}: the headline names the first one short too (#1582)",
              tile.one("div", "num-row").text.endswith("FeedScreen") and "com.example" not in tile.one("div", "num-row").text,
              tile.one("div", "num-row").text)
    with i18n.use("ru"):
        threads = page_of(report).one("article", id="check-monitor_contention").one("div", "mb").all("span", "mb-n")
    check("a name that is short already has no tooltip, and the main thread is a word",
          [(b.text, b.attrs.get("title")) for b in threads]
          == [("StuckForever", None), ("LockWaiter", None), ("главный поток", None)],
          [(b.text, b.attrs) for b in threads])


def whole_recording(budget=None):
    """A scroll scenario's report whose window is the whole recording,
    20 s as the scenario set it, with two checks worth a look."""
    rep = make([entry("binder_txn", [row("Sync", 41.0, runs="5/5")]), entry("gc_pressure", [row("gc", 90.0, runs="5/5")])],
               duration=20000.0, budget=budget, runs=5, startup=False)
    rep["window"]["defined_by"] = "whole"
    return plain.annotate(rep)


@pytest.mark.parametrize("lang", ["en", "ru"])
def test_a_whole_recording_heads_with_what_the_checks_found(lang):
    """#1695: a scenario whose window is the whole recording headed "The
    recording takes 20.0 s", the length the scenario set, which says nothing
    of the app; it drew the fastest, median and slowest of that length, and
    its Time limit card asked how long the launch may take. The head says
    what the checks found, there are no such cells, and the card names the
    recording, in the page's language."""
    from echolot.pages import i18n

    with i18n.use(lang):
        page = page_of(whole_recording(budget=25000.0))
        found, takes = i18n.t("report.head.found.yellow", n=2), i18n.t("plain.verdict.takes.recording", took="")
        sub, launch = i18n.t("report.limit.sub.recording"), i18n.t("dash.what.launch")
    head = page.one("h1").text
    check("the head says what the checks found", head == found, head)
    check("and not how long the recording takes", takes.split("{")[0].strip(" .") not in head, head)
    check("no fastest, median and slowest of the recording's length", not page.all("ul", "cal"))
    tile = page.one("article", "lim-tile").text
    check("the Time limit card names the recording, not a launch", sub in tile and launch.lower() not in tile.lower(), tile)
    # The head and its line count five recordings, and so does every check's row.
    with i18n.use(lang):
        five, three = i18n.t("report.in_all.recording", n=5), i18n.t("report.in_all.recording", n=3)
    check("the rows count the recordings the line does", five in page.text and three not in page.text, page.text[:400])


# --- the heavy-work tile beside the binder tile ---------------------------------------------

BINDER_ON_MAIN = [row(MAIN, 72.1, runs="5/5", count=31, max_ms=9.4, thread="main thread", detail="main thread")]
BLOCK_UNDER_BINDER = [row("binder transaction", 72.1, runs="5/5", count=31, self_ms=72.1, max_ms=9.4, detail=MAIN),
                      row("activityStart", 120.0, runs="5/5", self_ms=56.5, max_ms=120.0, detail=MAIN),
                      row("makeApplication", 90.0, runs="5/5", self_ms=44.8, max_ms=90.0, detail=MAIN)]


def heavy_work(binder_rows, block_rows=BLOCK_UNDER_BINDER):
    """The heavy-work tile and its report: a cold start whose main thread's
    largest slice is `binder transaction`, beside a binder check with
    `binder_rows`."""
    report = plain.annotate(make([entry("binder_txn", copy.deepcopy(binder_rows)),
                                  entry("main_thread_block", copy.deepcopy(block_rows))], duration=900.0, runs=5))
    return page_of(report).one("article", id="check-main_thread_block"), report


def test_the_heavy_work_tile_leaves_the_binder_tiles_calls_to_it():
    """A binder call on the main thread is a wait for another process, and the
    binder tile says how long the main thread waited on them: the heavy-work
    tile does not lead with the same figure and call it its own work."""
    tile, report = heavy_work(BINDER_ON_MAIN)
    binder = page_of(report).one("article", id="check-binder_txn").one("span", "n-big").text
    head = tile.one("div", "num-row")
    check("the binder tile's figure is the calls'", binder.replace("\xa0", " ") == "72 ms", binder)
    check("the heavy-work tile's headline is not the binder tile's figure",
          head.one("span", "n-big").text != binder, head.text)
    check("it names the heaviest of the rest", head.one("code").text == "activityStart", head.text)
    # 56.5 ms of its own work, a time under a second: whole milliseconds (#1787).
    check("its figure in whole milliseconds", head.one("span", "n-big").text.replace("\xa0", " ") == "57 ms", head.text)
    bars = [b.text for b in tile.one("div", "mb").all("span", "mb-n")]
    check("its bars leave the calls out", bars == ["activityStart", "makeApplication"], bars)
    check("its headline is its first bar's figure",
          head.one("span", "n-big").text == tile.one("div", "mb").all("span", "mb-v")[0].text, head.text)
    said = tile.one("p", "c-said").text
    check("its sentence says no own work of the calls", "binder transaction" not in said
          and said.startswith("The heaviest piece is activityStart"), said)
    found = next(d for d in report["detectors"] if d["id"] == "main_thread_block")["plain"]["found"]
    check("nor does the report's", "`binder transaction`" not in found, found)
    check("Details still lists every row", "binder transaction" in tile.one("details").text, tile.one("details").text)


@pytest.mark.parametrize("binder_rows", [
    pytest.param([], id="binder-found-nothing"),
    pytest.param([row("Sync Worker", 72.1, runs="5/5", count=31, max_ms=9.4, thread="background",
                      detail="background")], id="binder-found-another-thread")])
def test_without_the_binder_tile_on_the_main_thread_the_heavy_work_tile_leads_with_the_calls(binder_rows):
    """Where the binder tile says nothing of the main thread, the heavy-work
    tile is the only one to tell its calls, and keeps them first."""
    tile, report = heavy_work(binder_rows)
    head = tile.one("div", "num-row")
    check("it leads with the calls", head.one("code").text == "binder transaction", head.text)
    bars = [b.text for b in tile.one("div", "mb").all("span", "mb-n")]
    check("its bars keep them", bars == ["binder transaction", "activityStart", "makeApplication"], bars)
    check("and so does its sentence", tile.one("p", "c-said").text.startswith(
        "The heaviest piece is binder transaction: 72 ms of its own work"), tile.one("p", "c-said").text)


def test_a_heavy_work_tile_of_nothing_but_calls_still_tells_them():
    """With every row a binder call, there is no rest to lead with: the tile
    tells the calls as it would alone."""
    tile, _ = heavy_work(BINDER_ON_MAIN, BLOCK_UNDER_BINDER[:1])
    check("it leads with the calls", tile.one("div", "num-row").one("code").text == "binder transaction",
          tile.one("div", "num-row").text)
    check("in its sentence too", tile.one("p", "c-said").text.startswith("The heaviest piece is binder transaction"),
          tile.one("p", "c-said").text)


def test_a_heavy_work_tile_read_from_its_file_says_what_its_sentence_says():
    """Read back from report.json, the tile leaves the calls to the binder tile
    where its sentence is this version's, and leads with them where the
    report keeps the sentence another version wrote of every row: its
    figure, its headline and its sentence then tell one row."""
    _, report = heavy_work(BINDER_ON_MAIN)
    report = json.loads(json.dumps(report))
    tile = page_of(report).one("article", id="check-main_thread_block")
    check("this version's sentence: the rest leads", tile.one("div", "num-row").one("code").text == "activityStart",
          tile.one("div", "num-row").text)
    block = next(d for d in report["detectors"] if d["id"] == "main_thread_block")
    block["plain"]["found"] = ("The heaviest piece is `binder transaction`: 72 ms of its own work, in all 5 launches. "
                               "That is 8% of the launch. 2 more pieces took long, too.")
    tile = page_of(report).one("article", id="check-main_thread_block")
    head = tile.one("div", "num-row")
    check("another version's sentence: its row leads", head.one("code").text == "binder transaction"
          and head.one("span", "n-big").text.replace("\xa0", " ") == "72 ms", head.text)
    bars = [b.text for b in tile.one("div", "mb").all("span", "mb-n")]
    check("with every row on its bars", bars == ["binder transaction", "activityStart", "makeApplication"], bars)
