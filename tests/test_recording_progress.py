#!/usr/bin/env python3
"""Where a recording is while it runs: the stages `collect` writes to its
progress file (`runner.Stages`), and what `check.rows` reads of them.

A launch goes through its stages in order: the app stopped, the phone
cooled, the trace started, the app opened (or the scenario's command run),
the trace's own window waited out, the trace saved. `collect` writes the one
under way and when it began, nothing per second; the page asks for the time.
What is pinned here:

  - the stages are written in the order the adb calls go, and what each
    kept launch's stages took is kept;
  - `check.rows` reads them as the launch's stages, each done, under way or
    to come, with the time in the one under way;
  - the share of a launch never reaches the end of the stage under way
    before it ends, and the whole bar never goes back;
  - a file of an older `collect`, with no stages, reads as it did before.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import check as check_mod  # noqa: E402
from echolot import files, runner  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import PACKAGE, FakeAdb  # noqa: E402

T0 = 1_796_200_000.0
LAUNCH_STAGES = ["stop", "cool", "trace", "open", "record", "save"]


def a_run(launches: int = 3, mode: str = "launch", started: float = T0) -> dict:
    """The job of a check whose recording is running, started at `started`."""
    return {"job": "check", "status": "running", "started": started,
            "what": {"do": "record", "scenario": "coldStart", "mode": mode, "launches": launches},
            "steps": [{"id": "collect", "status": "running", "started": started},
                      {"id": "analyze", "status": "waiting"}]}


def own(**fields) -> dict:
    """collect.json of that run, as `collect` writes it, with `fields` over it."""
    base = {"scenario": "coldStart", "mode": "launch", "started": T0 + 1, "pid": 1, "iterations": 3, "done": 0}
    return {**base, **fields}


# --- collect writes them ------------------------------------------------------


@pytest.fixture
def adb(monkeypatch) -> FakeAdb:
    fake = FakeAdb()
    monkeypatch.setattr(runner, "_run", fake)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    return fake


def test_collect_writes_each_stage_as_it_begins_in_the_order_of_its_adb_calls(tmp_path, adb):
    told: list[tuple[int, dict]] = []
    state: dict = {}

    def progress(**fields):
        state.update(fields)
        told.append((len(adb.calls), dict(fields)))

    runner.collect(PACKAGE, tmp_path / "traces", 2, section={}, name="startup", log=lambda line: None,
                   progress=progress)
    check("the stages a repeat goes through are listed once, before the first",
          state["stages"] == ["stop", "trace", "open", "record", "save"], state.get("stages"))
    entered = [(n, f["stage"]) for n, f in told if f.get("stage")]
    kinds = adb.kinds()

    def next_call(n: int) -> str:
        return kinds[n] if n < len(kinds) else "(none)"

    first = entered[:5]
    check("each stage is told right before its first adb call", [(stage, next_call(n)) for n, stage in first] == [
        ("stop", "force-stop"), ("trace", "screen"), ("open", "start"), ("record", "wait"), ("save", "pull")],
          [(stage, next_call(n)) for n, stage in first])
    check("and again for the second repeat", [stage for _, stage in entered] == ["stop", "trace", "open", "record",
                                                                                 "save"] * 2, entered)
    opened = next(f for _, f in told if f.get("stage") == "open")
    check("the trace's own window is told with its start", opened["trace_s"] == 12.0
          and abs(opened["traced_at"] - opened["stage_at"]) < 1, opened)
    check("what each kept repeat took, stage by stage", len(state["took"]) == 2
          and set(state["took"][0]["s"]) == {"stop", "trace", "open", "record", "save"}, state["took"])
    check("between repeats and at the end nothing says a stage is under way", state["stage"] is None
          and state["stage_at"] is None and state["spent"] == {}, state)
    read, wrong = files.COLLECT.shape.fault({"started": T0, **state}, "")
    check("and the progress file holds all of it as it was written", wrong is None and read["took"] == state["took"],
          wrong)


def test_a_repeat_recorded_again_starts_its_stages_over():
    told: dict = {}
    clock = iter([0.0, 1.0, 3.0, 4.0, 9.0])
    stages = runner.Stages(told.update, clock=lambda: next(clock))
    stages.enter("stop")
    stages.enter("trace")
    stages.again()
    stages.enter("stop")
    stages.enter("trace")
    stages.kept()
    check("the repeat that was set aside is not counted in what the kept one took",
          told["took"] == [{"s": {"stop": 1.0, "trace": 5.0}}], told)


@pytest.mark.parametrize("waited, before_c, limit, end", [
    (40.0, 33.9, 180, "target"),
    (180.0, 36.4, 180, "limit"),
    (75.0, 36.1, 180, "level"),
])
def test_how_a_wait_for_the_phone_ended_is_kept_with_the_repeat(waited, before_c, limit, end):
    cooled = runner.cooled_as(waited, {"max_c": 34.0, "sensor": "cpu", "before_c": before_c}, limit)
    check("how long, at what reading, against which target, and why it ended",
          cooled == {"s": waited, "c": before_c, "target_c": 34.0, "end": end}, cooled)
    check("no wait, nothing kept", runner.cooled_as(0.0, {"max_c": 34.0, "before_c": 30.0}, limit) is None)


# --- check.rows reads them ----------------------------------------------------


def test_the_launch_under_way_shows_its_stages_and_the_time_in_the_one_under_way():
    now = T0 + 40
    file = own(done=1, stages=LAUNCH_STAGES, stage="record", stage_at=now - 3, traced_at=now - 5, trace_s=12.0,
               spent={"stop": 1.2, "cool": 0.0, "trace": 1.6, "open": 1.9},
               took=[{"s": {"stop": 1.0, "cool": 0.0, "trace": 1.5, "open": 2.0, "record": 10.0, "save": 4.0}}])
    rows = check_mod.rows(a_run(), file, now=now)
    first, under = rows[0], rows[1]
    check("the launch kept says what it took", first["state"] == "done" and first["took"] == 18, first)
    check("the one under way says its stage in words, with the time in it", under["state"] == "now"
          and under["note"] == "recording…" and under["elapsed"] == 3, under)
    check("each stage, done, under way or to come", [(s["id"], s["state"]) for s in under["stages"]] == [
        ("stop", "done"), ("cool", "done"), ("trace", "done"), ("open", "done"), ("record", "now"), ("save", "wait")],
          under["stages"])
    check("the stages done say what they took", [s.get("elapsed") for s in under["stages"]] == [1, 0, 2, 2, 3, None],
          under["stages"])
    check("the trace's window, by perfetto's own clock", under["window"] == {"at": 5.0, "of": 12.0}, under)
    check("and the sentence a screen reader hears names the stage",
          check_mod.running_words(a_run(), file).endswith("launch 2 of 3, recording."))


def test_a_wait_for_the_phone_is_said_in_numbers_and_moves_no_share():
    now = T0 + 100
    file = own(done=1, stages=LAUNCH_STAGES, stage="cool", stage_at=now - 70, spent={"stop": 1.0},
               cooling="cpu 36.2 °C, waiting for 34", cooling_sensor="cpu", cooling_c=36.2, cooling_target_c=34.0,
               cooling_rest_c=32.0, cooling_since=now - 69, cooling_limit_s=180)
    under = check_mod.rows(a_run(), file, now=now)[1]
    check("said as a wait, as before", under["note"] == "waiting for the phone to cool down…", under)
    check("with the reading, the target, the reading before the set, how long and the limit", under["cool"] == {
        "sensor": "cpu", "c": 36.2, "target_c": 34.0, "rest_c": 32.0, "since": now - 69, "waited": 69,
        "limit_s": 180}, under["cool"])
    stopped = check_mod.stages_of({**file, "stage": "stop"}, now)
    check("the wait itself moves the launch on not at all: no recording moved while it ran",
          under["part"] == pytest.approx(2.0 / 19.0, abs=1e-3) and under["part"] >= stopped["part"], under["part"])


def test_a_kept_launch_that_waited_says_how_the_wait_ended():
    file = own(done=1, stages=LAUNCH_STAGES, stage="stop", stage_at=T0 + 300,
               took=[{"s": {"stop": 1.0, "cool": 180.0}, "cooled": {"s": 180.0, "c": 36.4, "target_c": 34.0,
                                                                    "end": "limit"}}])
    first = check_mod.rows(a_run(), file, now=T0 + 301)[0]
    check("the wait, its reading and why it ended", first["cooled"] == {"s": 180.0, "c": 36.4, "target_c": 34.0,
                                                                         "end": "limit"}, first)


def test_a_stage_slower_than_the_launches_before_says_so():
    took = [{"s": {"stop": 1.0, "trace": 1.5, "open": 2.0, "record": 10.0, "save": 5.0}}]
    file = own(done=1, stages=["stop", "trace", "open", "record", "save"], stage="save", took=took)
    quick = check_mod.stages_of({**file, "stage_at": T0}, T0 + 9)
    slow = check_mod.stages_of({**file, "stage_at": T0}, T0 + 14)
    check("under twice what it took, and SLOW_S past it, nothing is said",
          "slow" not in quick["stages"][-1], quick["stages"][-1])
    check("past both, the time launch 1 took for it", slow["stages"][-1]["slow"]
          == "Longer than launch 1 took for this (5 s).", slow["stages"][-1])


def test_a_launch_never_reaches_the_end_of_the_stage_under_way_and_the_bar_never_goes_back():
    """A run of three launches, its files as `runner.Stages` writes them, read
    every half second: the share of the launch under way stays inside the
    stage under way, and the bar of the whole run only ever grows."""
    file = own()
    clock = [T0]
    stages = runner.Stages(file.update, clock=lambda: clock[0])
    file["stages"] = ["stop", "trace", "open", "record", "save"]
    plan = {"stop": 1.0, "trace": 1.5, "open": 1.0, "record": 11.0, "save": 30.0}
    last, reads = -1.0, 0
    for launch in range(3):
        for name, lasting in plan.items():
            extra = {"traced_at": clock[0], "trace_s": 12.0} if name == "open" else {}
            stages.enter(name, **extra)
            began = clock[0]
            while clock[0] < began + lasting:
                rows = check_mod.rows(a_run(), file, now=clock[0])
                under = rows[launch]
                got = check_mod.share(rows)
                ids = [s["id"] for s in under["stages"]]
                here = ids.index(name)
                ceiling = check_mod.stages_of({**file, "stage": ids[here + 1]}, clock[0])["part"] \
                    if here + 1 < len(ids) else 1.0
                check(f"launch {launch + 1}, {name}: the launch is short of the stage after this one",
                      under["part"] < ceiling, (under["part"], ceiling, clock[0] - began))
                check(f"launch {launch + 1}, {name}: the bar never goes back", got >= last, (got, last))
                check("and never counts this launch as done", got < (launch + 1) / len(rows), got)
                last = got
                reads += 1
                clock[0] += 0.5
        stages.kept()
        file["done"] = launch + 1
    check("read at every half second of the run", reads > 200, reads)


def test_a_file_of_an_older_collect_reads_as_it_did():
    older = own(done=1)
    rows = check_mod.rows(a_run(), older, now=T0 + 30)
    check("the rows of before: a name, a state and a note, nothing more", [sorted(r) for r in rows[:3]]
          == [["name", "note", "state"]] * 3, rows)
    check("the launch under way is recording, as it was", rows[1]["note"] == "recording…")
    check("and its share is none: the bar moves when a launch ends", check_mod.share(rows) == pytest.approx(1 / 4))
    cooling = check_mod.rows(a_run(), own(done=1, cooling="battery 41.2 °C, waiting for 38"), now=T0 + 30)
    check("a wait an older collect wrote in words alone is a wait, as it was", cooling[1] == {
        "state": "now", "name": "Launch 2 of 3", "note": "waiting for the phone to cool down…"}, cooling[1])


@pytest.mark.parametrize("broken", [
    {"stages": "stop,trace"},
    {"stages": ["stop", "dance"]},
    {"stage": "dance"},
    {"stage": 5},
])
def test_stages_that_do_not_read_leave_the_rows_as_before(broken):
    file = own(done=1, stages=LAUNCH_STAGES, stage="record", stage_at=T0 + 20, **{})
    file.update(broken)
    read, wrong = files.COLLECT.shape.fault({**file}, "")
    rows = check_mod.rows(a_run(), read, now=T0 + 30)
    check("the file still reads", wrong is None, wrong)
    check("and the row under way says what it said before", rows[1]["note"] == "recording…"
          and "stages" not in rows[1], rows[1])


# --- a macrobenchmark round ----------------------------------------------------


def test_a_round_lists_its_stages_and_counts_its_launches_as_the_phone_writes_them():
    run = a_run(launches=None, mode="gradle")
    run["what"]["expect"] = 8
    ids = ["cool", "build", "phone", "launches", "collect"]
    base = {"scenario": "startup", "mode": "gradle", "started": T0 + 1, "pid": 1, "iterations": None, "done": 0,
            "stages": ids}
    cooling = check_mod.rows(run, {**base, "cooling_c": 37.3, "cooling_target_c": 36.0, "cooling_since": T0 + 2,
                                   "cooling_sensor": "cpu", "cooling_limit_s": 180}, now=T0 + 17)[0]
    check("it cools first, said in numbers", cooling["stage"] == "cool" and cooling["cool"]["c"] == 37.3, cooling)
    building = check_mod.rows(run, {**base, "phase": "build", "stage_at": T0 + 40}, now=T0 + 100)[0]
    check("then builds, with its time", building["stage"] == "build"
          and [s["state"] for s in building["stages"]] == ["done", "now", "wait", "wait", "wait"]
          and building["stages"][1]["elapsed"] == 60, building)
    phone = check_mod.rows(run, {**base, "phase": "phone", "stage_at": T0 + 160, "written": 3}, now=T0 + 230)[0]
    check("on the phone with traces written, it is launching: 3 of 8 cells done",
          phone["stage"] == "launches" and phone["cells"] == {"of": 8, "done": 3}, phone)
    check("its share grows with the launches the phone wrote", phone["part"] > building["part"], phone["part"])
    check("after the task, the traces are collected", runner.round_words({"phase": "collect"})
          == "collecting the traces")
