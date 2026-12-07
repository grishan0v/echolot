"""The pages say how a launch window closed as `report.md` does (#1283).

A set whose repeats are two windows, as where the app called
`reportFullyDrawn` in some and not in others (#1279), gets a warning in
`report.md`: the medians mix the two, and `compare` refuses the report. The
start page's card and the report page said "It closes on a first frame", as
if every repeat's window had, and had no warning. They now show the line
`report.md` writes, from the function that writes it, which warns exactly
where `compare` refuses; and the verdict's sentence says in how many
launches the app went on drawing after the frame the window closed on.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from echolot import files, plain  # noqa: E402
from echolot import launch as launch_mod  # noqa: E402
from echolot.pages import kit, report_page, start_page  # noqa: E402
from echolot.render import to_markdown  # noqa: E402
from tests.support import check  # noqa: E402

AFTER = {"frames": 8, "ms": 334.87, "ms_min": 301.2, "ms_max": 368.5, "main_cpu_ms": 120.0,
         "until": "quiet", "material": True}


def _report(window: dict) -> dict:
    """A five-launch report of `coldStart` with this window, read plainly."""
    return plain.annotate({
        "schema": files.REPORT_SCHEMA, "scenario": "coldStart", "runs": 5,
        "trace": "coldStart.perfetto-trace",
        "window": {"process": "com.example.app", "duration_ms": 1012.0,
                   "duration_ms_min": 934.0, "duration_ms_max": 1088.0, **window},
        "detectors": [], "summary": {"detectors_fired": 0, "detectors_run": 0},
        "directories": [{"path": "connected", "read": 5, "scenario": "coldStart"}]})


def _mixed(called_in_every: bool = False) -> dict:
    """The app called `reportFullyDrawn` in 3 launches of 5, after the first
    frame, and not in 2. `report_fully_drawn` is the least any repeat had:
    none. A report written before #1279 has the same counts for a set that
    called it in every launch, two of them before the first frame; its
    `report_fully_drawn` is set."""
    return _report({
        "defined_by": "launch and launch+reportFullyDrawn",
        "defined_by_runs": {"launch": "2/5", "launch+reportFullyDrawn": "3/5"},
        "report_fully_drawn": "app" if called_in_every else None,
        "after": {**AFTER, "runs": "2/5"}})


def _card(rep: dict) -> str:
    view = {"latest": [{"key": "coldStart", "scenario": "coldStart", "path": "out/report.json",
                        "verdict": rep["verdict"], "plain": "Measured on 5 launches.",
                        "notes": report_page.window_notes(rep)}],
            "investigations": []}
    return start_page._reports(view, lambda *a, **k: "/report")


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", "", html.replace("&nbsp;", " "))).replace("&#x27;", "'")


def test_a_set_closed_two_ways_is_not_said_to_close_on_a_first_frame():
    text = _mixed()["verdict"]["text"]
    check("no single way of closing", "It closes on a first frame" not in text, text)
    check("the stretch after the frame, in the launches that closed on one",
          "In 2 of the 5 launches the app drew 8 more frames over 0.3 s after the first frame "
          "the window closes on: if the screen was not ready at that frame, the wait was longer."
          in text, text)


def test_the_pages_carry_report_md_s_warning_from_the_function_that_writes_it():
    rep = _mixed()
    written = launch_mod.mixed_lines(rep["window"])
    check("report.md writes one warning line", len(written) == 1 and written[0] in to_markdown(rep),
          (written, to_markdown(rep)[:1500]))
    line = written[0].removeprefix("> ")
    check("it says the medians mix two windows and compare refuses the report",
          "the medians below mix them, and `compare` refuses this report" in line, line)
    check("which compare does", launch_mod.differ(rep, rep) is not None)
    notes = report_page.window_notes(rep)
    # The pages say it in their own words, without the window (#1546).
    line = next((n.removeprefix("⚠️ ") for n in notes if "reportFullyDrawn" in n), "")
    check("the pages' notes hold it in their words", line.startswith(
        "The app called `reportFullyDrawn` in 3 of 5 repeats and not in 2. Those are two different measurements")
        and "the medians below mix them, and `compare` refuses this report" in line and "window" not in line, notes)
    check("and mark it as a warning", kit.marked(f"⚠️ {line}")[0], kit.marked(line))
    said = _text(kit.prose(kit.marked(f"⚠️ {line}")[1]))
    page = report_page.render(rep)
    yellow = re.search(r'<div class="tile warn lv-yellow" id="window-notes" role="note">(.*?)</div></div>',
                       page, re.S)
    check("the report page draws it as a warning", yellow is not None and said in _text(yellow.group(1)),
          yellow and yellow.group(1))
    card = _card(rep)
    check("and so does the start page's card", said in _text(card), _text(card))
    check("neither says it closes on a first frame",
          "closes on a first frame," not in _text(page) and "closes on a first frame," not in _text(card))


def test_a_stretch_after_the_window_in_some_launches_only_says_in_how_many():
    rep = _report({"defined_by": "launch", "after": {**AFTER, "runs": "3/5"}})
    text = rep["verdict"]["text"]
    check("in 3 of the 5", "In 3 of the 5 launches the app drew 8 more frames over 0.3 s after "
                           "the first frame the window closes on" in text, text)
    check("and no warning: every repeat closed the same way",
          not any("did not close the same way" in n for n in report_page.window_notes(rep)))


def test_a_set_that_closed_on_its_first_frame_in_every_launch_reads_as_before():
    rep = _report({"defined_by": "launch", "after": {**AFTER, "runs": "5/5"}})
    check("as before", rep["verdict"]["text"] ==
          "The launch takes 1.0 s. It closes on a first frame, and the app drew 8 more frames over "
          "0.3 s after it: if the screen was not ready at that frame, the wait was longer. No time "
          "limit is set, so there is nothing to compare it with.", rep["verdict"]["text"])
    old = _report({"defined_by": "launch", "after": {k: v for k, v in AFTER.items()}})
    check("a report written before `runs` was kept reads as before too",
          old["verdict"]["text"] == rep["verdict"]["text"], old["verdict"]["text"])


def test_a_set_that_called_it_in_every_launch_is_one_window_on_the_pages_too():
    """The issue's own report: written before #1279, the counts of a set
    whose app called `reportFullyDrawn` in every launch, two of them before
    the first frame. `compare` reads it as one window now, and nothing warns
    of two: neither `report.md` nor the pages."""
    rep = _mixed(called_in_every=True)
    check("compare takes it", launch_mod.mixed(rep) is None and launch_mod.differ(rep, rep) is None)
    check("report.md does not warn", launch_mod.mixed_lines(rep["window"]) == []
          and "two windows" not in to_markdown(rep))
    check("nor do the pages", not any("two windows" in n for n in report_page.window_notes(rep)))
    check("its window line counts the race as #1279 does, and does not say the call closed nothing",
          "the call came before the first frame in 2 of 5 repeats. Which came first is the app's own race, "
          "and one window either way." in to_markdown(rep) and "closes nothing" not in to_markdown(rep),
          to_markdown(rep)[:1500])
    text = rep["verdict"]["text"]
    check("and the sentence says in how many launches the window closed on a first frame",
          "In 2 of the 5 launches the app drew 8 more frames over 0.3 s after the first frame "
          "the window closes on" in text and "It closes on a first frame" not in text, text)


def test_a_set_handed_over_in_some_launches_only_is_warned_of_on_the_pages():
    rep = _report({"defined_by": f"{launch_mod.HANDOVER} and {launch_mod.LAUNCH}",
                   "defined_by_runs": {launch_mod.HANDOVER: "1/5", launch_mod.LAUNCH: "4/5"}})
    written = launch_mod.mixed_lines(rep["window"])
    check("report.md warns", len(written) == 1 and written[0] in to_markdown(rep), written)
    check("the pages carry it in their words, without the window (#1546)",
          "⚠️ The launch did not end the same way in every repeat: at the end of the launch the app handed over to "
          "in 1 and at the launch's end in 4 of 5. Those are two different measurements" in "".join(
              report_page.window_notes(rep)), report_page.window_notes(rep))
