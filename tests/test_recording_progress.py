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
from echolot.pages import start_page  # noqa: E402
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
    check("the rows of before: a launch's number, its name, its state and a note, and what the one under way does",
          [sorted(r) for r in rows[:3]] == [["launch", "name", "note", "state"], ["doing", "launch", "name", "note", "state"],
                                            ["launch", "name", "note", "state"]], rows)
    check("the launch under way is recording, as it was", rows[1]["note"] == "recording…")
    check("and its share is none: the bar moves when a launch ends", check_mod.share(rows) == pytest.approx(1 / 4))
    cooling = check_mod.rows(a_run(), own(done=1, cooling="battery 41.2 °C, waiting for 38"), now=T0 + 30)
    check("a wait an older collect wrote in words alone is a wait, as it was", cooling[1] == {
        "state": "now", "name": "Launch 2 of 3", "note": "waiting for the phone to cool down…", "launch": 2,
        "doing": "cool"}, cooling[1])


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


# --- the start page draws them ------------------------------------------------


def page_of(rows) -> "Node":  # noqa: F821
    from tests.test_report_page import read
    return read(f"<div>{start_page.live(rows)}</div>")


COOLING = dict(stages=LAUNCH_STAGES, stage="cool", stage_at=T0 + 31, spent={"stop": 1.0},
               cooling="cpu 36.2 °C, waiting for 34", cooling_sensor="cpu", cooling_c=36.2, cooling_target_c=34.0,
               cooling_rest_c=32.0, cooling_since=T0 + 31, cooling_limit_s=180)


def test_the_page_draws_a_cell_for_each_launch_and_the_stages_of_the_one_under_way():
    now = T0 + 40
    file = own(done=1, stages=LAUNCH_STAGES, stage="record", stage_at=now - 3, traced_at=now - 5, trace_s=12.0,
               spent={"stop": 1.0, "cool": 0.0, "trace": 1.6, "open": 1.9},
               took=[{"s": {"stop": 1.0, "cool": 0.0, "trace": 1.5, "open": 2.0, "record": 10.0, "save": 4.0}}])
    page = page_of(check_mod.rows(a_run(), file, now=now))
    check("which launch, and its stage with the time in it", page.one("p", "lx-fig").text == "Launch 2 of 3"
          and page.one("p", "lx-now").text == "Recording 3 s", page.one("div", "lx-h").raw())
    cells = page.one("ol", "lx-cells").all("li")
    check("a cell a launch, each saying what it is to a reader who does not see it",
          [li.one("span", "vh").text for li in cells] == ["Launch 1: recorded", "Launch 2: under way", "Launch 3: to come"])
    fill = float(cells[1].one("i").attrs["style"].split("(")[1].rstrip(")"))
    # The stages weigh what launch 1 took for them: 4.5 s done before the recording, 10 s of it, 4 s after.
    check("the launch under way filled past the stages done, short of the end of the recording",
          4.5 / 18.5 < fill < 14.5 / 18.5, fill)
    ladder = page.one("ol", "ladder")
    check("its stages, the one under way named as the step", [li.attrs["class"] for li in ladder.all("li")]
          == ["done", "done", "done", "done", "now", "wait"]
          and ladder.one("li", aria_current="step").one("span", "ld-n").text == "Recording: under way", ladder.raw())
    check("a stage with no wait says so", ladder.all("li")[1].one("span", "ld-t").text == "no wait")
    check("the trace's own clock under the recording", "7 s left of the 12 s trace" in ladder.text, ladder.text)
    check("how many stages there are, for a phone that shows two of them",
          page.one("p", "ld-k").text == "Stage 5 of 6")
    check("the steps after the launches are the list", [li.one("b").text for li in page.one("ol", "run").all("li")]
          == ["Reading the recordings"])


def test_a_wait_for_the_phone_is_drawn_in_numbers_with_why_and_until_when():
    rows = check_mod.rows(a_run(), own(done=1, **COOLING), now=T0 + 101)
    panel = page_of(rows).one("div", "cool")
    text = panel.text
    check("the reading, the target and the sensor", panel.one("span", "cool-c").text == "36.2 °C"
          and "waiting for 34.0 °C" in text and "CPU sensor, read every 10 s" in text, text)
    check("how long, the limit and what happens at it", "1 min 10 s so far, at most 3 min, or sooner once it stops "
          "cooling: then this launch is recorded anyway, and the report says how hot it ran." in text, text)
    check("the reading before the set the target comes from", "Before the check it read 32.0 °C at rest; the target is "
          "that + 2 °C." in text, text)
    check("why it waits, and that the next launch may wait too",
          "a hot phone starts apps slower and less evenly" in text and "The last launch may wait too, up to 3 min." in text,
          text)
    check("a group a screen reader can find, not words it hears every ten seconds",
          panel.attrs["role"] == "group" and "aria-live" not in panel.attrs)


def test_the_readings_the_server_was_given_draw_the_wait_and_say_when_it_stops_falling(tmp_path):
    project = tmp_path / "project"
    seen = []
    for i, c in enumerate([38.0, 37.0, 36.4, 36.3, 36.25, 36.2, 36.2, 36.15, 36.1]):
        rows = check_mod.remember(project, check_mod.rows(a_run(), own(done=1, **{**COOLING, "cooling_c": c}),
                                                          now=T0 + 31 + 10 * i))
        seen = rows[1]["cool"]["seen"]
    check("a point a reading, at its time in the wait", [c for _, c in seen] == [
        38.0, 37.0, 36.4, 36.3, 36.25, 36.2, 36.2, 36.15, 36.1] and seen[-1][0] == 80.0, seen)
    panel = page_of(rows).one("div", "cool")
    check("drawn as a line on a chart as long as the limit", len(panel.one("polyline").attrs["points"].split()) == 9)
    check("and a line that stopped falling is said: the wait ends then", panel.one("p", "cool-flat").text
          == "It has hardly cooled over the last minute (36.3 → 36.1 °C): once it stops falling, echolot stops "
             "waiting and records this launch as the phone is.", panel.one("p", "cool-flat").text)
    again = check_mod.remember(project, check_mod.rows(a_run(), own(done=2, **{**COOLING, "cooling_since": T0 + 500}),
                                                       now=T0 + 505))
    check("the next wait starts its own line", [c for _, c in again[2]["cool"]["seen"]] == [36.2])


def test_a_launch_recorded_warmer_than_its_target_carries_a_mark():
    took = [{"s": {"stop": 1.0, "cool": 180.0}, "cooled": {"s": 180.0, "c": 36.4, "target_c": 34.0, "end": "limit"}}]
    page = page_of(check_mod.rows(a_run(), own(done=1, stages=LAUNCH_STAGES, stage="stop", stage_at=T0 + 300,
                                                took=took), now=T0 + 301))
    first = page.one("ol", "lx-cells").all("li")[0]
    check("an amber dot, and what it means in words", first.all("u", "warm")
          and first.one("span", "vh").text == "Launch 1: recorded, at 36.4 °C, warmer than its target of 34.0 °C")


def test_a_file_of_an_older_collect_draws_the_launches_without_their_stages():
    page = page_of(check_mod.rows(a_run(), own(done=1), now=T0 + 30))
    check("the cells and the launch, as collect counts them", page.one("p", "lx-fig").text == "Launch 2 of 3"
          and [li.attrs["class"] for li in page.one("ol", "lx-cells").all("li")] == ["done", "now", "wait"])
    check("the launch says what it always said, and no stages", page.one("p", "lx-now").text == "Recording"
          and not page.all("ol", "ladder"))


# A launch that did not finish in its recording, five seconds into it: the run ended at T0 + 45.
RECORDING = dict(done=1, stages=LAUNCH_STAGES, stage="record", stage_at=T0 + 40, traced_at=T0 + 38, trace_s=12.0,
                 spent={"stop": 1.0, "cool": 0.0, "trace": 1.6, "open": 1.9},
                 took=[{"s": {"stop": 1.0, "cool": 0.0, "trace": 1.5, "open": 2.0, "record": 10.0, "save": 4.0}}])


def an_ended_run(how: str, launches: int = 3, mode: str = "launch") -> dict:
    """The job of a check whose recording ended `how`: failed or stopped at T0 + 45, or cut short with its process
    gone, its step still running and no end written."""
    run = a_run(launches, mode)
    status = {"failed": "failed", "stopped": "stopped", "cut": "interrupted"}[how]
    run["status"] = status
    if how != "cut":
        run["steps"][0].update(status=status, finished=T0 + 45)
    return run


@pytest.mark.parametrize("how, said, took", [("failed", "did not finish", 5), ("stopped", "stopped", 5),
                                             ("cut", "cut short", None)])
def test_a_launch_that_did_not_finish_keeps_its_stages_as_they_stood(how, said, took):
    rows = check_mod.rows(an_ended_run(how), own(**RECORDING), now=T0 + 3600)
    under = rows[1]
    check("the launch says how it ended", under["state"] == how and under["note"] == said, under)
    check("its stages as they stood, the one it ended in marked so", [s["state"] for s in under["stages"]]
          == ["done", "done", "done", "done", how, "wait"], under["stages"])
    check("what each took, the one it ended in up to the end where the end is known",
          [s.get("elapsed") for s in under["stages"]] == [1, 0, 2, 2, took, None], under["stages"])
    check("nothing under way: no share, no window, no wait", not {"part", "window", "cool", "elapsed"} & set(under),
          under)
    written = check_mod.rows(an_ended_run("failed"), own(**RECORDING, finished=T0 + 44, exit=2), now=T0 + 3600)[1]
    check("the end collect wrote is the end", written["stages"][4]["elapsed"] == 4, written["stages"])


def test_once_the_run_ended_the_page_draws_the_cells_and_the_stages_it_ended_in():
    page = page_of(check_mod.rows(an_ended_run("failed"), own(**RECORDING), now=T0 + 3600))
    check("which launch, and how it ended", page.one("p", "lx-fig").text == "Launch 2 of 3"
          and page.one("p", "lx-now").text == "Did not finish" and "failed" in page.one("p", "lx-now").attrs["class"],
          page.one("div", "lx-h").raw())
    cells = page.one("ol", "lx-cells").all("li")
    check("a cell a launch, as the run left them", [li.attrs["class"] for li in cells] == ["done", "failed", "wait"]
          and cells[1].one("span", "vh").text == "Launch 2: did not finish")
    ladder = page.one("ol", "ladder")
    check("the stages of the launch that did not finish, the one it ended in marked",
          [li.attrs["class"] for li in ladder.all("li")] == ["done", "done", "done", "done", "failed", "wait"]
          and ladder.all("li")[4].one("span", "ld-n").text == "Recording: did not finish"
          and ladder.all("li")[4].one("time").text == "5 s", ladder.raw())
    check("nothing is said to be under way", not ladder.all("li", aria_current="step") and "left of the" not in ladder.text
          and not page.all("div", "cool"), ladder.raw())
    check("how many stages, for a phone that shows two of them", page.one("p", "ld-k").text == "Stage 5 of 6")
    stopped = page_of(check_mod.rows(an_ended_run("stopped"), own(done=3, stages=LAUNCH_STAGES), now=T0 + 3600))
    check("a set that ended between launches is its cells alone", [li.attrs["class"] for li in
                                                                   stopped.one("ol", "lx-cells").all("li")]
          == ["done", "done", "done"] and not stopped.all("ol", "ladder") and not stopped.all("p", "lx-now"))


def test_a_round_that_did_not_finish_keeps_its_stages_and_its_cells():
    run = an_ended_run("failed", launches=None, mode="gradle")
    run["what"]["expect"] = 8
    file = {"scenario": "startup", "mode": "gradle", "started": T0 + 1, "pid": 1, "iterations": None, "done": 0,
            "stages": ["cool", "build", "phone", "launches", "collect"], "phase": "phone", "stage_at": T0 + 30,
            "written": 3, "spent": {"cool": 0.0, "build": 20.0, "phone": 2.0}}
    row = check_mod.rows(run, file, now=T0 + 3600)[0]
    check("the round ended in its launches, the three written kept", row["state"] == "failed"
          and [s["state"] for s in row["stages"]] == ["done", "done", "done", "failed", "wait"]
          and row["cells"] == {"of": 8, "done": 3}, row)
    page = page_of([row])
    check("its name, and how it ended", page.one("span", "lx-t").text == "The macrobenchmark"
          and page.one("p", "lx-now").text == "Did not finish")
    check("its cells as the phone left them, none under way", [li.attrs["class"] for li in
                                                               page.one("ol", "lx-cells").all("li")]
          == ["done"] * 3 + ["wait"] * 5)
    check("its stages as they stood", page.one("ol", "ladder").all("li")[3].attrs["class"] == "failed")


ROUND = {"scenario": "startup", "mode": "gradle", "started": T0 + 1, "pid": 1, "iterations": None, "done": 0,
         "stages": ["build", "phone", "launches", "collect"]}


def a_round(**fields) -> list[dict]:
    """The rows of a macrobenchmark round under way, 183 s after the press."""
    run = a_run(launches=None, mode="gradle")
    run["what"]["expect"] = 5
    return check_mod.rows(run, {**ROUND, **fields}, now=T0 + 183)


def test_a_round_says_where_it_is_once_in_its_stages_and_its_head_keeps_the_time_since_the_press():
    """The round's head named the stage beside its stages, in other words and
    with the round's time where the stage under way showed its own (#1391).
    Once the stages are drawn, they alone say where it is; the head keeps
    the time since the press as a quiet total."""
    page = page_of(a_round(phase="phone", stage_at=T0 + 126))
    head = page.one("div", "lx-h")
    check("no stage named in the head", not head.all("p", "lx-now") and "getting the app ready" not in head.text.lower(),
          head.raw())
    check("the time since the press, once, as a total", head.one("p", "lx-all").text == "3 min 3 s so far"
          and head.one("time").attrs["datetime"] == "PT183S", head.raw())
    now = page.one("ol", "ladder").one("li", aria_current="step")
    check("the stage under way says it, with its own time", now.one("span", "ld-n").all("span")[0].text
          == "Getting the app ready on the phone" and now.one("time").text == "57 s", now.raw())
    older = page_of(check_mod.rows(a_run(launches=None, mode="gradle"), {k: v for k, v in ROUND.items() if k != "stages"},
                                   now=T0 + 183))
    check("a round whose collect names no stages still says where it is in its head",
          older.one("p", "lx-now").text.startswith("Running"), older.one("div", "lx-h").raw())


def test_every_stage_has_its_pieces_in_one_order_and_its_name_for_its_width():
    """The style lines the stages up piece by piece (#1391): a mark, a name,
    then a time and what is said under it where the stage has them, in that
    order and nothing around them. A name carries itself in `data-n`, the
    width the style lays it out at whatever its state."""
    for fields in ({"phase": "build", "stage_at": T0 + 120}, {"phase": "phone", "stage_at": T0 + 160, "written": 2},
                   {"phase": "collect", "stage_at": T0 + 180, "written": 5,
                    "spent": {"build": 120.0, "phone": 30.0, "launches": 25.0}}):
        ladder = page_of(a_round(**fields)).one("ol", "ladder")
        for k, li in enumerate(ladder.all("li")):
            pieces = [kid.attrs.get("class", "").split()[0] for kid in li.kids if not isinstance(kid, str)]
            check("its mark and its name first, then its time, then what is said under it",
                  pieces[:2] == ["ld-i", "ld-n"] and pieces[2:] in ([], ["ld-t"], ["ld-s"], ["ld-t", "ld-s"]), (fields, pieces))
            check("nothing but the pieces", all(not kid.strip() for kid in li.kids if isinstance(kid, str)), li.raw())
            name = li.one("span", "ld-n")
            check("the name carries itself for its width", name.attrs["data-n"] == name.all("span")[0].text, name.raw())
            check("its place in the line, for the stages to draw in turn", li.attrs["style"] == f"--k:{k}", li.attrs)
    launching = page_of(a_round(phase="phone", stage_at=T0 + 170, written=2)).one("li", aria_current="step")
    check("a time and then what is said under it, each a piece of its own",
          launching.one("time").attrs["class"] == "ld-t" and launching.one("span", "ld-s").text
          == "2 of 5 written on the phone", launching.raw())


def test_a_run_with_no_launches_to_count_is_the_list_it_was():
    run = a_run()
    run["what"].update(do="elsewhere", launches=None)
    run["steps"] = [{"id": "analyze", "status": "running", "started": T0}]
    page = page_of(check_mod.rows(run, None, now=T0 + 5))
    check("the bar and the list, and no cells", page.all("div", "run-bar") and not page.all("ol", "lx-cells")
          and page.one("ol", "run").one("b").text == "Reading the recordings")


@pytest.mark.parametrize("stopped", [False, True])
def test_collect_notes_what_each_launch_waited_for_the_phone_in_the_run_log(tmp_path, adb, monkeypatch, stopped):
    """The run log keeps what each kept launch of a set waited, 0 where it needed not to, whether the set ended
    well or was stopped: the start page counts the next set's waits from it (`check.cool_s`)."""
    from echolot import main as main_mod
    from echolot import recorder
    took = [{"s": {"stop": 1.0}}, {"s": {"stop": 1.0, "cool": 41.0},
                                   "cooled": {"s": 41.0, "c": 33.8, "target_c": 34.0, "end": "target"}}]

    def collect(*args, progress=None, **kw):
        progress(stages=["stop", "cool", "trace", "open", "record", "save"], took=took)
        if stopped:
            raise KeyboardInterrupt
        return []

    monkeypatch.setattr(runner, "collect", collect)
    noted: dict = {}
    monkeypatch.setattr(recorder, "note", lambda **facts: noted.update(facts))
    from tests.test_ui import LAUNCH
    (tmp_path / "echolot.yml").write_text(LAUNCH + "runner:\n  cooldown: true\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    code = main_mod.main(["collect", "-c", str(tmp_path / "echolot.yml"), "-n", "3"])
    check("ended as it did", code == (check_mod.STOPPED_EXIT if stopped else 0), code)
    check("a wait a kept launch", noted.get("cooled_s") == [0.0, 41.0], noted)
