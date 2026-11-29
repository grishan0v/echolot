"""Which kinds of core the app ran on, and the packet that says it (#1022).

`collect` recorded no CPU topology, so trace_processor read every core of
every trace as one unknown kind. The clock in `environment.cpu` is weighted
by where the app's threads ran, and a fast core at a low clock reads the
same as a slower one at its own: on one phone a list scroll ran 89–92% of
the app's CPU time on its single big core and a tab switch 92–94% of it on
the medium cluster, at the same 1630–1778 MHz mean clock.

`collect` now asks for `linux.system_info`; the report says how the app's
CPU time split by kind of core, `compare` says when the split moved, and a
set recorded before the source and one recorded after are recorded alike.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, recording, render, report, runner, selftest  # noqa: E402
from echolot import compare as compare_mod  # noqa: E402
from echolot.analyze import analyze_trace  # noqa: E402
from echolot.config import Config  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_compare import det, report as side_report  # noqa: E402


@pytest.fixture(scope="module")
def reports(tmp_path_factory) -> tuple[dict, dict]:
    """The fixture with its topology packet, and recorded as before it."""
    root = tmp_path_factory.mktemp("cores")
    now, old = root / "now.perfetto-trace", root / "old.perfetto-trace"
    now.write_bytes(fixture.build())
    old.write_bytes(fixture.build(topology=False))
    cfg = Config(selftest.FIXTURE_CONFIG)
    return analyze_trace(now, cfg), analyze_trace(old, cfg)


def compare(before: dict, after: dict) -> dict:
    return compare_mod.build(before, after, before_path="a.json", after_path="b.json")


def warned(cmp: dict, wid: str) -> list[str]:
    return [w["text"] for w in cmp["warnings"] if w["id"] == wid]


# --- the recording ---------------------------------------------------------------

@pytest.mark.parametrize("environment", [True, False])
def test_collect_asks_for_the_topology_whatever_else_it_records(environment) -> None:
    text = runner.trace_config("com.example.app", 12000, runner.DEFAULT_CATEGORIES,
                               131072, environment=environment)
    check("one data source of its own",
          text.count('name: "linux.system_info"') == 1, text)


# --- the report ----------------------------------------------------------------

def test_the_app_s_cpu_time_is_split_by_kind_of_core(reports) -> None:
    now, _ = reports
    kinds = now["environment"]["cores"]["kinds"]
    check("little, medium and big, from the slowest", list(kinds) == ["little", "medium", "big"],
          kinds)
    check("the fixture's cores and the app's time on each",
          [(k["cpus"], k["app_ms"], k["app_pct"]) for k in kinds.values()]
          == [(4, 1285.0, 67.1), (4, 570.0, 29.8), (2, 60.0, 3.1)], kinds)
    check("the whole of it is the clock's on-CPU time",
          sum(k["app_ms"] for k in kinds.values()) == now["environment"]["cpu"]["on_cpu_ms"])
    check("how busy each kind was, anything on it",
          [k["busy_pct"] for k in kinds.values()] == [32.0, 26.6, 3.0], kinds)
    head = report.to_markdown(now)
    check("the header says it under the clock, the fastest first",
          "Cores: of the app's CPU time, 3% on big (2 cores, busy 3% of the window), "
          "30% on medium" in head, head[:1500])


def test_a_trace_without_the_packet_has_no_split_and_says_nothing(reports) -> None:
    _, old = reports
    env = old["environment"]
    check("no cores", env["cores"] is None, env["cores"])
    check("and not missing: the clock is what a missing device state is about",
          "cores" not in env["missing"], env["missing"])
    check("nothing in the header", "Cores:" not in report.to_markdown(old))


def test_repeats_keep_the_median_share_and_its_spread() -> None:
    def one(big: float, medium: float) -> dict:
        return {"kinds": {"medium": {"cpus": 3, "app_ms": medium * 10, "app_pct": medium,
                                     "busy_pct": 40.0},
                          "big": {"cpus": 1, "app_ms": big * 10, "app_pct": big,
                                  "busy_pct": 90.0}}}
    merged = report._merge_cores([one(89.0, 11.0), one(92.0, 8.0), None, one(90.0, 10.0)])
    big = merged["kinds"]["big"]
    check("the median, the lowest and the highest",
          (big["app_pct"], big["app_pct_min"], big["app_pct_max"]) == (90.0, 89.0, 92.0), big)
    check("the repeats that said", merged["runs"] == "3/4", merged)
    line = render._cores_line(merged)
    check("said with its spread, and the repeats it came from",
          line == "Cores: of the app's CPU time, 90% (89–92% across repeats) on big "
                  "(1 core, busy 90% of the window), 10% (8–11% across repeats) on "
                  "medium (3 cores, busy 40% of the window); read in 3 of 4 repeats.", line)
    check("nothing to merge", report._merge_cores([None, {}]) is None)


# --- compare -------------------------------------------------------------------

def _side(values: list[float], cores: dict | None) -> dict:
    rows = [{"location": "row", "runs": "4/4", "count": 1, "self_ms": sorted(values)[2],
             "spread": {"self_ms": {"min": min(values), "max": max(values), "values": values}}}]
    env = {"cores": cores} if cores is not None else {}
    return side_report([det("main_thread_block", rows)], runs=4, environment=env)


def _ran(big: float, medium: float, little: float) -> dict:
    return {"kinds": {"little": {"cpus": 4, "app_pct": little},
                      "medium": {"cpus": 3, "app_pct": medium},
                      "big": {"cpus": 1, "app_pct": big}}, "runs": "4/4"}


BEFORE, AFTER = [100.0, 102.0, 98.0, 101.0], [200.0, 204.0, 196.0, 202.0]


def test_the_work_gone_to_another_kind_of_core_is_said() -> None:
    said = warned(compare(_side(BEFORE, _ran(90.0, 7.0, 3.0)),
                          _side(AFTER, _ran(4.0, 93.0, 3.0))), "environment-cores")
    check("one warning, each kind that moved with both sides",
          len(said) == 1 and "big 90% before and 4% after, medium 7% before and 93% after — "
                             "86 points went to another kind" in said[0], said)
    check("a kind that held is not listed", "little" not in said[0], said)


def test_what_repeats_differ_by_is_not_a_move() -> None:
    check("16 points is under the bar",
          not warned(compare(_side(BEFORE, _ran(90.0, 7.0, 3.0)),
                             _side(AFTER, _ran(74.0, 22.0, 4.0))), "environment-cores"))


def test_a_side_without_the_split_is_nothing_to_set_against() -> None:
    cmp = compare(_side(BEFORE, None), _side(AFTER, _ran(4.0, 93.0, 3.0)))
    check("no sentence", not warned(cmp, "environment-cores"), cmp["warnings"])


# --- the recording condition -------------------------------------------------------

OURS = ["android.surfaceflinger.frametimeline", "linux.ftrace", "linux.process_stats"]


def _recorded(*sources: list[str]) -> dict:
    return recording.merge([{"runner": "launch", "data_sources": s} for s in sources])


def test_a_set_recorded_before_the_packet_and_one_after_are_recorded_alike(reports) -> None:
    now, old = reports
    check("the report lists what the recording asked for",
          "linux.system_info" in now["recording"]["data_sources"]
          and "linux.system_info" not in old["recording"]["data_sources"])
    cmp = compare(old, now)
    check("no difference said for it",
          not {"recording", "recording-mixed"} & {w["id"] for w in cmp["warnings"]},
          cmp["warnings"])


def test_another_source_beside_it_is_still_said_without_it() -> None:
    said = recording.moved({"recording": _recorded(OURS[1:])},
                           {"recording": _recorded([*OURS, "linux.system_info"])}, needs={})
    check("frametimeline named, the packet not",
          [m["id"] for m in said] == ["recording"]
          and "only after `android.surfaceflinger.frametimeline`" in said[0]["text"]
          and "system_info" not in said[0]["text"], said)


def test_a_side_half_recorded_with_it_is_one_way_of_recording() -> None:
    half = _recorded(OURS, OURS, [*OURS, "linux.system_info"], [*OURS, "linux.system_info"])
    said = recording.moved({"recording": half}, {"recording": _recorded(OURS)}, needs={})
    check("not mixed, and not different", said == [], said)
    split = _recorded(OURS, OURS[1:], [*OURS, "linux.system_info"], OURS[1:])
    said = recording.moved({"recording": split}, {"recording": _recorded(OURS)}, needs={})
    mixed = [m["text"] for m in said if m["id"] == "recording-mixed"]
    check("a real split is still said, counted without the packet",
          len(mixed) == 1 and "(2 different sets)" in mixed[0], said)
