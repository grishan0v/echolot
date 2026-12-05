#!/usr/bin/env python3
"""`runner.compose_names`: a Compose app's Perfetto SDK switched on for a set
over adb, and off after it (echolot/composenames.py, #363).

The app answers from a script with what an SM-A515F printed for a Compose
app built with `runtime-tracing` and `tracing-perfetto` 1.0.1: the enable
broadcast without a library says `result=11` and the version it needs, the
same with the pushed library says `result=1`, and `am broadcast` prints both
on a `Broadcast completed` line.

An app on `runtime-tracing` 1.13 has no `TracingReceiver`: the same
broadcast answers `result=0`, and its Tracing 2.0 receiver answers `START`
with 1 and a flush with 2 and the directory it copied the app's traces to,
as Tasks.org built on Compose 1.13.1 did on that device (#1385).
"""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import compare, composenames, render, report, runner  # noqa: E402
from echolot.runner import RunnerError  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_fake_adb import PACKAGE, SERIAL, FakeAdb  # noqa: E402
from tests.test_moves import known as known_reports  # noqa: E402
from tests.test_stabilize import shell  # noqa: E402

ENABLE = "am broadcast -a androidx.tracing.perfetto.action.ENABLE_TRACING_COLD_START"
ENABLE_NOW = "am broadcast -a androidx.tracing.perfetto.action.ENABLE_TRACING -n"
DISABLE = "am broadcast -a androidx.tracing.perfetto.action.DISABLE_TRACING_COLD_START"
COMPLETED = 'Broadcast completed: result={code}, data="{{"exitCode":{code},"requiredVersion":"1.0.1"{extra}}}"'
MISSING = ',"message":"java.lang.UnsatisfiedLinkError: dlopen failed: library \\"libtracing_perfetto.so\\" not found"'
MEDIA = f"/sdcard/Android/media/{PACKAGE}"
START = "am broadcast -a androidx.tracing.profiler.action.START"
STOP = "am broadcast -a androidx.tracing.profiler.action.STOP"
FLUSH = "am broadcast -a androidx.tracing.profiler.action.FLUSH_TRACES_GET_PATH"
COPIES = f"/storage/emulated/0/Android/media/{PACKAGE}/perfetto_traces"
RECOMPOSE_START = "am broadcast -a androidx.compose.tracing.action.START_RECOMPOSE_TRACING"
RECOMPOSE_STOP = "am broadcast -a androidx.compose.tracing.action.STOP_RECOMPOSE_TRACING"
DEBUGGABLE = f"run-as {PACKAGE} true 2>&1 || true"
SIZES = f"run-as {PACKAGE} ls -l no_backup/perfetto_traces 2>&1 || true"
# What the app's flush copied: the start's switch-on process, a warm-up's, and
# the repeat's, which is the newest.
FILES = ["perfetto-2026-12-03-12-39-58-0.perfetto-trace",
         "perfetto-2026-12-03-12-40-39-0.perfetto-trace",
         "perfetto-2026-12-03-12-40-39-1.perfetto-trace"]


def _aar(abis=("arm64-v8a",)) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for abi in abis:
            z.writestr(f"jni/{abi}/libtracing_perfetto.so", f"ELF for {abi}")
    return buf.getvalue()


@pytest.fixture
def caches(tmp_path, monkeypatch):
    """Gradle's cache with the 1.0.1 AAR in it, and an empty echolot cache."""
    gradle = tmp_path / "gradle"
    aar = (gradle / "caches/modules-2/files-2.1/androidx.tracing/tracing-perfetto-binary"
           / "1.0.1/58c6ede6/tracing-perfetto-binary-1.0.1.aar")
    aar.parent.mkdir(parents=True)
    aar.write_bytes(_aar())
    monkeypatch.setenv("GRADLE_USER_HOME", str(gradle))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    return tmp_path


class App:
    """The device and the app's tracing receiver, answering as on the A51."""

    def __init__(self, first: int = 11, second: int = 1, unanswered: bool = False,
                 installed: bool = True, running: bool = False, wire: int | None = None,
                 flush: int = 2, stop: int = 1, files: list[str] | None = None,
                 recompose: int = 1, recompose_stop: int = 1, debuggable: bool = True,
                 sizes: list[int] | None = None) -> None:
        self.first, self.second = first, second
        self.unanswered = unanswered
        self.installed = installed
        self.running = running
        # Tracing 2.0's receiver: what it answers START with, None for an app
        # without it; the flush and STOP; and the files a flush copies.
        self.wire, self.flush, self.stop = wire, flush, stop
        self.files = FILES if files is None else files
        # Recomposition tracing's receiver, whether `run-as` reads the app's
        # data, and the sizes of the app's newest file as it is looked at,
        # the last one kept.
        self.recompose, self.recompose_stop = recompose, recompose_stop
        self.debuggable = debuggable
        self.sizes = list(sizes or [4_000_000])
        self.asked: list[str] = []

    def __call__(self, args, stdin=None, timeout=120) -> str:
        text = shell(args)
        self.asked.append(text)
        if text.startswith("pidof"):
            return "4100\n" if self.running else ""
        if text.startswith(START):
            return f"Broadcast completed: result={self.wire or 0}\n"
        if text.startswith(RECOMPOSE_START):
            return f"Broadcast completed: result={self.recompose}\n"
        if text.startswith(RECOMPOSE_STOP):
            return f"Broadcast completed: result={self.recompose_stop}\n"
        if text == DEBUGGABLE:
            return "" if self.debuggable else f"run-as: package not debuggable: {PACKAGE}\n"
        if text == SIZES:
            size = self.sizes.pop(0) if len(self.sizes) > 1 else self.sizes[0]
            return (f"total 9\n-rw------- 1 u0_a1 u0_a1 120 2026-12-03 12:39 {FILES[0]}\n"
                    f"-rw------- 1 u0_a1 u0_a1 {size} 2026-12-03 12:40 {FILES[2]}\n")
        if text.startswith(STOP):
            return f"Broadcast completed: result={self.stop}\n"
        if text.startswith(FLUSH):
            return f'Broadcast completed: result={self.flush}, data="{COPIES}"\n'
        if text == f"ls -1 {COPIES}":
            return "".join(f"{f}\n" for f in self.files)
        if " pull " in text and COPIES in text:
            Path(args[-1]).write_bytes(f"<{args[-2].rsplit('/', 1)[-1]}>".encode())
            return "1 file pulled"
        if text.startswith((ENABLE, ENABLE_NOW)):
            code = self.second if "--es path" in text else self.first
            if code == 0:
                return "Broadcast completed: result=0\n"
            return COMPLETED.format(code=code, extra=MISSING if code == 11 else "") + "\n"
        if text.startswith(DISABLE):
            if self.unanswered:
                return "Broadcast completed: result=0\n"
            return COMPLETED.format(code=1, extra="") + "\n"
        if text == "getprop ro.product.cpu.abi":
            return "arm64-v8a\n"
        if text.startswith(f"pm path {PACKAGE}"):
            return f"package:/data/app/~~kQ1==/{PACKAGE}-x9A==/base.apk\n" if self.installed else ""
        return ""


def names(app: App, log=None, stays: bool = False, noted=None,
          recompose: bool = False) -> composenames.Names:
    return composenames.Names(PACKAGE, SERIAL, run=app, stays=stays, noted=noted,
                              recompose=recompose,
                              log=log.append if log is not None else (lambda m: None))


# --- what the section may say, and what the app answers -------------------

def test_compose_names_is_off_unless_set_and_refused_when_it_cannot_be_meant() -> None:
    check("absent or false", not composenames.wanted({})
          and not composenames.wanted({"compose_names": False}))
    check("true", composenames.wanted({"compose_names": True}))
    with pytest.raises(RunnerError, match="is not true or false"):
        composenames.wanted({"compose_names": "yes"})


def test_the_receivers_answer_as_am_prints_it() -> None:
    check("success, with the version", composenames.answer(
        "Broadcasting: Intent { … }\n" + COMPLETED.format(code=1, extra=""))
        == (1, {"exitCode": 1, "requiredVersion": "1.0.1"}))
    code, data = composenames.answer(COMPLETED.format(code=11, extra=MISSING))
    check("no library: the version it needs, the message's quotes kept",
          code == 11 and data["requiredVersion"] == "1.0.1"
          and 'library "libtracing_perfetto.so" not found' in data["message"], data)
    check("nothing answered", composenames.answer("Broadcast completed: result=0") == (0, {}))
    check("extras after the data", composenames.answer(
        COMPLETED.format(code=2, extra="") + ", extras: Bundle[mParcelledData.dataSize=48]")[0] == 2)
    with pytest.raises(RunnerError, match="gave no answer"):
        composenames.answer("Error: Activity not started")


# --- the library ------------------------------------------------------------

def test_the_library_comes_from_gradles_cache_for_the_devices_abi(caches) -> None:
    lib = composenames.library("1.0.1", "arm64-v8a", log=lambda m: None)
    check("extracted from the AAR Gradle cached", lib.read_bytes() == b"ELF for arm64-v8a", lib)
    with pytest.raises(RunnerError, match="has no library for x86"):
        composenames.library("1.0.1", "x86", log=lambda m: None)


def test_the_library_is_fetched_from_maven_and_checked(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("GRADLE_USER_HOME", str(tmp_path / "no-gradle"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    body = _aar()
    import hashlib
    served = {composenames.MAVEN.format(v="1.2.0"): body,
              composenames.MAVEN.format(v="1.2.0") + ".sha1":
                  hashlib.sha1(body).hexdigest().encode()}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(composenames.urllib.request, "urlopen",
                        lambda url, timeout=60: Response(served[url]))
    said: list[str] = []
    lib = composenames.library("1.2.0", "arm64-v8a", log=said.append)
    check("fetched, said so, and cached as an AAR beside echolot's own",
          lib.read_bytes() == b"ELF for arm64-v8a"
          and (tmp_path / "cache/echolot/tracing-perfetto-binary-1.2.0.aar").exists()
          and any("fetching tracing-perfetto-binary 1.2.0" in line for line in said), said)

    served[composenames.MAVEN.format(v="1.3.0")] = body
    served[composenames.MAVEN.format(v="1.3.0") + ".sha1"] = b"0" * 40
    with pytest.raises(RunnerError, match="arrived with SHA-1"):
        composenames.library("1.3.0", "arm64-v8a", log=lambda m: None)

    def offline(url, timeout=60):
        raise composenames.urllib.error.URLError("no network")

    monkeypatch.setattr(composenames.urllib.request, "urlopen", offline)
    with pytest.raises(RunnerError, match="could not be fetched .* put the AAR at"):
        composenames.library("1.4.0", "arm64-v8a", log=lambda m: None)


# --- around a set -------------------------------------------------------------

def test_an_app_without_its_library_gets_its_version_pushed_and_put_back(caches) -> None:
    app, said = App(), []
    with names(app, said):
        during = list(app.asked)
    check("asked the version, then the ABI, pushed, switched on, stopped the app",
          during[0].startswith(ENABLE) and "--es path" not in during[0]
          and during[1] == "getprop ro.product.cpu.abi"
          and during[2] == f"mkdir -p {MEDIA}"
          and " push " in during[3] and during[3].endswith(f"{MEDIA}/libtracing_perfetto.so")
          and during[4].startswith(ENABLE)
          and f"--es path {MEDIA}/libtracing_perfetto.so --es persistent true" in during[4]
          and during[5] == f"am force-stop {PACKAGE}", during)
    check("off after the set, and the library gone",
          app.asked[-2].startswith(DISABLE)
          and app.asked[-1] == f"rm -f {MEDIA}/libtracing_perfetto.so", app.asked[-3:])
    check("each step said", any("tracing-perfetto 1.0.1, its library for arm64-v8a pushed"
                                in line for line in said)
          and "  put back: composable names" in said, said)


def test_an_unanswered_switch_off_removes_the_config_itself(caches) -> None:
    """A locked phone's sleeping app answered the disable with `result=0` and
    kept its config, and would have loaded the SDK at every start after."""
    app = App(unanswered=True)
    with names(app):
        pass
    check("the config and the library both removed",
          f"rm -f {MEDIA}/libtracing_perfetto_startup.properties" in app.asked
          and app.asked[-1] == f"rm -f {MEDIA}/libtracing_perfetto.so", app.asked[-4:])


def test_already_on_is_left_on(caches) -> None:
    app = App(first=2)
    with names(app):
        pass
    check("nothing pushed, nothing switched off",
          not any(" push " in q or q.startswith(DISABLE) for q in app.asked), app.asked)


def test_an_app_that_carries_the_library_needs_none_pushed(caches) -> None:
    app = App(first=1)
    with names(app):
        pass
    check("switched on and off, nothing pushed",
          not any(" push " in q for q in app.asked)
          and app.asked[-1].startswith(DISABLE), app.asked)


@pytest.mark.parametrize("first, second, said", [
    (0, 1, "carries neither `tracing-perfetto`'s `TracingReceiver`, which `runtime-tracing` "
           "before 1.13 writes through, nor Tracing 2.0's `ConnectedProfilerTracingReceiver`"),
    (11, 13, "refused the library's checksum"),
    (11, 12, "another version than the app's `tracing-perfetto`"),
])
def test_a_refusal_is_a_sentence_and_leaves_nothing_behind(caches, first, second, said) -> None:
    app = App(first=first, second=second)
    with pytest.raises(RunnerError, match=said.replace("`", ".").replace("(", ".").replace(")", ".")):
        with names(app):
            pass
    pushed = any(" push " in q for q in app.asked)
    check("a pushed library is removed again",
          not pushed or app.asked[-1] == f"rm -f {MEDIA}/libtracing_perfetto.so", app.asked)


def test_an_app_that_is_not_there_is_said_so_and_not_called_one_without_tracing(caches) -> None:
    """Nothing answers the broadcast for an app that is not installed either,
    and "it does not carry runtime-tracing" was said of one (#385)."""
    app = App(first=0, installed=False)
    with pytest.raises(RunnerError) as e:
        with names(app):
            pass
    said = str(e.value)
    check("not installed, on that device",
          f"{PACKAGE} is not installed on {SERIAL}" in said
          and "runtime-tracing" not in said, said)
    check("asked the device only after nothing answered",
          app.asked.index(f"pm path {PACKAGE} || true") > 0, app.asked)


# --- runtime-tracing 1.13 and later: Tracing 2.0 (#1385) ------------------------

def test_an_app_on_tracing_2_is_switched_on_with_its_own_receiver(caches) -> None:
    """Nothing answers the Perfetto SDK's broadcast for an app on Compose 1.13,
    and the round stopped saying it did not carry runtime-tracing."""
    app, said = App(first=0, wire=1), []
    with names(app, said) as n:
        during = list(app.asked)
        check("Tracing 2.0, said", n.wire, said)
    check("the SDK's broadcast first, the app's install, then Tracing 2.0's START",
          during[0].startswith(ENABLE) and during[1] == f"pm path {PACKAGE} || true"
          and during[2] == f"{START} -n {PACKAGE}/{composenames.PROFILER}", during)
    check("nothing pushed: Tracing 2.0 loads no library",
          not any(" push " in q or "getprop" in q for q in app.asked), app.asked)
    check("the app stopped, its next start a cold one with tracing on",
          during[-1] == f"am force-stop {PACKAGE}", during)
    check("after the set: START clears the app's files, STOP switches off",
          app.asked[-2].startswith(START) and app.asked[-1].startswith(STOP), app.asked[-3:])
    check("each step said",
          any("composable names: Tracing 2.0, which runtime-tracing 1.13 and later writes "
              "through, on for every cold start of the set" in line for line in said)
          and any("put back: composable names, Tracing 2.0 switched off" in line
                  for line in said), said)


def test_each_repeat_gets_its_process_trace_appended(caches, tmp_path) -> None:
    """A Perfetto trace is a run of packets, so the app's own appended to the
    system's is one trace, with the names where `analyze` reads them. Of the
    files the flush copies, the newest is the process the repeat started."""
    app, noted, said = App(first=0, wire=1, running=True), [], []
    trace = tmp_path / "startup_iter000.perfetto-trace"
    trace.write_bytes(b"<system>")
    with names(app, said, noted=lambda serial, path: noted.append(path)) as n:
        added = n.take(trace)
    check("the newest file, appended after the system's",
          trace.read_bytes() == f"<system><{FILES[2]}>".encode()
          and added == len(f"<{FILES[2]}>"), trace.read_bytes())
    check("flushed while the app was up, then listed and pulled",
          app.asked.index(f"pidof {PACKAGE} || true") < app.asked.index(
              f"{FLUSH} -n {PACKAGE}/{composenames.PROFILER}"), app.asked)
    check("no part left beside the trace",
          not any(p.name.endswith(".app") for p in tmp_path.iterdir()), list(tmp_path.iterdir()))
    check("every copy on the phone told to the round's leftovers before the pull",
          noted == [f"{COPIES}/{f}" for f in FILES], noted)
    check("and removed after the set", app.asked[-1] == f"rm -rf {COPIES}", app.asked[-3:])


def test_a_repeat_whose_app_is_gone_gets_no_names_and_says_so(caches, tmp_path) -> None:
    """A flush asked of an app that is not up starts a process with nothing
    in it, and that process's empty file would be the newest."""
    app, said = App(first=0, wire=1, running=False), []
    trace = tmp_path / "t.perfetto-trace"
    trace.write_bytes(b"<system>")
    with names(app, said) as n:
        added = n.take(trace)
    check("nothing flushed, nothing added", added == 0 and trace.read_bytes() == b"<system>"
          and not any(q.startswith(FLUSH) for q in app.asked), app.asked)
    check("said", any("the app was not running when the repeat ended" in line
                      for line in said), said)
    check("nothing copied, nothing to remove", not any("rm -rf" in q for q in app.asked),
          app.asked)


def test_a_flush_from_a_driver_started_late_is_taken_and_said(caches, tmp_path) -> None:
    app, said = App(first=0, wire=1, running=True, flush=-2), []
    trace = tmp_path / "t.perfetto-trace"
    trace.write_bytes(b"<system>")
    with names(app, said) as n:
        added = n.take(trace)
    check("taken", added > 0, trace.read_bytes())
    check("said that the launch has none", any(
        "does not start Tracing 2.0 at its launch, and the launch has no names" in line
        for line in said), said)


@pytest.mark.parametrize("flush, files, said", [
    (-1, FILES, "the app's flush answered -1"),
    (2, [], "the app's flush copied no trace"),
])
def test_a_flush_that_brings_nothing_leaves_the_trace_as_it_was(caches, tmp_path, flush,
                                                                files, said) -> None:
    app, log = App(first=0, wire=1, running=True, flush=flush, files=files), []
    trace = tmp_path / "t.perfetto-trace"
    trace.write_bytes(b"<system>")
    with names(app, log) as n:
        check("nothing added", n.take(trace) == 0 and trace.read_bytes() == b"<system>")
    check("said", any(said in line for line in log), log)


def test_an_unanswered_stop_puts_the_switch_back_as_the_manifest_has_it(caches) -> None:
    """A locked phone's sleeping app answers nothing, and the switch, a
    component's enabled state, would trace every start after the round."""
    app = App(first=0, wire=1, stop=0)
    with names(app):
        pass
    check("the component back to its default, disabled", app.asked[-1]
          == f"pm default-state {PACKAGE}/{composenames.ENABLED}", app.asked[-3:])


def test_an_app_on_the_perfetto_sdk_has_nothing_appended(caches, tmp_path) -> None:
    app = App(first=1)
    trace = tmp_path / "t.perfetto-trace"
    trace.write_bytes(b"<system>")
    with names(app) as n:
        check("nothing taken", n.take(trace) == 0 and not n.wire)
    check("Tracing 2.0 never asked", not any("androidx.tracing.profiler" in q
                                             for q in app.asked), app.asked)


def test_a_running_app_on_tracing_2_is_switched_on_where_it_runs(caches) -> None:
    app, said = App(first=0, wire=1, running=True), []
    with names(app, said, stays=True):
        pass
    check("never stopped", not any("force-stop" in q for q in app.asked), app.asked)
    check("said", any("Tracing 2.0, which runtime-tracing 1.13 and later writes through, "
                      "on in the running app" in line for line in said), said)


def test_the_newest_file_is_told_by_the_time_and_number_in_its_name() -> None:
    check("the later second", composenames._newest(FILES[:2]) == FILES[1])
    check("of two in one second, the higher number",
          composenames._newest(["perfetto-2026-12-03-12-40-39-9.perfetto-trace",
                                "perfetto-2026-12-03-12-40-39-10.perfetto-trace"])
          == "perfetto-2026-12-03-12-40-39-10.perfetto-trace")
    check("a file of another shape is no trace of the app's",
          composenames._newest(["notes.txt"]) is None)


def test_the_flush_answer_is_a_code_and_a_path() -> None:
    check("code and path", composenames.flushed(
        f'Broadcast completed: result=2, data="{COPIES}"') == (2, COPIES))
    check("a failure has no path", composenames.flushed("Broadcast completed: result=-1")
          == (-1, None))
    with pytest.raises(RunnerError):
        composenames.flushed("Error: Activity not started")


def test_the_flushed_copies_are_leftovers_the_round_knows() -> None:
    from echolot import leftovers
    check("the path the app answers with", leftovers._PHONE.match(f"{COPIES}/{FILES[0]}"))
    check("and under /sdcard", leftovers._PHONE.match(
        f"{MEDIA}/perfetto_traces/{FILES[0]}"))
    check("nothing else in that folder", not leftovers._PHONE.match(f"{COPIES}/notes.txt"))


# --- recomposition tracing (#1386) --------------------------------------------

@pytest.fixture
def clock(monkeypatch):
    """`time.sleep` that moves a clock `time.monotonic` reads, and nothing else."""
    import time
    now = [0.0]
    monkeypatch.setattr(time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    return now


def test_recomposition_tracing_is_its_receivers_and_off_after_the_set(caches) -> None:
    app, said = App(first=0, wire=1), []
    with names(app, said, recompose=True):
        during = list(app.asked)
    check("Tracing 2.0 on, the build's data readable, recomposition on, then the stop",
          during.index(f"{START} -n {PACKAGE}/{composenames.PROFILER}")
          < during.index(DEBUGGABLE)
          < during.index(f"{RECOMPOSE_START} -n {PACKAGE}/{composenames.RECOMPOSER}")
          < during.index(f"am force-stop {PACKAGE}"), during)
    after = app.asked[len(during):]
    check("off before Tracing 2.0 is", after[0].startswith(RECOMPOSE_STOP)
          and after[1].startswith(START) and after[2].startswith(STOP), after)
    check("said: for causes, not for timing", any(
        "recomposition tracing: on, for finding causes and not for timing" in line
        for line in said) and "  put back: recomposition tracing" in said, said)


def test_recomposition_tracing_asks_for_the_names_too() -> None:
    check("asked alone, it switches the names on",
          composenames.wanted({"recomposition_tracing": True})
          and composenames.recompose_wanted({"recomposition_tracing": True})
          and not composenames.recompose_wanted({"compose_names": True}))
    with pytest.raises(RunnerError, match="runner.recomposition_tracing: 'yes'"):
        composenames.recompose_wanted({"recomposition_tracing": "yes"})


def test_an_app_on_the_perfetto_sdk_is_refused_recomposition_tracing(caches) -> None:
    """It comes only with runtime-tracing 1.13 and later, through Tracing 2.0."""
    app = App(first=1)
    with pytest.raises(RunnerError, match="comes only with `runtime-tracing` 1.13 and later"):
        with names(app, recompose=True):
            pass
    check("the SDK it did switch on is switched off again",
          app.asked[-1].startswith(DISABLE), app.asked[-2:])


def test_a_build_that_is_not_debuggable_is_refused_it(caches) -> None:
    """Nothing can tell when the app has written its backlog out, and a flush
    asked for at once runs past the broadcast's minute into an ANR."""
    app = App(first=0, wire=1, debuggable=False)
    with pytest.raises(RunnerError, match="is not a debuggable build"):
        with names(app, recompose=True):
            pass
    check("never switched on, Tracing 2.0 switched off",
          not any(q.startswith(RECOMPOSE_START) for q in app.asked)
          and app.asked[-1].startswith(STOP), app.asked[-3:])


def test_each_repeat_waits_out_the_backlog_before_its_flush(caches, tmp_path, clock) -> None:
    """The writer runs on for minutes after the scenario, and a flush asked
    for while it runs waits on it past the broadcast's minute (#1235)."""
    grows = [5_000_000, 20_000_000, 41_000_000] + [44_700_000] * 7
    app, said = App(first=0, wire=1, running=True, sizes=grows), []
    trace = tmp_path / "t.perfetto-trace"
    trace.write_bytes(b"<system>")
    with names(app, said, recompose=True) as n:
        mark = len(app.asked)
        added = n.take(trace)
        asked = app.asked[mark:]
    stop, flush = asked.index(f"{RECOMPOSE_STOP} -n {PACKAGE}/{composenames.RECOMPOSER}"), \
        asked.index(f"{FLUSH} -n {PACKAGE}/{composenames.PROFILER}")
    check("switched off in the process, the file watched until it stopped, then flushed",
          stop < asked.index(SIZES) < flush
          and asked[stop:flush].count(SIZES) >= 6, asked)
    check("on again for the next start", any(
        q.startswith(RECOMPOSE_START) for q in asked[flush:]), asked)
    check("taken", added > 0 and trace.read_bytes().endswith(f"<{FILES[2]}>".encode()))
    check("the wait said", any("recomposition tracing: the app wrote its trace out in"
                               in line and "44.7 MB" in line for line in said), said)
    check("at least the quiet spell waited", clock[0] >= composenames.QUIET_S, clock)


def test_a_backlog_that_never_stops_growing_fails_the_repeat(caches, tmp_path, clock) -> None:
    app = App(first=0, wire=1, running=True,
              sizes=list(range(1_000_000, 10**9, 1_000_000)))
    trace = tmp_path / "t.perfetto-trace"
    trace.write_bytes(b"<system>")
    with pytest.raises(RunnerError, match="still growing 360 s after the repeat"):
        with names(app, recompose=True) as n:
            n.take(trace)
    check("nothing appended", trace.read_bytes() == b"<system>")
    check("and switched off for good", any(q.startswith(RECOMPOSE_STOP)
                                           for q in app.asked[-4:]), app.asked[-4:])


def test_an_unanswered_stop_puts_recomposition_tracing_back_as_the_manifest_has_it(
        caches) -> None:
    app = App(first=0, wire=1, recompose_stop=0)
    with names(app, recompose=True):
        pass
    check("its component back to its default, disabled",
          f"pm default-state {PACKAGE}/{composenames.RECOMPOSE_ENABLED}" in app.asked,
          app.asked[-5:])


def test_recomposition_tracing_on_already_is_left_on(caches) -> None:
    """The app answers 2: on before this set, so this set did not switch it
    on and does not switch it off after."""
    app, said = App(first=0, wire=1, recompose=2), []
    with names(app, said, recompose=True):
        pass
    check("said, and left as it is",
          "  recomposition tracing: on already in the running app, and left as it is" in said, said)
    check("no stop after the set", not any(q.startswith(RECOMPOSE_STOP) for q in app.asked), app.asked)


class Gone(App):
    """The device dropped off adb while the set ran: the stop has no answer."""

    def __call__(self, args, stdin=None, timeout=120) -> str:
        if shell(args).startswith(RECOMPOSE_STOP):
            raise RunnerError("adb: device 'EXAMPLE0001' not found")
        return super().__call__(args, stdin, timeout)


def test_a_stop_that_cannot_reach_the_device_is_said_and_the_rest_put_back(caches) -> None:
    app, said = Gone(first=0, wire=1), []
    with names(app, said, recompose=True):
        pass
    check("said as a line, not raised",
          "  [!] could not put back recomposition tracing: adb: device 'EXAMPLE0001' not found" in said, said)
    check("and Tracing 2.0 is still stopped after it", any(q.startswith(STOP) for q in app.asked), app.asked)


@pytest.mark.parametrize("code, said", [(3, "failed"), (0, "did not answer")])
def test_a_refused_start_is_a_sentence(caches, code, said) -> None:
    app = App(first=0, wire=1, recompose=code)
    with pytest.raises(RunnerError, match=f"did not switch it on .result {code}.*{said}"):
        with names(app, recompose=True):
            pass


def test_the_report_counts_it_and_compare_says_both_had_it() -> None:
    merged = report._merge_recomposition([
        {"groups": 1469, "writes": 384, "invalidations": 1073},
        {"groups": 1400, "writes": 380, "invalidations": 1000}, None])
    check("medians of the runs it ran in, and how many",
          merged == {"groups": 1434, "writes": 382, "invalidations": 1036, "runs": "2/3"},
          merged)
    check("none ran, nothing", report._merge_recomposition([None, None]) is None)
    line = render._recomposition_lines(merged)[0]
    check("a warning, the repeats it ran in, and what it is for",
          line.startswith("> ⚠️ Recorded with recomposition tracing, in 2 of 3 repeats")
          and "not measurements" in line, line)
    check("a report from before the key is unknown",
          compare.recomposing({"environment": {}}) is None
          and compare.recomposing({"environment": {"recomposition_tracing": None}}) is False)
    before, after = known_reports()
    for side in (before, after):
        side.setdefault("environment", {})["recomposition_tracing"] = merged
    text = compare.to_markdown(compare.build(before, after, before_path="b.json", after_path="a.json"))
    check("two rounds with it: the comparison says so above its table",
          f"> ⚠️ {compare.RECOMPOSING_SAID}" in text, text[:1500])
    after["environment"]["recomposition_tracing"] = None
    text = compare.to_markdown(compare.build(before, after, before_path="b.json", after_path="a.json"))
    check("one with it alone does not say it", compare.RECOMPOSING_SAID not in text, text[:1500])


def test_collect_switches_recomposition_tracing_on_with_the_names(tmp_path, monkeypatch,
                                                                    caches, clock) -> None:
    adb = WireAdb(App(first=0, wire=1))
    monkeypatch.setattr(runner, "_run", adb)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    said: list[str] = []
    runner.collect(PACKAGE, tmp_path / "traces", 1, section={"recomposition_tracing": True},
                   name="startup", log=said.append)
    asked = [shell(c) for c in adb.calls]
    check("on, waited out, flushed, and off after the set",
          any(q.startswith(RECOMPOSE_START) for q in asked)
          and any(q == SIZES for q in asked)
          and asked.index(next(q for q in asked if q.startswith(FLUSH)))
          > asked.index(SIZES), asked)
    check("off before Tracing 2.0, and both put back", any(
        q.startswith(RECOMPOSE_STOP) for q in asked[-5:]), asked[-5:])


# --- a set that stops nothing between repeats ------------------------------------

def test_a_running_app_is_switched_on_where_it_runs_and_not_stopped(caches) -> None:
    """`reset_policy: none` leaves the app on the screen its scenario works
    on; stopped for its names, it opened on another, and the scroll ran
    there with nothing said."""
    app, said = App(running=True), []
    with names(app, said, stays=True):
        during = list(app.asked)
    check("asked whether it runs before anything could start it",
          during[0] == f"pidof {PACKAGE} || true", during)
    check("switched on now, with the pushed library, and nothing written for a start",
          during[1].startswith(ENABLE_NOW) and "persistent" not in during[1]
          and during[-1].startswith(ENABLE_NOW)
          and f"--es path {MEDIA}/libtracing_perfetto.so" in during[-1]
          and "persistent" not in during[-1], during)
    check("never stopped", not any("force-stop" in q for q in app.asked), app.asked)
    check("nothing to switch off for a start; the library removed",
          not any(q.startswith(DISABLE) for q in app.asked)
          and app.asked[-1] == f"rm -f {MEDIA}/libtracing_perfetto.so", app.asked)
    check("said where the names are on, and what stays on after",
          any("the Perfetto SDK on in the running app, which stays on the screen it is on"
              in line for line in said)
          and any("keeps its Perfetto SDK until it ends" in line for line in said), said)


def test_an_app_that_was_not_running_is_switched_on_for_its_start_and_left_stopped(
        caches) -> None:
    app, said = App(running=False), []
    with names(app, said, stays=True):
        during = list(app.asked)
    check("the cold-start switch, and the app stopped again, as it was found",
          during[0] == f"pidof {PACKAGE} || true"
          and during[1].startswith(ENABLE) and during[-1] == f"am force-stop {PACKAGE}", during)
    check("switched off after the set", any(q.startswith(DISABLE) for q in app.asked), app.asked)
    check("said", any("on for the app's next start: it was not running" in line
                      for line in said), said)


def test_a_set_that_stops_the_app_asks_nothing_of_whether_it_runs(caches) -> None:
    app = App(running=True)
    with names(app):
        pass
    check("the cold-start switch, as before", not any(q.startswith("pidof") for q in app.asked)
          and any(q == f"am force-stop {PACKAGE}" for q in app.asked), app.asked)


# --- in collect ----------------------------------------------------------------

class NamingAdb(FakeAdb):
    def __init__(self, app: App, **kw) -> None:
        super().__init__(**kw)
        self.app = app

    def __call__(self, args, stdin=None, timeout=120) -> str:
        text = shell(args)
        if text.startswith(("am broadcast", "getprop", "mkdir", "rm -f /sdcard", "pidof")) \
                or " push " in text:
            self.calls.append(list(args))
            self.stdin.append(stdin)
            return self.app(args, stdin, timeout)
        return super().__call__(args, stdin, timeout)


def test_collect_records_names_without_waiting_on_the_sdks_producers(tmp_path, monkeypatch,
                                                                      caches) -> None:
    adb = NamingAdb(App())
    monkeypatch.setattr(runner, "_run", adb)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    slept: list[float] = []
    import time
    monkeypatch.setattr(time, "sleep", slept.append)
    runner.collect(PACKAGE, tmp_path / "traces", 2, section={"compose_names": True},
                   name="startup", log=lambda m: None)
    starts = [c for c in adb.calls if "perfetto" in " ".join(c) and "-c" in c]
    check("the recording asks for Compose's track events",
          all('name: "track_event"' in (adb.stdin[adb.calls.index(c)] or "")
              and 'enabled_categories: "rendering"' in adb.stdin[adb.calls.index(c)]
              for c in starts) and len(starts) == 2, starts)
    check("and detaches at once, the launch two seconds after",
          all("--background" in c and "--background-wait" not in c for c in starts)
          and slept == [runner.TRACK_EVENT_START_S] * 2, (starts, slept))
    check("switched off after the set, the library removed",
          shell(adb.calls[-2]).startswith(DISABLE)
          and shell(adb.calls[-1]) == f"rm -f {MEDIA}/libtracing_perfetto.so",
          [shell(c) for c in adb.calls[-3:]])


def test_collect_with_reset_none_stops_the_running_app_for_nothing(tmp_path, monkeypatch,
                                                                    caches) -> None:
    adb = NamingAdb(App(running=True))
    monkeypatch.setattr(runner, "_run", adb)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    import time
    monkeypatch.setattr(time, "sleep", lambda s: None)
    said: list[str] = []
    runner.collect(PACKAGE, tmp_path / "traces", 1,
                   section={"compose_names": True, "reset_policy": "none"},
                   name="scroll", log=said.append)
    asked = [shell(c) for c in adb.calls]
    check("switched on in the running app",
          any(q.startswith(ENABLE_NOW) for q in asked)
          and not any(q.startswith(ENABLE) for q in asked), asked)
    check("and nothing in the round stopped it", not any("force-stop" in q for q in asked), asked)


class WireAdb(NamingAdb):
    """An app on Tracing 2.0, up from its recording's pull until it is stopped."""

    def __init__(self, app: App, **kw) -> None:
        super().__init__(app, **kw)
        self.up = False

    def __call__(self, args, stdin=None, timeout=120) -> str:
        text = shell(args)
        if text.startswith(f"pidof {PACKAGE} ||"):
            self.app.running = self.up
        if text.startswith(("ls -1", "pm default-state", "rm -rf", "run-as")) \
                or (" pull " in text and COPIES in text):
            self.calls.append(list(args))
            self.stdin.append(stdin)
            return self.app(args, stdin, timeout)
        out = super().__call__(args, stdin, timeout)
        if " pull " in text:
            self.up = True
        if "force-stop" in text:
            self.up = False
        return out


def test_collect_appends_the_apps_trace_to_every_repeat(tmp_path, monkeypatch, caches) -> None:
    adb = WireAdb(App(first=0, wire=1))
    monkeypatch.setattr(runner, "_run", adb)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    import time
    monkeypatch.setattr(time, "sleep", lambda s: None)
    results = runner.collect(PACKAGE, tmp_path / "traces", 2, section={"compose_names": True},
                             name="startup", log=lambda m: None)
    own = f"<{FILES[2]}>".encode()
    check("each kept trace ends with the app's own, and its size counts it",
          len(results) == 2 and all(
              r["path"].read_bytes().endswith(own) and r["size"] == r["path"].stat().st_size
              for r in results), [(r["path"].read_bytes(), r["size"]) for r in results])
    asked = [shell(c) for c in adb.calls]
    check("a flush a repeat, each before the next repeat's stop",
          sum(q.startswith(FLUSH) for q in asked) == 2, asked)
    check("switched off and the copies removed after the set",
          asked[-3].startswith(START) and asked[-2].startswith(STOP)
          and asked[-1] == f"rm -rf {COPIES}", asked[-4:])


def test_without_names_the_recording_is_what_it_was(tmp_path, monkeypatch) -> None:
    adb = FakeAdb()
    monkeypatch.setattr(runner, "_run", adb)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    runner.collect(PACKAGE, tmp_path / "traces", 1, section={}, name="startup",
                   log=lambda m: None)
    start = next(i for i, c in enumerate(adb.calls) if "perfetto" in " ".join(c) and "-c" in c)
    check("--background-wait, and no track events", "--background-wait" in adb.calls[start]
          and "track_event" not in (adb.stdin[start] or ""), adb.calls[start])


# --- what the report and compare make of it -------------------------------------

def test_the_report_merges_and_says_names() -> None:
    merged = report._merge_compose_names([{"asked": True, "calls": 920},
                                          {"asked": True, "calls": 922}, None])
    check("median calls of the runs that had any, and how many runs",
          merged == {"asked": True, "calls": 921, "runs": "2/3"}, merged)
    lines = render._compose_names_lines(merged)
    check("named, with the repeats that lacked them, and the cost said",
          "Composable names: 921 calls, in 2 of 3 repeats." in lines[0]
          and "compare these numbers only with another round recorded with them" in lines[0], lines)
    asked = render._compose_names_lines({"asked": True, "calls": 0, "runs": "0/2"})
    wire = render._compose_names_lines({"asked": True, "calls": 2237, "runs": "1/1",
                                        "library": "tracing-wire"})
    check("Tracing 2.0's said as such", "They come through Tracing 2.0" in wire[0]
          and "Perfetto SDK" not in wire[0], wire)
    check("one library across the set, or both",
          report._merge_compose_names([{"asked": True, "calls": 9, "library": "tracing-wire"}]
                                      * 2)["library"] == "tracing-wire"
          and report._merge_compose_names([
              {"asked": True, "calls": 9, "library": "tracing-wire"},
              {"asked": True, "calls": 9, "library": "tracing-perfetto"}])["library"]
          == "tracing-perfetto and tracing-wire")
    check("asked for and none arrived is a warning",
          asked[0].startswith("> ⚠️ The recording asked for composable names and none arrived"),
          asked)
    check("never asked, nothing said", render._compose_names_lines(None) == [])


def test_compare_warns_when_one_round_had_names() -> None:
    def rep(block):
        return {"environment": {"compose_names": block}}
    on, off = {"asked": True, "calls": 921, "runs": "5/5"}, None
    warned = compare._compose_names_moved(rep(off), rep(on))
    check("off before, on after, said", [w["id"] for w in warned] == ["compose_names"]
          and "were off before and on after" in warned[0]["text"], warned)
    check("alike is quiet", compare._compose_names_moved(rep(on), rep(on)) == []
          and compare._compose_names_moved(rep(off), rep(off)) == [])
    check("a report from before the field is unknown, and quiet",
          compare._compose_names_moved({"environment": {}}, rep(on)) == [])


def test_compare_warns_when_the_names_came_through_two_libraries() -> None:
    """The Perfetto SDK loads a native library at the start and Tracing 2.0
    none: a round on each pays differently for its names (#1385)."""
    def rep(library):
        block = {"asked": True, "calls": 921, "runs": "5/5"}
        if library:
            block["library"] = library
        return {"environment": {"compose_names": block}}
    warned = compare._compose_names_moved(rep("tracing-perfetto"), rep("tracing-wire"))
    check("said, with both", [w["id"] for w in warned] == ["compose_names"]
          and "`tracing-perfetto` (runtime-tracing before 1.13) before and Tracing 2.0 "
              "(runtime-tracing 1.13 and later) after" in warned[0]["text"], warned)
    check("alike is quiet",
          compare._compose_names_moved(rep("tracing-wire"), rep("tracing-wire")) == [])
    check("a side that does not say is quiet",
          compare._compose_names_moved(rep(None), rep("tracing-wire")) == [])
