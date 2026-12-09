#!/usr/bin/env python3
"""The comparison as a page: `comparison.html`, beside `comparison.json`.

The page is drawn from a comparison and its plain reading (`echolot/moves.py`)
and adds labels alone, so what is pinned here is that:

  - it is one file that names no address, and the same comparison gives the
    same bytes;
  - every word about a check is the reading's, and a movement is an icon and
    a word, never a colour alone;
  - it says once, under the verdict, that a colour here is a direction;
  - `compare --html` writes it beside the comparison. That `echolot ui` serves
    the same page is in `tests/test_ui_after.py`.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import echolot  # noqa: E402
from echolot import compare as compare_mod  # noqa: E402
from echolot import moves, needs, recorder  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.main import main  # noqa: E402
from echolot.pages import compare_page, i18n, kit  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_moves import entry, known, report, row, steady  # noqa: E402
from tests.test_report_page import SCHEME, outside, own_face, read  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PAGES = Path(echolot.__file__).resolve().parent / "pages"


def comparison(before, after):
    """What `compare --html` builds: the comparison with its plain reading."""
    cmp = compare_mod.build(before, after, before_path="before.json", after_path="after.json")
    return moves.annotate(cmp, before, after)


def page_of(before, after, **kw):
    return read(compare_page.render(comparison(before, after), **kw))


def rows_of(page):
    """Every check, by its key, in the page's order: a tile for one that found
    something on a side, a row of the tile of its kind for one fine both
    times or not checked."""
    return {n.attrs["data-id"]: n for n in page.walk() if "data-id" in n.attrs}


def panel_of(page, did):
    """What a check's Details opens in place, or what its row opens: why it
    matters, what each report said of it, and its rows."""
    node = rows_of(page)[f"mv-{did}"]
    return node.one("div", "grp-b") if node.tag == "details" else node.one("details", "more").one("div", "more-b")


def title_of(node):
    return (node.all("h3") or node.all("span", "grp-n"))[0].text


def said_of(node):
    return (node.all("p", "c-said") or node.all("p", "grp-s"))[0]


def pill_of(node):
    """The movement a check's tile says beside its title."""
    return node.one("div", "t-head").one("span", "st")


@pytest.fixture(scope="module")
def demo(demo_report, demo_changed_report):
    """The demo app's five repeats against the same five with its one change planted."""
    return comparison(demo_report, demo_changed_report)


def every_movement():
    """A pair with a check of every movement in it."""
    def pair(did, b, a, **kw):
        return entry(did, b, **kw), entry(did, a, **kw)
    pairs = [
        pair("main_thread_waits", [steady("worker_pool_#", 700, detail="blocked in loadConfig")], []),
        pair("uninstrumented_cpu", [steady("worker_pool_0", 500), steady("worker_pool_1", 400)], [steady("worker_pool_0", 200)]),
        pair("main_thread_block", [steady("inflate", 300)], [steady("inflate", 600), steady("bind", 250)]),
        pair("repeated_work", [], [steady("loadConfig", 240, detail="entered from 2: a, b — on main")]),
        pair("binder_txn", [row("main", 40, 200, 230)], [row("main", 45, 50, 52)]),
        pair("gc_pressure", [], []),
        pair("io_wait", [], [], checked=False, reason=needs.NO_PLATFORM_STATE),
    ]
    before = report([b for b, _ in pairs], launches=(1968.0, 2118.0, 2166.0), budget=520.0)
    after = report([a for _, a in pairs], launches=(1418.0, 1421.0, 1477.0), budget=520.0)
    return before, after


# --- one file, nothing fetched ----------------------------------------------------------


def test_the_page_names_no_address_of_any_kind(demo):
    for name, cmp in (("the demo", demo), ("by hand", comparison(*every_movement()))):
        text = compare_page.render(cmp)
        check(f"{name}: nothing loads and nothing reaches out", not outside(text), outside(text))
        check(f"{name}: no address anywhere in the file, as text either",
              not SCHEME.search(own_face(text)) and "//www." not in text, SCHEME.findall(own_face(text))[:5])
        page = read(text)
        check(f"{name}: two scripts, both written into the file",
              [s.attrs for s in page.all("script")] == [{}, {}], [s.attrs for s in page.all("script")])
        check(f"{name}: one stylesheet, written into the file", len(page.all("style")) == 1)


def test_the_browser_is_told_to_hold_the_page_to_it():
    cmp = comparison(*known())
    strict = read(compare_page.render(cmp)).one("meta", http_equiv="Content-Security-Policy").attrs["content"]
    check("a page on disk fetches nothing and sends nothing", "default-src 'none'" in strict
          and "form-action 'none'" in strict and "connect-src" not in strict, strict)
    served = read(compare_page.render(cmp, policy=kit.SERVED)).one("meta", http_equiv="Content-Security-Policy")
    check("a served one carries the server's policy", served.attrs["content"] == kit.SERVED)


NASTY = '"><script src=https://example.com/x.js></script><img src=x onerror=alert(1)>`</template>&amp;'


def test_a_name_out_of_a_trace_cannot_become_markup():
    before = report([entry("main_thread_waits", [steady(NASTY, 700, detail=NASTY)])], launches=(1968.0, 2118.0, 2166.0))
    after = report([entry("main_thread_waits", [steady(NASTY, 100, detail=NASTY)])], launches=(1418.0, 1421.0, 1477.0))
    after["scenario"] = before["scenario"] = NASTY
    text = compare_page.render(comparison(before, after))
    page = read(text)
    check("one script before the body's and one after, no third", len(page.all("script")) == 2)
    check("no element a name could have brought", not page.all("img") and not outside(text), outside(text))
    check("the name is there, as text, under the check's Details", NASTY.split("`")[0] in panel_of(page, "main_thread_waits").raw())


# --- the same comparison, the same bytes ------------------------------------------------


def test_the_same_comparison_gives_the_same_bytes(demo):
    first = compare_page.render(demo)
    check("twice the same", first == compare_page.render(copy.deepcopy(demo)))
    check("and it survives the file: read back from JSON, the same page",
          first == compare_page.render(json.loads(report_mod.to_json(demo))))


def test_the_bytes_do_not_depend_on_the_process(tmp_path):
    """No clock, no random number, no order a hash decides: the page is of the
    two reports, and of nothing about when or where it was drawn."""
    before, after = every_movement()
    (tmp_path / "before.json").write_text(report_mod.to_json(before), encoding="utf-8")
    (tmp_path / "after.json").write_text(report_mod.to_json(after), encoding="utf-8")
    code = ("import hashlib, json, sys; from echolot import compare, moves; from echolot.pages import compare_page; "
            "b, a = (json.load(open(p, encoding='utf-8')) for p in sys.argv[1:3]); "
            "cmp = moves.annotate(compare.build(b, a, before_path='before.json', after_path='after.json'), b, a); "
            "print(hashlib.sha256(compare_page.render(cmp).encode()).hexdigest())")
    here = hashlib.sha256(compare_page.render(comparison(before, after)).encode()).hexdigest()
    for seed in ("1", "4242"):
        time.sleep(1.1)   # the comparison is stamped to the second, and the page must not show it
        out = subprocess.run([sys.executable, "-c", code, str(tmp_path / "before.json"), str(tmp_path / "after.json")],
                             cwd=ROOT, env={"PYTHONHASHSEED": seed, "PATH": "", "ECHOLOT_NO_RECORD": "1"},
                             capture_output=True, text=True, check=True).stdout.strip()
        check(f"hash seed {seed}, a second later", out == here, (out, here))


def test_rendering_leaves_the_comparison_as_it_was(demo):
    kept = copy.deepcopy(demo)
    compare_page.render(demo)
    check("nothing is written into what was read", demo == kept)


def test_a_comparison_without_its_reading_is_no_page():
    before, after = known()
    bare = compare_mod.build(before, after, before_path="before.json", after_path="after.json")
    check("it says it has none", not compare_page.has_reading(bare) and compare_page.has_reading(comparison(before, after)))
    with pytest.raises(ValueError, match="compare --html"):
        compare_page.render(bare)
    for broken in (None, [], {"plain": "yes"}, {"plain": {"verdict": {}, "checks": []}}):
        check(f"nor does {broken!r}", not compare_page.has_reading(broken))


def _fields(node, path=()):
    """Every place in a part of a comparison: the keys of its objects and the
    first items of its lists."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield path + (k,)
            yield from _fields(v, path + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node[:3]):
            yield path + (i,)
            yield from _fields(v, path + (i,))


ODD = ["zz", ["x"], {"a": 1}, 7, None, True, [{"a": 1}], -1.5]


def test_a_reading_of_the_wrong_shape_says_where_and_any_other_still_draws():
    """Each field of the reading, and of the rows, put to each odd kind of
    value: either the file says which part does not read (`misshapen`), or
    the page is drawn. It never fails (#733)."""
    before, after = every_movement()
    cmp = comparison(before, after)
    check("what compare writes reads", compare_page.misshapen(cmp) is None)
    places = [("plain", *p) for p in _fields(cmp["plain"])] + [("rows",)] + [("rows", 0, k) for k in cmp["rows"][0]]
    failed, said = [], set()
    for place in places:
        for value in ODD:
            odd = copy.deepcopy(cmp)
            node = odd
            for k in place[:-1]:
                node = node[k]
            node[place[-1]] = value
            if not compare_page.has_reading(odd):
                continue
            wrong = compare_page.misshapen(odd)
            if wrong:
                said.add(wrong)
                with pytest.raises(ValueError, match="does not read"):
                    compare_page.render(odd)
                continue
            try:
                compare_page.render(odd)
            except Exception as err:  # noqa: BLE001
                failed.append(f"{place} = {value!r}: {type(err).__name__}: {err}")
    check("every one is drawn or said not to read", not failed, "\n".join(failed[:20]))
    for named in ("`plain.notes` is text, not a list", "`plain.checks[0]` is text, not an object",
                  "`plain.checks[0].before` is text, not an object", "`plain.window.before` is text, not an object",
                  "`plain.window.after.runs` is text, not a whole number"):
        check(f"it names the part: {named}", named in said)


# --- top to bottom ----------------------------------------------------------------------


def test_the_page_from_the_verdict_to_the_technical_comparison():
    text = compare_page.render(comparison(*every_movement()))
    marks = ['<h1 class="h1"', '<ul class="notes">', "A colour on this page", 'class="cmp-fig"', "What changed, check by check",
             'class="tile ov"', "How a movement is decided", 'class="tile chk', 'class="tile grp', "Every row, before and after",
             "The full technical comparison"]
    at = [text.find(m) for m in marks]
    check("each block is there, in this order", all(i >= 0 for i in at) and at == sorted(at), list(zip(marks, at, strict=True)))


def test_the_verdict_is_the_readings_and_the_notes_follow_it():
    before, after = every_movement()
    cmp = comparison(before, after)
    page = read(compare_page.render(cmp))
    top = page.one("article", "cmp-h")
    v = cmp["plain"]["verdict"]
    check("the large pill says the movement, icon and word", top.one("span", "lg").text == "Better"
          and "green" in top.one("span", "lg").attrs["class"] and top.one("span", "lg").all("svg"))
    check("the headline and the sentence are the reading's", page.one("h1").text == v["headline"] == "Faster by 0.7 s"
          and page.one("p", "lead").text == v["text"])
    check("the scenario stands beside the pill", top.one("div", "rowf").one("span", "sub").text == "coldStart")
    notes = page.one("ul", "notes").all("li")
    check("a note per note of the reading, its first words bold",
          [(n.one("b").text, n.one("p").text) for n in notes]
          == [(n["title"], f"{n['title']} {n['text']}") for n in cmp["plain"]["notes"]]
          and [n.one("b").text for n in notes] == ["Still over the limit.", "Not certain check by check yet."])
    check("each with the icon of how much attention it needs", all(n.all("svg") for n in notes))


def _same_set(launches):
    rep = report([entry("gc_pressure")], launches=launches)
    rep["traces"] = [f"coldStart_iter{i:03d}.perfetto-trace" for i in range(len(launches))]
    return rep


@pytest.mark.parametrize("before, after, headline", [
    ((1000.0, 1010.0, 1020.0, 1030.0, 1040.0), (2000.0, 2010.0, 2020.0, 2030.0, 2040.0), "Медленнее на 1,0 с"),
    ((2000.0, 2010.0, 2020.0, 2030.0, 2040.0), (1000.0, 1010.0, 1020.0, 1030.0, 1040.0), "Быстрее на 1,0 с"),
    ((1920.0, 1900.0, 1980.0), None, "С обеих сторон одни и те же записи")])
def test_a_russian_page_says_the_verdict_from_its_facts_in_russian(before, after, headline):
    """#1574: the headline and the sentence of the verdict in the page's
    language, its times in the page's unit; the English page the reading's."""
    sides = ((_same_set(before), _same_set(before)) if after is None else
             (report([entry("gc_pressure")], launches=before), report([entry("gc_pressure")], launches=after)))
    cmp = comparison(*sides)
    v = cmp["plain"]["verdict"]
    check("the same recordings say their raw window in English", after is not None or "1920.0 ms" in v["text"], v)
    with i18n.use("ru"):
        page = read(compare_page.render(cmp))
    said = [page.one("h1").text, page.one("p", "lead").text]
    check("the headline is the facts'", said[0] == headline, said)
    check("its direction said once (#1590)", len(re.findall(r"(?i)быстрее|медленнее", " ".join(said))) <= 1, said)
    for text in said:
        check("no English sentence, no ms, no point", not re.search(r"[A-Za-z]{3,}|\bms\b|\d\.\d",
                                                                    text.replace("\u00a0", " ")), text)
    with i18n.use("en"):
        page = read(compare_page.render(cmp))
    check("in English the reading's own words", [page.one("h1").text, page.one("p", "lead").text]
          == [v["headline"], v["text"]], v)


def test_the_median_after_is_written_one_way_beside_its_limit():
    """#1482: the sentence under the headline said the launch went "to 1.4 s",
    the note under it that it "takes 1.42 s", and the chart's figure 1.4 s
    again. One median is said in one form on the page: the note's, which
    gives it the digits of the limit (0.52 s) and of the ratio beside it."""
    page = page_of(*every_movement())
    went = re.search(r"went from (\S+ s) to (\S+ s)", page.one("p", "lead").text)
    takes = re.search(r"takes (\S+ s)\.", page.one("ul", "notes").all("li")[0].text)
    lanes = page.one("div", "cmp-fig").all("div", "cr")[1:]
    figures = [r.one("div", "cr-v").one("b").text for r in lanes]
    check("the sentence and the note say the median after alike", went and takes
          and went.group(2) == takes.group(1) == "1.42 s", (went and went.groups(), takes and takes.group(1)))
    check("the median before in the same form, in the sentence and on the chart",
          went.group(1) == figures[0] == "2.12 s" and figures[1] == takes.group(1), (went.groups(), figures))
    check("and the ratio is the quotient of what is written", "2.7 times as long" in page.one("ul", "notes").text
          and f"{1.42 / 0.52:.1f}" == "2.7")


def window_axis(page):
    """The window chart's axis: its unit, its ticks, the mark past its end
    if any, and the rows that draw the limit's line."""
    fig = page.one("div", "cmp-fig")
    ax = fig.one("div", "ax")
    past = ax.all("span", "ax-past")
    return (ax.one("span", "ax-u").text, [x.text for x in ax.one("div", "ticks").all("span")],
            past[0].text if past else None, len(fig.all("i", "thr")), [x.text for x in fig.one("p", "key").all("span")])


@pytest.mark.parametrize("code", ["en", "ru"])
def test_a_limit_far_past_the_launches_is_a_mark_past_the_axis(code):
    """#1645: with a 5 s limit and launches of 170 and 400 ms the axis ran to
    5 000 ms and both bars sat in its first eighth. Past twice the largest
    median, the axis ends at the medians and the limit is a mark past its
    end, "limit 5,000 ms →"; a limit within reach stays on the axis."""
    def axis(budget):
        before = report([], launches=(166.0, 170.0, 174.0), budget=budget)
        after = report([], launches=(396.0, 400.0, 404.0), budget=budget)
        with i18n.use(code):
            return window_axis(page_of(before, after))

    unit, ticks, past, lines, key = axis(5000.0)
    per = 1000.0 if unit.split(",")[0] in ("s", "с") else 1.0
    end = float(ticks[-1].replace("\u00a0", "").replace(" ", "").replace(",", ".")) * per
    check("the axis ends at the medians, under a second", 404 <= end < 1000, (unit, ticks))
    check("the limit a mark past its end, in the chart's unit", past == ("limit 5,000 ms →" if code == "en"
                                                                         else "лимит 5 000 мс →"), past)
    check("with no line on the axis, and not in the key as one", lines == 0 and not any(
        "limit" in k or "лимит" in k for k in key), (lines, key))
    unit, ticks, past, lines, key = axis(500.0)
    check("a limit within reach stays on the axis, its line on each row it is for", past is None and lines == 2
          and any("limit" in k or "лимит" in k for k in key), (past, lines, key))


def test_what_a_colour_means_is_said_once_where_the_first_pill_is():
    text = compare_page.render(comparison(*every_movement()))
    page = read(text)
    said = [p for p in page.all("p") if p.text.startswith("A colour on this page says which way something moved")]
    check("once", len(said) == 1 and text.count("A colour on this page") == 1)
    check("in words: the three directions, and that the report means something else",
          "green got better, red got worse, grey was not called a change" in said[0].text
          and "On the report, and beside the notes above, a colour says how much attention" in said[0].text, said[0].text)
    fold = said[0].parent.parent
    block = page.one("h1").parent
    check("in the verdict's own block, under its pill, folded closed under its Details at the block's foot",
          fold.tag == "details" and "foot" in fold.attrs["class"] and fold.one("summary").text == "Details"
          and fold.parent is block and [k for k in block.kids if not isinstance(k, str)][-1] is fold
          and "open" not in fold.attrs)


def test_a_verdict_with_nothing_to_note_has_no_list():
    four = (2000.0, 2010.0, 2020.0, 2030.0)
    page = page_of(report([entry("gc_pressure")], launches=four), report([entry("gc_pressure")], launches=four))
    check("no notes, no empty list", not page.all("ul", "notes"))
    check("and the sentence on colour names no notes", "On the report a colour says how much attention something needs."
          in page.text and "notes above" not in page.text)
    check("and the verdict is grey: no change", "grey" in page.one("span", "lg").attrs["class"]
          and page.one("span", "lg").text == "No change" and page.one("h1").text == "No clear change")


def test_a_launch_slower_short_of_a_change_is_grey_with_the_arrow_of_its_direction():
    """#1076: a move that holds under a fifth is named, and not called worse."""
    from tests.test_moves import CLEAN, PLANTED
    sides = []
    for launches in (CLEAN, PLANTED):
        rep = report([entry("gc_pressure")], launches=launches)
        rep["window"]["values"] = list(launches)
        sides.append(rep)
    pill = page_of(*sides).one("span", "lg")
    check("the word, in grey", pill.text == "Slower" and "grey" in pill.attrs["class"], pill.attrs)
    shapes = {m: kit.move_icon(m) for m in (moves.SLOWER, moves.FASTER, moves.NO_CHANGE, moves.WORSE, moves.BETTER)}
    check("each with a shape of its own", len(set(shapes.values())) == 5)
    check("drawn in grey, the tint of no change called", all("var(--grey)" in shapes[m] and "var(--red)" not in shapes[m]
                                                             for m in (moves.SLOWER, moves.FASTER)), shapes)


def test_a_russian_comparison_says_its_notes_and_its_times_in_russian():
    """#1589: the Russian comparison page said its two notes under the
    verdict in English ("Still over the limit. The launch takes 1.42 s. …",
    "Not certain check by check yet."), its axis in «s, медиана», and the
    times on its check tiles and in their tooltips in "ms". The notes are
    said anew from the reading's facts, and every time in «с» and «мс». The
    technical comparison is the CLI's own text, and a check's explanation is
    the reading's English: both are left out here."""
    with i18n.use("ru"):
        page = page_of(*known())
    notes = page.one("ul", "notes")
    check("the note of the limit, in Russian", "Всё ещё дольше лимита. Запуск длится 1,42 с. Вы задали 0,52 с, так что "
          "это в 2,7 раза дольше." in notes.text, notes.text)
    check("and the one on launches too few to say which single changes hold",
          "По отдельным проверкам пока не сказать. 3 запусков до и 3 после мало, чтобы сказать" in notes.text, notes.text)
    check("no note in English", not re.search(r"Still over|Not certain|The launch takes|times as long", notes.text),
          notes.text)
    unit = page.one("div", "cmp-fig").one("span", "ax-u").text
    check("the axis in seconds, said in Russian", unit == "с, медиана", unit)
    for node in page.all("div", "md") + page.all("p", "c-said") + page.all("p", "grp-s") + page.all("script"):
        node.parent.kids.remove(node)
    said = page.one("body").text + " ".join(v for n in page.walk() for k, v in n.attrs.items()
                                             if k in ("data-tip", "aria-label", "title"))
    check("a time in «мс» everywhere, never in ms", not re.search(r"\bms\b", said),
          re.findall(r".{30}\bms\b.{10}", said))
    tiles = [n.text for n in page.all("div", "ba")]
    check("the tiles say their times so", any("мс" in t for t in tiles), tiles)


def _russian(before, after):
    with i18n.use("ru"):
        return read(compare_page.render(comparison(before, after)))


# What the reading says in English, and a page in Russian may not.
ENGLISH = ("Added up", "cannot tell a change", "Record 3", "Besides the app", "A time can move",
           "The technical comparison says", "Too few launches", "In every run", "No check reads these",
           "are too few to call", "overlap, so it is not counted", "of its findings", "is new.")


def test_a_russian_comparison_says_its_checks_and_its_notes_in_russian():
    """#1606: under «Подробнее» a check said what it found in English ("Added
    up, what this check found went from 0.3 s to 0.9 s."), and so did the
    notes on launches too few to tell a change, on two sides not recorded
    alike, and on work only one side has. `comparison.json` keeps the
    English; the page reads each sentence back as its message."""
    from tests.test_one_sided_names import JIT, side
    page = _russian(*every_movement())
    said = {c["movement"]: c for c in compare_page._checks(comparison(*every_movement())["plain"])}
    for movement in (moves.WORSE, moves.BETTER, moves.NO_CHANGE):
        node = rows_of(page)[said[movement]["key"]]
        text = " ".join(p.text for p in node.all("p") if {"c-said", "grp-s"} & set(p.attrs.get("class", "").split()))
        check(f"a {movement} check says what it found in Russian", text.startswith("В сумме найденное этой проверкой")
              and not any(e in text for e in ENGLISH), text)
    for movement, lead in ((moves.GONE, "Сейчас эта проверка ничего не находит. Раньше: Главный поток ждал"),
                           (moves.NEW, "Раньше эта проверка ничего не находила. Сейчас: `loadConfig` вызывается")):
        node = rows_of(page)[said[movement]["key"]]
        text = node.one("p", "c-said").text
        check(f"a check {movement} says its opening, and quotes its report's finding, in Russian",
              text.startswith(lead.replace("`", "")), text)

    odd = [row("main", 448.0, 430.0, 470.0), row("worker", 90.0, of=3)]
    few = _russian(report([entry("binder_txn", odd)], launches=(877.0, 938.0, 1076.0), budget=520.0),
                   report([entry("binder_txn", [row("main", 270.0, 276.0)])], launches=(945.0, 1005.0), budget=520.0))
    unlike = [report([entry("gc_pressure")]), report([entry("gc_pressure")])]
    unlike[0]["environment"] = {"compile": {"filter": "speed-profile", "reason": "install-dm"}}
    unlike[1]["environment"] = {"compile": {"filter": "verify", "reason": "install"}}
    unlike[0]["config"], unlike[1]["config"] = {"sha": "aaa"}, {"sha": "bbb"}
    one_side = _russian(side([{"common": 30.0}] * 3), side([{"common": 30.0, JIT: 6.0}] * 3))
    for name, page, words in (
            ("too few", few, "Слишком мало запусков, чтобы судить. 3 запусков до и 2 после мало, чтобы отличить"),
            ("not recorded alike", _russian(*unlike), "Записаны не одинаково. Кроме приложения, между ними отличалось"),
            ("work only one side has", one_side, "Работа, которая есть только с одной стороны.")):
        notes = page.one("ul", "notes").text
        check(f"the note {name} in Russian", words in notes and not any(e in notes for e in ENGLISH), notes)
    listed = one_side.one("ul", "notes").one("p", "small").text
    check("and the names it lists", listed.startswith("Во всех прогонах после и ни в одном прогоне до: ")
          and "(6 мс на прогон, Jit thread pool)" in listed, listed)
    record = few.one("ul", "notes").text
    check("a note says its numbers in digits throughout", "4 с каждой стороны или 3 против 5" in record
          and "четыре" not in record, record)


def test_a_russian_check_not_checked_and_its_rows_say_why_in_russian():
    """#1614: a check the recording gave nothing to read said its reason in
    English, in its sentence and under each side, and a row's caption under
    its bar ("blocked in loadConfig") stayed the detector's English."""
    page = _russian(*every_movement())
    blind = rows_of(page)["mv-io_wait"]
    reason = "В записи нет состояния самого телефона"
    said = [n.text for n in blind.walk() if n.tag == "p" and "grp-s" in n.attrs.get("class", "").split()]
    check("the check's sentence says why in Russian", said and said[0].startswith("Не проверено ни разу")
          and reason in said[0], said)
    sides = panel_of(page, "io_wait").one("dl", "props").text
    check("and so does each side", sides.count(reason) == 2 and "phone" not in sides, sides)
    captions = {s.text for s in page.walk() if s.tag == "span" and "cr-s" in s.attrs.get("class", "").split()}
    check("a row's caption is said in Russian, its names as they are",
          {"заблокирован в loadConfig", "входы из 2: a, b — в main"} <= captions, captions)


def _served(before, after):
    """A comparison as `echolot ui` serves it: of two reports read from their
    files, and itself read back from comparison.json."""
    b, a = (json.loads(json.dumps(r)) for r in (before, after))
    return json.loads(report_mod.to_json(comparison(b, a)))


def _texts(cmp):
    """What the page says of each check, in Russian, by its id."""
    with i18n.use("ru"):
        return {c["id"]: c for c in compare_page._checks(cmp["plain"])}


def test_a_served_russian_comparison_says_what_each_report_found_in_russian():
    """#1615: `comparison.json` keeps a report's sentence in English, so the
    page `echolot ui` serves said a check gone or new, and each side of a
    check, in English. The file keeps its messages beside it now."""
    said = _texts(_served(*every_movement()))
    gone = said["main_thread_waits"]
    check("a check gone quotes its report in Russian", gone["text"]
          .startswith("Сейчас эта проверка ничего не находит. Раньше: Главный поток ждал"), gone["text"])
    check("a check new does", said["repeated_work"]["text"]
          .startswith("Раньше эта проверка ничего не находила. Сейчас: `loadConfig` вызывается"), said["repeated_work"]["text"])
    with i18n.use("ru"):
        side = compare_page._side(said["main_thread_block"]["before"])
    check("and a side says what its report found in Russian", "Самый тяжёлый кусок" in side
          and "heaviest" not in side, side)
    check("a file whose messages no longer say its English keeps the English",
          compare_page._found_said({"found": "Other words.", "found_said": {"key": "plain.found.block",
                                                                            "text": "x", "args": {}}})
          == {"found": "Other words.", "found_said": {"key": "plain.found.block", "text": "x", "args": {}}})


@pytest.mark.parametrize("served", [False, True], ids=["drawn", "served"])
def test_a_russian_comparison_says_what_was_held_and_what_moved_for_sure_in_russian(served):
    """#1615: why a check was not compared, a compile or a threshold that
    changed, and a finding that moved for sure in a check that did not,
    stayed in English, in the check's sentence and in the verdict's."""
    from tests.test_moves_findings import CLEAN, OTHER, SLOW, journey

    def side(launches, filter_, reason):
        rep = report([entry("main_thread_block", [steady("inflate", 300, n=5)])], launches=launches)
        rep["environment"] = {"compile": {"filter": filter_, "reason": reason}}
        return rep
    build = _served if served else comparison
    compiled = _texts(build(side((930.0, 935.0, 940.0, 945.0, 950.0), "verify", "cmdline"),
                            side((630.0, 635.0, 640.0, 645.0, 650.0), "speed-profile", "install-dm")))
    check("a compile that changed", compiled["main_thread_block"]["text"].startswith(
        "До приложение было скомпилировано как `verify` (cmdline), после — как `speed-profile` (install-dm), "
        "так что сдвиг здесь может быть от компиляции"), compiled["main_thread_block"]["text"])
    held = _texts(build(report([entry("main_thread_block", [steady("inflate", 300)], params={"min_slice_ms": 83.3})]),
                        report([entry("main_thread_block", [steady("inflate", 300), steady("bind", 600)],
                                      params={"min_slice_ms": 16})])))
    check("a threshold that changed", held["main_thread_block"]["text"].startswith(
        "Её пороги между ними изменились (min_slice_ms с 83,3 до 16 мс)"), held["main_thread_block"]["text"])
    cmp = build(journey([OTHER, CLEAN]), journey([OTHER, SLOW]))
    text = _texts(cmp)["main_thread_block"]["text"]
    check("a finding that moved for sure, in its check's sentence", "Но одна находка сдвинулась наверняка: "
          "`Compose:insertMovableContent` — было 137 мс, стало 509 мс, и сдвиг устойчив: с уверенностью 95 % "
          "он между +343 мс и +403 мс." in text, text)
    with i18n.use("ru"):
        head = read(compare_page.render(cmp)).one("article", "cmp-h")
    words = head.all("p")[0].text
    check("and in the verdict's, with its check's name", "Но одна находка сдвинулась наверняка, в проверке, "
          "которая не сдвинулась: Compose:insertMovableContent (Тяжёлая работа на главном потоке)" in words
          and "Опоздавших кадров было 3,5 %, стало 3,5 %." in words, words)
    with i18n.use("ru"):
        page = compare_page.render(cmp)
    check("whose headline says that something inside moved", "Явного изменения нет, но внутри кое-что сдвинулось"
          in head.text, head.text)
    check("and a card says its share as the language writes it", "Меньше 20\u00a0% — не в счёт." in page)


def test_the_whole_window_before_and_after():
    page = page_of(*every_movement())
    fig = page.one("div", "cmp-fig")
    lanes = fig.all("div", "cr")[1:]
    check("in the verdict's tile, beside its words", any(f is fig for f in page.one("article", "cmp-h").all("div", "cmp-fig")))
    check("a row before and a row after", [r.one("div", "cr-n").text for r in lanes] == ["Before", "After"])
    check("each with its median and its range, in the verdict's form", [r.one("div", "cr-v").one("b").text for r in lanes]
          == ["2.12 s", "1.42 s"] and lanes[0].one("div", "cr-v").all("span")[0].text == "1.97 – 2.17 s")
    ticks = [s.text for s in fig.one("div", "ticks").all("span")]
    check("and the axis in the same unit", ticks == ["0", "0.6", "1.2", "1.8", "2.4"]
          and fig.one("span", "ax-u").text == "s, median", ticks)
    check("before is drawn in the soft neutral, after in the colour of measured time",
          "var(--track)" in lanes[0].one("i", "bar").attrs["style"]
          and "var(--track)" not in lanes[1].one("i", "bar").attrs["style"])
    check("a dot per launch, launches on one spot one dot", [len(r.all("i", "dot")) for r in lanes] == [3, 2])
    check("the time limit is a line through both", [len(r.all("i", "thr")) for r in lanes] == [1, 1])
    key = [s.text for s in fig.one("p", "key").all("span")]
    check("and the key names it", key == ["median", "each launch", "your limit, 0.52 s"], key)
    check("the exact figures are in the tooltip", lanes[0].attrs["data-tip"]
          == "Before\nmedian: 2,118.00 ms\neach launch: 1,968.00 · 2,118.00 · 2,166.00", lanes[0].attrs["data-tip"])


def _lanes(before, after):
    """Each side's row of the chart: its range as written, and its median and
    the launches its dots stand for, in milliseconds, from its tooltip."""
    out = []
    for lane in page_of(before, after).one("div", "cmp-fig").all("div", "cr")[1:]:
        tip = lane.attrs["data-tip"].split("\n")
        median = float(tip[1].split(": ")[1].removesuffix(" ms").replace(",", ""))
        each = [float(v.replace(",", "")) for v in tip[2].split(": ")[1].split(" · ")]
        out.append((lane.one("div", "cr-v").all("span")[0].text, median, each))
    return out


def test_each_side_draws_its_range_from_its_own_launches():
    """#1588: the "after" side, whose median had moved, was drawn with the
    range of the launches before it: median 1.52 s, range 1.9 – 2.0 s. Each
    side's range runs from its own fastest launch to its own slowest, and
    holds its own median."""
    before = report([entry("gc_pressure")], launches=(1900.0, 2000.0, 2100.0))
    after = report([entry("gc_pressure")], launches=(1500.0, 1900.0, 2000.0))
    got = _lanes(before, after)
    check("two sides of different ranges, each its own", [g[0] for g in got] == ["1.9 – 2.1 s", "1.5 – 2.0 s"], got)
    check("the dots are each side's own launches", [g[2] for g in got]
          == [[1900.0, 2000.0, 2100.0], [1500.0, 1900.0, 2000.0]], got)

    # A side whose report keeps every launch draws its range from them.
    after["window"]["values"] = [1500.0, 1900.0, 2000.0]
    after["window"]["duration_ms_min"], after["window"]["duration_ms_max"] = 1900.0, 2000.0
    check("from the launches the report keeps", _lanes(before, after)[1][0] == "1.5 – 2.0 s", _lanes(before, after))

    # A side whose median moved and whose ends did not: the median stays inside its range.
    moved = copy.deepcopy(before)
    moved["window"]["duration_ms"] = 1520.0
    for text, median, each in _lanes(before, moved):
        check("a median inside its side's range", min(each) <= median <= max(each), (text, median, each))
    check("and the side's range is not the other side's", _lanes(before, moved)[1][0] == "1.5 – 2.1 s",
          _lanes(before, moved))


def test_more_than_three_launches_show_the_two_ends_and_say_so(demo):
    page = read(compare_page.render(demo))
    fig = page.one("div", "cmp-fig")
    lanes = fig.all("div", "cr")[1:]
    check("a report keeps the fastest and the slowest of five", [len(r.all("i", "dot")) for r in lanes] == [2, 2])
    check("and the key does not call them every launch", "the fastest and the slowest launch" in fig.one("p", "key").text
          and "each launch" not in fig.one("p", "key").text, fig.one("p", "key").text)
    check("nor does the tooltip", "fastest" in lanes[0].attrs["data-tip"] and "of 5 launches" in lanes[0].attrs["data-tip"])


def test_no_window_no_chart():
    before, after = known()
    after["window"]["duration_ms"] = None
    page = page_of(before, after)
    check("there are no two times to draw", not page.all("div", "cmp-fig") and page.one("h1").text == "No time to compare")


# --- the checks -------------------------------------------------------------------------


def test_a_checks_two_sides_share_one_unit_and_a_side_with_nothing_is_a_word():
    page = page_of(*every_movement())
    rows = [n for n in page.walk() if n.attrs.get("class") == "ba"]
    sides = [[s for s in r.all("span") if {"ba-b", "ba-a"} & set(s.attrs["class"].split())] for r in rows]
    figures = [[s.text for s in two if "ba-w" not in s.attrs["class"]] for two in sides]
    check("every check's row has its two sides", len(rows) >= 4 and all(len(two) == 2 for two in sides))
    check("where both are figures, both are in one unit, the one the larger takes",
          all(len({f.rsplit(" ", 1)[-1] for f in two}) == 1 for two in figures if len(two) == 2)
          and ["200 ms", "50 ms"] in figures, figures)
    words = [s.text for two in sides for s in two if "ba-w" in s.attrs["class"]]
    check("a side with nothing is a word, set as text, not as a figure",
          words == ["nothing", "nothing"] and all(not w[0].isdigit() for w in words), words)


def untimed(text: str) -> str:
    """A sentence with each time in it as one mark: a card writes the times
    of its sentences in its head's unit (#1627), which its own test holds."""
    return re.sub(r"\d[\d.,]* m?s\b", "T", text)


def test_a_check_per_item_in_the_readings_order_and_words():
    cmp = comparison(*every_movement())
    page = read(compare_page.render(cmp))
    rows = rows_of(page)
    items = cmp["plain"]["checks"]
    check("one per item, in its order", list(rows) == [f"mv-{c['id']}" for c in items], list(rows))
    for r, c in zip(rows.values(), items, strict=True):
        check(f"{c['id']}: the title and the sentence are the reading's, its times aside",
              title_of(r) == c["title"] and untimed(said_of(r).text) == untimed(c["text"].replace("`", "")), said_of(r).text)
    check("a name in a sentence is code",
          [c.text for c in said_of(rows["mv-main_thread_waits"]).all("code")] == ["worker_pool_#", "loadConfig"])
    check("a check that found something is a tile of its own, named by its title; the others rows of a tile",
          {k[3:]: n.tag for k, n in rows.items()} == {
              "main_thread_block": "article", "repeated_work": "article", "uninstrumented_cpu": "article",
              "main_thread_waits": "article", "binder_txn": "article", "gc_pressure": "details", "io_wait": "details"}
          and all(n.attrs["aria-labelledby"] == n.one("h3").attrs["id"] for n in rows.values() if n.tag == "article"))


def test_a_movement_is_an_icon_and_a_word_never_colour_alone():
    page = page_of(*every_movement())
    got = {did[3:]: (pill_of(r).text, pill_of(r).attrs["class"].split()[1], len(pill_of(r).all("svg")))
           for did, r in rows_of(page).items() if r.tag == "article"}
    check("each movement of a check that found something in its word and its tint, with an icon", got == {
        "main_thread_block": ("Worse", "red", 1), "repeated_work": ("New", "red", 1),
        "main_thread_waits": ("Gone", "green", 1), "uninstrumented_cpu": ("Better", "green", 1),
        "binder_txn": ("No change", "grey", 1)}, got)
    groups = {t.attrs["id"]: (t.one("h3").text, next(c for c in t.attrs["class"].split() if c.startswith("lv-")),
                              len(t.one("div", "t-head").all("svg")))
              for t in page.all("article", "grp")}
    check("the ones with nothing to say under a tile named by their movement, in its tint, with an icon", groups == {
        "group-fine": ("Fine both times · 1", "lv-green", 1), "group-unchecked": ("Not checked · 1", "lv-grey", 1)},
          groups)
    shapes = {m: kit.move_icon(m) for m in kit.MOVES}
    check("better, worse and no change have shapes of their own",
          len({shapes[moves.BETTER], shapes[moves.WORSE], shapes[moves.NO_CHANGE], shapes[moves.GONE], shapes[moves.NEW]}) == 5)
    check("a movement this version does not know is grey and says its name",
          kit.move_pill("sideways") == f'<span class="st grey">{kit.move_icon("sideways")}Sideways</span>')
    check("every movement of the reading has a word and a tint", set(moves.MOVEMENTS) | {moves.NOT_COMPARED}
          <= set(kit.MOVE_WORD) & set(kit.MOVE_TONE) & set(kit.MOVES))


def test_the_figures_of_a_check():
    page = page_of(*every_movement())
    got = {did[3:]: (r.one("span", "ba-b").text, r.one("span", "ba-a").text)
           for did, r in rows_of(page).items() if r.tag == "article"}
    check("a time, and nothing for a side that found none", got == {
        "main_thread_block": ("304 ms", "858 ms"), "repeated_work": ("nothing", "244 ms"),
        "main_thread_waits": ("704 ms", "nothing"), "uninstrumented_cpu": ("908 ms", "204 ms"),
        "binder_txn": ("200 ms", "50 ms")}, got)
    check("a check with no figure to give shows none",
          not any(r.all("div", "ba") for r in rows_of(page).values() if r.tag == "details"))
    cells = rows_of(page)["mv-binder_txn"]
    check("a screen reader hears which figure is which, the arrow being a picture",
          [v.text for v in cells.one("div", "ba").all("span", "vh")] == ["Before:", ", after:"]
          and cells.one("span", "ba-to").attrs["aria-hidden"] == "true")
    odd = page_of(report([entry("main_thread_waits", [row("worker_pool_#", 456.0, of=3)])]),
                  report([entry("main_thread_waits")]))
    check("findings no typical launch has are `at times`",
          (odd.one("span", "ba-b").text, odd.one("span", "ba-a").text) == ("at times", "nothing"))


def held_of(node):
    """The line a check's card keeps in sight under its figures, outside its Details, or None."""
    lines = [p for p in node.kids if not isinstance(p, str) and p.tag == "p" and "c-held" in p.attrs.get("class", "")]
    return lines[0].text if lines else None


def test_a_pill_that_seems_to_say_otherwise_than_the_figures_says_why_in_sight():
    cmp = comparison(*every_movement())
    page = read(compare_page.render(cmp))
    rows = rows_of(page)
    check("figures that moved, called no change: why, under them, outside the fold",
          held_of(rows["mv-binder_txn"]) == "Launches overlap, so not counted."
          and not rows["mv-binder_txn"].one("details", "more").all("p", "c-held"), rows["mv-binder_txn"].raw()[:600])
    check("the reading says why, as a word", {c["id"]: c.get("uncounted") for c in cmp["plain"]["checks"]
                                               if c["movement"] == moves.NO_CHANGE} == {"binder_txn": "overlap"})
    check("a pill the figures agree with has no line",
          [k for k, r in rows.items() if r.tag == "article" and held_of(r)] == ["mv-binder_txn"])
    same = page_of(*known())
    check("and figures that differ by a little, said in one unit", held_of(rows_of(same)["mv-main_thread_block"])
          == "Under 20%, so not counted."
          and same.one("article", id="check-mv-main_thread_block").one("span", "ba-a").text == "513 ms")
    with i18n.use("ru"):
        ru = read(compare_page.render(cmp))
    check("in every language", held_of(rows_of(ru)["mv-binder_txn"]) == "Запуски перекрываются — не в счёт.")


def test_the_demo_says_why_a_change_too_small_is_not_counted(demo):
    rows = rows_of(read(compare_page.render(demo)))
    got = {k[3:]: held_of(r) for k, r in rows.items() if r.tag == "article" and held_of(r)}
    check("under a share of itself, and under a share of the launch", got == {
        "frame_jank": "Under 20%, so not counted.", "main_thread_block": "Under 20%, so not counted.",
        "monitor_contention": "Under 5% of the launch, so not counted.",
        "uninstrumented_cpu": "Under 20%, so not counted."}, got)


def test_a_check_judged_by_its_main_thread_says_so_in_sight():
    from echolot.selftest import _cold_starts
    from tests.test_compare_rank import WAIT_AFTER, WAIT_BEFORE
    before, after = _cold_starts(WAIT_BEFORE), _cold_starts(WAIT_AFTER)
    cmp = moves.annotate(compare_mod.build(before, after, before_path="a.json", after_path="b.json"), before, after)
    card = rows_of(read(compare_page.render(cmp)))["mv-monitor_contention"]
    check("worse, while the whole sum went down: the main thread's, in sight",
          (card.one("span", "ba-b").text, card.one("span", "ba-a").text, pill_of(card).text, held_of(card))
          == ("8.64 s", "4.66 s", "Worse", "On the main thread: 20.5 ms → 350 ms."),
          (card.one("span", "ba-b").text, card.one("span", "ba-a").text, pill_of(card).text, held_of(card)))


def test_the_checks_with_nothing_to_say_are_rows_of_a_tile():
    rows = rows_of(page_of(*every_movement()))
    quiet = {did[3:] for did, r in rows.items() if r.tag == "details"}
    check("fine both times and not checked", quiet == {"gc_pressure", "io_wait"}, quiet)


def test_the_counts_are_by_movement_and_lead_to_the_checks():
    page = page_of(*every_movement())
    ov = page.one("aside", "ov")
    counts = [(n.attrs["data-view"], n.one("span").text, n.one("b").text) for n in ov.one("nav", "legend").walk()
              if "data-view" in n.attrs]
    check("how many, then got better, did not change, got worse, fine both times, not checked",
          ov.one("h2").text == "7 checks" and counts == [
              ("better", "Got better", "2"), ("same", "Did not change", "1"), ("worse", "Got worse", "2"),
              ("fine", "Fine both times", "1"), ("unchecked", "Not checked", "1")], counts)
    groups = {did[3:]: r.attrs["data-group"] for did, r in rows_of(page).items()}
    check("gone is a kind of better and new of worse", groups["main_thread_waits"] == "better"
          and groups["repeated_work"] == "worse" and groups["binder_txn"] == "same", groups)
    check("every check is in a group the counts have", set(groups.values()) <= {v[0] for v in counts})
    first: dict[str, str] = {}
    for did, r in rows_of(page).items():
        first.setdefault(r.attrs["data-group"], f"#check-{did}")
    check("each count leads to the first check it counts", {a.attrs["data-view"]: a.attrs["href"] for a in ov.all("a", "lgd")}
          == first, first)
    calm = page_of(*known())
    said = [n.attrs["data-view"] for n in calm.one("nav", "legend").walk() if "data-view" in n.attrs]
    check("with nothing worse there is no such count", "worse" not in said, said)
    check("and a count of none leads nowhere", all(n.tag == "span" for n in calm.one("nav", "legend").walk()
                                                   if "data-view" in n.attrs and n.one("b").text == "0"))


def test_two_apps_have_a_verdict_and_no_checks():
    before, after = known()
    after["window"]["process"] = "com.example.other"
    text = compare_page.render(comparison(before, after))
    page = read(text)
    check("the verdict says they cannot be compared", page.one("h1").text == "These two cannot be compared"
          and page.one("span", "lg").text == "Not compared")
    check("no checks and no counts", not rows_of(page) and not page.all("aside", "ov") and not page.all("template"))
    check("and the technical comparison still says why", "Different processes" in text)


# The times a text says, as a page writes them in either language.
TIMES = re.compile(r"\d[\d\u00a0.,]* (?:m?s|м?с)\b")


@pytest.mark.parametrize("code", ["en", "ru"])
def test_a_card_says_each_value_as_its_head_does(code):
    """#1627: a card's head read "304 мс → 858 мс" and its sentence "было
    0,3 с, стало 0,9 с"; or "3,16 с → 3,53 с" over "3,2 с до и 3,5 с
    после". The sentence and what each report said of it take the head's
    unit and precision, on a page drawn as it is built and from the file."""
    before = report([entry("main_thread_block", [steady("inflate", 300)]),
                     entry("uninstrumented_cpu", [steady("worker_pool_0", 3156)])], launches=(1968.0, 2118.0, 2166.0))
    after = report([entry("main_thread_block", [steady("inflate", 854)]),
                    entry("uninstrumented_cpu", [steady("worker_pool_0", 3526)])], launches=(1968.0, 2118.0, 2166.0))
    cmp = comparison(before, after)
    with i18n.use(code):
        built, filed = (read(compare_page.render(c)) for c in (cmp, json.loads(json.dumps(cmp))))
    for name, page in (("as built", built), ("from the file", filed)):
        for did, unit in (("main_thread_block", {"ms", "мс"}), ("uninstrumented_cpu", {"s", "с"})):
            tile = rows_of(page)[f"mv-{did}"]
            head = [tile.one("span", "ba-b").text, tile.one("span", "ba-a").text]
            check(f"{name}, {did}: the head in its unit", all(h.rsplit(" ", 1)[-1] in unit for h in head), head)
            said = said_of(tile).text
            check(f"{name}, {did}: the sentence says the head's two figures, as the head writes them",
                  TIMES.findall(said)[:2] == head, (head, said))
            sides = [s.all("span")[0].text for s in panel_of(page, did).one("dl", "props").all("div", "side")]
            times = [x for side in sides for x in TIMES.findall(side)]
            check(f"{name}, {did}: what each report said, its times in the head's unit",
                  times and all(x.rsplit(" ", 1)[-1] in unit for x in times), (head, sides))
    check("the heads say what was asked of them", [rows_of(built)[f"mv-{d}"].one("span", "ba-b").text
                                                   for d in ("main_thread_block", "uninstrumented_cpu")]
          == (["304 ms", "3.16 s"] if code == "en" else ["304 мс", "3,16 с"]),
          [rows_of(built)[f"mv-{d}"].one("span", "ba-b").text for d in ("main_thread_block", "uninstrumented_cpu")])


@pytest.mark.parametrize("code", ["en", "ru"])
def test_a_card_in_seconds_draws_its_bars_in_seconds(code):
    """#1634: under a head of "3,16 с → 3,53 с" the bars' axis read "мс,
    медиана" with ticks 0…4 000, and the row "3 160 → 3 530 мс". They take
    the head's unit; a card in milliseconds keeps its bars as they were."""
    before = report([entry("main_thread_block", [steady("inflate", 300)]),
                     entry("uninstrumented_cpu", [steady("worker_pool_0", 3156)])], launches=(1968.0, 2118.0, 2166.0))
    after = report([entry("main_thread_block", [steady("inflate", 854)]),
                    entry("uninstrumented_cpu", [steady("worker_pool_0", 3526)])], launches=(1968.0, 2118.0, 2166.0))
    with i18n.use(code):
        page = read(compare_page.render(comparison(before, after)))

    def bars(did):
        chart = panel_of(page, did).one("div", "more-m").one("div", "chart")
        return (chart.one("span", "ax-u").text, [x.text for x in chart.one("div", "ticks").all("span")],
                [b.text for b in chart.all("b")])

    seconds = ("s, median", ["0", "1", "2", "3", "4"], ["3.16 → 3.53 s"]) if code == "en" else \
        ("с, медиана", ["0", "1", "2", "3", "4"], ["3,16 → 3,53 с"])
    check("a card in seconds: its axis, its ticks and its row in seconds", bars("uninstrumented_cpu") == seconds,
          bars("uninstrumented_cpu"))
    millis = ("ms, median", ["0", "250", "500", "750", "1,000"], ["304 → 858 ms"]) if code == "en" else \
        ("мс, медиана", ["0", "250", "500", "750", "1 000"], ["304 → 858 мс"])
    check("a card in milliseconds as it was", bars("main_thread_block") == millis, bars("main_thread_block"))


def test_a_row_gone_or_come_on_a_card_in_seconds_says_its_side_in_seconds():
    """#1634: the row of a finding only one side has says that side's
    figure in the card's seconds too."""
    before = report([entry("uninstrumented_cpu", [steady("SyncWorker", 3156)])], launches=(1968.0, 2118.0, 2166.0))
    after = report([entry("uninstrumented_cpu", [steady("DiskReader", 3526)])], launches=(1968.0, 2118.0, 2166.0))
    for code, said in (("en", ["3.16 s → none", "none → 3.53 s"]), ("ru", ["3,16 с → нет", "нет → 3,53 с"])):
        with i18n.use(code):
            page = read(compare_page.render(comparison(before, after)))
        rows = sorted(b.text for b in panel_of(page, "uninstrumented_cpu").one("div", "more-m").all("b"))
        check(f"each side's row in seconds ({code})", rows == sorted(said), rows)


# --- what a check's Details opens ---------------------------------------------------------


def test_details_says_why_then_each_side_then_the_rows():
    cmp = comparison(*every_movement())
    page = read(compare_page.render(cmp))
    item = next(c for c in cmp["plain"]["checks"] if c["id"] == "uninstrumented_cpu")
    tile = rows_of(page)["mv-uninstrumented_cpu"]
    panel = panel_of(page, "uninstrumented_cpu")
    check("the tile: the movement, the title, the sentence; under Details how it touches the app",
          pill_of(tile).text == "Better" and tile.one("h3").text == item["title"]
          and untimed(said_of(tile).text) == untimed(item["text"]) and panel.one("p", "c-why").text == item["why"])
    sides = panel.one("dl", "props").all("div", "side")
    check("what each report said of it, in that report's own sentence",
          [untimed(s.all("span")[0].text) for s in sides] == [untimed(item[k]["found"].replace("`", "")) for k in ("before", "after")]
          and [d.text for d in panel.one("dl", "props").all("dt")] == ["Before", "After"])
    check("and its level there in words, with no pill of a level on this page",
          [s.one("span", "sub").text for s in sides] == ["Its level in that report: worth a look."] * 2
          and not panel.all("span", "st"))
    check("then its name in echolot", panel.one("div", "more-m").one("code").text == "uninstrumented_cpu")
    check("Details opens the tile in place, with script switched off too",
          tile.one("details", "more").one("summary").text == "DetailsLess")


def test_a_row_of_the_comparison_is_two_lanes_before_above_after():
    page = page_of(*every_movement())
    chart = panel_of(page, "uninstrumented_cpu").one("div", "chart")
    lanes = {r.one("span", "mono").text: r for r in chart.all("div", "cr")[1:]}
    kept, gone = lanes["worker_pool_0"], lanes["worker_pool_1"]
    check("a row on both sides has a bar and its dots in each lane",
          [len(kept.all("i", "bar", )), len(kept.one("div", "two").all("i", "b")), len(kept.one("div", "two").all("i", "a"))] == [2, 3, 3])
    check("a row that is gone has the lane before alone", len(gone.one("div", "two").all("i", "b")) == 3
          and not gone.one("div", "two").all("i", "a"))
    check("the figures say from what to what, and what became of the row",
          (kept.one("div", "cr-v").one("b").text, kept.one("div", "cr-v").one("span").text) == ("504 → 204 ms", "smaller")
          and (gone.one("div", "cr-v").one("b").text, gone.one("div", "cr-v").one("span").text) == ("404 ms → none", "gone"))
    check("the tooltip has each launch of each side", gone.attrs["data-tip"]
          == "worker_pool_1\nbefore: 404.00 ms · each launch: 400.00 · 404.00 · 408.00\nafter: not found", gone.attrs["data-tip"])
    check("and the key names the two lanes and the dot",
          [s.text for s in panel_of(page, "uninstrumented_cpu").one("p", "key").all("span")] == ["before", "after", "each launch"])
    new = panel_of(page, "repeated_work").one("div", "chart").all("div", "cr")[1]
    check("a row that is new has the lane after alone", not new.one("div", "two").all("i", "b")
          and new.one("div", "cr-v").one("b").text == "none → 244 ms" and new.one("div", "cr-v").one("span").text == "new")
    check("with what the check said of it under its name", new.one("span", "cr-s").text == "entered from 2: a, b — on main")


def test_a_check_with_no_rows_says_that_it_has_none_and_why():
    page = page_of(*every_movement())
    fine, blind = panel_of(page, "gc_pressure"), panel_of(page, "io_wait")
    check("fine both times", "No rows: the check found nothing on either side." in fine.text and not fine.all("div", "chart"))
    check("not checked", "No rows to compare: the check could not look on one side or on both" in blind.text)
    check("and the side that could not look says why", needs.NO_PLATFORM_STATE
          in blind.one("dl", "props").text and "Its level in that report: not checked." in blind.one("dl", "props").text)


# --- the folds --------------------------------------------------------------------------


def test_how_a_movement_is_decided_says_the_rule_with_its_numbers():
    page = page_of(*every_movement())
    fold = page.one("aside", "ov").one("details", "foot")
    check("under the overview's Details, closed", fold.one("summary").text == "Details" and "open" not in fold.attrs)
    check("how many checks there are, then the rule under its heading",
          fold.one("div", "tg-b").all("p")[0].text.startswith("7 checks, the ones that got worse first.")
          and fold.one("h4").text == "How a movement is decided", fold.text)
    names = [li.one("b").text for li in fold.all("li")]
    check("a sentence per movement", names == ["Better, worse", "Gone, new", "No change", "Not compared", "Fine both times",
                                             "Not checked"])
    check("with the numbers the reading is made with", "changed by at least 20% and by at least 5% of the launch" in fold.text
          and "It takes 3 launches a side." in fold.text and "seen in one launch of three adds nothing" in fold.text, fold.text)
    check("each with the icon of its movement", all(li.all("svg") for li in fold.all("li")))


def test_every_row_on_one_axis_the_largest_moves_first():
    cmp = comparison(*every_movement())
    page = read(compare_page.render(cmp))
    fold = next(d for d in page.all("details") if d.one("summary").text == "Every row, before and after")
    names = [r.one("span", "mono").text for r in fold.one("div", "chart").all("div", "cr")[1:]]
    check("every row of the comparison, in its order", names == [r["location"] for r in cmp["rows"]], names)
    check("each says whose it is", fold.one("div", "chart").all("div", "cr")[1].one("span", "cr-s").text == cmp["rows"][0]["detector"])
    many = [steady(f"step_{i:02d}", 100 + i) for i in range(compare_page.ROWS_SHOWN + 5)]
    long = page_of(report([entry("main_thread_block", many)]), report([entry("main_thread_block", many[:1])]))
    fold = next(d for d in long.all("details") if d.one("summary").text == "Every row, before and after")
    check("a long comparison draws the ones that moved most, and says so",
          len(fold.one("div", "chart").all("div", "cr")) - 1 == compare_page.ROWS_SHOWN
          and f"The {compare_page.ROWS_SHOWN} rows that moved most, of {compare_page.ROWS_SHOWN + 5}." in fold.text)


def squeezed(text: str) -> str:
    return re.sub(r"[\s*`_\\|]+", "", text)


def test_the_last_fold_is_comparison_md_as_it_is_written(demo):
    for name, cmp in (("the demo", demo), ("by hand", comparison(*every_movement()))):
        page = read(compare_page.render(cmp))
        last = page.one("main").all("details")[-1]
        check(f"{name}: the last fold is the technical comparison", last.one("summary").text == "The full technical comparison")
        written = squeezed(last.one("div", "md").text)
        for line in compare_mod.to_markdown(cmp).splitlines():
            line = line.lstrip("#> ").replace("⚠️", "").strip()
            if not line or set(line) <= set("|-: "):
                continue
            for cell in ([c for c in line.strip("|").split(" | ")] if line.startswith("|") else [line]):
                check(f"{name}: it holds `{cell[:40]}`", squeezed(cell) in written, cell)


def test_a_comparison_too_bare_to_write_out_still_gives_a_page():
    cmp = comparison(*known())
    del cmp["summary"]
    page = read(compare_page.render(cmp))
    check("the plain layer stands", page.one("h1").text == "Faster by 0.7 s" and rows_of(page))
    check("and the fold says what is missing", "The technical comparison cannot be written out" in page.text)


# --- what the page is made of -----------------------------------------------------------


def test_what_a_reader_gets_with_script_switched_off():
    text = compare_page.render(comparison(*every_movement()))
    page = read(text)
    check("the root says so until a script runs", page.one("html").attrs["class"] == "no-js")
    check("nothing needs a note: every check opens in place, and the counts are links",
          not page.all("noscript") and not page.all("template")
          and all(r.tag == "details" or r.one("details", "more") for r in rows_of(page).values()))
    check("its one button is the switch of the theme, which needs script and is not shown without it",
          [(b.attrs["id"], "needs-js" in b.attrs["class"].split()) for b in page.all("button")] == [("theme", True)])


def test_the_top_bar_takes_the_rail_and_this_page_is_the_comparison():
    steps = [("start", "Overview", "/t/", False), ("report", "Report", "/t/report", False),
             ("after", "Comparison", "/t/after", True)]
    page = page_of(*known(), steps=steps)
    nav = page.one("nav", "rail")
    check("the rail", [a.text for a in nav.all("a", "rl")] == ["Overview", "Report", "Comparison"])
    check("and where the reader is", nav.one("a", aria_current="page").text == "Comparison")
    check("the app and the scenario are beside the name", page.one("span", "crumb").text == "com.example.app coldStart")
    check("a page on disk has no rail", not page_of(*known()).all("nav", "rail"))
    check("the title names the scenario", page.one("title").text == "echolot comparison: coldStart")


def test_light_and_dark_and_a_phone():
    page = page_of(*known())
    css = page.one("style").text
    check("the viewport is the device's", page.one("meta", name="viewport").attrs["content"].startswith("width=device-width"))
    check("both schemes are announced", page.one("meta", name="color-scheme").attrs["content"] == "light dark")
    check("dark by the system's choice, and by an attribute",
          '@media (prefers-color-scheme: dark)' in css and ':root:not([data-theme="light"])' in css
          and ':root[data-theme="dark"]' in css)
    check("on a narrow screen the head is one column, and the checks are one under the other",
          "@media (max-width: 999px) { .cmp-h { grid-template-columns: minmax(0, 1fr); } }" in css
          and ".flow { grid-template-columns: minmax(0, 1fr); }" in css)


def test_every_colour_is_a_token():
    literal = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(")
    check("the page's own stylesheet names no colour of its own", not literal.search(kit.asset("compare.css")),
          literal.findall(kit.asset("compare.css")))
    icons = "".join(kit.move_icon(m) for m in kit.MOVES)
    check("nor does a movement's icon", not literal.search(icons), literal.findall(icons))
    check("and each is drawn in a token", all("var(--" in kit.move_icon(m) for m in kit.MOVES))


def test_the_page_is_made_of_the_shared_pieces_in_order():
    text = compare_page.render(comparison(*known()))
    at = [text.index(kit.asset(n)) for n in compare_page.CSS + compare_page.JS]
    check("each is written in whole, in the order named", at == sorted(at))
    check("every one of them is inside the package", all((PAGES / n).is_file() for n in compare_page.CSS + compare_page.JS))
    check("the base, the tiles and its own", compare_page.CSS == ("base.css", "tiles.css", "compare.css")
          and compare_page.JS == ("base.js", "rove.js"))


def test_the_pieces_of_another_page_keep_their_bytes(demo_report):
    """The comparison's styles are its own: the report's page has none of them."""
    from echolot.pages import report_page
    text = report_page.render(demo_report)
    check("no rule of the comparison's is in the report's page", ".ba-a" not in text and ".cr-p.two" not in text
          and ".notes" not in text and ".cmp-h" not in text)


def test_ids_are_unique_and_every_check_opens_in_place(demo):
    for cmp in (demo, comparison(*every_movement())):
        page = read(compare_page.render(cmp))
        ids = [n.attrs["id"] for n in page.walk() if "id" in n.attrs]
        check("no id twice", len(ids) == len(set(ids)), sorted(i for i in set(ids) if ids.count(i) > 1))
        check("every check opens where it is, and there is no panel and nothing kept for one",
              all(r.tag == "details" or r.one("details", "more") for r in rows_of(page).values())
              and not page.all("dialog", "peek") and not page.all("template"))
        check("and every check is where a count leads", all(f"check-{k}" in ids for k in rows_of(page)))


def test_a_check_with_a_name_that_is_no_identifier_still_has_a_row_of_its_own():
    odd = "my check/v2"
    page = page_of(report([entry(odd, [steady("a", 700)]), entry("gc_pressure")]),
                   report([entry(odd, [steady("a", 100)]), entry("gc_pressure")]))
    ids = list(rows_of(page))
    check("its key is its place, and safe in a selector", ids == ["mv-check-0", "mv-gc_pressure"], ids)
    check("its title is its own name", title_of(rows_of(page)["mv-check-0"]) == odd)


def test_the_demo_pair_is_a_whole_page(demo):
    page = read(compare_page.render(demo))
    checks = demo["plain"]["checks"]
    check("a tile or a row per check, each opening where it is", len(rows_of(page)) == len(checks)
          and all(r.tag == "details" or r.one("details", "more") for r in rows_of(page).values()))
    check("the counts add up", sum(int(n.one("b").text) for n in page.one("nav", "legend").walk() if "data-view" in n.attrs)
          == len(checks))
    check("neutral names only", "com.example.app" in page.one("span", "crumb").text)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not here to parse the scripts")
@pytest.mark.parametrize("name", compare_page.JS)
def test_the_scripts_parse(name):
    done = subprocess.run(["node", "--check", str(PAGES / name)], capture_output=True, text=True)
    check(f"{name} is JavaScript", done.returncode == 0, done.stderr)


# --- the command ------------------------------------------------------------------------


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def pair(tmp_path, monkeypatch):
    before, after = every_movement()
    (tmp_path / "before.json").write_text(json.dumps(before), encoding="utf-8")
    (tmp_path / "after.json").write_text(json.dumps(after), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_compare_html_writes_the_page_beside_the_comparison(pair):
    code, out, err = run("compare", "before.json", "after.json", "-o", "out", "--html")
    page = pair / "out" / "comparison.html"
    check("it wrote the three files", code == 0 and page.is_file() and (pair / "out" / "comparison.md").is_file()
          and (pair / "out" / "comparison.json").is_file(), err)
    check("and says where the page is",
          f"→ {Path('out') / 'comparison.html'}  (the same comparison as a page: open it in a browser)" in err, err)
    check("the table is still what it prints", out.startswith("# Comparison"))
    written = json.loads((pair / "out" / "comparison.json").read_text(encoding="utf-8"))
    check("the page is of the comparison beside it, reading and all",
          page.read_text(encoding="utf-8") == compare_page.render(written) and "plain" in written)
    check("written twice from the same two reports, the same bytes",
          (run("compare", "before.json", "after.json", "-o", "again", "--html")[0] == 0)
          and (pair / "again" / "comparison.html").read_bytes() == page.read_bytes())


def test_plain_and_html_go_together(pair):
    code, out, err = run("compare", "before.json", "after.json", "-o", "out", "--html", "--plain")
    check("the list is printed and the page is written", code == 0 and out.startswith("BETTER")
          and (pair / "out" / "comparison.html").is_file(), (out[:60], err))


def test_a_page_that_stands_there_is_written_again_and_none_is_written_unasked(pair):
    code, out, err = run("compare", "before.json", "after.json", "-o", "out")
    check("no flag, no page", code == 0 and not (pair / "out" / "comparison.html").exists() and "comparison.html" not in err, err)
    run("compare", "before.json", "after.json", "-o", "out", "--html")
    first = (pair / "out" / "comparison.html").read_text(encoding="utf-8")
    # The other way round: what was the fix is now the regression.
    code, out, err = run("compare", "after.json", "before.json", "-o", "out")
    again = (pair / "out" / "comparison.html").read_text(encoding="utf-8")
    check("a page of the comparison before would read as this one's: it is written again", code == 0 and again != first
          and "<h1 class=\"h1\" id=\"cmp-h\">Slower by 0.7&nbsp;s</h1>" in again, again[:200])
    check("and it says so", "it stood there from an earlier comparison: written again from this one" in err, err)
    check("with the reading beside it, as the page is of it",
          compare_page.render(json.loads((pair / "out" / "comparison.json").read_text(encoding="utf-8"))) == again)


def test_html_with_nowhere_to_write_says_so(pair):
    code, out, err = run("compare", "before.json", "after.json", "--html")
    check("the comparison is printed and nothing is written", code == 0 and out.startswith("# Comparison")
          and not list(pair.glob("**/comparison.html")), err)
    check("and it says the page was not written either, and what the flag needs",
          "the page --html asks for was not written either: it goes beside comparison.json, in a folder -o names"
          in err, err)


def test_a_check_not_measured_alike_has_no_red_and_no_green():
    """#713: a threshold of 83.3 ms against 16 ms on the same recordings drew a red "Worse"."""
    before = report([entry("main_thread_block", [steady("inflate", 300)], params={"min_slice_ms": 83.3}),
                     entry("binder_txn", [steady("binder transaction", 600)])])
    after = report([entry("main_thread_block", [steady("inflate", 300), steady("bind", 600)],
                          params={"min_slice_ms": 16}),
                    entry("binder_txn", [steady("binder transaction", 300)])])
    page = page_of(before, after)
    rows = rows_of(page)
    pill = pill_of(rows["mv-main_thread_block"])
    check("grey, and says it was not compared", pill.text == "Not compared"
          and pill.attrs["class"].split()[1] == "grey", pill.attrs)
    check("in a grey tile", "lv-grey" in rows["mv-main_thread_block"].attrs["class"].split())
    check("with the threshold in its sentence", "min_slice_ms from 83.3 to 16 ms" in said_of(rows["mv-main_thread_block"]).text)
    check("the other check keeps its green", pill_of(rows["mv-binder_txn"]).text == "Better")
    views = [n.attrs["data-view"] for n in page.one("nav", "legend").walk() if "data-view" in n.attrs]
    check("the counts have it, and every check is in a group the counts have", "uncompared" in views
          and {r.attrs["data-group"] for r in rows.values()} <= set(views), views)
    for rep in (before, after):
        rep["traces"] = [f"coldStart_iter00{i}.perfetto-trace" for i in range(3)]
        for d in rep["detectors"]:
            d["params"] = {}
    same = page_of(before, after)
    top = same.one("main").one("span", "lg")
    check("the same recordings: the verdict is grey and says so", top.text == "Not compared"
          and "grey" in top.attrs["class"], top.attrs)
    tints = {pill_of(r).attrs["class"].split()[1] for r in rows_of(same).values() if r.tag == "article"}
    tiles = {c for r in rows_of(same).values() if r.tag == "article" for c in r.attrs["class"].split() if c.startswith("lv-")}
    check("and no check is red or green", tints == {"grey"} and tiles == {"lv-grey"}, (tints, tiles))
