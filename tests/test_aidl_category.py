"""`collect` records the `aidl` atrace category (#1024).

`binder_txn`'s `detail` names the AIDL method beside the process that
answered, from the server's `AIDL::…::server` slice inside its reply, and
only the `aidl` category writes that slice. `collect` did not record it, and
on 47 of its recordings `aidl_name` was empty for all 8362 synchronous
calls. Recorded on a phone's cold start, the category named the method of
350 of the app's 443 synchronous calls.

It writes a slice around every AIDL call, in the app's own threads as well,
inside the scenario: on the same phone's list scroll 163 ms of the main
thread's self time moved from `Choreographer#scheduleVsyncLocked` into a
`main_thread_block` row of the vsync request's own. So a side recorded
without it is another way of recording, said as one, with the detectors that
read it named.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, recording, runner  # noqa: E402
from tests.support import check  # noqa: E402

BEFORE = ["am", "binder_driver", "dalvik"]


def test_collect_asks_for_it_by_default() -> None:
    check("in the default list", "aidl" in runner.DEFAULT_CATEGORIES, runner.DEFAULT_CATEGORIES)
    text = runner.trace_config("com.example.app", 12000, runner.DEFAULT_CATEGORIES, 131072)
    check("and in the device's config", 'atrace_categories: "aidl"' in text, text)
    check("the fixture records what collect records",
          set(fixture.RECORDED_CATEGORIES) == set(runner.DEFAULT_CATEGORIES))


def test_a_project_s_own_list_is_recorded_as_it_is() -> None:
    text = runner.trace_config("com.example.app", 12000, BEFORE, 131072)
    check("runner.atrace_categories replaces the default, aidl included",
          'atrace_categories: "aidl"' not in text, text)


def _side(categories: list[str]) -> dict:
    return {"recording": recording.merge([{"runner": "launch",
                                           "atrace_categories": categories}] * 4),
            "detectors": [{"id": "binder_txn"}, {"id": "main_thread_block"},
                          {"id": "io_wait"}]}


def test_a_side_without_it_is_said_and_names_who_reads_it() -> None:
    said = recording.moved(_side(BEFORE), _side([*BEFORE, "aidl"]),
                           needs={"binder_txn": ("atrace:binder_driver",),
                                  "main_thread_block": (), "io_wait": ()})
    check("one difference, the category on the side that had it",
          [m["id"] for m in said] == ["recording"]
          and "atrace categories, only after `aidl`" in said[0]["text"], said)
    check("and the detectors that read it, alone",
          "`binder_txn`, `main_thread_block` read what one side recorded" in said[0]["text"]
          and "io_wait" not in said[0]["text"], said[0]["text"])


def test_a_detector_that_did_not_run_is_not_named() -> None:
    before, after = _side(BEFORE), _side([*BEFORE, "aidl"])
    before["detectors"] = after["detectors"] = [{"id": "io_wait"}]
    said = recording.moved(before, after, needs={"binder_txn": (), "main_thread_block": (),
                                                 "io_wait": ()})
    check("the difference, without them",
          said and "binder_txn" not in said[0]["text"]
          and "main_thread_block" not in said[0]["text"], said)


def test_another_build_of_trace_processor_and_aidl_are_both_named() -> None:
    """Two reasons a row can move besides the app, side by side (#1037):
    the reading's tool and the recording's category. Neither hides the
    other, in the warnings or in the plain reading's note."""
    from echolot import compare as compare_mod
    from echolot import moves
    from tests.test_recorded_conditions import AFTER, BEFORE as SLOW, PIN, blocks, side

    before = side(SLOW, recording=recording.merge(blocks(atrace_categories=[["am"]] * 4)),
                  detectors=("main_thread_block", "binder_txn"))
    after = side(AFTER, recording=recording.merge(blocks(atrace_categories=[["aidl", "am"]] * 4)),
                 detectors=("main_thread_block", "binder_txn"))
    before["toolchain"].update(PIN)
    after["toolchain"].update({**PIN, "trace_processor": "v60.0", "perfetto_package": "0.60.0"})
    cmp = compare_mod.build(before, after, before_path="a.json", after_path="b.json")
    said = {w["id"]: w["text"] for w in cmp["warnings"]}
    check("both warnings", {"trace-processor", "recording"} <= set(said), sorted(said))
    check("the recording one names aidl and who reads it",
          "only after `aidl`" in said["recording"]
          and "`binder_txn`, `main_thread_block` read what one side recorded" in said["recording"],
          said["recording"])
    unlike = next(n for n in moves.read(before, after, cmp)["notes"] if n["id"] == "unlike")
    check("the plain reading names both",
          {"trace-processor", "recording"} <= set(unlike["warnings"])
          and "different builds of trace_processor read them" in unlike["text"]
          and "the two sides were not recorded the same way" in unlike["text"], unlike)
