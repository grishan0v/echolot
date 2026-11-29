#!/usr/bin/env python3
"""An object's identity hash in a slice's name is the runtime's, folded (#1041).

ViewRootImpl names the slices of the app's window after the window and its
identity hash in hex, `draw-VRI[MainActivity]@5c1f3e2`, and so does the
window's buffer queue, `dequeueBuffer - VRI[MainActivity]@5c1f3e2#0(BLAST
Consumer)0`. Every process picks a new one, so the same window in two
processes, or in two cold starts, read as two rows and two sets of names.

What is pinned here: which `@…` the folds take for a hash and which they
leave (`names`), and that a window in another process is one row and no name
on one side only. The doctor check of the same claim runs the scene
`fixture.blind_main` draws with a window.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402

from echolot import fixture  # noqa: E402
from echolot import names as names_mod  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from tests.test_compare import compare  # noqa: E402
from tests.test_one_sided_names import CONFIG  # noqa: E402

DRAW = "draw-VRI[MainActivity]@5c1f3e2"
QUEUE = "dequeueBuffer - VRI[MainActivity]@5c1f3e2#0(BLAST Consumer)0"


def test_a_window_s_hash_is_the_runtime_s() -> None:
    fold = names_mod.runtime_name
    check("a row's name loses the hash", fold(DRAW) == "draw-VRI[MainActivity]@#", fold(DRAW))
    check("one all of letters too, and one inside a name",
          fold("VRI[MainActivity]@fadebac") == "VRI[MainActivity]@#"
          and fold("vri#screenState[VRI[Bouncer]@dd6d2cb] state=")
          == "vri#screenState[VRI[Bouncer]@#] state=")
    check("Object.toString()'s form after any name: a proxy, a coroutine",
          (fold("token=android.os.BinderProxy@b4c1 startId=3"),
           fold("StandaloneCoroutine{Active}@4f2a1b"))
          == ("token=android.os.BinderProxy@# startId=3", "StandaloneCoroutine{Active}@#"))
    check("the buffer queue's id after it is folded as before",
          fold(QUEUE) == "dequeueBuffer - VRI[MainActivity]@##(BLAST Consumer)0", fold(QUEUE))
    check("a version keeps its numbers, an address its 0x",
          (fold("bluetooth@1.0-service"), fold("[Surface(name=a1)/@0x7c - leash]"))
          == ("bluetooth@1.0-service", "[Surface(name=a1)/@0x# - leash]"))
    check("the project's own markers keep theirs",
          fold("AGENTTMP_load@beef", keep="AGENTTMP_") == "AGENTTMP_load@beef")


def test_the_looser_folds_take_it_whole() -> None:
    for fold in (names_mod.across_builds, names_mod.slice_across_builds):
        check(f"{fold.__name__}: the hash, not its digits one by one",
              fold(QUEUE.replace("5c1f3e2", "2a938bd")) == fold(QUEUE)
              == "dequeueBuffer - VRI[MainActivity]@###(BLAST Consumer)#", fold(QUEUE))
        check(f"{fold.__name__}: a name already folded folds to the same",
              fold(names_mod.runtime_name(DRAW)) == fold(DRAW))
    check("an anchor is written to match the window in every process",
          names_mod.as_written(DRAW) == "draw-VRI[[]MainActivity]@*"
          and names_mod.matches("draw-VRI[MainActivity]@2a938bd", names_mod.as_written(DRAW)))


def _starts(tmp_path: Path, tag: str, hashes: list[str]) -> dict:
    """One start of `fixture.blind_main` a hash, merged the way `analyze` merges them."""
    reports = []
    for run, ident in enumerate(hashes):
        path = tmp_path / f"{tag}-{run}.perfetto-trace"
        path.write_bytes(fixture.blind_main(0, run=run, window=ident))
        reports.append(analyze_trace(path, Config(CONFIG)))
    return report_mod.aggregate(reports)


def test_a_window_in_another_process_is_the_same_row(tmp_path: Path) -> None:
    hashes = fixture.WINDOW_HASHES
    before = _starts(tmp_path, "before", list(hashes[:3]))
    after = _starts(tmp_path, "after", [hashes[3]] * 3)
    draw = fixture.window_name("draw-VRI", "#")
    block = next(d for d in before["detectors"] if d["id"] == "main_thread_block")
    found = [(r["location"], r["runs"]) for r in block["rows"] if "VRI" in r["location"]]
    check("three cold starts, three hashes, one of them all letters: one row of 3",
          found == [(draw, "3/3")], found)
    cmp = compare(before, after)
    check("against a fourth process: matched by its name, steady",
          [(r["change"], r["matched_by"]) for r in cmp["rows"] if r["location"] == draw]
          == [("steady", "exact")], cmp["rows"])
    check("and no name of the window's buffer queue on one side only",
          cmp["names"]["before"] == cmp["names"]["after"] == [], cmp["names"])
