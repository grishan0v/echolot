#!/usr/bin/env python3
"""Names as the pages show them (#1178).

A field run's report listed `.mobile.android 476 ms` first under "Waiting for
the disk", while its sentence said "The main thread slept 0.5 s waiting for
the disk": the kernel names an app's main thread after the last fifteen
characters of its package. Other rows read `SharedPreferenc` and
`GoogleApiHandle`, names the kernel cut, and a sentence "until
SharedPreferenc let it go". What is pinned here:

  - on the detectors whose rows are threads, the main thread's own row is
    "the main thread", on the report page and in a comparison's rows;
  - a thread's name the kernel cut ends in "…", in the rows and in the
    sentences; a name of fifteen characters the runtime gives whole, and one
    folded with `#`, stay as they are; a row that is not a thread stays as
    the report names it;
  - the comparison's note on work only one side has is a count and one line,
    with the names, oat paths and JIT signatures among them, in a fold.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import compare as compare_mod  # noqa: E402
from echolot import moves, plain  # noqa: E402
from echolot import report as report_mod  # noqa: E402
from echolot.pages import compare_page, report_page  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_moves import report as moves_report  # noqa: E402
from tests.test_report_page import entry, make, read, row  # noqa: E402

PROCESS = "com.example.mobile.android"
KERNEL = PROCESS[-15:]          # ".mobile.android", the main thread's name in the trace


@pytest.mark.parametrize("name, said", [
    ("SharedPreferenc", "SharedPreferenc…"),     # SharedPreferencesImpl-load
    ("GoogleApiHandle", "GoogleApiHandle…"),     # GoogleApiHandler
    ("Jit thread pool", "Jit thread pool"),      # the runtime's own, whole at fifteen
    ("FinalizerDaemon", "FinalizerDaemon"),
    ("Chrome_IOThread", "Chrome_IOThread"),      # WebView's, whole at fifteen
    ("RenderThread", "RenderThread"),
    ("HwBinder:#_#", "HwBinder:#_#"),            # folded: its length says nothing
    ("pool-#-thread-#", "pool-#-thread-#"),
])
def test_a_name_the_kernel_cut_ends_in_an_ellipsis(name, said):
    check(f"{name!r} is said {said!r}", plain.thread_said(name) == said, plain.thread_said(name))


def a_report() -> dict:
    """A launch whose disk and system waits are the main thread's first, then
    workers' under names the kernel cut; and a hold-up a cut name let go."""
    rep = make([
        entry("io_wait", [row(KERNEL, 476.0, thread="main", detail="main"),
                          row("SharedPreferenc", 227.0, thread="background", detail="background", threads=97),
                          row("RenderThread", 144.0, thread="background", detail="background")]),
        entry("binder_txn", [row(KERNEL, 305.0, thread="main thread", detail="main thread · to system_server 97%"),
                             row("GoogleApiHandle", 120.0, thread="background", detail="background")]),
        entry("main_thread_kernel_waits", [row("SharedPreferenc", 180.0, detail="waking outside any slice 88%")]),
        entry("main_thread_block", [row("bindApplication", 640.0, detail=KERNEL)]),
        entry("runnable_starvation", [row("main", 90.0, threads=1), row("DefaultDispatch", 300.0, threads=8)]),
    ], duration=4500.0, runs=3)
    rep["window"]["process"] = PROCESS
    return plain.annotate(rep)


def test_the_main_threads_row_is_the_main_thread_and_a_cut_name_is_marked():
    rep = a_report()
    ctx = plain._Ctx(rep)
    said = {d["id"]: [plain.where_said(d["id"], r, ctx) for r in d["rows"]] for d in rep["detectors"]}
    check("the disk's rows", said["io_wait"] == ["the main thread", "SharedPreferenc…", "RenderThread"], said)
    check("the system's", said["binder_txn"] == ["the main thread", "GoogleApiHandle…"], said)
    check("the thread that let the main thread go", said["main_thread_kernel_waits"] == ["SharedPreferenc…"], said)
    check("a check whose rows are pieces of work names them as the report does",
          said["main_thread_block"] == ["bindApplication"], said)
    check("`main`, as the pool's rows name it since #511", said["runnable_starvation"]
          == ["the main thread", "DefaultDispatch…"], said)
    older = {"location": KERNEL, "total_ms": 30.0}           # a row from before #511, under the kernel's name
    check("and a row from before that, under the kernel's name", plain.where_said("monitor_contention", older, ctx)
          == "the main thread")


def test_the_sentences_mark_a_name_the_kernel_cut():
    found = {d["id"]: d["plain"]["found"] for d in a_report()["detectors"]}
    check("the thread that let it go", "until `SharedPreferenc…` let it go" in found["main_thread_kernel_waits"],
          found["main_thread_kernel_waits"])
    check("a pool, with how many threads it adds up", "`DefaultDispatch…` (8 threads together)"
          in found["runnable_starvation"], found["runnable_starvation"])
    check("a background thread's calls", found["binder_txn"].startswith("The main thread waited 0.3 s"),
          found["binder_txn"])


def test_the_report_page_names_the_rows_as_a_reader_reads_them():
    page = read(report_page.render(a_report()))
    disk = page.one(id="check-io_wait")
    check("the figure is the main thread's, in words and not as code",
          disk.one("span", "of").text == "the main thread" and not disk.one("span", "of").all("code"),
          disk.one("span", "of").raw())
    names = [(n.text, "mb-w" in n.attrs["class"].split()) for n in disk.all("span", "mb-n")]
    check("its largest rows, the main thread in the page's words and the cut name marked",
          names == [("the main thread", True), ("SharedPreferenc…", False), ("RenderThread", False)], names)
    calls = [n.text for n in page.one(id="check-binder_txn").all("span", "mb-n")]
    check("the system's too", calls == ["the main thread", "GoogleApiHandle…"], calls)
    tips = [n.attrs["data-tip"] for n in disk.walk() if "in the trace:" in (n.attrs.get("data-tip") or "")]
    check("a chart row's tip says the name the trace gives it", any(t.startswith("the main thread\nin the trace: "
          + KERNEL) for t in tips), tips)
    check("the sentence of the hold-up marks the name", "until SharedPreferenc… let it go"
          in page.one(id="check-main_thread_kernel_waits").text)


# --- a comparison ----------------------------------------------------------------------------------

ONE_SIDE = {
    "after": {"Open oat file /data/dalvik-cache/arm64/data@app@~~Ab12==@com.example.app-Cd34==@base.apk@classes.dex": 3.0,
              "JIT compiling int com.example.app.Parser.read(java.lang.String) (kind=Baseline)": 2.5,
              "monitor contention with owner DefaultDispatcher-worker-1 (4127) at java.lang.Object "
              "com.example.app.Cache.get(java.lang.String)(Cache.java:41) waiters=0 blocking from void "
              "com.example.app.Cache.put(java.lang.String, java.lang.Object)(Cache.java:58)": 2.0,
              "inflate": 1.5},
    "before": {"Open oat file /data/dalvik-cache/arm64/data@app@~~Ef56==@com.example.app-Gh78==@base.apk@classes.dex": 2.8},
}


def with_names(tag: str, names: dict[str, float]) -> dict:
    side = moves_report([], launches=(2000.0, 2010.0, 2020.0, 2030.0, 2040.0))
    side.update(runs=5, traces=[f"{tag}{i}.perfetto-trace" for i in range(5)])
    side[report_mod.SLICE_NAMES] = report_mod._merge_names([{report_mod.NAMES_ALL: {
        name: {"total_ms": ms, "max_ms": ms, "threads": ["main"]}
        for name, ms in {"common": 30.0, **names}.items()}} for _ in range(5)])
    return side


def a_comparison() -> dict:
    before, after = with_names("a", ONE_SIDE["before"]), with_names("b", ONE_SIDE["after"])
    return moves.annotate(compare_mod.build(before, after, before_path="before.json", after_path="after.json"),
                          before, after)


def the_note(page):
    return next(li for li in page.one("ul", "notes").all("li") if "Work only one side has." in li.text)


def test_work_only_one_side_has_is_a_count_and_a_line_with_the_names_in_a_fold():
    cmp = a_comparison()
    note = the_note(read(compare_page.render(cmp)))
    line = note.all("p")[0].text
    check("one line: how many, on which side, how long the longest, and what lists them", line == (
        "Work only one side has. 5 kinds of work ran on one side only: 4 after and 1 before, none of them more "
        "than 3 ms a launch. No check reads these, so no check moves for them; echolot compare --names lists "
        "them all."), line)
    fold = note.one("details")
    check("the names are in a fold, closed", fold.one("summary").text == "The names" and "open" not in fold.attrs,
          fold.one("summary").text)
    named = fold.text
    check("with what the reading says of them, names and all, and not its last sentence twice",
          "Open oat file /data/dalvik-cache" in named and "JIT compiling int com.example.app.Parser.read" in named
          and "lists them all" not in named, named)
    check("the reading for a terminal is as it was", next(n for n in cmp["plain"]["notes"] if n["id"] == "names")
          ["text"].endswith("`echolot compare --names` lists them all."))


def test_a_comparison_that_kept_no_names_says_its_note_as_it_was_written():
    cmp = a_comparison()
    text = next(n for n in cmp["plain"]["notes"] if n["id"] == "names")["text"]
    del cmp["names"]
    note = the_note(read(compare_page.render(cmp)))
    check("the note's own words, and no fold", not note.all("details") and "Open oat file" in note.text
          and note.text.endswith("lists them all."), (text, note.text))


@pytest.mark.parametrize("one, said", [(1, "1 kind of work ran after only, 3 ms a launch."),
                                       (2, "2 kinds of work ran after only, none of them more than 3 ms a launch.")])
def test_one_side_alone_is_said_alone(one, said):
    names = {"after": [{"name": f"n{i}", "total_ms": 3.0 - i} for i in range(one)]}
    check(said, compare_page._one_side(names, "launch").startswith(said), compare_page._one_side(names, "launch"))


def test_a_comparisons_row_of_the_main_thread_is_the_main_thread():
    before = moves_report([entry("io_wait", [row(KERNEL, 300.0, thread="main", detail="main")])], process=PROCESS)
    after = moves_report([entry("io_wait", [row(KERNEL, 700.0, thread="main", detail="main")])], process=PROCESS)
    cmp = moves.annotate(compare_mod.build(before, after, before_path="before.json", after_path="after.json"),
                         before, after)
    mark, _ = compare_page._mark(cmp["rows"][0], "launch", "launches", [])
    check("named in words, not as code", mark["name"] == "the main thread" and mark["mono"] is False, mark)
