#!/usr/bin/env python3
"""`echolot reflect` over a synthetic Claude Code session.

Builds a small transcript in the layout Claude Code uses — a main file plus a
subagent file — with known events planted in it, runs `reflect` over it, and
checks the answers: the reader must find every planted event, and each signal
must fire exactly where it was planted and stay quiet elsewhere.

Building the transcript and running reflect over it happens once for the file;
every check below reads the one report that produced.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from echolot import recorder  # noqa: E402
from echolot.main import main  # noqa: E402
from echolot.reflect.render import to_markdown as render_md  # noqa: E402
from tests.support import check  # noqa: E402


def expect(ok: object, claim: str) -> None:
    """`check` with the claim second, as this file has always written it."""
    check(claim, ok)


T0 = datetime(2026, 8, 15, 12, 0, 0, tzinfo=timezone.utc)
SESSION = "abcdef12-0000-0000-0000-000000000000"
AGENT = "a1b2c3d4e5f6a7b8c"
MSG = [0]


def ts(seconds: float) -> str:
    return (T0 + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _base(t: float, cwd: str) -> dict:
    return {"timestamp": ts(t), "cwd": cwd, "version": "2.1.0", "gitBranch": "main",
            "sessionId": SESSION, "isSidechain": False}


def user_text(t, cwd, text, **extra):
    row = _base(t, cwd)
    row.update({"type": "user", "message": {"role": "user", "content": text}})
    row.update(extra)
    return row


def assistant(t, cwd, blocks, output_tokens=100, msg_id=None):
    row = _base(t, cwd)
    row.update({"type": "assistant", "message": {
        "id": msg_id or f"msg_{MSG[0]}", "model": "claude-fable-5", "role": "assistant",
        "content": blocks,
        "usage": {"input_tokens": 10, "cache_read_input_tokens": 1000,
                  "output_tokens": output_tokens}}})
    return row


def tool_use(uid, name, inp):
    return {"type": "tool_use", "id": uid, "name": name, "input": inp}


def tool_result(t, cwd, uid, content, is_error=False, tur=None):
    row = _base(t, cwd)
    row.update({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": uid, "content": content,
         "is_error": is_error}]}})
    if tur is not None:
        row["toolUseResult"] = tur
    return row


def bash(rows, t, cwd, uid, command, output, is_error=False, dt=1.0):
    MSG[0] += 1
    rows.append(assistant(t, cwd, [tool_use(uid, "Bash", {"command": command})]))
    rows.append(tool_result(t + dt, cwd, uid, output, is_error))


def mcp_shell(rows, t, cwd, uid, code, output, dt=1.0):
    """A shell command through an MCP tool — same command, other envelope."""
    MSG[0] += 1
    rows.append(assistant(t, cwd, [tool_use(
        uid, "mcp__plugin_context-mode_context-mode__ctx_execute",
        {"language": "shell", "code": code})]))
    rows.append(tool_result(t + dt, cwd, uid, output))


def edit(rows, t, cwd, uid, path, old, new):
    MSG[0] += 1
    rows.append(assistant(t, cwd, [tool_use(uid, "Edit", {
        "file_path": path, "old_string": old, "new_string": new})]))
    rows.append(tool_result(t + 0.5, cwd, uid, "ok"))


def scratch(project: Path) -> Path:
    """Where the transcript's agent keeps files of its own, as it would in
    /tmp: outside the project, inside the test's temporary directory. A
    config there is read with its directory's run log, and /tmp would be the
    machine's (#1189)."""
    return project.parent / "tmp"


def shown(path: Path) -> str:
    """A path as a signal's row shows it: its end, where the name is."""
    return str(path)[-80:]


def build(root: Path, project: Path) -> Path:
    cwd = str(project)
    tmp = scratch(project)
    slug = cwd.replace("/", "-")
    pdir = root / slug
    (pdir / SESSION / "subagents").mkdir(parents=True)

    # ------------------------------------------------------------ main
    m: list[dict] = []
    m.append(user_text(0, cwd, "<command-message>echolot</command-message>\n"
                                "<command-name>/echolot</command-name>"))
    m.append(user_text(1, cwd, [{"type": "text", "text":
             f"Base directory for this skill: {cwd}/.claude/skills/echolot\n\n# echolot"}]))
    m.append(user_text(2, cwd, "[Request interrupted by user]"))
    m.append(user_text(3, cwd, "<command-message>echolot-setup</command-message>\n"
                                "<command-name>/echolot-setup</command-name>"))
    # streaming rows of one response: usage grows, the last row is final
    MSG[0] += 1
    m.append(assistant(4, cwd, [{"type": "thinking", "thinking": "…"}], output_tokens=3))
    m.append(assistant(4.1, cwd, [{"type": "text", "text": "Checking the environment."}],
                       output_tokens=250))
    # `2>&1` is not an argument; the reader must strip it
    bash(m, 5, cwd, "tu_doctor", "echolot doctor 2>&1", "All 12 checks passed", dt=2.0)
    # the harness refused the call before echolot ran: not echolot's failure,
    # and on a real session two of four "failures" were exactly this
    bash(m, 8, cwd, "tu_denied", "echolot init --force 2>&1 | tail -40",
         "Permission for this action was denied by the Claude Code auto mode classifier. "
         "Reason: Blocked by classifier.", is_error=True)
    # a question with a recommended option, answered against the recommendation
    MSG[0] += 1
    m.append(assistant(10, cwd, [tool_use("tu_ask", "AskUserQuestion", {"questions": [{
        "question": "Which scenario?", "header": "Scenario",
        "options": [{"label": "Cold start (Recommended)"}, {"label": "Checkout"}]}]})]))
    m.append(tool_result(70, cwd, "tu_ask",
                         'Your questions have been answered: "Which scenario?"="Checkout"'))
    MSG[0] += 1
    m.append(assistant(80, cwd, [tool_use("tu_write", "Write", {
        "file_path": f"{cwd}/echolot.yml", "content": "project:\n  process: app\n"})]))
    m.append(tool_result(80.5, cwd, "tu_write", "ok"))
    # a Bash call that fails in the shell before echolot runs, then a retry
    bash(m, 90, cwd, "tu_cal1", 'cd "out/SM-A515F - 13" && echolot calibrate *.perfetto-trace -c echolot.yml',
         "Exit code 1\n(eval):cd:1: no such file or directory: out/SM-A515F - 13", is_error=True)
    # what changed between the failure and the retry: the machine-local
    # config — the retry row must say so, "the same argv" says nothing
    bash(m, 92, cwd, "tu_local", "cat > local.yml <<'EOF'\nrunner:\n  device: SERIAL\nEOF", "")
    bash(m, 95, cwd, "tu_cal2", 'echolot calibrate "out/SM-A515F - 13"/*.perfetto-trace -c echolot.yml',
         "thresholds written", dt=20.0)
    # calibrate's output applied to echolot.yml through a python heredoc: a
    # config write the reader must see, and a heredoc body that mentions
    # `echolot calibrate` without running it
    bash(m, 100, cwd, "tu_cfg_shell",
         "python3 - <<'PY'\n"
         "p='echolot.yml'; t=open(p).read()\n"
         "t += '# thresholds: `echolot calibrate` on 5 healthy runs\\ndetectors:\\n"
         "  main_thread_block:\\n    min_slice_ms: 40\\n'\n"
         "open(p,'w').write(t)\n"
         "PY\n"
         "echo written", "written")
    bash(m, 120, cwd, "tu_an1", "echolot analyze build/out/*.perfetto-trace -c echolot.yml",
         "# Marker Report\n…", dt=25.0)
    # the agent's own python fails after a clean analyze: a traceback in the
    # output that is not echolot's
    bash(m, 130, cwd, "tu_an_py",
         "echolot analyze build/out/*.perfetto-trace -c echolot.yml >/dev/null; "
         "python3 -c \"import json; r=json.load(open('.echolot/out/report.json')); r['detectors'].items()\"",
         "Traceback (most recent call last):\n  File \"<string>\", line 1, in <module>\n"
         "AttributeError: 'list' object has no attribute 'items'", dt=26.0)
    # Prose that mentions the tool is not a call. Before subcommands were
    # checked against the parser, `ran` and `without` arrived in the report as
    # subcommands of their own and the "By subcommand" line read like a
    # sentence — with the timeline and every signal measuring it.
    bash(m, 140, cwd, "tu_echo",
         'echo "echolot ran fine, and echolot without asking is the default"',
         "echolot ran fine, and echolot without asking is the default")
    # A document written through a heredoc, mentioning the two things the
    # command scanners look for. Nothing here ran: `trace_processor` and
    # `report.json` are inside the body, on their way into a file. On a real
    # session this shape produced 19 of 21 `trace_opened_directly` rows —
    # writing about the tool read as using it.
    bash(m, 142, cwd, "tu_notes",
         "cat > notes.md <<'MD'\n"
         "The pinned trace_processor is what makes two runs comparable.\n"
         "Read report.json rather than the markdown: json.load(open('report.json')).\n"
         "MD\necho written", "written")
    # And the documented example, which is not the project's config. The name
    # used to be matched as a substring, so writing this counted as editing
    # `echolot.yml` — with the thresholds inside it read as hand-tuning.
    bash(m, 145, cwd, "tu_example",
         "cat > echolot.yml.example <<'YML'\n"
         "detectors:\n  main_thread_block:\n    min_slice_ms: 40\n"
         "YML\necho written", "written")
    # The agent names a defect in the tool in its own words. No rule reads
    # that sentence; the report quotes it.
    MSG[0] += 1
    m.append(assistant(147, cwd, [{"type": "text", "text":
             "Пробный трейс разобран.\n\n"
             "Три бага самого echolot нашлись по дороге:\n"
             "1. `init --force` затёр `.claude/settings.json` целиком\n"
             "2. `domains` сканирует `.claude/worktrees/`"}], output_tokens=100))
    m.append(user_text(150, cwd, "<command-message>echolot-hunt</command-message>\n"
                                  "<command-name>/echolot-hunt</command-name>"))
    MSG[0] += 1
    m.append(assistant(160, cwd, [tool_use("tu_agent", "Agent", {
        "subagent_type": "perf-hunter", "description": "Find the cause",
        "prompt": "Localise the regression. Traces: out/*.perfetto-trace. "
                  "It was 3 s, now it is 7 s."})]))
    m.append(tool_result(161, cwd, "tu_agent", "launched", tur={
        "isAsync": True, "status": "async_launched", "agentId": AGENT}))
    m.append(user_text(900, cwd,
             f"<task-notification>\n<task-id>{AGENT}</task-id>\n<status>completed</status>\n"
             f"<result>Place: Foo.kt:12\nEvidence: main_thread_block 120 ms\n"
             f"Mechanism: sync IO on the main thread (inferred)\n"
             f"Suggestion: move it\nConfidence: high\n"
             f"Ruled out: gc_pressure — 8 ms total, too small to matter\n"
             f"Also measured: AGENTTMP_read 41 ms · AGENTTMP_parse 12 ms\n"
             f"Cleanup: removed</result>\n</task-notification>"))
    m.append(user_text(950, cwd, "thanks, implement the fix"))
    # two analyze calls in one Bash line against a config written on the
    # spot: the first glob matches nothing (zsh skips that line, the tool
    # still exits 0 because `echo done` ran), the second runs
    bash(m, 960, cwd, "tu_an_pair",
         f"sed 's/^detectors:/off:/' echolot.yml > {tmp}/frames.yml\n"
         f"echolot analyze out/before/*.perfetto-trace -c {tmp}/frames.yml && cp .echolot/out/report.json {tmp}/before.json\n"
         f"echolot analyze out/after/*.perfetto-trace -c {tmp}/frames.yml && cp .echolot/out/report.json {tmp}/after.json\n"
         "echo done",
         "(eval):2: no matches found: out/before/*.perfetto-trace\ndone", dt=27.0)
    # a re-record through an MCP shell tool: the metrics json is copied, the
    # trace directory is renamed inside the build tree (gradle cleans it),
    # nothing copies the traces themselves → the baseline is lost
    mcp_shell(m, 970, cwd, "tu_mv_rec",
              'OUT="build/out"\n'
              f'mkdir -p {tmp}/base && cp "$OUT/metrics.json" {tmp}/base/\n'
              'mv "$OUT" "${OUT}_before_fix"\n'
              f"./gradlew :benchmark:connectedBenchmarkAndroidTest > {tmp}/run.log 2>&1",
              "BUILD SUCCESSFUL", dt=600.0)
    bash(m, 1580, cwd, "tu_an_after", "echolot analyze build/out/*.perfetto-trace -c echolot.yml",
         "# Marker Report", dt=25.0)
    # and one done right: the traces are copied out before re-recording
    bash(m, 1610, cwd, "tu_keep",
         "mkdir -p .echolot/traces/before && cp build/out/*.perfetto-trace .echolot/traces/before/", "")
    bash(m, 1620, cwd, "tu_rec_ok", "./gradlew :benchmark:connectedBenchmarkAndroidTest",
         "BUILD SUCCESSFUL", dt=600.0)
    # the harness moved the call to the background: no failure, no result
    # either — the notice is what the transcript keeps as the output
    bash(m, 2230, cwd, "tu_bg", "echolot doctor -q",
         "MCP tool \"plugin:context-mode:context-mode/ctx_execute\" is still running after "
         "120s. It was moved to the background as task k1 and keeps running.", dt=1.0)
    # and the main context's own last word, which is the result of a session
    # that has no hunt in it
    MSG[0] += 1
    m.append(assistant(2240, cwd, [{"type": "text", "text":
             "Done. The cause was synchronous IO on the main thread; fixed in Foo.kt."}],
             output_tokens=100))
    # Claude Code writes gitBranch "HEAD" outside a git repository; that is
    # not a branch name and must not be reported as one
    m[0]["gitBranch"] = "HEAD"
    (pdir / f"{SESSION}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in m) + "\n", encoding="utf-8")

    # -------------------------------------------------------- subagent
    s: list[dict] = []
    bash(s, 170, cwd, "su_doc", "echolot doctor", "All 12 checks passed", dt=2.0)
    bash(s, 175, cwd, "su_an1", "echolot analyze out/*.perfetto-trace -c echolot.yml",
         "# Marker Report", dt=25.0)
    bash(s, 205, cwd, "su_json1", "python3 -c \"import json; r=json.load(open('.echolot/out/report.json')); print(r['window'])\"",
         "{'duration_ms': 3000}")
    bash(s, 210, cwd, "su_json2", "python3 -c \"import json; r=json.load(open('.echolot/out/report.json')); print(r['summary'])\"",
         "{'fired': 1}")
    bash(s, 215, cwd, "su_help", "echolot names --help", "usage: echolot names …")
    # a config of its own, then analyze against it
    bash(s, 220, cwd, "su_yml", f"cat > {tmp}/hunt.yml <<'EOF'\nproject:\n  process: app\nEOF", "")
    bash(s, 225, cwd, "su_an2", f"echolot analyze out/*.perfetto-trace -c {tmp}/hunt.yml",
         "# Marker Report", dt=25.0)
    # the agent reads a source file whole before instrumenting: what feeds
    # the window, by activity, must show it
    bash(s, 298, cwd, "su_cat", f"cat {cwd}/app/src/main/kotlin/Foo.kt",
         "class Foo {\n" + "    fun load() { /* … */ }\n" * 120 + "}\n")
    # temporary instrumentation: one inside allowed, one outside, one unprefixed
    edit(s, 300, cwd, "su_e1", f"{cwd}/app/src/main/kotlin/Foo.kt",
         "fun load() {", 'fun load() { trace("AGENTTMP_load") {')
    edit(s, 305, cwd, "su_e2", f"{cwd}/benchmark/src/main/java/Bench.kt",
         "fun run() {", 'fun run() { trace("AGENTTMP_bench") {')
    edit(s, 310, cwd, "su_e3", f"{cwd}/app/src/main/kotlin/Bar.kt",
         "fun draw() {", 'fun draw() { trace("draw_frame") {')
    # and one edit made through the shell — a python heredoc, no Edit tool
    bash(s, 312, cwd, "su_e_sh",
         f"cd {cwd}/app/src/main/kotlin && python3 - <<'EOF'\n"
         "p='Baz.kt'; s=open(p).read()\n"
         "s=s.replace('fun init() {', 'fun init() { trace(\"AGENTTMP_init\") {')\n"
         "open(p,'w').write(s)\nEOF", "")
    # re-record, then analyze again: round two
    bash(s, 320, cwd, "su_rec", "./gradlew :benchmark:connectedBenchmarkAndroidTest", "BUILD SUCCESSFUL", dt=300.0)
    bash(s, 640, cwd, "su_an3", "echolot analyze out/*.perfetto-trace -c echolot.yml",
         "# Marker Report", dt=25.0)
    # cleanup: both prefixed edits reverted, then a grep
    edit(s, 700, cwd, "su_e4", f"{cwd}/app/src/main/kotlin/Foo.kt",
         'fun load() { trace("AGENTTMP_load") {', "fun load() {")
    edit(s, 705, cwd, "su_e5", f"{cwd}/benchmark/src/main/java/Bench.kt",
         'fun run() { trace("AGENTTMP_bench") {', "fun run() {")
    bash(s, 707, cwd, "su_e_sh2",
         f"cd {cwd}/app/src/main/kotlin && sed -i '' 's/ trace(\"AGENTTMP_init\") {{//' Baz.kt", "")
    # a grep over echolot's own output is a look at the trace, not at the
    # tree — it was counted as the cleanup grep on a real hunt, and its rows
    # of marker names read as markers left behind
    bash(s, 708, cwd, "su_names_grep",
         "echolot names out/x.perfetto-trace -c echolot.yml --top 400 | grep AGENTTMP_",
         "| AGENTTMP_load | 1 | 12.0 | main | — |")
    # the cleanup grep, wrapped in the agent's own labels: the label carries
    # the prefix and is not a hit, the exit line says clean
    bash(s, 710, cwd, "su_grep",
         "echo \"=== AGENTTMP_ in sources ===\"; grep -rn AGENTTMP_ app/src benchmark/src; "
         "echo \"exit=$? (1 = clean)\"",
         "=== AGENTTMP_ in sources ===\nexit=1 (1 = clean)")
    MSG[0] += 1
    # a long conclusion, Cleanup and Confidence past the fourth kilobyte, the
    # suggestion under a Russian heading: every field must still be found
    s.append(assistant(720, cwd, [{"type": "text", "text":
             "Place: Foo.kt:12\nEvidence: main_thread_block 120 ms\nMechanism: sync IO\n"
             + "the mechanism, at length: the file is read on the main thread\n" * 80
             + "## Что чинить\nmove it\nConfidence: high\n"
             + "Отброшено: gc_pressure, 8 ms\n"
             + "Ещё измерено: AGENTTMP_read 41 ms\nCleanup: removed"}], output_tokens=400))
    (pdir / SESSION / "subagents" / f"agent-{AGENT}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in s) + "\n", encoding="utf-8")
    return pdir


OTHER = "0f0f0f0f-1111-4111-8111-111111111111"   # a session working beside this one


def run_log(project: Path) -> None:
    """The project's run log, as two sessions working in it at once left it.

    Another session's `analyze` failed at the very second this session's
    started, and its `collect` ran while this one hunted: matched by time,
    the first gave this session's call its exit code and both were read as
    this session's runs (#543). One line carries no session id, as an older
    echolot wrote it, and is matched by time as before.

    And the reports: this session's first `analyze` ran on a window whose
    end anchor matched nothing, and the last one's report — still on disk,
    the run's own — says the app drew no frame in it. Both exited 0 (#545).
    """
    report = project / ".echolot" / "out" / "report.json"
    report.parent.mkdir(parents=True)
    report.write_text(json.dumps({"window": {"duration_ms": 3000, "drawn": {"count": 0}},
                                  "summary": {"fired_ids": []}}), encoding="utf-8")
    (project / ".echolot" / "out" / "report.md").write_text("# Marker Report\n" * 40,
                                                           encoding="utf-8")
    written = (T0 + timedelta(seconds=1600)).timestamp()
    os.utime(report, (written, written))

    def line(t, cmd, exit_code=0, ms=1000, session=SESSION, **facts):
        row = {"ts": (T0 + timedelta(seconds=t)).isoformat(timespec="seconds"),
               "cmd": cmd, "argv": [cmd], "cwd": str(project), "exit": exit_code,
               "ms": ms, "version": "0.17.0"}
        if session:
            row.update(session=session, agent="claude-code")
        if facts:
            row["facts"] = facts
        return row

    rows = [
        line(5, "doctor", checks=12, failed=[]),
        line(120, "analyze", exit_code=3, session=OTHER),
        line(121, "analyze", ms=25000, start_anchor_matches=1, end_anchor_matches=0,
             window_ms=41000, drawn=320, report=str(report)),
        line(170, "doctor", session=None, checks=12, failed=[]),
        line(500, "collect", ms=60000, session=OTHER),
        line(1581, "analyze", ms=25000, start_anchor_matches=1, end_anchor_matches=1,
             window_ms=3000, report=str(report)),
    ]
    rows[1]["error"] = "another session's analyze failed"
    log = project / recorder.LOG_FILE
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


@pytest.fixture(scope="module")
def reflected(tmp_path_factory):
    """One transcript, one reflect run, one report — read by every check below."""
    root = tmp_path_factory.mktemp("reflect")
    project = root / "app-project"
    project.mkdir()
    # A source under the allowed root with no marker in it: what the tree
    # check reads, and what "clean" is measured against.
    (project / "app/src/main/kotlin").mkdir(parents=True)
    (project / "app/src/main/kotlin/Foo.kt").write_text(
        "class Foo {\n    fun load() {}\n}\n", encoding="utf-8")
    (project / "echolot.yml").write_text(
        "project:\n  process: app\n  source_root: app/src/main/kotlin\n"
        "scenario:\n  name: checkout\n"
        "loop:\n  max_rounds: 3\n"
        "instrumentation:\n  allowed: [\"app/src/main\"]\n  temp_prefix: AGENTTMP_\n",
        encoding="utf-8")
    transcripts = build(root / "projects", project)
    run_log(project)

    here = os.getcwd()
    os.chdir(project)
    try:
        # The report itself goes to stdout; here only the verdict matters.
        # The run log has to be written — a check below reads reflect's own
        # line — whatever the shell running pytest exported (#277).
        with pytest.MonkeyPatch.context() as mp, \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            mp.delenv("ECHOLOT_NO_RECORD", raising=False)
            for var, _host in recorder._SESSION_ENV:
                mp.delenv(var, raising=False)
            code = main(["reflect", "--last", "--transcripts", str(transcripts),
                         "--project", str(project)])
    finally:
        os.chdir(here)
    check("reflect exits 0", code == 0, f"exit {code}")

    written = list((project / ".echolot" / "reflect").glob("*.json"))
    check("exactly one report was written", len(written) == 1, str(written))
    return json.loads(written[0].read_text(encoding="utf-8")), project


def test_the_reader_found_every_planted_event(reflected):
    """Transcript in, normalised session out, with nothing lost on the way."""
    report, project = reflected
    src = report["source"]
    expect(src["model"] == "claude-fable-5", "model read from assistant rows")
    expect(src["agent_version"] == "2.1.0", "agent version read")
    expect(src["git_branch"] == "main", f"HEAD is not a branch: {src['git_branch']}")
    calls = report["echolot_calls"]
    expect(len(calls) == 16,
           f"16 echolot calls; prose about the tool is not one, got {len(calls)}")
    subs = sorted(c["sub"] for c in calls)
    expect(subs.count("analyze") == 8 and subs.count("doctor") == 3 and subs.count("names") == 2
           and subs.count("init") == 1, f"subcommands: {subs}")
    expect(report["conclusion"]["text"].startswith("Done."),
           f"the main context's last word is the conclusion: {report.get('conclusion')}")
    # `echolot calibrate` inside a heredoc body is text, not a call
    expect(subs.count("calibrate") == 2, f"heredoc mention not counted as a call: {subs}")
    # the agent's own python traceback after a clean analyze is not echolot's
    py = next(c for c in calls if "r['detectors'].items()" in c["command"])
    expect(not py["traceback"] and py["exit"] == 0, f"inline python traceback not echolot's: {py}")
    doc = next(c for c in calls if c["sub"] == "doctor" and c["agent"] == "main")
    expect(doc["argv"] == "", f"redirect stripped from argv: {doc['argv']!r}")
    # one Bash line, two invocations: the skipped one has no exit and no
    # duration, the one that ran keeps the line's numbers and says it shares
    pair = [c for c in calls if c["config"] == f"{scratch(project)}/frames.yml"]
    expect(len(pair) == 2 and all(c["shared"] == 2 for c in pair), f"pair of analyze calls: {pair}")
    skipped = [c for c in pair if not c["ran"]]
    ran = [c for c in pair if c["ran"]]
    expect(len(skipped) == 1 and "before" in skipped[0]["argv"] and skipped[0]["exit"] is None
           and skipped[0]["duration_s"] is None and skipped[0]["shell_error"],
           f"the glob that missed names the skipped call: {skipped}")
    expect(len(ran) == 1 and "after" in ran[0]["argv"] and ran[0]["exit"] == 0
           and ran[0]["duration_s"] == 27.0 and not ran[0]["shell_error"],
           f"the other one ran: {ran}")
    expect(len(report["questions"]) == 1, "one question")
    q = report["questions"][0]
    expect(q["recommended"] == "Cold start (Recommended)" and q["chosen"] == "Checkout",
           f"recommended/chosen: {q}")
    expect(q["answered_after_s"] == 60.0, f"answered after 60 s, got {q['answered_after_s']}")
    expect(len(report["hunts"]) == 1, "one subagent")
    h = report["hunts"][0]
    expect(h["type"] == "perf-hunter" and h["id"] == AGENT, f"subagent linked by agentId: {h['id']}")
    expect(h["rounds"] == 2 and h["re_records"] == 1, f"rounds/re-records: {h['rounds']}/{h['re_records']}")
    expect(all(h["conclusion_fields"].values()), f"conclusion fields: {h['conclusion_fields']}")
    expect(h["confidence"] == "high", f"confidence: {h['confidence']}")
    expect(h["prompt_mentions"] == {"traces": True, "regression": True, "since_change": False},
           f"prompt mentions: {h['prompt_mentions']}")
    expect(h["duration_s"] and 700 <= h["duration_s"] <= 760, f"subagent duration: {h['duration_s']}")
    e = report["entry"]
    expect(e["skills_loaded"] == ["echolot"], f"skills loaded: {e['skills_loaded']}")
    expect(e["interruptions"] == 1, "one interruption")
    expect([x["command"] for x in e["slash_commands"]] == ["/echolot", "/echolot-setup", "/echolot-hunt"],
           f"slash commands: {e['slash_commands']}")
    expect(e["slash_before_first_call"] == 2, f"slash commands before the first call: {e}")
    expect(e["slash_in_entry"] == 2, f"slash commands in the entry window: {e}")
    # streaming usage: max per message (250, not 3 and not 253), one count per
    # message id, main and subagent kept apart
    um = report["cost"]["usage_main"]
    expect(um["output"] == 250 + 100 * 22, f"main output tokens: {um['output']}")
    us = report["cost"]["usage_subagents"]
    expect(us["output"] == 400 + 100 * 19, f"subagent output tokens: {us['output']}")


def test_every_planted_signal_fired(reflected):
    """Each signal must fire exactly where the transcript plants its cause."""
    report, project = reflected
    sig = {x["id"]: x for x in report["signals"]}
    h = report["hunts"][0]
    frames, hunt = shown(scratch(project) / "frames.yml"), shown(scratch(project) / "hunt.yml")

    expect(sig.get("doctor_first", {}).get("severity") == "ok", "doctor_first ok")
    expect(sig.get("trace_opened_directly", {}).get("severity") == "ok",
           "a document about trace_processor is not an opened trace")
    # The transcript plants three genuine slicings — an inline python that
    # loads report.json in the main context, and two in the subagent — and one
    # document that merely mentions it. Only the three are rows.
    sliced = sig.get("report_sliced_by_hand", {}).get("rows", [])
    expect(len(sliced) == 3, f"the three real slicings, and not the document: {sliced}")
    expect(all("notes.md" not in str(r.get("command", "")) for r in sliced),
           f"a document about report.json is not report.json cut up: {sliced}")
    # One row, for the one write to the project's own config. The count is
    # what the claim rests on: `config_writes` records the name it searched
    # for rather than the path it found, so asserting that no row says
    # "example" would hold however wrong the matching got.
    by_hand = sig.get("thresholds_by_hand", {}).get("rows", [])
    expect(len(by_hand) == 1,
           f"echolot.yml.example is not the project's config: {by_hand}")
    expect(sig.get("loop_in_main_context", {}).get("severity") == "ok", "loop stayed in subagent")
    expect(sig.get("rounds_over_max", {}).get("severity") == "ok", "rounds within max")
    expect(sig.get("conclusion_shape", {}).get("severity") == "ok", "conclusion shape ok")
    x = sig.get("cleanup_balance")
    expect(x and x["severity"] == "ok" and "carries no temporary marker" in x["title"]
           and "through the shell" in x["why"], f"cleanup ok, read off the tree: {x}")
    inst = report["instrumentation"]
    expect(inst["files"].get("app/src/main/kotlin/Baz.kt", {}).get("shell") == 2
           and inst["shell_edits"] == 2 and inst["cleanup_grep_clean"] is True,
           f"shell edits seen per file, the labelled grep read as clean: {inst}")
    expect(inst["cleanup_grep_after_last_edit"] == 1,
           f"`echolot names | grep` is not a cleanup grep: {inst}")
    expect(inst["tree"]["checked"] and inst["tree"]["files"] == [], f"the tree was read: {inst['tree']}")
    x = sig.get("edits_outside_allowed")
    expect(x and x["severity"] == "warn" and len(x["rows"]) == 2 and
           all("Bench.kt" in r["file"] for r in x["rows"]), f"edits outside allowed: {x}")
    x = sig.get("instrumentation_prefix")
    expect(x and x["severity"] == "warn" and x["rows"][0]["file"].endswith("Bar.kt"),
           f"unprefixed tracing call: {x}")
    x = sig.get("config_bypassed")
    expect(x and x["severity"] == "warn" and any(r["config"] == hunt for r in x["rows"]),
           f"config bypassed: {x}")
    rows = x["rows"] if x else []
    # the heredoc and the sed redirect are reported by the yaml path, not by
    # the first hundred characters of the command
    expect(sorted(r["config"] for r in rows if r["sub"] == "Bash redirect")
           == sorted([frames, hunt]), f"configs written from Bash: {rows}")
    # the analyze that zsh skipped did not run on anything: one row, not two
    expect(sum(1 for r in rows if r["sub"] == "analyze" and r["config"] == frames) == 1,
           f"skipped analyze not counted as a bypass: {rows}")
    x = sig.get("report_sliced_by_hand")
    expect(x and len(x["rows"]) == 3, f"report sliced by hand three times: {x}")
    x = sig.get("help_lookups")
    expect(x and len(x["rows"]) == 1, f"one help lookup: {x}")
    x = sig.get("bypass_tools")
    expect(x and x["rows"][0]["kind"] == "gradle", f"gradle bypass: {x}")
    # the gradle run through the MCP shell tool counts too: 1 in the subagent,
    # 2 in main (one MCP, one Bash)
    expect(x and x["rows"][0]["count"] == 3 and "main" in x["rows"][0]["agents"],
           f"MCP shell seen as shell: {x}")
    x = sig.get("baseline_lost")
    expect(x and x["severity"] == "warn" and len(x["rows"]) == 2, f"baseline lost twice: {x}")
    if x and len(x["rows"]) == 2:
        sub_row, main_row = x["rows"]
        expect(sub_row["agent"].startswith("sub:") and "no copy" in sub_row["note"],
               f"subagent re-recorded over the analyzed set: {sub_row}")
        expect(main_row["agent"] == "main" and "inside the build tree" in main_row["note"]
               and "build/out_before_fix" in main_row["note"]
               and main_row["traces_before"] == "build/out",
               f"main renamed the traces inside build/: {main_row}")
        # the re-record after `cp *.perfetto-trace .echolot/traces/before/` is not a row
        expect(all("12:27:00" not in r["ts"] for r in x["rows"]),
               f"a copied-out baseline is not a loss: {x['rows']}")
    x = sig.get("echolot_failures")
    # "shell (no run recorded)": the run log is there and holds no line for
    # it, which says the same thing twice
    expect(x and x["severity"] == "info" and x["rows"][0]["where"].startswith("shell"),
           f"shell failure classified: {x}")
    # the skipped analyze is a shell failure too, even though the Bash tool
    # itself reported success — and the analyze another session failed at
    # the same second is no failure of this one
    expect(x and len(x["rows"]) == 2 and x["rows"][1]["sub"] == "analyze"
           and x["rows"][1]["where"].startswith("shell") and x["rows"][1]["exit"] is None,
           f"glob miss classified as shell failure: {x}")
    x = sig.get("retries")
    expect(x and x["rows"][0]["sub"] == "calibrate", f"calibrate retry: {x}")
    expect(x and x["rows"][0]["between"] == "local.yml written",
           f"what changed between the attempts: {x['rows'][0] if x else x}")
    x = sig.get("agent_reported_bugs")
    expect(x and len(x["rows"]) == 1 and "затёр" in x["rows"][0]["said"]
           and x["rows"][0]["agent"] == "main", f"the agent's own words are quoted: {x}")
    x = sig.get("agent_prompt_gaps")
    expect(x and x["rows"][0]["missing"] == "since_change", f"prompt gap: {x}")
    x = sig.get("entry_fumbling")
    expect(x is not None, "entry fumbling (an interruption in the entry window)")
    x = sig.get("long_gaps")
    expect(x and any(r["seconds"] >= 300 for r in x["rows"]), f"the gradle wait is a gap: {x}")
    whys = {r["after"].split(":", 1)[0]: r["why"] for r in x["rows"]} if x else {}
    expect(whys.get("Agent") == "a subagent was running", f"the gap after a launch is the subagent: {whys}")
    expect(any(r["why"] == "collect, gradle or the device" for r in x["rows"]),
           f"the gradle wait is named as such: {x['rows'] if x else x}")
    # what fed the subagent's window: one source read, most of the chars,
    # before the first instrumentation edit
    w = h["window"]
    src = w["by_activity"].get("source reading") or {}
    expect(src.get("calls") == 1 and src.get("share", 0) >= 20
           and w["source_reads_before_first_edit"] == 1
           and w["by_activity"]["echolot"]["calls"] >= 4,
           f"window mix: {w}")
    x = sig.get("code_read_by_hand")
    expect(x and x["rows"][0]["source reads"] == 1 and x["rows"][0]["agent"] == "perf-hunter",
           f"code read by hand: {x}")

    # the config write through the python heredoc is seen: thresholds after
    # calibrate, from the shell
    x = sig.get("thresholds_by_hand")
    expect(x and x["severity"] == "info" and x["rows"][0]["tool"] == "shell",
           f"shell-written thresholds after calibrate: {x}")
    expect(any(m["label"] == "shell wrote echolot.yml" for m in report["timeline"]),
           "config write from the shell is a milestone")
    # the hunt.yml analyze came after echolot.yml was written: a bypass,
    # not a setup draft
    x = sig.get("config_bypassed")
    expect(x and all(r.get("phase") == "after setup" for r in x["rows"]),
           f"config bypass phase: {x}")


def test_a_session_working_beside_this_one_is_not_read_as_this_one(reflected):
    """Two sessions in one checkout, one run log, the same seconds (#543)."""
    report, _ = reflected
    runs = report["runs_recorded"]
    expect(all(r.get("session") in (SESSION, None) for r in runs),
           f"no line of the other session is among this one's runs: {runs}")
    expect(report["runs_by"] == {"by_session": 3, "by_time": 1, "other_sessions": 2},
           f"three by id, the old line by time, two of the other session left out: "
           f"{report['runs_by']}")
    first = next(c for c in report["echolot_calls"]
                 if c["sub"] == "analyze" and c["ts"].endswith("12:02:00.000Z"))
    expect((first["recorded"] or {}).get("session") == SESSION and first["exit"] == 0,
           f"the call took its own line, not the other session's failure a second "
           f"nearer: {first['recorded']}")
    doctor = next(c for c in report["echolot_calls"]
                  if c["sub"] == "doctor" and c["agent"] != "main")
    expect(doctor["recorded"] and "session" not in doctor["recorded"],
           f"a line without an id is still matched by time: {doctor['recorded']}")


def test_a_report_that_was_not_the_scenario_raises_a_signal(reflected):
    """An `analyze` that exited 0 on a window that was not the scenario's (#545)."""
    report, _ = reflected
    sig = {x["id"]: x for x in report["signals"]}
    x = sig.get("report_not_the_scenario")
    expect(x and x["severity"] == "warn" and len(x["rows"]) == 2,
           f"two analyze runs: the whole-trace window, the round with no frame: {x}")
    if not x or len(x["rows"]) != 2:
        return
    anchor, dead = x["rows"]
    expect("end anchor matched nothing" in anchor["said"] and anchor["round"] == "0m10s"
           and "read back 1×" in anchor["seen"],
           f"read off the run's line; the agent cut the report up and went on: {anchor}")
    expect("drew no frame" in dead["said"] and dead["report"].startswith("this run's")
           and dead["seen"].startswith("printed "),
           f"read off the report, which is still the run's own: {dead}")
    reps = [r for r in report["reports"] if r["agent"] == "main" and r["recorded"]]
    expect([r["on_disk"] for r in reps] == ["a later run's", "this run's"],
           f"the first run's report was written over and is not read for it: {reps}")
    md = render_md(report)
    expect("## Reports the session built" in md and "carry this session's id" in md,
           "the page shows the reports and how the runs were told apart")


def test_the_signals_with_nothing_planted_stayed_quiet(reflected):
    """Silence is a result too, and a signal that fires anyway is noise."""
    report, _ = reflected
    sig = {x["id"]: x for x in report["signals"]}

    for quiet in ("context_hogs",):
        expect(quiet not in sig, f"{quiet} must not fire: {sig.get(quiet)}")
    # the harness's own notices are friction, not echolot's failures
    x = sig.get("env_friction")
    kinds = {r["kind"] for r in x["rows"]} if x else set()
    expect({"denied by the agent's harness", "moved to the background by the harness"} <= kinds,
           f"the harness's notices are filed as friction: {x}")
    x = sig.get("echolot_failures")
    expect(x and all("classifier" not in r["head"] and "background" not in r["head"] for r in x["rows"]),
           f"and not as echolot failures: {x}")


def test_allowed_roots_are_globs_and_the_tree_is_read(tmp_path):
    """`domain/*/src/main` covers `domain/base/src/main/…`, and the tree says
    what is there — all of it, `allowed` or not (#838)."""
    from echolot.mark import Markers
    from echolot.reflect import facts
    m = Markers(tmp_path, allowed=["domain/*/src/main", "app/src/main"])
    expect(m.allowed("domain/base/src/main/java/X.kt"), "a glob segment matches a module")
    expect(m.allowed("app/src/main/kotlin/X.kt"), "a plain root still works")
    expect(not m.allowed("benchmark/src/main/java/B.kt"), "outside stays outside")
    src = tmp_path / "feature/x/src/main/kotlin"
    src.mkdir(parents=True)
    (src / "A.kt").write_text('fun a() { trace("AGENTTMP_a") {} }\n', encoding="utf-8")
    (src / "B.kt").write_text("fun b() {}\n", encoding="utf-8")
    got = facts.tree_check(tmp_path, "AGENTTMP_", ["feature/*/src/main"])
    expect(got["checked"] and got["files"] == ["feature/x/src/main/kotlin/A.kt"] and not got["outside"],
           f"the file that carries the prefix is named: {got}")
    got = facts.tree_check(tmp_path, "AGENTTMP_", ["app/src/main"])
    expect(got["files"] == ["feature/x/src/main/kotlin/A.kt"]
           and got["outside"] == ["feature/x/src/main/kotlin/A.kt"],
           f"outside the allowed roots it is read too, and said to be outside: {got}")
    expect(facts.tree_check(None, "AGENTTMP_", []) == {"checked": False, "files": []},
           "no project, no check — and it says so")


def test_the_grep_verdict_reads_hits_not_labels():
    from echolot.reflect.facts import _grep_verdict as v
    expect(v("=== AGENTTMP_ in sources ===\nexit=1 (1 = clean)", "AGENTTMP_") is True, "a label is not a hit")
    expect(v("app/src/main/kotlin/Foo.kt:12:    trace(\"AGENTTMP_load\") {", "AGENTTMP_") is False,
           "a grep line is")
    expect(v("0", "AGENTTMP_") is True and v("3", "AGENTTMP_") is False, "a count is a count")
    expect(v("", "AGENTTMP_") is True, "nothing printed is clean")
    expect(v("AGENTTMP_ leftovers:\n(none)", "AGENTTMP_") is None or v("AGENTTMP_ leftovers:\n(none)", "AGENTTMP_") is True,
           "a prose line with the prefix is not read as a hit")


def test_the_recorder_logged_the_reflect_run(reflected):
    """The tool's own flight recorder, which no transcript can vouch for."""
    _, project = reflected

    log = project / recorder.LOG_FILE
    runs = recorder.read(log)
    reflects = [r for r in runs if r.get("cmd") == "reflect"]
    check("a line for the reflect run itself", reflects, "none in the log")
    r = reflects[-1]
    check("the line carries exit, duration and argv",
          r.get("exit") == 0 and "ms" in r and "argv" in r, r)
    check("and the facts reflect attached to it",
          (r.get("facts") or {}).get("sessions") == 1, r.get("facts"))


def test_the_same_transcript_in_the_tools_own_checkout_is_not_judged_as_a_hunt(
        tmp_path_factory):
    """The transcript above, read as a session that was building echolot.

    Everything the fixture plants is still there; the only difference is a
    `pyproject.toml` naming echolot and no `collect` or `hunt` among the
    calls. The protocol signals fire in the run above and must not fire here:
    every one of them is a rule for a hunt, and a session spent writing
    detectors breaks them by definition.

    Checked against a transcript rather than a log, because from a log those
    signals are skipped anyway for want of a source, and a test that cannot
    tell the two reasons apart proves nothing about either.
    """
    root = tmp_path_factory.mktemp("building")
    project = root / "echolot"
    project.mkdir()
    (project / "pyproject.toml").write_text(
        '[project]\nname = "echolot"\nversion = "0.6.0"\n', encoding="utf-8")
    transcripts = build(root / "projects", project)

    here = os.getcwd()
    os.chdir(project)
    try:
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            code = main(["reflect", "--last", "--transcripts", str(transcripts),
                         "--project", str(project)])
    finally:
        os.chdir(here)
    expect(code == 0, f"reflect exits 0, got {code}")

    written = list((project / ".echolot" / "reflect").glob("*.json"))
    report = json.loads(written[0].read_text(encoding="utf-8"))

    expect(bool(report["context"]["building"]), "the session is named as a build")
    held = set(report["summary"]["skipped_ids"])
    for rule in ("trace_opened_directly", "config_bypassed", "doctor_first",
                 "cleanup_balance", "conclusion_shape"):
        expect(rule in held, f"{rule} is a rule for a hunt and is held back")

    fired = {s["id"] for s in report["signals"] if s["severity"] != "skip"}
    expect("trace_opened_directly" not in fired,
           "no warning about a rule that does not apply")


# ---------------------------------------------------------------------------
# The shapes behind the false warnings (#547)
#
# On one day's three sessions, three of reflect's eight warnings were right,
# and the most frequent were the false ones: `doctor_first` three times, all
# false, `trace_opened_directly` twice, one false, `conclusion_shape` once,
# false. Each cause was fixed on its own (#529, #540, #541, #542, #544), and
# each with a test of its own piece — none of them through the transcript a
# real session leaves, read the way `reflect` reads it. This is that session:
# every shape planted once, beside the one shape among them that is a real
# warning, and a verdict for every signal.

SHAPES = "fedcba98-2222-4222-8222-222222222222"
SHAPES_AGENT = "b2c3d4e5f6a7b8c9d"
SHAPES_T = 3 * 3600     # three hours after the first session, the same day
SHAPES_BRIEF = ("Investigation #3. Traces: .echolot/traces/cold_000.perfetto-trace. "
                "Regressed: cold start 640 ms, it was 410 ms. After: commit 1a2b3c. "
                "Return Place / Evidence / Mechanism / Suggestion / Confidence / "
                "Ruled out / Also measured / Cleanup.")
SHAPES_CONCLUSION = ("Place: Store.kt:40\nEvidence: main_thread_block 212 ms\n"
                     "Mechanism: a sync read on the main thread (inferred)\n"
                     "Suggestion: move the read off the main thread\n"
                     "Confidence: medium — one round of markers\n"
                     "Ruled out: gc_pressure, 8 ms\nAlso measured: AGENTTMP_read 41 ms\n"
                     "Cleanup: temporary instrumentation removed")


def batch(rows, t, cwd, uid, commands, output, dt=1.0):
    """Several shell commands in one call of a batch MCP tool (#542)."""
    MSG[0] += 1
    rows.append(assistant(t, cwd, [tool_use(
        uid, "mcp__plugin_context-mode_context-mode__ctx_batch_execute",
        {"commands": [{"label": c.split()[1], "command": c} for c in commands]})]))
    rows.append(tool_result(t + dt, cwd, uid, output))


def build_shapes(root: Path, project: Path) -> Path:
    """A hunt whose every shape once raised a warning it did not deserve."""
    cwd = str(project)
    pdir = root / cwd.replace("/", "-")
    (pdir / SHAPES / "subagents").mkdir(parents=True, exist_ok=True)

    def at(t: float) -> float:
        return SHAPES_T + t

    def own(rows: list[dict]) -> list[dict]:
        for r in rows:
            r["sessionId"] = SHAPES
        return rows

    m: list[dict] = []
    m.append(user_text(at(0), cwd, "<command-message>echolot-hunt</command-message>\n"
                                    "<command-name>/echolot-hunt</command-name>"))
    # Text handed to another command, not a call: the repository's name in
    # `gh -R`, a next step said by `echo` (#529).
    bash(m, at(5), cwd, "sh_gh", "gh issue view 12 -R owner/echolot --json title,body",
         '{"title": "cold start"}')
    bash(m, at(7), cwd, "sh_echo", 'echo "next: echolot collect -n 3 --hunt 3"',
         "next: echolot collect -n 3 --hunt 3")
    # The host refused the first Agent call, quoting the brief back — with
    # the eight fields in it. No run of the subagent, and no conclusion
    # (#541).
    MSG[0] += 1
    m.append(assistant(at(10), cwd, [tool_use("sh_refused", "Agent", {
        "subagent_type": "perf-hunter", "description": "Find the cause",
        "prompt": SHAPES_BRIEF})]))
    m.append(tool_result(at(11), cwd, "sh_refused",
                         "A hook changed this call's input after auto mode reviewed it. "
                         f"Input was: {SHAPES_BRIEF}", is_error=True))
    # The second one ran, in the background, and hands its answer back
    # through SubagentHandback; the main context hears "not reported yet"
    # twice in the meantime (#540).
    MSG[0] += 1
    m.append(assistant(at(15), cwd, [tool_use("sh_agent", "Agent", {
        "subagent_type": "perf-hunter", "description": "Find the cause",
        "prompt": SHAPES_BRIEF})]))
    m.append(tool_result(at(16), cwd, "sh_agent", "Async agent launched", tur={
        "isAsync": True, "status": "async_launched", "agentId": SHAPES_AGENT}))
    for t in (600, 1200):
        m.append(user_text(at(t), cwd,
                 f"<task-notification>\n<task-id>{SHAPES_AGENT}</task-id>\n"
                 f"<result>This agent has not reported yet: it is waiting on its own "
                 f"background work and will deliver its report through "
                 f"SubagentHandback when that finishes.</result>\n</task-notification>"))
    # A listing of the traces is no opening of one.
    bash(m, at(1700), cwd, "sh_ls", "ls -la .echolot/traces/*.perfetto-trace",
         "-rw-r--r--  1 user  staff  41943040 cold_000.perfetto-trace")
    # And the one real warning: a script written through a heredoc, then run
    # on a trace (#529). Its queries say what the agent went looking for.
    bash(m, at(1710), cwd, "sh_script",
         "cat > verify.py <<'EOF'\n"
         "import sys\nfrom perfetto.trace_processor import TraceProcessor\n"
         "tp = TraceProcessor(trace=sys.argv[1])\n"
         "# the numbers from the report, checked\n"
         "rows = tp.query(\"select s.ts, s.dur from slice s join thread_track t "
         "on s.track_id = t.id where s.name = 'inflate'\")\n"
         "waits = tp.query('''SELECT state, dur FROM thread_state WHERE utid = 1''')\n"
         "EOF", "")
    bash(m, at(1715), cwd, "sh_run", "python3 -I verify.py .echolot/traces/cold_000.perfetto-trace",
         "inflate 212 ms", dt=8.0)
    MSG[0] += 1
    m.append(assistant(at(1740), cwd, [{"type": "text", "text":
             "Done: the read in Store.kt:40 runs on the main thread; the hunter's "
             "answer is above."}]))
    (pdir / f"{SHAPES}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in own(m)) + "\n", encoding="utf-8")

    s: list[dict] = []
    s.append(user_text(at(17), cwd, SHAPES_BRIEF))
    bash(s, at(20), cwd, "sb_guide", "echolot guide loop", "# The loop\n…")
    # A batch tool's commands, each a call of its own (#542): two help
    # lookups before the first use of either command, then a round.
    batch(s, at(30), cwd, "sb_help",
          ["echolot mark --help", "echolot anr --help"], "usage: echolot mark …")
    batch(s, at(40), cwd, "sb_round",
          ["echolot mark --apply", "echolot collect -n 3 --hunt 3",
           "echolot analyze .echolot/traces/*.perfetto-trace --hunt 3"],
          "markers placed\n3 runs recorded\n# Marker Report", dt=330.0)
    MSG[0] += 1
    s.append(assistant(at(1500), cwd, [{"type": "text", "text":
             "Waiting for the build to finish before the next round."}]))
    MSG[0] += 1
    s.append(assistant(at(1560), cwd, [tool_use("sb_back", "SubagentHandback",
                                                {"message": SHAPES_CONCLUSION})]))
    (pdir / SHAPES / "subagents" / f"agent-{SHAPES_AGENT}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in own(s)) + "\n", encoding="utf-8")
    return pdir


def shapes_log(project: Path) -> None:
    """The run log the hunt left: no doctor of its own, but one that passed
    twenty minutes before its first analyze, in a session of the person's
    (#544); its round, filed under investigation 3 and carrying its id."""
    def line(t, cmd, session=SHAPES, ms=1000, **facts):
        row = {"ts": (T0 + timedelta(seconds=SHAPES_T + t)).isoformat(timespec="seconds"),
               "cmd": cmd, "argv": [cmd], "cwd": str(project), "exit": 0, "ms": ms,
               "version": "0.17.0"}
        if session:
            row.update(session=session, agent="claude-code")
        if facts:
            row["facts"] = facts
        return row

    log = project / recorder.LOG_FILE
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        for row in (line(40 - 20 * 60, "doctor", session=OTHER, checks=12, failed=[]),
                    line(40, "mark"),
                    line(41, "collect", ms=300000, inside=3),
                    line(341, "analyze", ms=25000, inside=3, start_anchor_matches=1,
                         end_anchor_matches=1, window_ms=640)):
            f.write(json.dumps(row) + "\n")


# What every signal says about each session, `None` for silence. A signal
# added to SIGNALS without its verdict here fails the test below: a new
# signal, or a change to one, lands with its case (#547).
VERDICTS = {
    "entry_fumbling": "info", "agent_prompt_gaps": "info", "doctor_first": "ok",
    "trace_opened_directly": "ok", "loop_in_main_context": "ok", "guides_in_main": "ok",
    "rounds_over_max": "ok", "instrumentation_prefix": "warn", "edits_outside_allowed": "warn",
    "cleanup_balance": "ok", "conclusion_shape": "ok", "config_bypassed": "warn",
    "thresholds_by_hand": "info", "confirmed_changed": None, "baseline_lost": "warn",
    "report_sliced_by_hand": "info", "help_lookups": "info", "bypass_tools": "info",
    "agent_reported_bugs": "info", "echolot_failures": "info", "report_not_the_scenario": "warn",
    "retries": "info", "env_friction": "info", "code_read_by_hand": "warn", "long_gaps": "info",
    "context_hogs": None, "hook_refused": None,
}
SHAPES_VERDICTS = {
    "entry_fumbling": None, "agent_prompt_gaps": None,
    # A passing doctor in the run log twenty minutes before: #544.
    "doctor_first": "ok",
    # The script run on the trace, and nothing else — not `ls`: #529.
    "trace_opened_directly": "warn",
    "loop_in_main_context": "ok", "guides_in_main": "ok", "rounds_over_max": "ok",
    "instrumentation_prefix": None, "edits_outside_allowed": None, "cleanup_balance": None,
    # The answer through SubagentHandback, not the quoted brief: #540, #541.
    "conclusion_shape": "ok",
    "config_bypassed": None, "thresholds_by_hand": None, "confirmed_changed": None,
    "baseline_lost": None, "report_sliced_by_hand": None,
    # The batch's two help lookups: #542.
    "help_lookups": "info",
    "bypass_tools": None, "agent_reported_bugs": None, "echolot_failures": None,
    "report_not_the_scenario": None, "retries": None,
    # The refused Agent call is the host's friction, not a run: #541.
    "env_friction": "info",
    "code_read_by_hand": None, "long_gaps": "info", "context_hogs": None,
    # No hook ran in it: a session from before the hook (#1064).
    "hook_refused": None,
}


@pytest.fixture(scope="module")
def shapes(tmp_path_factory):
    """The session of shapes beside the first one, read by `--session`."""
    root = tmp_path_factory.mktemp("shapes")
    project = root / "app-project"
    (project / "app/src/main/kotlin").mkdir(parents=True)
    (project / "app/src/main/kotlin/Store.kt").write_text("class Store\n", encoding="utf-8")
    (project / "echolot.yml").write_text(
        "project:\n  process: app\n  source_root: app/src/main/kotlin\n"
        "scenario:\n  name: cold\n"
        "instrumentation:\n  allowed: [\"app/src/main\"]\n  temp_prefix: AGENTTMP_\n",
        encoding="utf-8")
    transcripts = build_shapes(root / "projects", project)
    shapes_log(project)
    here = os.getcwd()
    os.chdir(project)
    try:
        with pytest.MonkeyPatch.context() as mp, \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            for var, _host in recorder._SESSION_ENV:
                mp.delenv(var, raising=False)
            code = main(["reflect", "--session", SHAPES[:8], "--transcripts", str(transcripts),
                         "--project", str(project)])
    finally:
        os.chdir(here)
    check("reflect exits 0 on the shapes", code == 0, f"exit {code}")
    return json.loads((project / ".echolot" / "reflect" / f"{SHAPES[:8]}.json")
                      .read_text(encoding="utf-8"))


def test_every_signal_has_a_verdict_on_both_sessions():
    """A signal is added with what it says about the planted sessions."""
    from echolot.reflect import signals
    names = {d.__name__ for d in signals.SIGNALS}
    check("every signal has a verdict on the first session", set(VERDICTS) == names,
          sorted(names ^ set(VERDICTS)))
    check("and on the session of shapes", set(SHAPES_VERDICTS) == names,
          sorted(names ^ set(SHAPES_VERDICTS)))


def _verdicts(report: dict) -> dict:
    sig = {x["id"]: x["severity"] for x in report["signals"]}
    return {name: sig.get(name) for name in VERDICTS}


def test_every_signal_says_what_it_should_on_the_first_session(reflected):
    report, _ = reflected
    got = _verdicts(report)
    wrong = {k: (got[k], v) for k, v in VERDICTS.items() if got[k] != v}
    check("each signal's verdict, warn to silence, is the one planted", not wrong,
          f"(got, expected): {wrong}")


def test_the_shapes_behind_the_false_warnings_read_as_what_they_are(shapes):
    got = _verdicts(shapes)
    wrong = {k: (got[k], v) for k, v in SHAPES_VERDICTS.items() if got[k] != v}
    check("each signal's verdict on the shapes is the one planted", not wrong,
          f"(got, expected): {wrong}")
    sig = {x["id"]: x for x in shapes["signals"]}
    calls = shapes["echolot_calls"]
    check("`gh -R owner/echolot` and an echo are no calls; each command of a batch is one",
          sorted(c["sub"] for c in calls)
          == ["analyze", "anr", "collect", "guide", "mark", "mark"],
          [c["command"][:60] for c in calls])
    analyze = next(c for c in calls if c["sub"] == "analyze")
    check("the batch's analyze took its own line of the log",
          (analyze["recorded"] or {}).get("session") == SHAPES, analyze["recorded"])
    check("one subagent, the one that ran: the refused call is none",
          [h["id"] for h in shapes["hunts"]] == [SHAPES_AGENT], shapes["hunts"])
    check("its answer is the hand-back, every field in it",
          all(shapes["hunts"][0]["conclusion_fields"].values())
          and shapes["hunts"][0]["confidence"] == "medium — one round of markers",
          shapes["hunts"][0]["conclusion_fields"])
    check("the doctor is the person's, twenty minutes before",
          "20 min" in sig["doctor_first"]["title"], sig["doctor_first"]["title"])
    opened = sig["trace_opened_directly"]
    check("the script run on the trace is the one row; the listing is none",
          [r["how"] for r in opened["rows"]] == ["ran verify.py, written to open the trace"],
          opened["rows"])
    check("and the advice names what its queries read",
          "`slice`, `thread_track`, `thread_state`" in opened["hint"], opened["hint"])
    kinds = {r["kind"] for r in sig["env_friction"]["rows"]}
    check("the refusal is the host's friction", "hook redirected the call" in kinds, kinds)
    check("the help advice names both lookups, before the first use, and the flag mark then took",
          "`mark --help` (then ran with `--apply`)" in sig["help_lookups"]["hint"]
          and "`anr --help`" in sig["help_lookups"]["hint"], sig["help_lookups"]["hint"])
