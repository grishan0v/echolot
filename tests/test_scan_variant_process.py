#!/usr/bin/env python3
"""`echolot scan` drafts a process that leaves the app's other variants out (#1113).

For an app whose debug build sets `applicationIdSuffix ".debug"`, the draft
said `process: "com.example.app*"`, which matches `com.example.app.debug`
too. On a phone with both builds installed, the debug build's process ran
during one launch of a startup benchmark, a sync job's, and `analyze` took
it for that recording: the report was about the wrong build, and the config
`scan` wrote was the cause.

It is the benchmark's own package again (#467) in another shape: a package
the project installs that begins with the app's. So the variant table's
suffixed packages count as the benchmark's does: where no manifest declares
another process of the app, the draft names the app's exactly; where one
does, the mask stays, and its `_evidence` names the packages it also reaches.
"""

from __future__ import annotations

import io
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import fixture, scan  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_scan import repo  # noqa: E402
from tests.test_scan_benchmark_process import head, manifest, project  # noqa: E402

SUFFIXED = """
android {
  namespace = 'com.example.app'
  defaultConfig { applicationId = "com.example.app" }
  buildTypes {
    debug { applicationIdSuffix ".debug" }
    release { signingConfig signingConfigs.debug }
  }
}
"""
EXACT = ("; the process by its exact name, not `com.example.app*`: another variant's, "
         "`com.example.app.debug` (debug), begins with it, and no manifest here declares "
         "another process of the app")


def app(root: Path, script: str = SUFFIXED) -> Path:
    """An app with no benchmark module: release as `com.example.app`, debug beside it."""
    root.mkdir(parents=True, exist_ok=True)
    repo(root, script)
    shutil.rmtree(root / "benchmark")
    return root


# --- the draft ----------------------------------------------------------------------

def test_a_suffixed_debug_build_leaves_the_app_named_exactly(tmp_path: Path) -> None:
    lines = head(app(tmp_path))
    check("the whole block: the app's process by its name, and why", lines == [
        "project:",
        "  package: com.example.app",
        '  process: "com.example.app"',
        '  install: "./gradlew :app:installRelease"',
        "  _source: derived",
        '  _evidence: "applicationId in app/build.gradle, variant release — the others: '
        f'debug{EXACT}"'], lines)


def test_another_process_of_the_app_keeps_the_mask_and_names_the_variant(tmp_path: Path) -> None:
    root = app(tmp_path)
    manifest(root, "core/src/main", '<service android:name=".Sync" android:process=":sync" />')
    lines = head(root)
    check("the mask, the variant it also reaches, and the process it is kept for",
          '  process: "com.example.app*"' in lines
          and lines[-1].endswith(
              "; the mask matches another variant's process too, `com.example.app.debug` "
              "(debug), and analyze takes the one with more slices: it stays a mask for the "
              "app's other processes, `:sync` in core/src/main/AndroidManifest.xml\""), lines)


def test_several_suffixed_variants_are_each_named(tmp_path: Path) -> None:
    lines = head(app(tmp_path, SUFFIXED.replace(
        'debug { applicationIdSuffix ".debug" }',
        'debug { applicationIdSuffix ".debug" }\n    staging { applicationIdSuffix ".staging" }')))
    check("both packages, each with its variant",
          '  process: "com.example.app"' in lines
          and "other variants', `com.example.app.debug` (debug), `com.example.app.staging` "
              "(staging), begin with it" in lines[-1], lines)


def test_the_benchmarks_package_and_a_variants_are_both_said(tmp_path: Path) -> None:
    root = project(tmp_path)
    script = root / "app/build.gradle"
    script.write_text(script.read_text(encoding="utf-8").replace(
        "buildTypes {", 'buildTypes {\n    debug { applicationIdSuffix ".debug" }', 1),
        encoding="utf-8")
    lines = head(root)
    check("the exact name, and what begins with it",
          '  process: "com.example.app"' in lines
          and "the benchmark's own, `com.example.app.benchmark` (namespace in "
              "benchmark/build.gradle), and another variant's, `com.example.app.debug` (debug), "
              "begin with it" in lines[-1], lines)


def test_without_a_suffix_the_mask_stays(tmp_path: Path) -> None:
    lines = head(app(tmp_path, SUFFIXED.replace('    debug { applicationIdSuffix ".debug" }\n', "")))
    check("nothing else begins with the package: the mask, nothing added",
          '  process: "com.example.app*"' in lines and "exact name" not in lines[-1], lines)


def test_the_facts_carry_the_apps_processes_for_a_suffixed_variant(tmp_path: Path) -> None:
    root = app(tmp_path)
    manifest(root, "core/src/main", '<service android:name=".Sync" android:process=":sync" />')
    facts = scan.describe(root, devices=False)
    check("the processes the project's manifests declare",
          facts.app["processes"]
          == [{"process": ":sync", "manifest": "core/src/main/AndroidManifest.xml"}], facts.app)


# --- what analyze makes of it ---------------------------------------------------------

def test_the_exact_name_takes_the_release_build_and_says_nothing(tmp_path: Path) -> None:
    """A trace with the release build and its debug build alive, the debug one larger."""
    import contextlib

    from echolot.analyze import _resolve_process
    from echolot.tp import TraceSession
    trace = tmp_path / "both.perfetto-trace"
    trace.write_bytes(fixture.debug_beside())
    out = {}
    for mask in (f"{fixture.APP_NAME}*", fixture.APP_NAME):
        err = io.StringIO()
        with TraceSession(trace) as tp, contextlib.redirect_stderr(err):
            out[mask] = ([r["name"] for r in _resolve_process(tp, mask, str(trace))], err.getvalue())
    names, said = out[f"{fixture.APP_NAME}*"]
    check("the mask took the debug build, and said it matched several",
          names == [fixture.DEBUG_NAME, fixture.APP_NAME] and "matched" in said, out)
    names, said = out[fixture.APP_NAME]
    check("the exact name took the release build, and had nothing to say",
          names == [fixture.APP_NAME] and not said, out)
