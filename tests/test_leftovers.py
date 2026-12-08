#!/usr/bin/env python3
"""What a recording that failed or was stopped left behind, and its removal
(#1392, leftovers.py): found from what the round recorded and from nothing
else, offered on the start page and by `collect`, deleted by `clean` on a
yes, and never a complete set, a report's trace or a path outside
echolot's own folders."""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import leftovers, recorder, recording, runner  # noqa: E402
from echolot.main import main  # noqa: E402
from tests import support  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_collect_failures import _CtrlC  # noqa: E402
from tests.test_collect_fake_adb import (  # noqa: E402,F401
    CONFIG,
    GRADLE_CONFIG,
    FakeAdb,
    SERIAL,
    WRITES_TWO,
    old_set,
    wrapper,
)
from tests.test_ui_check import a_run, adb, page_of, press, project, quiet  # noqa: E402,F401
from tests.test_report_page import read  # noqa: E402
from tests.test_ui import get, site_of  # noqa: E402


class Phone(_CtrlC):
    """An adb interrupted at the `when`-th call of one kind, whose phone
    keeps the recording perfetto writes until something removes it. By
    default the third pull: the recording was whole, and its copy on the
    phone is what the round leaves there."""

    def __init__(self, at: str = "pull", when: int = 3):
        super().__init__(at, when)
        self.on_phone: set[str] = set()
        self.removed: list[str] = []

    def __call__(self, args, stdin=None, timeout=120) -> str:
        text = " ".join(args)
        if "perfetto -c" in text:
            self.on_phone.add(runner.DEVICE_TRACE)
        if "stat -c" in text:
            return "".join(f"4096 {p}\n" for p in sorted(self.on_phone) if p in text)
        if "rm -f" in text:
            for p in list(self.on_phone):
                if p in text:
                    self.on_phone.discard(p)
                    self.removed.append(p)
        return super().__call__(args, stdin=stdin, timeout=timeout)


def _stopped(tmp_path: Path, monkeypatch, capsys) -> tuple[Phone, int, str]:
    phone = Phone()
    monkeypatch.setattr(runner, "_run", phone)
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    (tmp_path / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with recorder.isolated():
        code = main(["collect"])
    # The collect that was stopped has ended: in a test its pid is this
    # process's, which is still here.
    monkeypatch.setattr("echolot.state._alive", lambda pid: False)
    return phone, code, capsys.readouterr().err


def test_a_round_stopped_halfway_lists_the_phones_copy_and_holds_half_its_set(tmp_path, monkeypatch, capsys):
    traces = tmp_path / ".echolot" / "traces"
    old_set(traces)
    phone, code, err = _stopped(tmp_path, monkeypatch, capsys)
    check("stopped", code == 130, err[-600:])
    offered = err[err.find("Left by"):err.find("`echolot clean` deletes them")]
    check("collect's last word lists what the round left of no further use, with sizes, counted as listed",
          "Left by recordings that failed or were stopped, of no further use: 1 item (4 KB)" in offered
          and f"{runner.DEVICE_TRACE} on {SERIAL}  4 KB" in offered
          and "`echolot clean` deletes them; it asks first." in err, err)
    check("the recordings it kept to be read are not among them, and are said as held",
          "startup_iter" not in offered
          and "Recorded before a round of startup was stopped, and kept to be read until a round of it passes: "
          "2 recordings" in err, err)
    before = sorted(p.name for p in traces.iterdir() if p.is_dir())
    left = err[err.find("Left by"):]
    check("the complete set before it is not listed", before and before[0] not in left, (before, left))

    with recorder.isolated():
        code = main(["clean", "--dry-run"])
    out, _ = capsys.readouterr()
    listed = out[:out.find("Recorded before")]
    check("--dry-run does not list the held recordings for deletion", code == 0 and "startup_iter" not in listed
          and "`echolot clean --yes` deletes the 1 above." in out, out)
    with recorder.isolated():
        code = main(["clean", "--all", "--dry-run"])
    out, _ = capsys.readouterr()
    check("--all does", code == 0 and ".echolot/traces/startup_iter000.perfetto-trace  " in out
          and ".echolot/traces/startup_iter001.perfetto-trace  " in out
          and "of no further use: 3 items" in out and "`echolot clean --all --yes` deletes the 3 above." in out, out)

    with recorder.isolated():
        code = main(["clean", "--yes"])
    out, err = capsys.readouterr()
    check("clean deletes the phone's copy alone", code == 0 and "Deleted 1 file " in out
          and len(list(traces.glob("startup_iter*"))) == 4, out + err)
    with recorder.isolated():
        code = main(["clean", "--all", "--yes"])
    out, err = capsys.readouterr()
    check("clean --all deletes the held ones", code == 0 and "Deleted 4 files" in out, out + err)
    check("the round's traces and their accounts are gone",
          not list(traces.glob("startup_iter*")), list(traces.iterdir()))
    check("the set before stays whole", [sorted(p.name for p in d.iterdir()) for d in traces.iterdir()
                                         if d.is_dir()] == [[f"startup_iter{i:03d}.perfetto-trace" for i in range(3)]],
          list(traces.rglob("*")))
    check("and the phone's copy is removed", phone.removed[-1:] == [runner.DEVICE_TRACE], phone.removed)
    check("the ledger forgets a round nothing is left of",
          json.loads((tmp_path / leftovers.LEDGER).read_text(encoding="utf-8"))["rounds"] == [])

    with recorder.isolated():
        code = main(["clean", "--yes"])
    out, _ = capsys.readouterr()
    check("with nothing left over, clean says so and deletes nothing",
          code == 0 and out.startswith("Nothing left over by a recording that failed or was stopped"), out)


def test_clean_asks_first(tmp_path, monkeypatch, capsys):
    _stopped(tmp_path, monkeypatch, capsys)
    traces = tmp_path / ".echolot" / "traces"
    with recorder.isolated():
        code = main(["clean"])
    out, err = capsys.readouterr()
    check("without a terminal and without --yes, nothing is deleted", code == 1
          and "no terminal to ask on" in err and len(list(traces.glob("startup_iter*"))) == 4, out + err)
    with recorder.isolated():
        code = main(["clean", "--dry-run"])
    out, _ = capsys.readouterr()
    check("--dry-run lists and deletes nothing", code == 0 and "Nothing deleted: --dry-run" in out
          and len(list(traces.glob("startup_iter*"))) == 4, out)
    monkeypatch.setattr("echolot.hosts.interactive", lambda stream: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    with recorder.isolated():
        code = main(["clean"])
    out, _ = capsys.readouterr()
    check("on a terminal it asks, and a no deletes nothing", code == 0 and "Nothing deleted." in out
          and len(list(traces.glob("startup_iter*"))) == 4, out)


def test_a_failed_rounds_kept_traces_wait_for_a_round_that_passes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(runner, "_run", FakeAdb())
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    home = tmp_path / "project"
    wrapper(home / "app", WRITES_TWO + "exit 1\n")
    (home / "echolot.yml").write_text(GRADLE_CONFIG, encoding="utf-8")
    monkeypatch.chdir(home)
    with recorder.isolated():
        code = main(["collect"])
    err = capsys.readouterr().err
    check("the round failed", code == 2, err[-600:])
    folders = [d for d in (home / ".echolot" / "traces").iterdir() if d.name.startswith("startup-failed-")]
    check("and kept its traces beside the set", len(folders) == 1, folders)
    built = "app/benchmark/build/outputs/connected_android_test_additional_output/benchmark/connected/Pixel/"
    check("the macrobenchmark's own copies are offered at once",
          f"{built}StartupBenchmark_startup_iter000_2026-09-28.perfetto-trace" in err
          and f"{built}StartupBenchmark_startup_iter001_2026-09-28.perfetto-trace" in err, err)
    check("the kept folder is not, and it is said until when",
          "Kept to explain a failure, until a round of startup passes: 4 files" in err
          and f".echolot/traces/{folders[0].name}/" in err, err)
    found = leftovers.find(home)
    check("held, not offered", [i.kind for i in found.held] == ["kept"]
          and sorted(i.kind for i in found.offered) == ["build", "build"], found)
    check("--all offers it", "kept" in [i.kind for i in leftovers.find(home, everything=True).offered])

    time.sleep(0.01)
    wrapper(home / "app", WRITES_TWO)
    with recorder.isolated():
        code = main(["collect"])
    check("a round of the scenario passes", code == 0, capsys.readouterr().err[-600:])
    found = leftovers.find(home)
    check("now the kept folder is offered", [i.kind for i in found.offered] == ["kept"], found)
    check("and the build's copies, rewritten by the round that passed, are no leftovers",
          not [i for i in found.offered if i.kind == "build"], found)


def test_a_path_outside_echolots_folders_is_never_listed(tmp_path):
    home = tmp_path / "project"
    (home / ".echolot" / "traces").mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    kept = elsewhere / "startup-failed-20261203-101010"
    kept.mkdir(parents=True)
    trace = elsewhere / "startup_iter000.perfetto-trace"
    for f in (trace, kept / "x_iter000.perfetto-trace", elsewhere / "build" / "y.perfetto-trace"):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"looks like a trace")
    st = (elsewhere / "build" / "y.perfetto-trace").stat()
    asked: list[str] = []
    leftovers.ended(home, {
        "scenario": "startup", "started": time.time() - 9, "out": str(elsewhere), "root": str(home / "app"),
        "wrote": [str(trace), "/etc/passwd"], "kept": str(kept),
        "phone": [{"serial": SERIAL, "path": "/sdcard/Download/startup_iter000.perfetto-trace"}],
        "built": [{"path": str(elsewhere / "build" / "y.perfetto-trace"), "size": st.st_size, "mtime": st.st_mtime}],
    }, "failed")
    found = leftovers.find(home, everything=True, look=lambda serial, paths: asked.extend(paths) or {})
    check("nothing offered and nothing held", not found.offered and not found.held, found)
    check("and the phone is not asked about a path echolot does not write", asked == [], asked)


def test_a_trace_a_report_was_read_from_is_never_offered(tmp_path):
    traces = tmp_path / ".echolot" / "traces"
    traces.mkdir(parents=True)
    trace = traces / "startup_iter000.perfetto-trace"
    trace.write_bytes(b"half a set")
    leftovers.ended(tmp_path, {"scenario": "startup", "started": time.time() - 9, "out": str(traces),
                               "wrote": [str(trace)]}, "failed")
    out = tmp_path / ".echolot" / "out"
    out.mkdir()

    def report(at: datetime) -> None:
        (out / "report.json").write_text(json.dumps({
            "generated_at": at.isoformat(timespec="seconds"),
            "traces": [".echolot/traces/startup_iter000.perfetto-trace"]}), encoding="utf-8")

    report(datetime.now(timezone.utc) + timedelta(minutes=1))
    check("read by a report: not offered", not leftovers.find(tmp_path).offered)
    report(datetime.now(timezone.utc) - timedelta(hours=1))
    check("a report of the set that had those names before: offered",
          [i.kind for i in leftovers.find(tmp_path).offered] == ["set"])
    later = time.time() + 60
    os.utime(trace, (later, later))
    check("a trace a later round wrote under the same name is that round's, and not offered",
          not leftovers.find(tmp_path).offered)


def test_a_round_cut_short_is_read_from_its_progress_file(tmp_path):
    traces = tmp_path / ".echolot" / "traces"
    traces.mkdir(parents=True)
    trace = traces / "startup_iter000.perfetto-trace"
    trace.write_bytes(b"half a set")
    first = traces / ".startup-first"
    first.mkdir()
    (first / "startup_iter001.perfetto-trace").write_bytes(b"waiting for its look")
    (tmp_path / runner.PROGRESS_FILE).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / runner.PROGRESS_FILE).write_text(json.dumps({
        "scenario": "startup", "started": time.time() - 9, "pid": support.NO_PROCESS + 1, "out": str(traces),
        "wrote": [str(first), str(trace)]}), encoding="utf-8")
    found = leftovers.find(tmp_path)
    check("its process gone and its file unfinished, what it wrote is offered",
          sorted(i.kind for i in found.offered) == ["scratch", "set"], found)
    leftovers.adopt(tmp_path)
    rounds = json.loads((tmp_path / leftovers.LEDGER).read_text(encoding="utf-8"))["rounds"]
    check("and the next collect files it before its own progress file goes", [r["how"] for r in rounds] == ["cut"],
          rounds)


def test_the_macrobenchmarks_traces_on_the_phone_are_recorded_by_path():
    told: list[dict] = []
    wrote = runner.Wrote(lambda **kw: told.append(kw))
    seen = iter([{"/sdcard/Android/media/b/additional_test_output/old.perfetto-trace"},
                 {"/sdcard/Android/media/b/additional_test_output/old.perfetto-trace",
                  "/sdcard/Android/media/b/additional_test_output/new.perfetto-trace"}])
    clock = iter([0.0, 20.0])
    watch = runner.GradleWatch(":b:connectedBenchmarkAndroidTest", SERIAL, lambda **kw: None,
                               look=lambda phone: next(seen), clock=lambda: next(clock), wrote=wrote)
    watch.heard("> Task :b:connectedBenchmarkAndroidTest")
    watch.tick()
    watch.tick()
    check("only the new one, by its path", wrote.phones == [
        {"serial": SERIAL, "path": "/sdcard/Android/media/b/additional_test_output/new.perfetto-trace"}],
          wrote.phones)


def test_the_start_page_offers_what_a_failed_round_left_and_deletes_exactly_that(project):  # noqa: F811
    a_run(project.ready(), "collect", end="failed", done=1)
    traces = project.root / ".echolot" / "traces"
    traces.mkdir(parents=True, exist_ok=True)
    trace = traces / "coldStart_iter000.perfetto-trace"
    trace.write_bytes(b"x" * 3000)
    recording.write(trace, {"scenario": "coldStart"})
    whole = traces / "coldStart-20261201-101010"
    whole.mkdir()
    (whole / "coldStart_iter000.perfetto-trace").write_bytes(b"a complete set")
    leftovers.ended(project.root, {"scenario": "coldStart", "started": time.time() - 30, "out": str(traces),
                                   "wrote": [str(trace)]}, "failed")
    site = site_of(project)
    page = page_of(site)
    said = page.one("div", id="run-left")
    check("a quiet line under the round, with the count of the list and the size",
          said.one("p").text == "This attempt left 1 item (3 KB) that won't help later.", said.one("p").text)
    check("the list, with what each is", ".echolot/traces/coldStart_iter000.perfetto-trace" in said.text
          and "part of a set that never got all its repeats" in said.text, said.text)
    token = said.one("input", name="list").attrs["value"]

    reply = press(site, "left/delete", fields={"list": "0" * 16})
    check("a list that is not the one drawn deletes nothing", reply.status == 409 and trace.exists(), reply.status)
    reply = press(site, "left/delete", fields={"list": token})
    check("Delete removes exactly those", reply.status == 303 and not trace.exists()
          and not recording.sidecar(trace).exists() and (whole / "coldStart_iter000.perfetto-trace").exists(),
          (reply.status, list(traces.rglob("*"))))
    check("and the line is gone", not page_of(site).all("div", id="run-left"))


def test_a_russian_page_says_the_sizes_left_in_its_own_units(project):  # noqa: F811
    """#1575: «2 КБ», «1,5 ГБ» on a Russian page, in the row and in its fold."""
    a_run(project.ready(), "collect", end="failed", done=1)
    traces = project.root / ".echolot" / "traces"
    traces.mkdir(parents=True, exist_ok=True)
    big, small = traces / "coldStart_iter000.perfetto-trace", traces / "coldStart_iter001.perfetto-trace"
    with big.open("wb") as f:
        f.truncate(3 * 1024 ** 3 // 2)
    small.write_bytes(b"x" * 2048)
    for trace in (big, small):
        recording.write(trace, {"scenario": "coldStart"})
    leftovers.ended(project.root, {"scenario": "coldStart", "started": time.time() - 30, "out": str(traces),
                                   "wrote": [str(big), str(small)]}, "failed")
    said = read(get(site_of(project), Cookie="echolot-lang=ru").body).one("div", id="run-left")
    row, fold = (said.one("p").text.replace("\u00a0", " "), said.one("ul").text.replace("\u00a0", " "))
    check("the row says the whole in Russian", "1,5 ГБ" in row, row)
    check("and the fold each item", "1,5 ГБ" in fold and "2 КБ" in fold, fold)
    for text in (row, fold):
        check("no English unit, no decimal point", not re.search(r"\b[KMG]B\b|\d\.\d", text), text)
    english = page_of(site_of(project)).one("div", id="run-left").text.replace("\u00a0", " ")
    check("the English page as it was", "(1.5 GB)" in english, english)


def test_a_run_that_ended_well_says_earlier_attempts_left_it(project):  # noqa: F811
    # A run that ended well left a report: its card is the run's (#1504).
    a_run(project.ready().traces().report(), "analyze", end="done", done=3)
    traces = project.root / ".echolot" / "traces"
    kept = traces / "coldStart-failed-20261201-101010"
    kept.mkdir(parents=True)
    (kept / "Bench_iter000.perfetto-trace").write_bytes(b"x" * 2048)
    leftovers.ended(project.root, {"scenario": "coldStart", "started": time.time() - 3600, "out": str(traces),
                                   "kept": str(kept)}, "failed")
    os.utime(kept, None)
    check("held while no round of the scenario passed", not page_of(site_of(project)).all("div", id="run-left"))
    leftovers.passed(project.root, "coldStart")
    said = page_of(site_of(project)).one("div", id="run-left")
    check("then offered, as earlier attempts'", said.one("p").text.startswith("Earlier attempts that failed")
          and "kept to explain a failure; a later round of the scenario has passed" in said.text, said.text)


def test_the_phone_is_asked_by_stat_and_cleared_by_rm(monkeypatch):
    asked: list[str] = []

    def run(args, stdin=None, timeout=120):
        asked.append(args[-1])
        if "stat -c" in args[-1]:
            return f"4096 {runner.DEVICE_TRACE}\nnot a line\n"
        return ""
    monkeypatch.setattr(runner, "_run", run)
    check("what is there, with its size", leftovers.phone_sizes(SERIAL, [runner.DEVICE_TRACE, "/sdcard/x"])
          == {runner.DEVICE_TRACE: 4096})
    check("removed in one call", leftovers._rm_phone(SERIAL, [runner.DEVICE_TRACE]) is None
          and asked[-1] == f"rm -f {runner.DEVICE_TRACE}", asked)

    def offline(args, stdin=None, timeout=120):
        raise runner.RunnerError("adb: device offline")
    monkeypatch.setattr(runner, "_run", offline)
    check("a phone that does not answer is no answer", leftovers.phone_sizes(SERIAL, ["/x"]) is None)
    check("and its removal says why", leftovers._rm_phone(SERIAL, ["/x"]) == "adb: device offline")


def test_what_is_held_and_what_no_phone_answered_for_are_said(tmp_path):
    traces = tmp_path / ".echolot" / "traces"
    kept = traces / "startup-failed-20261203-101010"
    kept.mkdir(parents=True)
    (kept / "B_iter000.perfetto-trace").write_bytes(b"x" * 2048)
    leftovers.ended(tmp_path, {"scenario": "startup", "started": time.time() - 9, "out": str(traces),
                               "kept": str(kept), "phone": [{"serial": SERIAL, "path": runner.DEVICE_TRACE}]},
                    "failed")
    found = leftovers.find(tmp_path, look=lambda serial, paths: None)
    said = "\n".join(leftovers.lines(found, tmp_path))
    check("held, with until when and how to take it now",
          "Kept to explain a failure, until a round of startup passes: 1 file (2 KB) in "
          ".echolot/traces/startup-failed-20261203-101010/. `echolot clean --all` deletes them now." in said, said)
    check("and the phone that did not answer", f"1 file a round wrote on {SERIAL} not looked at" in said, said)
    check("a ledger that does not read is an empty one", not leftovers._read_ledger(tmp_path / "nowhere")["rounds"])
    (tmp_path / leftovers.LEDGER).write_text("[1, 2]", encoding="utf-8")
    check("nor one that is no object", not leftovers.find(tmp_path).offered)


def _half_a_set(root: Path, how: str, scenario: str = "startup", n: int = 1) -> list[Path]:
    """`n` traces of a set a round that ended `how` pulled, each with its
    account, filed as that round's."""
    traces = root / ".echolot" / "traces"
    traces.mkdir(parents=True, exist_ok=True)
    wrote = []
    for i in range(n):
        trace = traces / f"{scenario}_iter{i:03d}.perfetto-trace"
        trace.write_bytes(b"x" * 2048)
        recording.write(trace, {"scenario": scenario})
        wrote.append(trace)
    leftovers.ended(root, {"scenario": scenario, "started": time.time() - 9, "out": str(traces),
                           "wrote": [str(t) for t in wrote]}, how)
    return wrote


def _wrote(root: Path, traces: list[Path]) -> None:
    """The last collect's progress file, as a round that records what it
    writes leaves it."""
    said = root / runner.PROGRESS_FILE
    said.write_text(json.dumps({**json.loads(said.read_text(encoding="utf-8")),
                                "wrote": [str(t) for t in traces]}), encoding="utf-8")


def test_a_stopped_rounds_half_set_is_held_until_a_round_passes(tmp_path):
    _half_a_set(tmp_path, "stopped")
    found = leftovers.find(tmp_path)
    check("held, not offered: the page offers to read it", not found.offered
          and [i.kind for i in found.held] == ["set"], found)
    check("--all offers it", [i.kind for i in leftovers.find(tmp_path, everything=True).offered] == ["set"])
    leftovers.passed(tmp_path, "startup", at=time.time() + 1)
    found = leftovers.find(tmp_path)
    check("offered once a later round of the scenario passed",
          [i.kind for i in found.offered] == ["set"] and not found.held, found)


def test_a_failed_rounds_half_set_is_offered_at_once(tmp_path):
    _half_a_set(tmp_path, "failed")
    found = leftovers.find(tmp_path)
    check("offered: nothing offers to read it", [i.kind for i in found.offered] == ["set"] and not found.held, found)


def test_the_count_is_of_what_the_list_shows(tmp_path):
    _half_a_set(tmp_path, "failed", n=2)
    said = leftovers.lines(leftovers.find(tmp_path), tmp_path)
    check("two traces, each with its account: two entries, and the heading counts two",
          said[0] == "Left by recordings that failed or were stopped, of no further use: 2 items (4 KB)"
          and len([line for line in said if line.startswith("  ")]) == 2, said)


def test_a_stopped_rounds_held_set_is_said_as_kept_to_be_read(tmp_path):
    _half_a_set(tmp_path, "stopped", n=2)
    said = "\n".join(leftovers.lines(leftovers.find(tmp_path), tmp_path))
    check("not as of no further use, nor as kept to explain a failure",
          "no further use" not in said and "explain a failure" not in said, said)
    check("as kept to be read, until when, and how to take it now",
          "Recorded before a round of startup was stopped, and kept to be read until a round of it passes: "
          "2 recordings (4 KB): .echolot/traces/startup_iter000.perfetto-trace, "
          ".echolot/traces/startup_iter001.perfetto-trace. `echolot clean --all` deletes them now." in said, said)


def test_the_start_page_does_not_offer_to_delete_what_it_offers_to_read(project):  # noqa: F811
    a_run(project.ready(), "collect", end="stopped", done=2, launches=5)
    _wrote(project.root, _half_a_set(project.root, "stopped", scenario="coldStart", n=2))
    page = page_of(site_of(project))
    check("the recordings are kept", page.one("p", id="run-end").text
          == "Stopped. 2 recordings are kept, and nothing was analysed.", page.one("p", id="run-end").text)
    check("and offered to read", "Read the recordings" in page.text, page.text)
    check("and not offered for deletion", not page.all("div", id="run-left"), page.one("div", id="run").text)


def test_after_delete_no_line_says_the_deleted_recordings_are_kept(project):  # noqa: F811
    a_run(project.ready(), "collect", end="failed", done=1)
    traces = _half_a_set(project.root, "failed", scenario="coldStart")
    _wrote(project.root, traces)
    site = site_of(project)
    page = page_of(site)
    check("before: recorded, and offered", page.one("p", "dash-sub").text == "At launch 2, after 1 launch recorded"
          and page.all("div", id="run-left"), page.one("div", id="run").text)
    token = page.one("div", id="run-left").one("input", name="list").attrs["value"]
    check("deleted", press(site, "left/delete", fields={"list": token}).status == 303 and not traces[0].exists())
    check("after: no line says it is there", not page_of(site).all("p", id="run-end")
          and "already here" not in page_of(site).one("p", id="check-hint").text,
          page_of(site).one("p", id="check-hint").text)


def test_a_stopped_line_counts_what_is_still_there(project):  # noqa: F811
    a_run(project.ready(), "collect", end="stopped", done=2, launches=5)
    traces = _half_a_set(project.root, "stopped", scenario="coldStart", n=2)
    _wrote(project.root, traces)
    traces[1].unlink()
    check("one of the two is left: one is kept", page_of(site_of(project)).one("p", id="run-end").text
          == "Stopped. 1 recording is kept, and nothing was analysed.")
    check("clean --all deletes it", not leftovers.remove(
        project.root, leftovers.find(project.root, everything=True, look=lambda serial, paths: {}).offered))
    check("none is left: none is said to be kept", page_of(site_of(project)).one("p", id="run-end").text
          == "Stopped. Nothing was analysed.", page_of(site_of(project)).one("p", id="run-end").text)
