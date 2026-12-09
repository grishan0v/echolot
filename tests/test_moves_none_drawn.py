#!/usr/bin/env python3
"""`frame_jank` in a comparison where one side drew none of the app's frames (#1271).

Since #1212 a report whose frame timeline holds none of the app's frames in
the window says "The app drew no frames in the window, so there was nothing
to judge." The comparison took that sentence from one report and said it of
both: of frames before that the app did draw, or, the other way round,
"Hardly any frame came late." of a side with nothing to judge. With findings
on the side that drew, it read as a check that found nothing now, or
nothing before.

Now a pair where one side drew none is not compared on `frame_jank`, and the
sentence says which side drew none and what the other side's report said.
The shared sentence is kept for a pair where both drew none. A window that
runs to the end of the recording, judged by its late frames, says which
side drew none in place of asking for a newer echolot.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import compare as compare_mod  # noqa: E402
from echolot import fixture, moves, plain, selftest  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from echolot.pages import compare_page  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_moves import entry, reading, report  # noqa: E402
from tests.test_moves_frames import drag  # noqa: E402

NONE_DRAWN = plain.NONE_DRAWN
CLEAN = "Hardly any frame came late."

_cache: dict[str, dict] = {}


def _trace(tmp_path: Path, name: str, **variant) -> dict:
    """A fixture recording analysed once: `drew` with late frames, `none`
    with a timeline and none of the app's frames in it."""
    if name not in _cache:
        trace = tmp_path / f"{name}.perfetto-trace"
        trace.write_bytes(fixture.build(**variant))
        _cache[name] = analyze_trace(trace, Config(selftest.FIXTURE_CONFIG))
    return _cache[name]


def _sides(tmp_path: Path) -> dict[str, dict]:
    """`smooth` is the build that keeps up with its 3 late frames of 60
    left out: frames drawn, and `frame_jank` silent."""
    smooth = copy.deepcopy(_trace(tmp_path, "smooth", smooth=True))
    next(d for d in smooth["detectors"] if d["id"] == "frame_jank")["rows"] = []
    return {"drew": _trace(tmp_path, "drew"), "smooth": plain.annotate(smooth),
            "none": _trace(tmp_path, "none", own_frames=False)}


def _jank(got: dict) -> dict:
    return next(c for c in got["checks"] if c["id"] == "frame_jank")


def test_the_fixtures_are_what_the_cases_need(tmp_path: Path) -> None:
    sides = _sides(tmp_path)
    for name, frames, rows in (("drew", 24, True), ("smooth", None, False), ("none", 0, False)):
        rep = sides[name]
        jank = next(d for d in rep["detectors"] if d["id"] == "frame_jank")
        check(f"{name}: frame_jank looked", jank["checked"] is True, jank)
        check(f"{name}: rows or none", bool(jank["rows"]) is rows, jank["rows"])
        count = rep["window"]["frames"]["count"]
        check(f"{name}: frames drawn", count == frames if frames is not None else count > 0, rep["window"])
        check(f"{name}: none drawn only in the one with none", plain.none_drawn(rep) is (name == "none"))


def test_frames_before_and_none_after_says_after_drew_none(tmp_path: Path) -> None:
    sides = _sides(tmp_path)
    item = _jank(reading(sides["smooth"], sides["none"]))
    check("not compared: one side had nothing to judge", item["movement"] == moves.NOT_COMPARED, item)
    check("says which side drew none, and what the other said", item["text"]
          == f"After, the app drew no frames in the window, so there was nothing to judge. Before: {CLEAN}",
          item["text"])


def test_none_before_and_frames_after_does_not_say_hardly_any_came_late_of_both(tmp_path: Path) -> None:
    sides = _sides(tmp_path)
    item = _jank(reading(sides["none"], sides["smooth"]))
    check("not compared", item["movement"] == moves.NOT_COMPARED, item)
    check("says before drew none", item["text"]
          == f"Before, the app drew no frames in the window, so there was nothing to judge. After: {CLEAN}",
          item["text"])


def test_a_side_that_drew_none_is_said_in_russian_and_so_is_the_other(tmp_path: Path) -> None:
    """#1615: the sentence, and what the other side's report said, were the
    reading's English on a Russian page, drawn or served from the file."""
    import json

    from echolot import report as report_mod
    from echolot.pages import i18n
    from tests.test_compare_page import comparison
    sides = _sides(tmp_path)
    for b, a, lead in (("smooth", "none", "После приложение не нарисовало ни одного кадра, так что судить "
                                          "было не о чем. До: Опоздавших кадров почти не было."),
                       ("none", "drew", "До приложение не нарисовало ни одного кадра, так что судить было "
                                        "не о чем. После: 5 из 24 кадров пришли с опозданием")):
        cmp = comparison(sides[b], sides[a])
        for how, data in (("drawn", cmp), ("served", json.loads(report_mod.to_json(cmp)))):
            with i18n.use("ru"):
                text = next(c for c in compare_page._checks(data["plain"]) if c["id"] == "frame_jank")["text"]
            check(f"{b} against {a}, {how}", text.startswith(lead), text)


def test_late_frames_on_the_side_that_drew_are_not_read_as_gone_or_new(tmp_path: Path) -> None:
    sides = _sides(tmp_path)
    found = next(d for d in plain.annotate(sides["drew"])["detectors"]
                 if d["id"] == "frame_jank")["plain"]["found"]
    item = _jank(reading(sides["drew"], sides["none"]))
    check("before's late frames are not a check that finds nothing now",
          item["movement"] == moves.NOT_COMPARED and item["text"]
          == f"After, the app drew no frames in the window, so there was nothing to judge. Before: {found}",
          item)
    item = _jank(reading(sides["none"], sides["drew"]))
    check("and after's are not a check that found nothing before",
          item["movement"] == moves.NOT_COMPARED and item["text"]
          == f"Before, the app drew no frames in the window, so there was nothing to judge. After: {found}",
          item)


def test_both_drew_none_keeps_the_shared_sentence(tmp_path: Path) -> None:
    sides = _sides(tmp_path)
    item = _jank(reading(sides["none"], sides["none"]))
    check("fine both times, said once", (item["movement"], item["text"]) == (moves.FINE_BOTH, NONE_DRAWN), item)
    item = _jank(reading(sides["smooth"], sides["smooth"]))
    check("both drew and none came late", (item["movement"], item["text"]) == (moves.FINE_BOTH, CLEAN), item)


def test_the_page_says_it_under_not_compared(tmp_path: Path) -> None:
    sides = _sides(tmp_path)
    cmp = compare_mod.build(sides["smooth"], sides["none"], before_path="b.json", after_path="a.json")
    moves.annotate(cmp, sides["smooth"], sides["none"])
    page = compare_page.render(cmp)
    check("the sentence is on the page",
          "After, the app drew no frames during the measurement, so there was nothing to judge." in page)
    check("and the shared sentence is not", NONE_DRAWN not in page)


def _drawn_and_none() -> tuple[dict, dict]:
    """Two sets of a journey to the end of the recording, the second with
    none of the app's frames drawn."""
    jank = entry("frame_jank")
    drew = drag((640, 650, 660), (2, 3, 2))
    none = drag((0, 0, 0), (0, 0, 0))
    for rep in (drew, none):
        rep["detectors"] = [jank]
    return plain.annotate(drew), plain.annotate(none)


def test_a_window_to_the_end_of_the_recording_says_which_side_drew_none() -> None:
    """Judged by its late frames (#586): a side with none drawn has no share
    of them. Its report is new enough to count frames, and asking for a
    newer echolot was wrong. A note under the verdict says so (#1628), and
    the verdict's sentence keeps to its figures."""
    drew, none = _drawn_and_none()
    got = reading(drew, none)
    note = next(n for n in got["notes"] if n["id"] == "drew_none")
    check("no share to judge it by, and which side drew none", (note["title"], note["text"], note["attention"])
          == ("No frames drawn after.", "There are no late frames to judge it by: read the checks below.",
              plain.WORTH_A_LOOK), note)
    check("in a note, not in the verdict's sentence", "drew no frames" not in got["verdict"]["text"]
          and "newer echolot" not in got["verdict"]["text"], got["verdict"]["text"])
    notes = reading(none, none)["notes"]
    check("on either side", [n["title"] for n in notes if n["id"] == "drew_none"]
          == ["No frames drawn on either side."], notes)
    check("a launch's window says none of it", not any(n["id"] == "drew_none" for n in reading(
        report([entry("frame_jank")]), report([entry("frame_jank")]))["notes"]))
    item = _jank(reading(none, drew))
    check("and the check says it of before", item["movement"] == moves.NOT_COMPARED
          and item["text"].startswith("Before, the app drew no frames in the window"), item)


@pytest.mark.parametrize("code, title, text", [
    ("en", "No frames drawn after.", "There are no late frames to judge it by: read the checks below."),
    ("ru", "После не нарисовано ни одного кадра.", "Судить по опоздавшим кадрам нельзя: смотрите проверки ниже.")])
def test_the_page_says_under_the_verdict_which_side_drew_none(code, title, text) -> None:
    """#1628: a Russian page said nothing of it, and «3,5 % → 3,5 %» read as
    a measurement; drawn as it is built and served from the file."""
    import json

    from echolot import report as report_mod
    from echolot.pages import i18n
    from tests.test_compare_page import comparison
    from tests.test_report_page import read
    cmp = comparison(*_drawn_and_none())
    for data in (cmp, json.loads(report_mod.to_json(cmp))):
        with i18n.use(code):
            notes = read(compare_page.render(data)).one("ul", "notes").all("li")
        first = notes[0].text
        check(f"the first note says it, {code}, once and with no window", first.startswith(title)
              and text in first and not any(w in first for w in ("window", "окн", "Приложение не нарисовало")),
              first)
        with i18n.use(code):
            verdict = read(compare_page.render(data)).one("article", "cmp-h").all("p")[0].text
        check(f"and the verdict's sentence names no window, {code}", "window" not in verdict
              and "окн" not in verdict, verdict)
        if code == "ru":
            said = " ".join(n.text for n in notes)
            check("and the note on runs too few says runs", "3 прогонов до и 3 после" in said, said)


def test_a_side_with_no_frame_timeline_is_not_taken_for_one_that_drew_none() -> None:
    blind = report([entry("frame_jank")])
    drew = report([entry("frame_jank")])
    drew["window"]["frames"] = {"count": 600, "late": 0}
    item = _jank(reading(blind, plain.annotate(drew)))
    check("no frame count is no claim about drawing", item["movement"] == moves.FINE_BOTH
          and item["text"] == CLEAN, item)
