"""How echolot.yml is read, in the shapes it read wrong: a `tp_binary` with `~`
or a relative path, `name: null` in an anchor, a misspelled detector, a file
that is not UTF-8 or not a file, and an entry with only comments under it.
"""

from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, recorder  # noqa: E402
from echolot.config import NO_ANCHOR, Config, ConfigError  # noqa: E402
from echolot.analyze import DETECTOR_DIR, plan_detectors  # noqa: E402
from echolot.main import _note_detectors, main  # noqa: E402
from echolot.tp import load_detectors  # noqa: E402
from tests.support import check  # noqa: E402

BASE = {"project": {"package": "com.example.app", "process": "com.example.app"},
        "scenario": {"name": "fixture", "start": {"name": "AppStart"},
                     "end": {"name": "Screen.firstFrame"}}}


def _config(root: Path, raw: dict, name: str = "echolot.yml") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def _run(*argv: str) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue() + err.getvalue()


def test_tp_binary_is_read_like_the_mapping(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = tmp_path / "project"
    (project / "tools").mkdir(parents=True)
    (project / "tools/trace_processor_shell").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    cfg = Config.load(_config(project, {**BASE, "toolchain": {
        "tp_binary": "tools/trace_processor_shell"}}))
    check("a relative path from the config's directory",
          cfg.tp_binary == str(project / "tools/trace_processor_shell"), cfg.tp_binary)
    cfg = Config.load(_config(project, {**BASE, "toolchain": {"tp_binary": "~/bin/tp"}}))
    check("~ expanded", cfg.tp_binary == str(tmp_path / "home/bin/tp"), cfg.tp_binary)
    cfg = Config.load(_config(project, {**BASE, "toolchain": {
        "tp_binary": "trace_processor_shell"}}))
    check("and a bare name left for PATH", cfg.tp_binary == "trace_processor_shell", cfg.tp_binary)


def test_name_null_is_no_anchor(tmp_path: Path) -> None:
    raw = {**BASE, "scenario": {**BASE["scenario"], "end": {
        "name": None, "_source": "derived", "_evidence": "nothing found in probe"}}}
    check("no anchor", Config(raw).scenario_end == NO_ANCHOR)
    raw["scenario"]["end"] = {"_source": "derived"}
    with pytest.raises(ConfigError, match="has no `name`"):
        Config(raw).scenario_end  # noqa: B018
    trace = tmp_path / "t.perfetto-trace"
    trace.write_bytes(fixture.build())
    code, said = _run("calibrate", str(trace), "-c", str(_config(tmp_path, raw)))
    check("and calibrate says so, no traceback",
          code == 2 and "has no `name`" in said and "Traceback" not in said, said[-600:])


def test_a_misspelled_detector_is_refused(tmp_path: Path) -> None:
    raw = {**BASE, "detectors": {"frame_jnk": False, "main_thread_blok": {"min_slice_ms": 40}}}
    with pytest.raises(ConfigError, match="no detector 'frame_jnk', 'main_thread_blok'"):
        plan_detectors(Config(raw))
    code, said = _run("calibrate", str(tmp_path / "t.perfetto-trace"),
                      "-c", str(_config(tmp_path, raw)))
    check("by calibrate too", code == 2 and "no detector 'frame_jnk'" in said, said[-400:])
    raw["detectors"]["main_thread_block"] = {"min_slice_ms": 40}
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        _note_detectors(Config(raw))
    shipped = len(load_detectors(DETECTOR_DIR))
    check("and the note counts shipped ones only",
          f"tunes 1 of {shipped} detectors; the other {shipped - 1}" in err.getvalue(),
          err.getvalue())


def test_a_config_that_cannot_be_read_is_a_sentence(tmp_path: Path) -> None:
    bad = tmp_path / "echolot.yml"
    bad.write_bytes("# price in \u20ac, see \u21165\nproject: {package: a}\n".encode("cp1251"))
    with pytest.raises(ConfigError, match="is not UTF-8"):
        Config.load(bad)
    with pytest.raises(ConfigError, match="is not a file"):
        Config.load(tmp_path)
    good = _config(tmp_path / "p", BASE)
    (good.parent / "local.yml").mkdir()
    with pytest.raises(ConfigError, match="is not a file"):
        Config.load(good)


def test_an_entry_with_only_comments_tunes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "echolot.yml"
    path.write_text(yaml.safe_dump(BASE) + "detectors:\n  main_thread_block:\n"
                    "    # min_slice_ms: kept the default, nothing to derive it from\n"
                    "  gc_pressure:\n    # min_count: kept the default\n", encoding="utf-8")
    cfg = Config.load(path)
    check("no overrides", cfg.detector_overrides == {}, cfg.detector_overrides)
    plan = {d.id: source for d, _, source in plan_detectors(cfg)}
    check("and the plan runs both on defaults",
          plan["main_thread_block"] == "default" and plan["gc_pressure"] == "default", plan)


# --- keys the config does not know (#582) ---------------------------------------

def _refused(path: Path) -> str:
    with pytest.raises(ConfigError) as e:
        Config.load(path)
    return str(e.value)


def test_scenario_written_for_scenarios_is_refused(tmp_path: Path) -> None:
    """Two named scenarios under `scenario:` were one scenario called `run`."""
    raw = {"project": BASE["project"], "scenario": {
        "cold": {"start": {"name": "bindApplication"}, "end": {"name": "home_shown"}},
        "scroll": {"start": {"name": "Feed.scroll"}, "end": {"name": "Feed.idle"}}}}
    said = _refused(_config(tmp_path, raw))
    check("the two names, and where they go",
          "'cold', 'scroll' reads as a scenario's name" in said and "`scenarios:`" in said, said)


def test_an_unknown_key_in_one_scenario_is_refused(tmp_path: Path) -> None:
    raw = {**BASE, "scenario": {**BASE["scenario"], "budgetms": 800}}
    said = _refused(_config(tmp_path, raw))
    check("by name, with what it takes",
          "scenario: no key 'budgetms'" in said and "budget_ms" in said, said)


@pytest.mark.parametrize("value, says", [
    ("coldStart", "`name: coldStart`"),
    ("launch", "`window: launch` under it"),
    (["coldStart", "scroll"], "`scenarios:`"),
])
def test_a_scenario_that_is_not_a_block_is_refused(tmp_path: Path, value: object,
                                                   says: str) -> None:
    """`scenario: coldStart` measured the whole recording as `run` (#736)."""
    said = _refused(_config(tmp_path, {"project": BASE["project"], "scenario": value}))
    check("what it got, and how a block is written",
          said.startswith("scenario must be a block") and repr(value) in said
          and "`name`, `start` and `end` under it" in said and says in said, said)


def test_a_scenario_with_nothing_after_it_still_loads(tmp_path: Path) -> None:
    path = tmp_path / "echolot.yml"
    path.write_text(yaml.safe_dump({"project": BASE["project"]}) + "scenario:\n",
                    encoding="utf-8")
    cfg = Config.load(path)
    check("the whole recording, as before", cfg.scenario_name == "run"
          and cfg.scenario_start == NO_ANCHOR, (cfg.scenario_name, cfg.scenario_start))
def test_a_misspelled_key_under_instrumentation_is_refused(tmp_path: Path) -> None:
    """`alowed` was dropped, and no list allows every place (#735)."""
    raw = {**BASE, "instrumentation": {"alowed": ["feature/only"]}}
    said = _refused(_config(tmp_path, raw))
    check("by name, with the keys it has",
          "no key 'alowed' under instrumentation" in said and "allowed" in said
          and "temp_prefix" in said, said)


@pytest.mark.parametrize("value", [5, {"app": "src"}, ["app/src/main", 7]])
def test_allowed_that_is_no_folder_is_refused(tmp_path: Path, value: object) -> None:
    said = _refused(_config(tmp_path, {**BASE, "instrumentation": {"allowed": value}}))
    check("what it got", "instrumentation.allowed must be a folder or a list of folders"
          in said and repr(value) in said, said)


def test_allowed_written_as_text_is_a_list_of_one(tmp_path: Path) -> None:
    for value, want in (("app/src/main", ["app/src/main"]), (["a", "b/*"], ["a", "b/*"]),
                        (None, [])):
        cfg = Config.load(_config(tmp_path, {**BASE, "instrumentation": {"allowed": value}}))
        check(f"{value!r}", cfg.allowed == want, cfg.allowed)


@pytest.mark.parametrize("section, block, key, lists", [
    ("runner", {"mode": "launch", "iteratons": 3}, "iteratons", "iterations"),
    ("runner", {"duraton_ms": 30000}, "duraton_ms", "duration_ms"),
    ("toolchain", {"tp_bniary": "x"}, "tp_bniary", "tp_binary"),
    ("project", {**BASE["project"], "maping": "m.txt"}, "maping", "mapping"),
    ("project", {"package": "com.example.app", "proces": "x"}, "proces", "process"),
    ("loop", {"max_round": 3}, "max_round", "max_rounds"),
])
def test_a_misspelled_key_in_a_section_is_refused(tmp_path: Path, section: str, block: dict,
                                                  key: str, lists: str) -> None:
    """Below the top level, a key nobody asked for was never looked at:
    `iteratons: 3` recorded five repeats, `tp_bniary` the bundled shell (#737)."""
    said = _refused(_config(tmp_path, {**BASE, section: block}))
    check("by name, with the keys the section has",
          f"no key {key!r} under {section}" in said and lists in said, said)


def test_a_misspelled_runner_key_in_a_named_scenario_is_refused(tmp_path: Path) -> None:
    raw = {"project": BASE["project"], "scenarios": {"cold": {
        "start": {"name": "AppStart"}, "end": {"name": "Screen.firstFrame"},
        "runner": {"mode": "command", "comand": "adb shell input tap 1 1"}}}}
    said = _refused(_config(tmp_path, raw))
    check("where it is", "no key 'comand' under scenarios.cold.runner" in said
          and "command" in said, said)


def test_a_misspelled_key_in_local_yml_names_local_yml(tmp_path: Path) -> None:
    path = _config(tmp_path, BASE)
    (tmp_path / "local.yml").write_text("runner:\n  devise: R58\n", encoding="utf-8")
    said = _refused(path)
    check("local.yml named", "local.yml: no key 'devise' under runner" in said, said)


def test_every_declared_key_and_setup_s_notes_still_load(tmp_path: Path) -> None:
    """A config that sets every declared key, in every section, loads (#828)."""
    from echolot.config import DECLARED_SECTIONS, declared
    raw: dict = {**BASE}
    for section in DECLARED_SECTIONS:
        raw[section] = {k.name: None for k in declared(section)} | {"_source": "scan"}
    raw["project"] |= BASE["project"]
    cfg = Config.load(_config(tmp_path, raw))
    check("loads", set(cfg.runner) == set(raw["runner"]), cfg.runner)
    scenarios = {"project": BASE["project"], "scenarios": {"cold": {
        "start": {"name": "AppStart"}, "runner": {k.name: None for k in declared("runner")}}}}
    Config.load(_config(tmp_path / "many", scenarios))


def test_the_example_and_what_scan_drafts_still_load(tmp_path: Path) -> None:
    from echolot import scan
    from tests.test_scan import repo
    from tests.test_scan_benchmark_kinds import LAUNCH, project
    Config.load(Path(__file__).resolve().parent.parent / "echolot.yml.example")
    (tmp_path / "app").mkdir()
    repo(tmp_path / "app")
    for name, root in (("app", tmp_path / "app"),
                       ("benchmark", project(tmp_path / "bench", StartupBenchmark=LAUNCH))):
        draft = tmp_path / f"{name}.yml"
        draft.write_text("\n".join(scan.skeleton(scan.describe(root, devices=False))) + "\n",
                         encoding="utf-8")
        check(f"the {name} draft loads", Config.load(draft).runner.get("mode") is not None)


_ROOT = Path(__file__).resolve().parent.parent / "echolot"


def _sources() -> dict[str, str]:
    return {str(p.relative_to(_ROOT)): p.read_text(encoding="utf-8")
            for p in sorted(_ROOT.rglob("*.py"))}


def test_every_module_that_declares_keys_is_imported_before_the_table_is_read() -> None:
    """A declaration only counts once its module has run. A module that
    declares keys and is not in `_DECLARING` would have them refused by a
    config loaded before anything imported it."""
    import re as re_
    from echolot import config
    declaring = {name.removesuffix(".py") for name, text in _sources().items()
                 if name != "config.py" and re_.search(r"^\w+ = key\(", text, re_.M)}
    check("each one listed", declaring == set(config._DECLARING),
          sorted(declaring ^ set(config._DECLARING)))


def test_no_key_of_a_declared_section_is_read_around_its_declaration() -> None:
    """Every key of these sections is read through its declaration: `Key.read`,
    `Config.value` or `Config.written`, never `cfg.get("runner.mode")` or
    `section.get("mode", "launch")` with a default of its own (#828). A raw
    read is how `runner.min_battery` came to be read and not allowed (#834)."""
    import re as re_
    from echolot.config import DECLARED_SECTIONS, keys_of
    dotted = re_.compile(r'\.get\("(?:%s)\.(\w+)"' % "|".join(DECLARED_SECTIONS))
    runner_names = "|".join(keys_of("runner"))
    raw_runner = re_.compile(r'(?:section|runner|\.runner|\(cfg\.runner or \{\}\))'
                             r'\.get\("(%s)"' % runner_names)
    found = []
    for name, text in _sources().items():
        if name == "config.py":
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for m in (*dotted.finditer(line), *raw_runner.finditer(line)):
                found.append(f"{name}:{number}: {m.group(0)}")
    check("none", not found, found)


def test_a_key_nobody_declared_cannot_be_read(tmp_path: Path) -> None:
    cfg = Config.load(_config(tmp_path, BASE))
    with pytest.raises(KeyError, match="runner.nosuch is read but not declared"):
        cfg.get("runner.nosuch")
    # Whatever the config holds there: a section that is a leaf hides no
    # mistake in the code (#1019).
    with pytest.raises(KeyError, match="project.a is read but not declared"):
        Config({"project": "a string, not a mapping"}).get("project.a", "default")
    check("a declared one reads", cfg.get("project.package") == "com.example.app")
    check("a section reads", cfg.get("scenario.name") == "fixture")


def test_each_declared_key_is_read_and_documented() -> None:
    """A key the code declares is read somewhere, by the code or by the agent
    its skill speaks to, and the skill's reference names it."""
    import re as re_
    from echolot.config import declared
    sources = _sources()
    text = "\n".join(sources.values())
    reference = (_ROOT / "claude" / "skills" / "echolot" / "references" / "config.md"
                 ).read_text(encoding="utf-8")
    constants = {}
    for source in sources.values():
        for m in re_.finditer(r'^(\w+) = key\("(\w+)", "(\w+)"', source, re_.M):
            constants[(m.group(2), m.group(3))] = m.group(1)
    by_the_agent = {"loop.on_exhausted", "instrumentation.cleanup"}
    unread, undocumented = [], []
    for k in declared():
        constant = constants[(k.section, k.name)]
        uses = len(re_.findall(rf"\b{constant}\b", text))
        if uses < 2 and k.dotted not in by_the_agent:
            unread.append(k.dotted)
        if not re_.search(rf"`{k.name}`|`{re_.escape(k.dotted)}`|^ +{k.name}:", reference, re_.M):
            undocumented.append(k.dotted)
    check("each read", not unread, unread)
    check("each in references/config.md", not undocumented, undocumented)


def test_each_declared_default_is_of_its_kind() -> None:
    from echolot.config import declared
    wrong = [k.dotted for k in declared()
             if k.default is not None and not k.kind.accepts(k.default)]
    check("none", not wrong, wrong)


def test_min_battery_loads_in_echolot_yml_and_local_yml_and_is_read(tmp_path: Path) -> None:
    """`collect` tells a person on a low battery to set `runner.min_battery: 0`
    in local.yml, and 0.18.0 refused that config as an unknown key (#834)."""
    from echolot import power
    cfg = Config.load(_config(tmp_path / "shared", {**BASE, "runner": {"min_battery": 10}}))
    check("echolot.yml", power.floor(cfg.runner) == 10, cfg.runner)
    path = _config(tmp_path / "local", BASE)
    (tmp_path / "local" / "local.yml").write_text("runner:\n  min_battery: 0\n", encoding="utf-8")
    cfg = Config.load(path)
    check("local.yml", power.floor(cfg.runner) == 0, cfg.runner)
    raw = {"project": BASE["project"], "scenarios": {"cold": {
        "start": {"name": "AppStart"}, "end": {"name": "Screen.firstFrame"},
        "runner": {"min_battery": 5}}}}
    check("a scenario's runner", power.floor(Config.load(_config(tmp_path / "s", raw)).runner) == 5)


def _config_examples() -> list[tuple[str, int, str]]:
    """Every YAML example in the docs, the READMEs and the skill that is a
    config or a piece of one: each of its top-level keys is a section."""
    import re as re_
    from echolot.config import _SECTIONS
    root = Path(__file__).resolve().parent.parent
    files = sorted((root / "docs").rglob("*.md")) + sorted(root.glob("README*.md"))
    files += sorted((root / "echolot" / "claude").rglob("*.md"))
    found = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        for m in re_.finditer(r"^```ya?ml\n(.*?)^```", text, re_.S | re_.M):
            try:
                data = yaml.safe_load(m.group(1))
            except yaml.YAMLError:
                continue
            if isinstance(data, dict) and data and all(k in _SECTIONS for k in data):
                found.append((str(path.relative_to(root)),
                              text.count("\n", 0, m.start()) + 1, m.group(1)))
    return found


def test_every_config_example_in_the_docs_loads(tmp_path: Path) -> None:
    """The runner examples in both collecting.md set `min_battery`, and
    neither loaded in 0.18.0 (#834)."""
    examples = _config_examples()
    check("some found", len(examples) > 20, len(examples))
    refused = []
    for i, (where, line, text) in enumerate(examples):
        path = tmp_path / str(i) / "echolot.yml"
        path.parent.mkdir()
        path.write_text(text, encoding="utf-8")
        try:
            Config.load(path)
        except ConfigError as e:
            refused.append(f"{where}:{line}: {e}")
    check("every one loads", not refused, refused)


def test_an_unknown_section_is_refused_by_name(tmp_path: Path) -> None:
    raw = {**BASE, "detectros": {"main_thread_block": {"min_slice_ms": 50}}}
    said = _refused(_config(tmp_path, raw))
    check("the section, and the known ones",
          "no section 'detectros'" in said and "detectors" in said, said)


def test_an_unknown_section_in_local_yml_names_local_yml(tmp_path: Path) -> None:
    path = _config(tmp_path, BASE)
    (tmp_path / "local.yml").write_text("runer:\n  device: R58\n", encoding="utf-8")
    said = _refused(path)
    check("local.yml named", "local.yml: no section 'runer'" in said, said)


def test_setup_s_own_notes_still_load(tmp_path: Path) -> None:
    cfg = Config.load(_config(tmp_path, {**BASE, "_source": "scan", "_evidence": "x",
                                          "threads": {"own": ["DefaultDispatch*"]},
                                          "scenario": {**BASE["scenario"], "_source": "x"}}))
    check("loads", cfg.scenario_name == "fixture", cfg.scenario_name)


@pytest.mark.parametrize("key, value", [
    ("package", ["com.example.app", "com.example.other"]),
    ("process", 12345),
])
def test_package_and_process_are_text(tmp_path: Path, key: str, value: object) -> None:
    raw = {**BASE, "project": {**BASE["project"], key: value}}
    said = _refused(_config(tmp_path, raw))
    check("the key and the value", f"project.{key} must be one name" in said
          and repr(value) in said, said)


def test_a_section_written_twice_is_refused_with_both_lines(tmp_path: Path) -> None:
    path = tmp_path / "echolot.yml"
    path.write_text("project:\n  package: com.example.app\n"
                    "scenario:\n  name: fixture\n"
                    "project:\n  package: com.example.other\n", encoding="utf-8")
    said = _refused(path)
    check("the key and both lines", "'project' is written twice, on lines 1 and 5" in said, said)


@pytest.mark.parametrize("written", [".nan", ".inf", "-.inf"])
def test_a_threshold_that_is_no_finite_number_is_refused_before_a_trace_is_opened(
        tmp_path: Path, written: str) -> None:
    """YAML reads `.nan` and `.inf` as floats. They passed as numbers, went
    into the query as the bare word `nan`, and the detector failed with "no
    such column" while `explain` showed them as the value in force (#852)."""
    value = yaml.safe_load(written)
    shared = Config.load(_config(tmp_path / "shared", {
        **BASE, "detectors": {"main_thread_block": {"min_slice_ms": value}}}))
    own = Config.load(_config(tmp_path / "own", {"project": BASE["project"], "scenarios": {
        "cold": {"start": {"name": "AppStart"},
                 "detectors": {"main_thread_block": {"min_slice_ms": value}}}}}))
    plain = Config.load(_config(tmp_path / "plain", BASE))
    for name, cfg, cli in (("detectors:", shared, None), ("a scenario's detectors:", own, None),
                           ("--set", plain, {"main_thread_block": {"min_slice_ms": value}})):
        with pytest.raises(ConfigError) as e:
            plan_detectors(cfg, cli_overrides=cli)
        check(name, "main_thread_block.min_slice_ms" in str(e.value)
              and "must be a number" in str(e.value), str(e.value))


GONE = ("project.source_root is gone since 0.21.0: no command read it since 0.19.0. "
        "Take the line out; project.root names the checkout when it is not the "
        "config's folder.")


def test_source_root_is_refused_with_what_to_do(tmp_path: Path) -> None:
    """0.19.0 said the next release refuses `project.source_root`, and 0.20.0
    still only warned (#1165). It is refused in its own words, with the file
    and the line to take out, and not as a key the section never had."""
    path = tmp_path / "echolot.yml"
    path.write_text("# the app\nproject:\n  package: com.example.app\n"
                    "  source_root: app/src/main/kotlin\n", encoding="utf-8")
    said = _refused(path)
    check("the file, the line and the sentence",
          said == f"{path}, line 4: {GONE}", said)
    check("not as an unknown key", "no key" not in said and "It takes" not in said, said)


def test_source_root_in_local_yml_is_refused_too(tmp_path: Path) -> None:
    path = _config(tmp_path, BASE)
    (tmp_path / "local.yml").write_text("project:\n  source_root: src\n", encoding="utf-8")
    said = _refused(path)
    check("local.yml named, with its line",
          said == f"{tmp_path / 'local.yml'}, line 2: {GONE}", said)


def test_a_config_without_source_root_loads_as_before(tmp_path: Path) -> None:
    cfg = Config.load(_config(tmp_path, {**BASE, "project": {**BASE["project"], "root": "."}}))
    check("loads", cfg.get("project.root") == ".")


def _project(tmp_path: Path, project: dict) -> None:
    (tmp_path / ".git").mkdir(exist_ok=True)
    (tmp_path / "echolot.yml").write_text(yaml.safe_dump({**BASE, "project": project}),
                                          encoding="utf-8")
    (tmp_path / "t.perfetto-trace").write_bytes(fixture.build())


@pytest.mark.parametrize("argv", [["analyze", "t.perfetto-trace"], ["mark"], ["domains"],
                                  ["calibrate", "t.perfetto-trace"]])
def test_every_command_that_reads_it_refuses_source_root(tmp_path: Path, monkeypatch,
                                                         argv: list[str]) -> None:
    """Each command that reads the config stops with the sentence, exit 2,
    and says it once; the same config without the line says nothing of it."""
    _project(tmp_path, {**BASE["project"], "source_root": "src"})
    monkeypatch.chdir(tmp_path)
    code, said = _run(*argv)
    check("exit 2, the sentence once, no traceback",
          code == 2 and said.count(GONE) == 1 and "Traceback" not in said, f"{code}\n{said[-800:]}")
    _project(tmp_path, BASE["project"])
    code, said = _run(*argv)
    check("without it, not a word", "source_root" not in said, said[-800:])


def test_status_and_the_page_say_it_where_the_config_goes(tmp_path: Path, monkeypatch) -> None:
    """`status` shows a config that does not load on its config line, as it
    does any other, and the page reads the same state."""
    from echolot import state
    _project(tmp_path, {**BASE["project"], "source_root": "src"})
    monkeypatch.chdir(tmp_path)
    _, said = _run("status")
    check("status, once", said.count(GONE) == 1 and "Traceback" not in said, said[-800:])
    st = state.project_state(tmp_path)
    check("the page's state", GONE in st["config"].get("error", ""), st["config"])


# Two ways a config fails to load: a key a release took out, and a file that
# is not YAML. Each reads as the line `status` and `next` name (#1248).
REFUSED = {
    "gone": ("project:\n  package: com.example.app\n  source_root: src\n"
             "scenario:\n  name: fixture\n", GONE),
    "yaml": ("project:\n  package: com.example.app\n   bad: [\n",
             "does not parse (line 3, column 7)"),
}


def _refused_project(tmp_path: Path, kind: str) -> str:
    (tmp_path / ".git").mkdir(exist_ok=True)
    text, said = REFUSED[kind]
    (tmp_path / "echolot.yml").write_text(text, encoding="utf-8")
    return said


def _loading_project(tmp_path: Path) -> None:
    (tmp_path / "echolot.yml").write_text(yaml.safe_dump(BASE), encoding="utf-8")


def _printed(*argv: str) -> tuple[int, str]:
    """The exit code and what went to stdout alone, where the run ends: the
    `[!]` line goes to stderr, and `_run` puts stderr after it."""
    out = io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(io.StringIO()):
        code = main(list(argv))
    return code, out.getvalue()


def _last_lines(said: str, n: int) -> str:
    return "\n".join(said.strip().splitlines()[-n:])


@pytest.mark.parametrize("kind", sorted(REFUSED))
def test_status_ends_on_a_config_that_does_not_load(tmp_path: Path, monkeypatch,
                                                    kind: str) -> None:
    """`status` printed the reason on its config line and exited 0, so a
    script that goes on after `echolot` stopped only on the next command
    that read the file (#1248). It exits 2, as those commands do; `--next`
    gives its word with 0, the word being the answer."""
    reason = _refused_project(tmp_path, kind)
    monkeypatch.chdir(tmp_path)
    code, said = _run("status")
    check("exit 2, the reason said, no traceback",
          code == 2 and reason in said and "Traceback" not in said, f"{code}\n{said[-800:]}")
    code, said = _run("status", "--next")
    check("--next: the word, exit 0", code == 0 and said.strip() in ("init", "fix-config"),
          f"{code} {said!r}")
    _loading_project(tmp_path)
    code, said = _run("status")
    check("a config that loads: exit 0", code == 0 and "does not load" not in said,
          f"{code}\n{said[-800:]}")


@pytest.mark.parametrize("quiet", [False, True], ids=["full", "quiet"])
@pytest.mark.parametrize("kind", sorted(REFUSED))
def test_doctor_ends_on_a_config_that_does_not_load(tmp_path: Path, monkeypatch,
                                                    kind: str, quiet: bool) -> None:
    """`doctor` said a config that does not load in one `[!]` line at the top
    and ended "All 214 checks passed" (#1248). The checks are about this
    computer and pass, and the exit code is still theirs: the GitHub Action
    reads 1 and 2 as a runner that cannot be trusted and a trace_processor
    that never came. The run ends on the reason, and is not called
    all-passed."""
    reason = _refused_project(tmp_path, kind)
    monkeypatch.chdir(tmp_path)
    argv = ["doctor", "-q"] if quiet else ["doctor"]
    code, said = _printed(*argv)
    last = _last_lines(said, 1)
    check("exit 0, the last line is the reason",
          code == 0 and reason in last and "does not load" in last, f"{code}\n{said[-800:]}")
    check("not called all-passed", "All " not in said and "checks passed" not in last, said[-800:])
    check("the checks are still said to pass",
          ("1 of 1 passed" if quiet else "1 of 1 checks passed") in said, said[-800:])
    _loading_project(tmp_path)
    code, said = _printed(*argv)
    check("a config that loads: as before",
          code == 0 and "does not load" not in said
          and _last_lines(said, 1) == ("self-check: 1 of 1 passed" if quiet else
                                       "All 1 checks passed — the pipeline computes correctly."),
          f"{code}\n{said[-800:]}")


def test_doctor_that_fails_still_ends_on_the_config(tmp_path: Path, monkeypatch) -> None:
    from echolot import selftest
    reason = _refused_project(tmp_path, "gone")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(selftest, "run", lambda tp_binary=None: [("a check", "it failed")])
    for argv in (["doctor"], ["doctor", "-q"]):
        code, said = _printed(*argv)
        check(f"{' '.join(argv)}: exit 1, the mismatch and the reason after it",
              code == 1 and reason in _last_lines(said, 1)
              and said.index("it failed") < said.rindex(reason), f"{code}\n{said[-800:]}")


@pytest.mark.parametrize("kind", sorted(REFUSED))
def test_init_ends_on_a_config_that_does_not_load(tmp_path: Path, monkeypatch,
                                                  kind: str) -> None:
    """`init` installed the layer and exited 0 with "Layer installed.", and
    only its `next` line named the config (#1248). The layer goes in, the
    run ends on the reason, with exit 2."""
    reason = _refused_project(tmp_path, kind)
    monkeypatch.chdir(tmp_path)
    code, said = _printed("init", "--no-input")
    check("exit 2, the layer in, the last line the reason",
          code == 2 and (tmp_path / ".claude").is_dir()
          and reason in _last_lines(said, 1) and _last_lines(said, 1).startswith("next  fix echolot.yml"),
          f"{code}\n{said[-800:]}")
    code, said = _printed("init", "--no-input", "--no-doctor")
    check("--no-doctor: the same", code == 2 and reason in _last_lines(said, 1),
          f"{code}\n{said[-800:]}")
    _loading_project(tmp_path)
    code, said = _printed("init", "--no-input")
    check("a config that loads: exit 0", code == 0 and "does not load" not in said,
          f"{code}\n{said[-800:]}")


def test_init_whose_self_check_fails_names_the_config_under_it(tmp_path: Path,
                                                                monkeypatch) -> None:
    """Where `next` is another step, the config is the line under it, and
    the self-check's exit code wins."""
    from echolot import selftest
    reason = _refused_project(tmp_path, "gone")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(selftest, "run", lambda tp_binary=None: [("a check", "it failed")])
    code, said = _printed("init", "--no-input")
    next_line, then_line = _last_lines(said, 2).splitlines()
    check("exit 1, next the doctor, then the config",
          code == 1 and next_line.startswith("next  echolot doctor")
          and then_line.startswith("then  fix echolot.yml") and reason in then_line,
          f"{code}\n{said[-800:]}")


@pytest.mark.parametrize("kind", sorted(REFUSED))
def test_the_page_reads_a_config_that_does_not_load(tmp_path: Path, monkeypatch,
                                                    kind: str) -> None:
    """The page reads `state.project_state` and `status`'s lines: the reason
    is there, and the exit 2 `status` now ends on breaks neither. Its next
    step says the reason itself: it pointed at "the line below", and the
    page draws none there (#1248)."""
    from echolot import ready, state
    reason = _refused_project(tmp_path, kind)
    monkeypatch.chdir(tmp_path)
    _printed("init", "--no-input", "--no-doctor")
    st = state.project_state(tmp_path)
    check("the state: the reason, and the step that fixes it",
          reason in st["config"]["error"] and state.next_kind(st) == "fix-config", st["config"])
    _, rows = ready.status_says(str(tmp_path / "echolot.yml"))
    check("status's lines, read as the page reads them",
          any(reason in line for line in rows.get("config", [])), rows)
    step = ready.next_step(st, rows, None)
    # The sentence ends on its own, and echolot's words on the config are
    # quoted under it (#1676).
    said = " ".join(line for _, line in step["says"])
    check("the step quotes the reason under its sentence, the file as named in the project",
          reason in said and reason not in step["text"] and step["text"].endswith("then press Refresh.")
          and said.startswith("echolot.yml") and str(tmp_path) not in said + step["text"],
          (step["text"], step["says"]))


def _named_in_the_project(said: str, tmp_path: Path, kind: str) -> bool:
    """The reason names the config as the project has it, the way `doctor`
    run in it does: `echolot.yml, line 3: …`, with no folder before it."""
    shown = "echolot.yml, line 3: " if kind == "gone" else "echolot.yml: does not parse"
    return (f"does not load: {shown}" in said
            and str(tmp_path.resolve() / "echolot.yml") not in said
            and str(tmp_path / "echolot.yml") not in said)


@pytest.mark.parametrize("kind", sorted(REFUSED))
def test_status_and_init_name_the_config_as_the_project_has_it(tmp_path: Path, monkeypatch,
                                                                kind: str) -> None:
    """`status`'s config line and `init`'s `next` line name the file from
    the project's folder, as `doctor` does, not by its whole path."""
    _refused_project(tmp_path, kind)
    monkeypatch.chdir(tmp_path)
    _, said = _run("status")
    check("status", _named_in_the_project(said, tmp_path, kind), said[-800:])
    for argv in (["init", "--no-input"], ["init", "--no-input", "--no-doctor"]):
        _, said = _printed(*argv)
        last = _last_lines(said, 1)
        check(" ".join(argv), _named_in_the_project(last, tmp_path, kind), last)


@pytest.mark.parametrize("doctor", [True, False], ids=["doctor", "no-doctor"])
@pytest.mark.parametrize("kind", sorted(REFUSED))
def test_init_says_the_reason_once(tmp_path: Path, monkeypatch, kind: str, doctor: bool) -> None:
    """`init` ends on the reason; the `[!]` line about the trace_processor
    the self-check takes says the config does not load and leaves the
    reason to that last line. Both streams together say it once."""
    reason = _refused_project(tmp_path, kind)
    monkeypatch.chdir(tmp_path)
    code, said = _run("init", "--no-input", *([] if doctor else ["--no-doctor"]))
    check("exit 2, the reason once", code == 2 and said.count(reason) == 1,
          f"{code}\n{said[-1200:]}")
    if doctor:
        check("the [!] line is still there, pointing at the end",
              "[!] the config does not load" in said and "the last line says why" in said,
              said[-1200:])


def test_init_whose_self_check_fails_says_the_reason_once(tmp_path: Path,
                                                          monkeypatch) -> None:
    from echolot import selftest
    reason = _refused_project(tmp_path, "gone")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(selftest, "run", lambda tp_binary=None: [("a check", "it failed")])
    code, said = _run("init", "--no-input")
    check("exit 1, the reason once, on the `then` line",
          code == 1 and said.count(reason) == 1 and f"then  fix echolot.yml — it does not load: "
          f"echolot.yml, line 3: {reason}" in said, f"{code}\n{said[-1200:]}")


def test_the_project_folder_is_taken_off_paths_alone(tmp_path: Path) -> None:
    from echolot.state import in_project
    project = tmp_path / "app"
    said = (f"{project / 'echolot.yml'}, line 3: see '{project / 'local.yml'}' "
            f"and {tmp_path}/my{project.name}/x")
    check("each path of the project, and nothing else",
          in_project(said, project) == f"echolot.yml, line 3: see 'local.yml' and {tmp_path}/my{project.name}/x",
          in_project(said, project))
    check("a project named as the working directory: as said",
          in_project("echolot.yml: ../x/y", Path(".")) == "echolot.yml: ../x/y")
