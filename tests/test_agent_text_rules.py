#!/usr/bin/env python3
"""Rules the agent texts state, held to the tool they describe (#274).

Each of these was an instruction an agent followed to a lost round or a dirty
tree: a marker form the module could not compile, a cleanup check that looked
at one module, a round recorded after the last analysis, a setup question
about numbers no command prints.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark  # noqa: E402
from tests.support import check  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LOOP = ROOT / "echolot" / "claude" / "agents" / "perf-hunter.md"
GUIDE_HUNT = ROOT / "echolot" / "guide" / "hunt.md"
HUNT_COMMAND = ROOT / "echolot" / "claude" / "commands" / "echolot-hunt.md"
SETUP_COMMAND = ROOT / "echolot" / "claude" / "commands" / "echolot-setup.md"
PLUGIN = ROOT / "plugins" / "echolot" / "skills"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _flat(path: Path) -> str:
    return " ".join(_read(path).split())


def test_the_marker_the_loop_writes_by_hand_is_what_mark_remove_deletes():
    """The form needs no dependency, is the same in Java, and every line of it
    goes with `echolot mark --remove`, beside the ones `--apply` wrote."""
    text = _read(LOOP)
    block = re.search(r"```kotlin\n(android\.os\.Trace\.beginSection.*?)```", text, re.S)
    check("the loop gives the framework's form", block, text)
    lines = [ln for ln in block.group(1).splitlines() if ln.strip() and ln.strip() != "…"]
    check("three lines around the body", len(lines) == 3, lines)
    check("each one is a line --remove deletes",
          all(mark.is_applied_line(ln) for ln in lines), lines)
    check("and the begin carries the prefix", "AGENTTMP_" in lines[0], lines)
    check("androidx.tracing is no longer the form to copy",
          'androidx.tracing.trace("AGENTTMP_' not in text, text)


def test_the_loop_keeps_suspension_points_out_of_a_section():
    flat = _flat(LOOP)
    check("a rule about suspend calls",
          "Never put a suspension point inside a section" in flat, flat)


def test_the_loop_stops_before_recording_a_round_nobody_analyses():
    text = _read(LOOP)
    limit = text.find("round == loop.max_rounds")
    record = text.find("re-record, round += 1")
    check("the limit is tested", limit >= 0, text)
    check("before the re-record", 0 <= limit < record, (limit, record))
    layer_doc = _read(ROOT / "docs" / "agent-layer.md")
    check("and the same in docs/agent-layer.md",
          0 <= layer_doc.find("round == loop.max_rounds") < layer_doc.find("re-record"),
          layer_doc)


def test_the_loop_says_bare_compare_takes_the_last_two_analyze_runs():
    flat = _flat(LOOP)
    check("the last two analyze runs", "last two `analyze` runs that are rounds" in flat, flat)
    check("that a look is left out, and the pair is named (#613)",
          "A look is left out" in flat and "names the two reports taken" in flat, flat)
    check("and how to pick the rounds after an extra one",
          "echolot hunt --show <n>" in flat, flat)


def test_every_cleanup_check_covers_the_checkout_and_the_untagged_half():
    """Markers may go into every path of `instrumentation.allowed`, C and C++
    under `src/main/cpp` among them (#1009), and the `endSection()` half of a
    pair carries the tag and not the prefix. The texts give the check
    `reflect` suggests, which greps the suffixes `mark.marker_files` reads."""
    from echolot.domains import NATIVE_EXT, SOURCE_EXT
    from echolot.reflect.signals import _cleanup_grep

    grep = _cleanup_grep("AGENTTMP_")
    check("the check greps every suffix the marker walk reads",
          all(f"--include='*{ext}'" in grep for ext in SOURCE_EXT + NATIVE_EXT), grep)
    for path in (LOOP, GUIDE_HUNT, HUNT_COMMAND):
        check(f"{path.name} gives the whole check", grep in _flat(path), path)
    for path in [*(ROOT / "echolot").rglob("*.md"), *(ROOT / "echolot").rglob("*.py"),
                 *PLUGIN.rglob("*.md")]:
        check(f"{path.relative_to(ROOT)} greps no single source root",
              "<source_root>" not in _read(path), path)


def test_a_hunt_takes_out_what_the_last_one_left_before_recording():
    for path in (GUIDE_HUNT, PLUGIN / "echolot-hunt" / "SKILL.md"):
        flat = _flat(path)
        check(f"{path.name} says to remove leftovers with mark --remove",
              "echolot mark --remove" in flat, flat)


def test_the_door_keeps_a_stale_layer_out_of_a_plugin_project():
    """`init --all` without `--for` keeps the saved choice and the layer, so
    Claude Code loads its skills beside the plugin's."""
    row = next(ln for ln in _read(PLUGIN / "echolot" / "SKILL.md").splitlines()
               if ln.startswith("| `init-force`"))
    check("init-force runs init for the plugin", "echolot init --for plugin" in row, row)
    check("and not init --all", "init --all" not in row, row)


def test_setup_asks_only_about_what_probe_prints_and_calibrates_collects_traces():
    text = _read(SETUP_COMMAND)
    check("no start times probe does not print", "@ 772 ms" not in text, text)
    check("the options carry max_ms", "max 867.65 ms" in text, text)
    check("calibrate reads the traces collect writes",
          "echolot calibrate .echolot/traces/<scenario>_iter*.perfetto-trace" in text, text)
    check("not a glob nothing matches", "run*.perfetto-trace" not in text, text)


def test_the_anr_guide_reads_the_lead_anr_prints():
    flat = _flat(ROOT / "echolot" / "guide" / "anr.md")
    check("the frames nearest to the app", "the frames nearest to the app" in flat, flat)
    check("the missing lock notes", "Who was holding what" in flat, flat)


def test_the_anr_texts_know_an_event_from_a_tool_holds_one_thread():
    """An agent holds a Crashlytics event from its tool, not the export; the
    texts say `anr` reads it, that it is one thread, and what to ask for when
    the question is a lock — in the words the report itself prints (#527)."""
    from echolot import anr
    from tests.test_anr_event import MAIN_IN_THE_APP, _event

    report = anr.parse(_event(MAIN_IN_THE_APP))
    printed = anr.render(report)
    door = _flat(ROOT / "echolot" / "claude" / "skills" / "echolot" / "SKILL.md")
    section = door[door.index("## When what arrived is an ANR"):door.index("## Reading the report")]
    for name, flat in (("the door's ANR section", section),
                       ("the anr guide", _flat(ROOT / "echolot" / "guide" / "anr.md")),
                       ("the loop", _flat(LOOP))):
        check(f"{name}: an event from a tool reads", "Crashlytics event" in flat, flat)
        check(f"{name}: one thread", "one thread" in flat, flat)
        check(f"{name}: the export is what to ask for on a lock",
              "console's export of that event" in flat, flat)
    for name, flat in (("the door", section), ("the guide",
                                               _flat(ROOT / "echolot" / "guide" / "anr.md"))):
        row = "The other threads, their states and their locks"
        check(f"{name} quotes the gap the report prints", row in flat and row in printed,
              printed)


# --- stale counts and keys (#275) -----------------------------------------------

REFS = ROOT / "echolot" / "claude" / "skills" / "echolot" / "references"


def test_the_loop_reads_calibration_with_cli_overrides_too():
    """`config+cli` is calibrated numbers with a flag on top, and a scenario's
    own `detectors:` is calibrated numbers too (#351)."""
    flat = _flat(LOOP)
    check("a source that names config or scenario counts as calibrated",
          "`detectors[].params_source` names `config` or `scenario`" in flat, flat)


def test_the_hunt_texts_let_collect_set_the_last_round_aside():
    for path in (LOOP, HUNT_COMMAND):
        flat = _flat(path)
        check(f"{path.name}: collect sets the round aside",
              ".echolot/traces/<scenario>-<stamp>/" in flat, flat)
        check(f"{path.name}: no hand copy into a directory of your own",
              ".echolot/traces/<round>/" not in flat and ".echolot/traces/<label>/" not in flat,
              flat)


def test_the_report_example_runs_every_shipped_detector():
    from echolot.analyze import DETECTOR_DIR
    from echolot.needs import debugging_only
    from echolot.tp import load_detectors
    detectors = load_detectors(DETECTOR_DIR)
    # An ordinary round's: the detectors of a debugging recording are left
    # out of it (#1387).
    ordinary = len(detectors) - len(debugging_only(detectors))
    text = _read(REFS / "report-schema.md")
    check("detectors_run is what an ordinary round runs",
          f'"detectors_run": {ordinary},' in text, ordinary)


def test_the_comparison_examples_carry_what_compare_writes():
    report_md, compare_md = _read(REFS / "report-compare.md"), _read(ROOT / "docs" / "compare.md")
    for name, text in (("report-compare.md", report_md), ("compare.md", compare_md)):
        check(f"{name}: the ratio as compare rounds it", '"ratio": 73.01' in text, name)
    check("report-compare.md: values and runs on both sides",
          report_md.count('"values": [ … ], "count": 1, "runs": "5/5"') == 2, report_md)


def test_the_report_reference_warns_where_the_report_does():
    from echolot import render
    key = render.BUDGET_LABELS[0][0]
    quiet = render._budget_lines({"window_ms": 100.0, "accounted_pct": 97.0, key: 97.0})
    loud = render._budget_lines({"window_ms": 100.0, "accounted_pct": 94.0, key: 94.0})
    check("97% passes in silence and 94% does not", len(loud) > len(quiet), (quiet, loud))
    flat = _flat(REFS / "report-window.md")
    check("the reference says 95%", "The report warns below 95%" in flat, flat)


def test_the_jit_thread_is_named_the_way_art_names_it():
    for path in [*(ROOT / "echolot").rglob("*.md"), *(ROOT / "echolot").rglob("*.sql")]:
        check(f"{path.relative_to(ROOT)}: no hyphenated JIT thread",
              "jit-thread-pool" not in _read(path), path)


def test_the_door_names_both_upgrades_the_tool_names():
    from echolot import layer
    flat = _flat(PLUGIN / "echolot" / "SKILL.md")
    for command in re.findall(r"`([^`]+)`", layer.UPGRADE):
        check(f"the door names {command}", command in flat, flat)


def test_the_guide_counts_its_warnings_and_names_both_readers():
    text = _read(ROOT / "echolot" / "guide" / "overview.md")
    check("no count that went stale", "Three things" not in text, text)
    finding = text.split("## From a finding to the code", 1)[1].split("\n## ", 1)[0]
    check("the outlier paragraphs sit under From a finding to the code",
          "`main_thread_outlier` is not `main_thread_block` again" in finding, finding)
    check("reflect reads Codex too",
          "Claude Code and Codex have a reader" in " ".join(text.split()), text)


def test_the_manual_recording_stops_instead_of_pulling_a_stale_trace():
    text = _read(REFS / "collect.md")
    check("the old trace is deleted first",
          "adb shell rm -f /data/misc/perfetto-traces/t.pftrace" in text, text)
    check("a perfetto that fails stops the script", "< /tmp/trace.cfg || exit 1" in text, text)
    check("the package reaches atrace_apps", 'atrace_apps: "$PKG"' in text
          and "<<'EOF'" not in text, text)


# --- who init sets up, who runs the loop, what detectors need (#247) ------------

DETECTORS_MD = ROOT / "docs" / "detectors.md"


def test_the_sample_detector_would_pass_the_check_on_shipped_ones():
    from tests.test_in_rows import _LIMIT_TAIL
    sample = re.search(r"```sql\n(-- @id: my_detector.*?)```", _read(DETECTORS_MD), re.S)
    check("the page opens with a sample detector", sample, DETECTORS_MD)
    check("which ends in its LIMIT", _LIMIT_TAIL.search(sample.group(1)), sample.group(1))
    # And holds the words `tests/test_explain.py` asks of a shipped one (#494).
    from echolot.tp import parse_header
    h = parse_header(sample.group(1))
    check("its threshold says what it means, in what unit",
          all(h.meanings[p] and h.units[p] for p in h.params), (h.units, h.meanings))
    check("and a line explains each column its query returns",
          list(h.columns) == ["location", "count", "total_ms", "max_ms", "detail"], h.columns)


def test_the_intervals_sample_stands_for_what_its_rows_count():
    """Whole slices for a row that counts whole slices, as gc_pressure does."""
    text = _read(DETECTORS_MD)
    block = re.search(r"```sql\n(ORDER BY .*?)```", text, re.S).group(1)
    gc = _read(ROOT / "echolot" / "sql" / "detectors" / "gc_pressure.sql")
    check("the sample's tail is gc_pressure's", "ORDER BY total_ms DESC" in block
          and "ORDER BY total_ms DESC" in gc, block)


def test_detectors_md_names_both_readers_of_claimed_name():
    flat = _flat(DETECTORS_MD)
    check("app_init reads _claimed_name too", "`repeated_work` and `app_init`" in flat, flat)
    check("no 'one detector with no mask'", "the one detector with no mask" not in flat, flat)
    check("the intervals item fails the build",
          "The first four things below fail the build" in flat, flat)


def test_the_main_thread_leaves_markers_to_the_loop():
    flat = _flat(GUIDE_HUNT)
    check("no mark --apply before the hand-off",
          "then `echolot mark --apply`, then one re-record" not in flat, flat)
    check("the brief carries it instead", "`Instrumentation: none`" in flat, flat)


def test_the_agent_layer_hands_the_loop_to_a_subagent_where_the_host_can():
    """The README said all three until it was cut to a first visit; the
    document it points to for agents without the plugin says them now."""
    flat = _flat(ROOT / "docs" / "agent-layer.md")
    check("a plain init finds only agents the project has",
          "writes a few lines into whatever the project shows evidence of" in flat, flat)
    check("Codex without the plugin is set up by name", "`--for …,codex` adds it" in flat, flat)
    check("the main context only where no subagent can start",
          "A client without one runs the loop in the main context" in flat, flat)


def test_every_text_lists_what_stands_on_thread_state():
    for path in (ROOT / "docs" / "collecting.md", REFS / "collect.md",
                 ROOT / "echolot" / "runner.py"):
        flat = _flat(path)
        check(f"{path.name}: io_wait goes silent too", "io_wait" in flat, path)


# --- stale counts, commands and keys in README, docs/ and the example (#248) ---

def test_every_lint_command_lints_what_ci_lints():
    # CI lints the whole tree (#1066), so a script added outside echolot/,
    # tests/ and action/ is read without a list to keep. Every text that tells
    # a person what to run gives the same root, and none still names directories.
    ci = _read(ROOT / ".github" / "workflows" / "checks.yml")
    runs = re.findall(r"run: (ruff check[^\n]*)", ci)
    check("CI lints the whole tree", runs == ["ruff check --output-format=github ."], runs)
    for path in ("CONTRIBUTING.md", ".github/pull_request_template.md",
                 "docs/publishing.md", "docs/ru/publishing.md"):
        commands = [c.strip() for c in re.findall(r"ruff check[^`\n#]*", _read(ROOT / path))]
        check(f"{path}: the root, the way CI lints it",
              commands and set(commands) == {"ruff check ."}, commands)


def test_the_example_config_lists_every_runner_and_project_key_the_code_reads():
    from echolot import runner
    text = _read(ROOT / "echolot.yml.example")
    check("project.mapping is there", "# mapping: " in text, text)
    for knob in runner.RECORDING_KNOBS:
        check(f"{knob} is among the knobs gradle mode ignores",
              knob in text.split("# mode: gradle", 1)[1].split("gradle_task", 1)[0], knob)
    check("the budget points at compare.md", 'docs/compare.md under "There is no performance gate'
          in " ".join(line.lstrip("# ") for line in text.splitlines()), text)


def test_the_comparison_example_has_the_sha_and_detail_compare_writes(tmp_path):
    from echolot.config import Config
    config = tmp_path / "echolot.yml"
    config.write_text("project:\n  process: app\n", encoding="utf-8")
    text = _read(ROOT / "docs" / "compare.md")
    sha = re.search(r'"config_sha": "([0-9a-f]+)"', text).group(1)
    check("as long as Config.sha", len(sha) == len(Config.load(config).sha), sha)
    check("detail on the row and both sides", text.count('"detail": "com.example.app"') == 3, text)


# --- several scenarios (#352) -----------------------------------------------------

def test_a_hunt_opens_on_the_scenario_its_question_is_about():
    """With several scenarios, the question picks one, the human settles it
    when the words cannot, and the investigation opens on it."""
    for path in (HUNT_COMMAND, GUIDE_HUNT, PLUGIN / "echolot-hunt" / "SKILL.md"):
        flat = _flat(path)
        check(f"{path.name}: the scenarios are read off status",
              "echolot status" in flat and "scenario" in flat, flat[:300])
        check(f"{path.name}: the investigation opens on one", "--scenario <name>" in flat,
              flat[:300])
    command = _flat(HUNT_COMMAND)
    check("the command asks when the words fit more than one",
          "when the words fit more than one, ask with `AskUserQuestion`" in command, command)
    # And proposes a scenario when they fit none, one scenario or several,
    # rather than hunting a scroll on the only scenario there is (#539).
    check("and proposes a new one when they fit none",
          "When the words fit none of the scenarios, propose adding one before anything is "
          "recorded" in command and "With one, the words still have to fit it" in command, command)
    check("and the agent is told which scenario the investigation is about",
          "which one the investigation is about" in command, command)


def test_the_loop_measures_the_investigations_scenario():
    flat = _flat(LOOP)
    check("its commands take it without the flag",
          "take it without `--scenario`" in flat and "the open investigation's" in flat, flat)
    check("and no other is passed", "Do not pass another" in flat, flat)


def test_setup_adds_a_scenario_and_keeps_the_one_there():
    text = _read(SETUP_COMMAND)
    check("a section for it", "## Adding a scenario" in text, text[-2000:])
    flat = " ".join(text.split())
    check("the old block moves under its own name, kept as it was",
          "keyed by its `name`, with `name` dropped and everything else kept as it is" in flat,
          flat[-2000:])
    check("the new one is probed by name", "echolot collect --scenario feed_scroll -n 1" in flat,
          flat[-2000:])
    # A command's journey begins with a tap or an intent, which the longest
    # slices never hold: its start is asked from the list made for it (#615).
    check("its start is asked from probe's start candidates",
          "from probe's \"Start candidates\"" in flat and "`deliverInputEvent*`" in flat,
          flat[-2000:])
    check("with where the window opens without one",
          "where it opens with no start" in flat, flat[-2000:])
    check("the plugin's setup points at it",
          "how to add a scenario" in _flat(PLUGIN / "echolot-setup" / "SKILL.md"))


def test_the_naming_reference_reads_compose_rows():
    """Compose's phases reach a report with nothing set up. The agent reading
    `Compose:recompose ×55, 224 ms` is told what the pass is, that its self
    time is the composables running with none of them named, how names get
    into a trace, and what they do to the rows (#364)."""
    naming = ROOT / "echolot" / "claude" / "skills" / "echolot" / "references" / "naming.md"
    flat = _flat(naming)
    check("each phase by where it sits, a view's first composition under `traversal` too",
          "| `Compose:recompose` | `Recomposer:recompose`, `AndroidOwner:onMeasure`, "
          "`traversal`, or nothing |" in flat
          and "| `Recomposer:recompose` | `animation`" in flat, flat[-3000:])
    check("the pass's self time is the composables, none of them named",
          "The self time of `Compose:recompose` is the composable functions running" in flat,
          flat[-3000:])
    check("names need the app and the recording, and collect's modes switch it on themselves",
          "androidx.compose.runtime:runtime-tracing" in flat
          and "androidx.benchmark.perfettoSdkTracing.enable=true" in flat
          and "In launch and command modes `runner.compose_names: true` switches it on" in flat,
          flat[-3000:])
    check("and where to see them until a detector ranks them",
          "echolot names <trace> --grep '\\.kt:'" in flat, flat[-3000:])


def _step(text: str, first: str, then: str) -> str:
    """One numbered step of the loop's protocol, from its line to the next's."""
    start = text.find(first)
    end = text.find(then, start + 1)
    check(f"the protocol has {first!r} and then {then!r}", 0 <= start < end, text[:400])
    return " ".join(text[start:end].split())


def test_the_loops_first_step_reads_the_views_and_never_report_json():
    """Step 1 told the loop to read report.json with `echolot guide report` as
    its schema, while the command list below said `echolot report` instead of
    jq over it. On a large app's cold start that was 239 KB of json and 60 KB
    of guide before the first hypothesis; the overview is 3.5 KB (#493)."""
    text = _read(LOOP)
    one = _step(text, "1. report = echolot analyze", "\n2. ")
    check("it reads the overview analyze prints",
          "the overview `echolot report` prints" in one, one)
    check("then each detector that fired, and the markers, one command each",
          "echolot report -d <id>" in one and "echolot report --markers" in one, one)
    check("and nothing else",
          "That is all step 1 reads" in one and "never cat it" in one, one)
    check("the guide is for one field, after the first hypothesis",
          "not before the first hypothesis" in one, one)
    for told in re.finditer(r"\bread\b[^.\n]*?report\.json", text):
        check("no line tells it to read report.json", False, told.group(0))
    check("nor to read the guide whole", "read .echolot/out/report.json" not in text
          and "the schema is what `echolot guide report`" not in text, one)
    two = _step(text, "2. check the config", "\n3. ")
    check("step 2 reads the overview's warnings, the fields behind them in --window --json",
          "The overview says each of these in a ⚠️ line" in two
          and "echolot report --window --json" in two, two)


def test_the_main_thread_reads_thresholds_off_the_overview():
    """The command that hands the loop its brief read `params_source` out of
    report.json; the plugin's hunt and the guide read the `thresholds` column
    of `echolot report`. One reading, in every text (#493)."""
    command = _flat(HUNT_COMMAND)
    check("the command reads the thresholds column",
          "the `thresholds` column of `echolot report`" in command
          and "in the last `report.json`" not in command, command)
    check("as the guide does", "`thresholds` column of `echolot report`" in _flat(GUIDE_HUNT))
    check("and the plugin's hunt",
          "`thresholds` column of `echolot report`" in _flat(PLUGIN / "echolot-hunt" / "SKILL.md"))
