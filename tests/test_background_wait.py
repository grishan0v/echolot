"""A phone whose `perfetto` has no `--background-wait` (#1403).

`--background-wait` came in Android 12. Android 11's `perfetto` refuses it
before it records anything, and `collect` passed it to every round without
composable names, so on such a phone no launch or command round recorded at
all. The refusal is the answer now: the recording starts again detached, the
scenario `TRACK_EVENT_START_S` after it, and the round says so once and keeps
how each recording started beside its trace.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import recording, runner  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import PACKAGE, FakeAdb  # noqa: E402

# What `perfetto` of an Android 11 phone printed for `--background-wait`, on
# a Redmi 10C, as `runner._run` passes on a call that failed.
REFUSED = ("perfetto: unrecognized option `--background-wait'\n"
           "[202.975] perfetto_cmd.cc:187\n"
           "Usage: perfetto\n"
           "  --background     -d      : Exits immediately and continues tracing in\n"
           "                             background\n")


class Android11(FakeAdb):
    """A phone whose `perfetto` knows `--background` and not `--background-wait`."""

    def __call__(self, args, stdin=None, timeout=120) -> str:
        if "--background-wait" in args:
            self.calls.append(list(args))
            self.stdin.append(stdin)
            raise runner.RunnerError(f"{' '.join(args)}\n{REFUSED}",
                                     gist=f"{' '.join(args)[:120]}: Usage: perfetto")
        return super().__call__(args, stdin, timeout)


def starts(adb: FakeAdb) -> list[str]:
    return [c[-1] for c in adb.calls if "perfetto" in c and "-c" in c]


def kept(out: Path) -> list[dict]:
    return [recording.kept(t, "recording_start")
            for t in sorted(out.glob("*.perfetto-trace"))]


@pytest.fixture
def slept(monkeypatch) -> list[float]:
    import time
    pauses: list[float] = []
    monkeypatch.setattr(time, "sleep", pauses.append)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    return pauses


@pytest.mark.parametrize("mode", ["launch", "command"])
def test_android_11_records_detached_and_says_so_once(tmp_path, monkeypatch, slept,
                                                      mode) -> None:
    adb = Android11()
    monkeypatch.setattr(runner, "_run", adb)
    section = {"mode": mode, **({"command": "true"} if mode == "command" else {})}
    said: list[str] = []
    out = tmp_path / "traces"
    results = runner.collect(PACKAGE, out, 3, section=section, name="startup", log=said.append)
    check("three repeats recorded", len(results) == 3, results)
    check("refused once, then started detached, without asking again",
          starts(adb) == ["--background-wait"] + ["--background"] * 3, starts(adb))
    check("the scenario two seconds into each recording",
          [s for s in slept if s == runner.TRACK_EVENT_START_S] == [2] * 3, slept)
    check("said once, before the first repeat's line",
          said.count(runner.NO_BACKGROUND_WAIT_LINE) == 1
          and said.index(runner.NO_BACKGROUND_WAIT_LINE)
          < next(i for i, s in enumerate(said) if "[1/3]" in s), said)
    check("each trace keeps how its recording started",
          kept(out) == [{"waited": False, "scenario_after_s": 2}] * 3, kept(out))


def test_a_phone_with_background_wait_waits_as_before(tmp_path, monkeypatch, slept) -> None:
    adb = FakeAdb()
    monkeypatch.setattr(runner, "_run", adb)
    said: list[str] = []
    out = tmp_path / "traces"
    runner.collect(PACKAGE, out, 2, section={}, name="startup", log=said.append)
    check("--background-wait every time", starts(adb) == ["--background-wait"] * 2, starts(adb))
    check("no pause, nothing said",
          runner.TRACK_EVENT_START_S not in slept
          and runner.NO_BACKGROUND_WAIT_LINE not in said, (slept, said))
    check("each trace keeps that it waited", kept(out) == [{"waited": True}] * 2, kept(out))
    sidecar = json.loads(recording.sidecar(sorted(out.glob("*.perfetto-trace"))[0]).read_text())
    check("in the sidecar beside it", sidecar["recording_start"] == {"waited": True}, sidecar)


def test_another_perfetto_failure_still_stops_the_round(tmp_path, monkeypatch, slept) -> None:
    adb = FakeAdb(fail="perfetto")
    monkeypatch.setattr(runner, "_run", adb)
    with pytest.raises(runner.RunnerError, match="perfetto refused"):
        runner.collect(PACKAGE, tmp_path / "traces", 2, section={}, name="startup",
                       log=lambda m: None)
    check("tried once, not another way", starts(adb) == ["--background-wait"], starts(adb))
