"""What a hunt could not settle: the verdict's `unresolved_alternatives`.

`ruled_out` is what was checked and is not a cause, `also_measured` what
else was measured. Neither had room for what a hunt could not settle either
way — an explanation nobody measured to the end, or a detector that could
not look — so it went unsaid, and its absence from `ruled_out` read as
checked (#1208).

An entry is words, `what`. An entry that names a detector names the report
too, and the report has to say that detector did not look: `checked: false`,
or an error. One that looked has rows, which are evidence, or silence, which
is a `ruled_out` line. A verdict without the field is accepted as before.

    python -m pytest tests/test_hunt_verdict_unresolved.py
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from echolot import hunt as hunt_mod
from echolot import verdict as verdict_mod
from echolot.pages import answer_page
from tests.support import check
from tests.test_hunt_verdict import ROUND_1, ROUND_2, VERDICT, hunt_with, problems, report, run, write


def looked(**states: Any) -> dict[str, Any]:
    """ROUND_1 with a detector per keyword and what its `checked` and `error` say:
    `True`, `False`, `"error"` (checked, and failed) or `None` (no key at all)."""
    rep = report(uninstrumented_cpu=["arch_disk_io_0", "pool-1-thread-1"],
                 main_thread_block=["Store.fill"])
    for d in rep["detectors"]:
        d["checked"] = True
    for did, state in states.items():
        entry: dict[str, Any] = {"id": did, "rows": [], "error": None}
        if state == "error":
            entry.update(checked=False, error="no such table: actual_frame_timeline_slice")
        elif state is not None:
            entry["checked"] = state
        rep["detectors"].append(entry)
    return rep


REPORT = looked(frame_jank=False, gc_pressure="error", io_wait=None, binder_txn=True)
BASE: dict[str, Any] = {"summary": "s", "causes": [
    {"title": "t", "where": ["Store.kt:70"],
     "evidence": [{"report": 1, "location": "Store.fill"}]}]}


def left(*entries: Any) -> list[str]:
    return problems({**BASE, "unresolved_alternatives": list(entries)}, REPORT)


def test_a_verdict_without_the_field_is_accepted_as_before() -> None:
    check("the base", problems(BASE, REPORT) == [], problems(BASE, REPORT))
    check("the example from before the field", problems(VERDICT, ROUND_1, ROUND_2) == [],
          problems(VERDICT, ROUND_1, ROUND_2))
    check("and an empty list says nothing", left() == [], left())


def test_words_alone_are_an_alternative_left_open() -> None:
    check("accepted", left({"what": "a lock in the SDK nobody measured"}) == [])


@pytest.mark.parametrize("detector", ["frame_jank", "gc_pressure", "io_wait"])
def test_a_detector_that_did_not_look_may_be_named(detector: str) -> None:
    why = left({"what": "w", "report": 1, "detector": detector})
    check(f"{detector}: not checked, failed, or from before the key", why == [], why)


@pytest.mark.parametrize("detector", ["binder_txn", "main_thread_block"])
def test_a_detector_that_looked_is_not_missing_data(detector: str) -> None:
    why = left({"what": "w", "report": 1, "detector": detector})
    check("refused, once", len(why) == 1, why)
    check("with why", f"{detector} looked in report 1 (checked: true)" in why[0]
          and "ruled_out" in why[0], why)


@pytest.mark.parametrize("entry, says", [
    ({"what": "w", "report": 1, "detector": "anr"}, "report 1 has no detector anr"),
    ({"what": "w", "report": 4, "detector": "frame_jank"}, "not one of this investigation's"),
    ({"what": "w", "report": 1}, "report and detector go together"),
    ({"what": "w", "detector": "frame_jank"}, "report and detector go together"),
    ({"what": "w", "report": "1", "detector": "frame_jank"}, "report and detector go together"),
    ({"what": "w", "report": 1, "detector": ""}, "report and detector go together"),
    ({"report": 1, "detector": "frame_jank"}, "unresolved_alternatives[0].what: required"),
    ({"what": "  "}, "unresolved_alternatives[0].what: required"),
    ({"what": "w", "why": "x"}, "unresolved_alternatives[0]: no such field why"),
    ("a lock", "unresolved_alternatives[0]: has to be an object with what"),
])
def test_what_an_entry_may_hold(entry: Any, says: str) -> None:
    why = left(entry)
    check(says, any(says in w for w in why), why)


def test_the_field_has_to_be_a_list() -> None:
    why = problems({**BASE, "unresolved_alternatives": "a lock"}, REPORT)
    check("refused with the shape named", len(why) == 1
          and why[0].startswith("unresolved_alternatives: has to be a list")
          and '"detector": "frame_jank"' in why[0], why)
    check("and it is one of the fields a misspelling names",
          "unresolved_alternatives" in verdict_mod.TOP_FIELDS)


VERDICT_LEFT: dict[str, Any] = {**BASE, "unresolved_alternatives": [
    {"what": "a lock in the SDK nobody measured"},
    {"what": "whether frames came late: no frame timeline", "report": 1,
     "detector": "frame_jank"}]}


def test_kept_as_written_and_shown_after_the_lists(tmp_path: Path) -> None:
    p = hunt_with(tmp_path, REPORT)
    code, _, err = run(p, "hunt", "--done", "--verdict", write(p, {
        **VERDICT_LEFT, "ruled_out": ["GC: no pause above 8 ms"]}))
    check("accepted", code == 0, err)
    check("whole and unchanged",
          hunt_mod.load(p)["verdict"]["unresolved_alternatives"]
          == VERDICT_LEFT["unresolved_alternatives"])
    _, out, _ = run(p, "hunt", "--show", "1")
    for want in ("unresolved (2):", "- a lock in the SDK nobody measured",
                 "- whether frames came late: no frame timeline (report 1 · frame_jank: did not look)"):
        check(f"says: {want}", want in out, out)
    check("after ruled out, before the cleanup",
          out.index("ruled out (1)") < out.index("unresolved (2)") < out.index("cleanup:"), out)


def test_a_refused_entry_leaves_the_hunt_open(tmp_path: Path) -> None:
    p = hunt_with(tmp_path, REPORT)
    code, _, err = run(p, "hunt", "--done", "--verdict", write(p, {
        **BASE, "unresolved_alternatives": [
            {"what": "w", "report": 1, "detector": "main_thread_block"}]}))
    check("refused", code != 0, err)
    check("by name", "main_thread_block looked in report 1" in err, err)
    check("and nothing recorded", hunt_mod.load(p).get("verdict") is None)


def test_read_back_whatever_its_shape() -> None:
    text = "\n".join(verdict_mod.lines({**BASE, "unresolved_alternatives": [
        None, "a string", {"what": ""}, {"what": "two\nlines"}, {"what": "x", "detector": "d"}]}))
    check("only the entries with words are counted", "unresolved (2):" in text, text)
    check("a line of several lines keeps its place", "    - two\n      lines" in text, text)
    check("a list that is not one is skipped",
          "unresolved" not in "\n".join(verdict_mod.lines({**BASE, "unresolved_alternatives": "x"})))


def test_the_answer_page_lists_what_was_left_open() -> None:
    html = answer_page._lists(VERDICT_LEFT)
    check("a heading of its own", ">Unresolved</h3>" in html, html)
    check("each entry", "a lock in the SDK nobody measured" in html
          and "frame_jank: did not look" in html, html)
    check("and nothing without it", "Unresolved" not in answer_page._lists(BASE))
