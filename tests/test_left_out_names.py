"""How the "Left out" sentences name their traces (#1151).

A set merged from several `collect` rounds names its files the same way in
every round, so `startup_iter000.perfetto-trace` came out twice in one
sentence and said neither which. Each sentence now names a trace with its
folder where two of them share a file name, as the one for launches that
ended elsewhere already did; and one unfinished launch reads "Its launch",
not "Its's launch".
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import render  # noqa: E402
from tests.support import check  # noqa: E402

A = "/sets/round-1/startup_iter000.perfetto-trace"
B = "/sets/round-2/startup_iter000.perfetto-trace"
ONE = "/sets/round-1/startup_iter001.perfetto-trace"
BOTH = "`round-1/startup_iter000.perfetto-trace`, `round-2/startup_iter000.perfetto-trace`"


def test_one_unfinished_launch_reads_its_launch() -> None:
    one = render.unfinished_said([{"trace": ONE}], 4)
    check("its", one.startswith("Left out: `startup_iter001.perfetto-trace`. Its launch had "
                                "not drawn its first frame"), one)
    two = render.unfinished_said([{"trace": ONE}, {"trace": A}], 3)
    check("each one's", ". Each one's launch had not drawn" in two, two)


def test_two_traces_of_one_name_are_named_with_their_folders() -> None:
    left = [{"trace": A}, {"trace": B}]
    said = {
        "unfinished": render.unfinished_said(left, 3),
        "not_cold": render.not_cold_said(
            [{"trace": A, "state": "WARM"}, {"trace": B, "state": "WARM"}], 3),
        "crashed": render.crashed_said(left, 3),
        "elsewhere": render.elsewhere_said(
            [{"trace": A, "activity": "LoginActivity"}, {"trace": B, "activity": "LoginActivity"}], 3),
        "no_window": render.no_window_said(
            [{"trace": t, "said": "no launch of com.example.app in trace "
              "startup_iter000.perfetto-trace."} for t in (A, B)], 3),
    }
    for why, text in said.items():
        check(f"{why}: with the folders", "`round-1/startup_iter000.perfetto-trace`" in text
              and "`round-2/startup_iter000.perfetto-trace`" in text, text)
    check("no_window: the reason without the file",
          said["no_window"] == f"Left out: {BOTH}. They give no window to read: no launch of "
          f"com.example.app. The numbers are over the other 3.", said["no_window"])
    check("not_cold: each with its state",
          "`round-1/startup_iter000.perfetto-trace` (WARM), "
          "`round-2/startup_iter000.perfetto-trace` (WARM)" in said["not_cold"], said["not_cold"])


def test_names_that_differ_stay_file_names() -> None:
    said = render.unfinished_said([{"trace": A}, {"trace": ONE}], 3)
    check("file names alone", said.startswith(
        "Left out: `startup_iter000.perfetto-trace`, `startup_iter001.perfetto-trace`."), said)
