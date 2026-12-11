"""What `echolot ui` reads before it draws a page: whether the setup is ready,
what is next, the settings with where each comes from, and the reports there are.

Nothing here judges on its own. Every answer is one the CLI already gives, and
is asked of the function the CLI stands on:

    where the project is     state.project_state, state.next_kind, state.by_hand
    the words of `echolot`   cmd_status itself, its printed lines read by name
    the repository           scan.describe, kept between pages while what it
                             read is as it was (scan_cache), and scan.render
                             for its words
    the phone                runner.pick_device, the one `collect` records on
    the build on it          installed.read, whether the build of the
                             config's package there can be traced
    the thresholds           plan_detectors
    the investigations       hunt.history, hunt.archived_reports

The page puts a plain sentence in front and shows the CLI's own words behind
it, so that it never says what the CLI would not say.

Reading only. No file is written and no command is started; the phone is asked
for the list `adb devices` prints and, where it is connected, the config names
a package and no recording is under way, for that package's installed manifest
(`echolot/installed.py`), at every page.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import analyze
from .files import runs as _runs
from . import config as config_mod
from . import hunt as hunt_mod
from . import installed as installed_mod
from . import job
from . import layer, plain, runner, state, when
from . import main as cli
from . import project as project_mod
from . import scan as scan_mod
from . import scan_cache
from .config import LAUNCH, NO_ANCHOR, Config, ConfigError
from .config import PACKAGE
from .pages import report_page
from .words import Figure, Said, joined
from .words import counted_in_words as _counted

GREEN, RED, GREY = "green", "red", "grey"
# A tone is never colour alone: what it means, in words. Each sentence here
# that a page shows names its message in the pages' catalogs too (`Said`,
# #1415): a page in another language says it in that one.
STATE = {GREEN: Said("ready.state.green", "ready"), RED: Said("ready.state.red", "in the way"),
         GREY: Said("ready.state.grey", "not checked")}
# The same, as the sentence "All settings" shows behind a line.
_STATE_SAID = {GREEN: Said("ready.state_said.green", "Ready."), RED: Said("ready.state_said.red", "In the way."),
               GREY: Said("ready.state_said.grey", "Not checked.")}
# What each ready line is about, at its start.
COMPUTER = Said("ready.lead.computer", "This computer")
PHONE = Said("ready.lead.phone", "The phone")
APP = Said("ready.lead.app", "The app")


@dataclass
class Sources:
    """What is read from outside the project's files: the repository with the
    devices adb lists, and the phone `collect` would pick. The real ones are
    the functions behind `scan` and `collect`; a test hands in doubles.

    `kept` is the reading of the repository kept between two pages
    (`echolot/scan_cache.py`, #931), where there is one: `scan` is then that
    reading, the start page says when it was taken, and Refresh forgets it.

    `installed` reads the build of a package on a phone (#1281): what the app
    line decides on where the phone has one. `release` reads the Android
    version of a device, for the top bar's chip; a double gives none."""
    scan: Callable[[Path], scan_mod.Facts]
    pick_device: Callable[[str | None], str]
    kept: scan_cache.Kept | None = None
    installed: Callable[[str, str], installed_mod.Build | None] = installed_mod.read
    release: Callable[..., str | None] = lambda serial, ask=True: None


def android_release(serial: str) -> str | None:
    """The Android version of a device, as `ro.build.version.release` says
    it, or None where adb does not give it."""
    try:
        said = runner._run(["adb", "-s", serial, "shell", "getprop", "ro.build.version.release"], timeout=10)
    except runner.RunnerError:
        return None
    return said.strip() or None


def kept_releases() -> Callable[..., str | None]:
    """`android_release`, asked once per device: a version a device gave
    stays its own while the server runs, and one it did not give is asked
    again on the next page. Without `ask`, only the version already known:
    while a check records, the phone is asked nothing it need not be, and
    the top bar still says the version it said before."""
    known: dict[str, str] = {}

    def release(serial: str, ask: bool = True) -> str | None:
        if ask and serial not in known and (said := android_release(serial)):
            known[serial] = said
        return known.get(serial)
    return release


def real_sources() -> Sources:
    kept = scan_cache.Kept()
    return Sources(scan=kept, pick_device=runner.pick_device, kept=kept, release=kept_releases())


# ---------------------------------------------------------------------------
# the CLI's own words


# `cmd_status` prints; its lines are caught here. One at a time: the stream it
# prints to is the process's, and a second page drawn at the same moment would
# write into the first one's.
_PRINTING = threading.Lock()


def status_says(config: str, tp_binary: str | None = None) -> tuple[str, dict[str, list[str]]]:
    """What `echolot` prints here: its first line, and the lines under it by
    the word each opens with (`config`, `doctor`, `next`, …).

    Read off the command itself and not rebuilt from the state, so the words
    are `status`'s by construction. The recap it adds after a blank line, for
    an agent to ask "carry on, or start new?", is not a line of the table.

    The project is the config's folder, as `echolot` run there finds it. A
    config that is not there yet is a project before its setup, and `echolot`
    says so on its lines: handed over as a `-c`, it would stop on "config not
    found", on the terminal that runs `echolot ui`, at every page.
    """
    path = Path(config).resolve()
    where = project_mod.Project(path.parent, path, "folder", Path.cwd().resolve())
    out = io.StringIO()
    with _PRINTING, contextlib.redirect_stdout(out):
        cli.cmd_status(argparse.Namespace(config=config, next=False, tp_binary=tp_binary, where=where))
    lines = out.getvalue().splitlines()
    rows: dict[str, list[str]] = {}
    for text in lines[1:]:
        if not text.strip():
            break
        key, _, value = text.partition(" ")
        rows.setdefault(key, []).append(value.strip())
    return (lines[0] if lines else ""), rows


def scan_says(facts: scan_mod.Facts | None) -> dict[str, list[str]]:
    """What `echolot scan` prints of these facts, by what a line is about:
    `app` (the module line), `profileable`, `start` (which variant to start
    from), `devices`, `notes`. The Markdown marks are taken off."""
    said: dict[str, list[str]] = {}
    if facts is None:
        return said
    section = "top"
    for text in scan_mod.render(facts).splitlines():
        if text.startswith("## "):
            section = text[3:].strip().lower()
            if section == "a config to start from":
                break
            continue
        text = text.strip()
        if not text or text.startswith("|"):
            continue
        clean = text[2:] if text.startswith("- ") else text
        clean = clean.replace("**", "").strip("_")
        if section == "top" and text.startswith("App module"):
            said.setdefault("app", []).append(clean)
        elif section == "top" and text.startswith("profileable:"):
            said.setdefault("profileable", []).append(clean)
        elif section == "variants" and text.startswith("Start from"):
            said.setdefault("start", []).append(clean)
        elif section in ("devices", "notes", "benchmarks"):
            said.setdefault(section, []).append(clean)
    return said


# scan's verdicts that name a file or a plugin, and the placeholder it is in.
_VERDICT_PATHS = {"scan.measure.profileable_by": "by", "scan.measure.own_manifest": "path"}


def _verdict(said: Any) -> Any:
    """scan's verdict on a build as the page says it: the file or plugin it
    names in code, as every other name on the page is. scan's own text, which
    the CLI prints, keeps it bare (#1708)."""
    arg = _VERDICT_PATHS.get(getattr(said, "key", None) or "")
    if arg is None or not said.args.get(arg):
        return said
    name = str(said.args[arg])
    return Said(said.key, str(said).replace(name, f"`{name}`"), **{**said.args, arg: f"`{name}`"})


def _sentence(text: str) -> str:
    """A line of the CLI's as the end of a sentence of the page's."""
    text = " ".join(str(text).split())
    return text if text.endswith((".", "!", "?")) else text + "."


def device_said(e: runner.RunnerError) -> Said | None:
    """Why no device can be recorded on (`runner.pick_device`, its `why`) as
    a sentence a page says in its language; its English is the error's own,
    word for word. None for any other failure, which keeps the CLI's words."""
    why = e.why or ()
    if why[:1] == ("none",):
        said: Said = Said("ready.device.none", str(e))
    elif why[:1] == ("missing",):
        serial, listed = why[1], ", ".join(why[2])
        said = (Said("ready.device.missing", str(e), serial=serial, found=listed) if listed
                else Said("ready.device.missing_none", str(e), serial=serial))
    elif why[:1] == ("states",):
        said = joined([_state_said(*d) for d in why[1]], "; ")
    else:
        return None
    return said if str(said) == str(e) else None


def _state_said(serial: str, state: str, detail: str) -> Said:
    """`runner._state_hint` as a sentence of the catalogs."""
    english = runner._state_hint(serial, state, detail)
    key = {"unauthorized": "ready.device.unauthorized", "offline": "ready.device.offline",
           "no permissions": "ready.device.no_permissions"}.get(state, "ready.device.state")
    return Said(key, english, serial=serial, state=state, detail=f" — {detail}" if detail else "")


def _line(tone: str, lead: str, text: str, behind: list[tuple[str, str]]) -> dict[str, Any]:
    return {"tone": tone, "state": STATE[tone], "lead": lead, "text": text, "behind": behind}


# ---------------------------------------------------------------------------
# ready: this computer, the phone, the app


def computer(st: dict, says: dict[str, list[str]]) -> dict[str, Any]:
    """This computer, from the last self-check as `echolot` reads it off the
    run log. Red on the fact `next` sends a person to `doctor` for, and on no
    other; a self-check that never ran here is not known, which is grey."""
    behind = [("echolot", f"doctor: {said}") for said in says.get("doctor", [])]
    last = st.get("last_doctor")
    if not last:
        return _line(GREY, COMPUTER, Said("ready.computer.unchecked", "has not been checked yet. `echolot doctor` "
                     "checks that it computes correctly, and `echolot init` runs the same check."), behind)
    if (last.get("facts") or {}).get("failed"):
        return _line(RED, COMPUTER, Said("ready.computer.failed", "is not ready: its last self-check did not "
                     "pass, and no report from it can be trusted until one does. Run `echolot doctor` in a "
                     "terminal and fix what it names."), behind)
    return _line(GREEN, COMPUTER, Said("ready.computer.ok", "is ready."), behind)


def phone(cfg: Config | None, facts: scan_mod.Facts | None, said: dict[str, list[str]],
          src: Sources, local: Path | None = None, shown: str = "local.yml", android: bool = True) -> dict[str, Any]:
    """The phone `collect` would record on: `runner.device` when the config
    names one, else the one adb lists. When there is none to pick, the
    sentence is the one `collect` stops with, but for several devices.

    `local` is the `local.yml` beside where `echolot.yml` is or goes, read
    alone while there is no config to lay it over: before the first **Set it
    up**, `runner.device` written there went unread, and the page went on
    asking for it (#1282). `shown` is how the page names that file. Several
    devices and none named is said in the page's own words: `collect`'s
    sentence names `--device`, a flag the page has not.

    Where there is a device to pick between, the line carries the `choice`
    the page offers under it (#1390): every device adb lists ready, with its
    model and whether it is an emulator, the ones it lists and cannot use
    with their state, the one in force, and the file a pick writes. A green
    line on an emulator says so in `emulator`, for the page to warn that its
    timings do not describe a phone. Every phone line says it is one in
    `kind`, for the page to draw it with a phone. A green line carries the
    device's Android version, asked of it only where `android`: while a
    recording runs on it, the version it gave before, which the server
    keeps (`kept_releases`), and none where it gave none yet."""
    behind = [("echolot scan", f"devices: {s}") for s in said.get("devices", [])]
    wanted = None
    if cfg is not None:
        with contextlib.suppress(ConfigError):
            wanted = cfg.value(runner.DEVICE)
    elif local is not None:
        with contextlib.suppress(ConfigError):
            wanted = config_mod.local_value(local, runner.DEVICE)
    attached = [d for d in ((facts.devices if facts else None) or []) if d.get("serial")]
    usable = [_device(d) for d in attached if d.get("state") == "device"]
    others = [{"serial": d["serial"], "state": d.get("state") or ""} for d in attached if d.get("state") != "device"]

    def choice(current: str | None) -> dict[str, Any]:
        return {"devices": usable, "others": others, "current": current, "file": shown}

    try:
        serial = src.pick_device(str(wanted) if wanted else None)
    except runner.SeveralDevices as e:
        if not usable:
            usable = [_device({"serial": s}) for s in e.serials]
        serials = ", ".join(e.serials)
        return {**_line(RED, PHONE, Said("ready.phone.several", f"is not ready: several devices connected: {serials}. "
                                         f"Pick the one to record on under Phone on the start page, or name it as "
                                         f"`runner.device` in `{shown}`.", serials=serials, file=shown),
                        behind), "kind": "phone", "choice": choice(None)}
    except runner.RunnerError as e:
        gist = _sentence(e.gist)
        # Said in the page's language where `runner.pick_device` said why,
        # with the full stop `_sentence` adds.
        why = device_said(e)
        told: Any = gist if why is None else why if gist == str(why) else joined([why, "."], "")
        line = {**_line(RED, PHONE, Said("ready.phone.not_ready", f"is not ready: {gist}", said=told), behind),
                "kind": "phone"}
        # A device named that is not there, while others are: one of them
        # may be picked in its place, from the page.
        return {**line, "choice": choice(None)} if wanted and usable else line
    listed = next((d for d in usable if d["serial"] == serial), None) or _device({"serial": serial})
    what = listed["model"] or serial
    said = (Said("ready.phone.emulator", f"is connected: {what}, an emulator.", device=what) if listed["emulator"]
            else Said("ready.phone.connected", f"is connected: {what}.", device=what))
    # The serial, for whoever asks the phone more: the line beside the
    # button, about the app a macrobenchmark replaces (`check.offer`). The
    # model, for the chip in the top bar.
    line = {**_line(GREEN, PHONE, said, behind), "kind": "phone", "serial": serial,
            "emulator": listed["emulator"], "model": listed["model"],
            "android": src.release(serial, ask=android)}
    # One device and nothing else attached: nothing to pick, as before.
    if len(usable) > 1 or (usable and others):
        line["choice"] = choice(serial)
    return line


def _device(listed: dict[str, Any]) -> dict[str, Any]:
    """A device as the choice names it: its serial, the model adb gives,
    and whether it is an emulator (`runner.is_emulator`)."""
    serial = str(listed["serial"])
    return {"serial": serial, "model": listed.get("model") or None, "emulator": runner.is_emulator(serial)}


def app_name(cfg: Config | None, facts: scan_mod.Facts | None) -> str | None:
    """What the app is called here: the package the config measures, else the
    one the build script installs."""
    if cfg is not None and cfg.value(PACKAGE):
        return str(cfg.value(PACKAGE))
    if facts is not None and facts.app:
        chosen = scan_mod.preferred(facts.variants) or {}
        return chosen.get("application_id") or facts.app.get("application_id")
    return None


def on_phone(cfg: Config | None, line: dict[str, Any], src: Sources,
             facts: scan_mod.Facts | None = None) -> installed_mod.Build | None:
    """The build of the app on the phone the phone line names; None where
    there is no phone, no package, or the phone did not answer.

    The app is `app_name`'s, the one the page's lines name: the config's
    package, else, before **Set it up**, the one the build script installs.
    Asking the phone only once a config named a package left the page
    reading the sources before setup and the phone after it, so one build
    read green and then red (#1306)."""
    serial = line.get("serial") if line.get("tone") == GREEN else None
    package = None
    with contextlib.suppress(ConfigError):
        package = app_name(cfg, facts)
    if not serial or not package:
        return None
    try:
        return src.installed(str(serial), str(package).split(":", 1)[0])
    except runner.RunnerError:
        return None


def recording(st: dict) -> bool:
    """Whether a recording is under way: `collect` running, from anywhere, or
    a check this page started (#1281). The phone is then asked nothing it
    need not be: a read of an APK there would run beside the launches it
    measures, and a macrobenchmark's round replaces the app meanwhile."""
    if (st.get("collect") or {}).get("status") == "running":
        return True
    if st.get("project"):
        run = job.read(Path(st["project"]), "check")
        return run is not None and run.get("status") == job.RUNNING
    return False


def app(cfg: Config | None, facts: scan_mod.Facts | None, said: dict[str, list[str]],
        build: installed_mod.Build | None = None) -> dict[str, Any]:
    """The app, from `scan`: whether a recording of it will show the app at
    all (profileable), and which build to measure.

    Whether it can be traced is the build's on the phone, where `build` read
    one (#1281): `collect` records what is installed, and a plugin may put
    `<profileable>` into a build type's merged manifest that no source
    manifest has. Where there is none, or its manifest did not read, it is
    the sources'."""
    name = app_name(cfg, facts)
    behind = [("echolot scan", s) for key in ("profileable", "start") for s in said.get(key, [])]
    traced = build.traceable if build is not None and build.installed else None
    if traced is not None:
        how = ("profileable by the shell" if build.profileable else "debuggable" if build.debuggable
               else "neither profileable nor debuggable")
        behind.append(("the phone", f"{build.package} is installed ({build.apk}): its manifest makes it {how}."))
    found = facts.app if facts is not None else None
    if not found:
        behind += [("echolot scan", s) for s in said.get("notes", [])[:1]]
        if name:
            return _line(GREY, name, Said("ready.app.elsewhere", "is named in the config. Its code is not in this "
                         "folder, so echolot cannot say which build of it to measure."), behind)
        if facts is not None and facts.looked:
            # The root of a project whose modules were read: it was told that
            # no Android app was in its folder (#1101). Where echolot looked,
            # and how it reads a manifest, instead.
            looked = looked_words(facts.looked)
            return _line(RED, APP, Said("ready.app.no_launcher", f"was not found in this project: echolot read the "
                         f"modules in {looked}, and no manifest of theirs declares a launcher Activity, the screen "
                         "the launcher opens. It reads a module's `src/main/AndroidManifest.xml`, or the file its "
                         "build script names with `manifest.srcFile`.", looked=looked), behind)
        return _line(RED, APP, Said("ready.app.none", "was not found: no Android project with a launcher Activity "
                     "is in this folder. Start `echolot ui` in the folder of the app's project."), behind)
    lead = name or APP
    if traced is False and found.get("profileable"):
        # The edit is made and the build on the phone is older than it: the
        # step left is the build and the install, not the tag (#1306).
        return _line(RED, lead, Said("ready.app.reinstall", "cannot be measured yet: the build of it installed "
                     "on the phone is neither profileable nor debuggable, and a recording of it shows nothing of "
                     f"the app. `{found['manifest']}` already has `<profileable android:shell=\"true\" />`, and "
                     "the build on the phone was made before it: build the app and install it again.",
                     manifest=found["manifest"]), behind)
    if traced is False:
        return _line(RED, lead, Said("ready.app.not_traced", "cannot be measured yet: the build of it installed "
                     "on the phone is neither profileable nor debuggable, and a recording of it shows nothing of "
                     "the app. Add `<profileable android:shell=\"true\" />` inside `<application>` in "
                     f"`{found['manifest']}`, then build and install it again.", manifest=found["manifest"]), behind)
    if traced is None and not (found.get("profileable") or found.get("profileable_by")):
        return _line(RED, lead, Said("ready.app.not_profileable", "cannot be measured yet: a release-like build "
                     "of it shows nothing of the app in a recording. Add `<profileable android:shell=\"true\" />` "
                     f"inside `<application>` in `{found['manifest']}`, then build and install it again.",
                     manifest=found["manifest"]), behind)
    best = scan_mod.preferred(facts.variants)
    if best is None:
        return _line(GREEN, lead, Said("ready.app.no_variant", "can be measured. Which build to take could not "
                     "be read from its build script."), behind)
    if best.get("debuggable") is True:
        # `preferred` puts a debuggable variant last: when it comes first,
        # every variant is one.
        return _line(RED, lead, Said("ready.app.only_debuggable", "has only debuggable builds, and a debuggable "
                     "build runs slower and differently: what is measured on it is not what a user gets. Add a "
                     "build type that is not debuggable, the way a `benchmark` one is."), behind)
    chosen = measured(cfg, facts)
    if chosen is None:
        # The config measures a package no variant installs as (#812): what
        # a phone answers to that name is an install of something else, an
        # old build of another variant, and never this code. Said only when
        # every variant's package was read whole: a part set where `scan`
        # does not read it may be the one that makes the name.
        ids = list(dict.fromkeys(v["application_id"] for v in facts.variants if v.get("application_id")))
        if ids and not any(v.get("unread") for v in facts.variants):
            makes = ", ".join(f"`{i}`" for i in ids[:6])
            return _line(RED, lead, Said("ready.app.other_package", "is not a package this project's build script "
                         f"makes: it makes {makes}. A phone that answers to the name has another build on it, and "
                         "what is measured there is not this code. Set `project.package` in `echolot.yml` to "
                         f"`{best['application_id']}`, the `{best['name']}` build's, and install that build.",
                         makes=makes, package=best["application_id"], build=best["name"]), behind)
        return _line(GREEN, lead, Said("ready.app.unmatched", "can be measured. Which of this project's builds "
                     "installs as it could not be read from its build script."), behind)
    if chosen.get("debuggable") is True:
        return _line(RED, lead, Said("ready.app.debug", f"is the `{chosen['name']}` build, and a debug build runs "
                     "slower and differently: what is measured on it is not what a user gets. Set "
                     f"`project.package` in `echolot.yml` to `{best['application_id']}`, the `{best['name']}` "
                     "build's, and install that build.", chosen=chosen["name"], package=best["application_id"],
                     build=best["name"]), behind)
    text = Said("ready.app.ok", f"can be measured on the `{chosen['name']}` build.", build=chosen["name"])
    if chosen.get("unread"):
        # Part of the package is set where `scan` does not read it (#816):
        # the name may lack a suffix, and an old install of another variant
        # answers to the short one.
        base = str(chosen.get("application_id") or lead)
        text = joined([text, Said("ready.app.longer_name", "Part of its package is set where echolot does not "
                                  "read it, so the build may install under a longer name, and a phone that "
                                  "answers to this one may have another build on it: "
                                  f"`adb shell pm list packages {base}` lists the ones installed.", package=base)])
    return _line(GREEN, lead, text, behind)


def looked_words(looked: list[str]) -> str:
    """The module folders `scan` read for an app it did not find: three by
    name, the rest counted."""
    names = joined([Said("ready.looked.here", "this folder") if f in ("", ".") else f"`{f}`" for f in looked[:3]],
                   ", ")
    if len(looked) > 3:
        return Said("ready.looked.more", f"{names} and {len(looked) - 3} more", names=names, n=len(looked) - 3)
    return names


def measured(cfg: Config | None, facts: scan_mod.Facts) -> dict | None:
    """The variant a recording measures: the one the config's package
    installs as, else the one `scan` would start from. `None` when the
    config names a package no variant installs as, or when a variant's
    package could not be read and so cannot be matched."""
    pkg = None
    if cfg is not None:
        with contextlib.suppress(ConfigError):
            pkg = cfg.value(PACKAGE)
    if not pkg:
        return scan_mod.preferred(facts.variants)
    return scan_mod.preferred([v for v in facts.variants if v.get("application_id") == str(pkg)])


# ---------------------------------------------------------------------------
# the next step


_AGENT = {
    "claude": ("/echolot", Said("ready.how.claude", "Paste it into Claude Code opened on this project.")),
    "plugin": (None, Said("ready.how.plugin", "Ask the agent that has echolot's plugin: its echolot skill takes "
                          "this step.")),
    "any": ("echolot guide", Said("ready.how.any", "Run it for your agent: it prints how the agent takes this "
                                  "step.")),
}
_TERMINAL = Said("ready.how.terminal", "Run it in a terminal opened in the project's folder, then press Refresh.")


def next_step(st: dict, says: dict[str, list[str]], cfg: Config | None) -> dict[str, Any]:
    """What to do next, as a plain sentence and a command to copy.

    Which step it is comes from `state.next_kind`, the command from the
    functions `next` builds its own line from, and that line is kept beside
    them: the page says the step in plain words and shows the CLI's.
    """
    kind = state.next_kind(st)
    step: dict[str, Any] = {"kind": kind, "text": "", "command": None, "how": _TERMINAL, "note": None, "red": None,
                            "behind": [("echolot", f"next: {said}") for said in says.get("next", [])]}
    ask, how_agent = _AGENT[state.door(st)]
    if kind == "upgrade":
        step.update(text=Said("ready.next.upgrade", "This project's files for the agent were written by a newer "
                              f"echolot than the one running here. Upgrade it: {layer.UPGRADE}. Then press Refresh.",
                              command=layer.UPGRADE),
                    how=None)
    elif kind == "init":
        fresh = st.get("layer_verdict") == "absent"
        step.update(text=(Said("ready.next.init", "echolot is not set up in this project yet. This installs its "
                               "files for the agent and checks this computer.") if fresh else
                          Said("ready.next.init_older", "echolot's files in this project are from an older "
                               "version. This brings them up to date.")),
                    command="echolot init", older=not fresh)
    elif kind == "doctor":
        step.update(text=Said("ready.next.doctor", "This computer's last self-check did not pass, so no report "
                              "made here can be trusted. Run it again and fix what it names."),
                    command="echolot doctor")
    elif kind == "setup":
        step.update(text=Said("ready.next.setup", "echolot does not know this app yet: the project has no "
                              "`echolot.yml`. An agent writes it from the repository and one trial recording."),
                    command=ask if ask != "echolot guide" else "echolot guide setup", how=how_agent)
    elif kind == "fix-config":
        # The reason in the step itself: under All settings alone it is
        # folded away. It is echolot's own line, in English in every
        # language, so the page quotes it under the sentence as the
        # terminal prints it (`says`) and does not run it on inside a
        # sentence of its own (#1676). `project_state` already names the
        # file as it is in the project.
        step.update(text=Said("ready.next.fix_config", "`echolot.yml` is there and does not load, so nothing can "
                              "be read from it. Fix what echolot says below, then press Refresh."),
                    says=[("echolot", str(st["config"]["error"]))], how=None)
    elif kind == "resume-or-new":
        question = (st.get("hunt") or {}).get("question") or Said("ready.next.earlier_question",
                                                                   "the earlier question")
        step.update(text=Said("ready.next.resume", f"An investigation is open: \"{question}\". An agent asks "
                              "whether to carry on with it or to start a new one.", question=question),
                    command=ask, how=how_agent)
    else:
        if kind == "init-force":
            step["note"] = Said("ready.next.init_force", "One thing only you can settle first: some files under "
                                "`.claude/` differ from the ones this echolot installs and may carry edits made "
                                "here. `echolot init` lists them, and `echolot init --all` overwrites them: keep "
                                "the edits with git before that.")
        elif kind == "fix-settings":
            step["note"] = Said("ready.next.fix_settings", "`.claude/settings.json` does not parse, so echolot "
                                "cannot add its permission to it. Fix it by hand when you can; the step below "
                                "works without it.")
        what, command = state.by_hand(st)
        step["what"] = what
        scenario = (st.get("config") or {}).get("scenario") or Said("ready.next.the_scenario", "the scenario")
        if what == "collect":
            mode = ""
            if cfg is not None:
                with contextlib.suppress(ConfigError):
                    mode = str(cfg.value(runner.MODE))
            step.update(text=(Said("ready.next.collect_gradle", f"There are no recordings of `{scenario}` yet. "
                                   "This runs its macrobenchmark on the phone and gathers the recordings it "
                                   "writes.", scenario=scenario)
                              if mode == "gradle" else
                              Said("ready.next.collect", f"There are no recordings of `{scenario}` yet. This "
                                   "opens the app on the phone a few times and records each run. Nothing in your "
                                   "code changes.", scenario=scenario)),
                        command=command)
        else:
            count = (st.get("traces") or {}).get("scenario")
            if count is None:
                count = (st.get("traces") or {}).get("count")
            step.update(text=Said("ready.next.analyze", f"The recordings of `{scenario}` are there, {count} of "
                                  "them. This reads them into a report and says in plain words what is fine and "
                                  "what needs attention.", scenario=scenario, n=count),
                        command=command)
    return step


# ---------------------------------------------------------------------------
# all settings: what the simple page decides, and what stands behind each


# Where a threshold comes from, in words: built in, the config's, the scenario's.
_SOURCE = {"default": Said("ready.set.source.default", "built-in"),
           "config": Said("ready.set.source.config", "set in the config"),
           "scenario": Said("ready.set.source.scenario", "set for this scenario")}


def _source_words(source: str) -> Said | str:
    parts = [_SOURCE.get(part, part) for part in source.split("+")]
    if len(parts) == 2:
        return Said("ready.set.source.both", f"{parts[0]} and {parts[1]}", a=parts[0], b=parts[1])
    return parts[0] if len(parts) == 1 else " and ".join(parts)


def _provenance(cfg: Config, key: str) -> Said | None:
    """What follows an anchor a person confirmed in the config (`Config.confirmed`)."""
    where = "scenario" if cfg.get("scenarios") is None else f"scenarios.{cfg.scenario_name}"
    if f"{where}.{key}.name" in cfg.confirmed():
        return Said("ready.set.confirmed", "Confirmed by you in the config.")
    return None


def _anchor(name: str, confirmed: Said | None) -> Said:
    """An anchor of the window, by its name, and who confirmed it."""
    said = Said("ready.set.anchor", f"`{name}`.", name=name)
    return joined([said, confirmed]) if confirmed else said


# The names of the rows of "All settings", by what each is about. Each is a
# message of the pages' catalogs (#1548): a page in another language says
# the drawer in that one, and `echolot`'s own lines under a row as they are.
LABEL = {
    "config": Said("ready.set.label.config", "Config"),
    "build": Said("ready.set.label.build", "Build to measure"),
    "noted": Said("ready.set.label.noted", "What scan noted"),
    "start_from": Said("ready.set.label.start_from", "A config to start from"),
    "runner": Said("ready.set.label.runner", "How it runs on the phone"),
    "measured": Said("ready.set.label.measured", "What is measured"),
    "opens": Said("ready.set.label.opens", "Starts at"),
    "closes": Said("ready.set.label.closes", "Ends at"),
    "runs": Said("ready.set.label.runs", "Runs"),
    "records": Said("ready.set.label.records", "Each run records for"),
    "limit": Said("ready.set.label.limit", "Time limit"),
    "thresholds": Said("ready.set.label.thresholds", "Thresholds"),
    "toolchain": Said("ready.set.label.toolchain", "Toolchain"),
    "next": Said("ready.set.label.next", "The next step"),
    "files": Said("ready.set.label.files", "Recordings and reports"),
    "hunts": Said("ready.set.label.hunts", "Investigations"),
}


def settings(st: dict, head: str, says: dict[str, list[str]], cfg: Config | None,
             facts: scan_mod.Facts | None, said: dict[str, list[str]]) -> list[dict[str, Any]]:
    """The rows of "All settings", read-only: a name, a sentence, and what
    `echolot` and `echolot scan` say behind it. `kind` names a row the page
    draws its own way: the time limit, which it may let the reader set. The
    config's row, where the config names several scenarios, also holds by
    scenario (`ran`) the sentence that the page is about that one because a
    check of it just ended done; its `text` gives the reason the page has
    otherwise."""
    rows: list[dict[str, Any]] = []

    def row(kind: str, text: str, behind: list[tuple[str, str]] | None = None,
            more: list[str] | None = None) -> None:
        rows.append({"kind": kind, "label": LABEL[kind], "text": text, "more": more or [], "behind": behind or []})

    status_config = [("echolot", f"config: {s}") for s in says.get("config", [])]
    known = st.get("config")
    if known is None:
        row("config", Said("ready.set.config.none", "None yet: the project has no `echolot.yml`. The rows below are "
                           "what `echolot scan` reads from the repository to start one from."), status_config)
    elif known.get("error"):
        row("config", joined([Said("ready.set.config.broken", "`echolot.yml` does not load:"),
                              _sentence(known["error"])]), status_config)
    else:
        names = known.get("scenarios") or []
        scenario = known["scenario"]
        local = Said("ready.set.config.local", "`local.yml` beside it is applied on top.") if known.get("local") else None

        def and_local(text: Said) -> Said:
            return joined([text, local]) if local else text

        def others(name: str) -> str:
            return ", ".join(f"`{n}`" for n in names if n != name)

        text: Said = Said("ready.set.config.one", f"`echolot.yml`, scenario `{scenario}`.", scenario=scenario)
        ran: dict[str, Said] = {}
        if len(names) > 1:
            text = Said("ready.set.config.several", f"`echolot.yml` names {len(names)} scenarios. This page is about "
                        f"`{scenario}`: the open investigation's, else the first. The others: {others(scenario)}.",
                        n=len(names), scenario=scenario, others=others(scenario))
            # The sentence for each scenario a check that ended done may put
            # the page on (`check.on_run`): the page picks the one it is about.
            ran = {name: and_local(Said("ready.set.config.several_ran", f"`echolot.yml` names {len(names)} scenarios. "
                                   f"This page is about `{name}`: the check that just ended. The others: "
                                   f"{others(name)}.", n=len(names), scenario=name, others=others(name)))
                   for name in names}
        row("config", and_local(text), status_config)
        rows[-1]["ran"] = ran

    # The build to measure, from the repository.
    found = facts.app if facts is not None else None
    start = [("echolot scan", s) for s in said.get("start", [])]
    if found:
        # The build the config's package installs as, the one the app line
        # speaks of (#812); scan's pick when the config names none of them.
        chosen = measured(cfg, facts) or scan_mod.preferred(facts.variants)
        if chosen:
            # `measure` is scan's answer to "measure on it?": "yes —
            # release-like and profileable", "no — debuggable: …", which a
            # page says in its language (#1671).
            measure = _verdict(chosen["measure"])
            text = Said("ready.set.build.chosen", f"`{chosen['name']}`. Measure on it: {measure}.",
                        name=chosen["name"], measure=measure)
            if chosen.get("application_id"):
                text = joined([text, Said("ready.set.build.installs", f"It installs as `{chosen['application_id']}`.",
                                          id=chosen["application_id"])])
            others = joined([Said("ready.set.build.other", f"`{v['name']}`: {_verdict(v['measure'])}", name=v["name"],
                                  measure=_verdict(v["measure"])) for v in facts.variants
                             if v["name"] != chosen["name"]], "; ")
            row("build", text, start,
                more=[Said("ready.set.build.others", f"The other builds, and whether to measure on each. {others}.",
                           others=others)] if others else [])
        else:
            row("build", Said("ready.set.build.no_variant", "The build script names no variant echolot can read."),
                [("echolot scan", s) for s in said.get("notes", [])])
    else:
        row("build", Said("ready.set.build.unknown", "Not known: the app's code is not in this folder."),
            [("echolot scan", s) for s in said.get("notes", [])[:1]])

    noted = [("echolot scan", s) for s in said.get("notes", [])]
    if noted and found:
        row("noted", Said("ready.set.noted", "Things about the repository and the devices that may need a look."), noted)

    if cfg is None:
        if known is None and facts is not None and found:
            row("start_from", Said("ready.set.start_from", "What `echolot scan` proposes, every value with where it "
                                   "came from."), more=["\n".join(scan_mod.skeleton(facts))])
        row("toolchain", _toolchain(head))
        return rows

    # How the scenario runs on the phone.
    try:
        section = cfg.runner
        mode = str(runner.MODE.read(section))
    except ConfigError as e:
        section, mode = {}, ""
        row("runner", _sentence(str(e)))
    if mode == "launch":
        row("runner", Said("ready.set.runner.launch", "echolot stops the app and starts it again itself, once per run "
                           "(`runner.mode: launch`)."), status_config)
    elif mode == "command":
        command = runner.COMMAND.read(section) or "none named"
        row("runner", Said("ready.set.runner.command", "A command of the project starts it, once per run "
                           f"(`runner.mode: command`): `{command}`.", command=command), status_config)
    elif mode == "gradle":
        task = " ".join(str(x) for x in [runner.GRADLE.read(section), runner.GRADLE_TASK.read(section) or "?",
                                         *(runner.GRADLE_ARGS.read(section) or [])])
        row("runner", Said("ready.set.runner.gradle", "A macrobenchmark of the project runs it (`runner.mode: gradle`): "
                           f"`{task}`.", task=task), status_config + [("echolot scan", s) for s in said.get("benchmarks", [])[:1]])
    elif mode:
        row("runner", Said("ready.set.runner.unknown", f"`runner.mode: {mode}`, which echolot does not know.", mode=mode),
            status_config)

    # Where the window opens and closes.
    try:
        if cfg.scenario_window == LAUNCH:
            row("measured", Said("ready.set.measured.launch", "The launch itself, as the phone records it (`window: "
                                 "launch`): from the moment the app is asked to start. The recording decides the end: "
                                 "the launch's end as the platform records it, or the app's `reportFullyDrawn` when "
                                 "that comes later. The report says which."))
        else:
            first, last = cfg.scenario_start, cfg.scenario_end
            row("opens", (Said("ready.set.opens.none", "The start of the recording: the config names no start.")
                          if first == NO_ANCHOR else _anchor(first, _provenance(cfg, "start"))))
            row("closes", (Said("ready.set.closes.none", "The end of the recording: the config names no end.")
                           if last == NO_ANCHOR else _anchor(last, _provenance(cfg, "end"))))
    except ConfigError as e:
        row("measured", _sentence(str(e)))

    # How many runs, and how long each records.
    if mode == "gradle":
        row("runs", Said("ready.set.runs.gradle", "The macrobenchmark decides: it runs as many as its own "
                         "`measureRepeated` asks for, and every recording it writes is gathered."))
    elif mode:
        named = "iterations" in section
        runs = runner.ITERATIONS.read(section)
        text = (Said("ready.set.runs.named", f"{runs}, from `runner.iterations`.", n=runs) if named
                else Said("ready.set.runs.default", f"{runs}, the default.", n=runs))
        if named and runs != 5:
            text = joined([text, Said("ready.set.runs.own", "A command that says `-n` asks for its own number: "
                                      "`-n` wins.")])
        row("runs", text)
        if mode in ("launch", "command"):
            ms = runner.DURATION_MS.read(section)
            span = _seconds(ms)
            row("records", Said("ready.set.records.named", f"{span}, from `runner.duration_ms`.", span=span)
                if "duration_ms" in section else Said("ready.set.records.default", f"{span}, the default.", span=span))

    # The time limit.
    try:
        budget = cfg.scenario_budget_ms
    except ConfigError as e:
        row("limit", _sentence(str(e)))
    else:
        # The line to edit comes after what the row reads: where the page
        # may rewrite the limit's line, its field stands there instead
        # (`echolot/time_limit.py`).
        under = "scenario" if cfg.get("scenarios") is None else f"scenarios.{cfg.scenario_name}"
        if budget is None:
            row("limit", Said("ready.set.limit.none", "None is set. The report then says how long the scenario takes "
                              "and holds that against nothing."),
                more=[Said("ready.set.limit.how", f"A line under `{under}:` in `echolot.yml` sets one, in "
                           "milliseconds: `budget_ms: 2000` is 2 seconds.", under=under)])
        else:
            limit, ms = plain.hum_limit(budget), f"{budget:g}"
            row("limit", Said("ready.set.limit.set", f"{limit} (`budget_ms: {ms}`). The report's first line holds "
                              "the scenario against it.", limit=limit, ms=ms),
                more=[Said("ready.set.limit.edit", f"To change it, edit that line under `{under}:` in `echolot.yml`.",
                           under=under)])

    # The thresholds, and where each comes from.
    try:
        plan = analyze.plan_detectors(cfg)
        off = sorted(cfg.disabled_detectors)
    except ConfigError as e:
        row("thresholds", _sentence(str(e)), status_config)
    else:
        tuned = sum(1 for _, _, source in plan if source != "default")
        total = len(plan)
        text = (Said("ready.set.thresholds.built_in", f"All {total} checks run on their built-in thresholds.",
                     n=total) if not tuned else
                Said("ready.set.thresholds.tuned", f"{tuned} of {total} checks run on thresholds set in the config, "
                     f"the other {total - tuned} on the built-in ones.", tuned=tuned, n=total, rest=total - tuned))
        if off:
            text = joined([text, Said("ready.set.thresholds.off", f"{len(off)} more {'is' if len(off) == 1 else 'are'} "
                                      "switched off in the config.", n=len(off))])
        each = []
        for det, overrides, source in plan:
            # A pattern is not a threshold: only the numbers, as on the report's panel.
            numbers: list[Any] = []
            for key, value in {**det.params, **overrides}.items():
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    continue
                shipped = det.params.get(key)
                if (key in overrides and shipped != value and isinstance(shipped, (int, float))
                        and not isinstance(shipped, bool)):
                    numbers.append(Said("ready.set.threshold.moved", f"`{key}` {value:g}, built-in is {shipped:g}",
                                        key=key, value=Figure(f"{value:g}"), shipped=Figure(f"{shipped:g}")))
                else:
                    numbers.append(Said("ready.set.threshold.value", f"`{key}` {value:g}", key=key,
                                        value=Figure(f"{value:g}")))
            each.append({"id": det.id, "title": det.plain_title,
                         "numbers": joined(numbers, " · ") if numbers else Said("ready.set.threshold.none",
                                                                               "no threshold"),
                         "source": _source_words(source)})
        each += [{"id": name, "title": "", "numbers": "", "source": Said("ready.set.source.off",
                                                                         "switched off in the config")}
                 for name in off]
        rows.append({"kind": "thresholds", "label": LABEL["thresholds"], "text": text, "more": [],
                     "behind": status_config, "each": each})

    row("toolchain", _toolchain(head))
    return rows


def _seconds(ms: Any) -> str:
    try:
        return f"{float(ms) / 1000:g} s"
    except (TypeError, ValueError):
        return f"{ms} ms"


def _toolchain(head: str) -> Said | str:
    """The versions of `echolot`'s first line, without the folder it ends
    with, each a name and its version as the CLI writes them."""
    parts = [p.strip() for p in head.split(" · ") if p.strip()]
    return " · ".join(f"`{p}`" for p in parts[:2]) or Said("ready.set.toolchain.unknown", "unknown")


# ---------------------------------------------------------------------------
# the reports there are


_UNIT = {"s": "second", "m": "minute", "h": "hour", "d": "day"}
# A length of time in words, by its unit, and the same as long ago.
_SPAN = {"s": "ready.span.s", "m": "ready.span.m", "h": "ready.span.h", "d": "ready.span.d"}
_AGO = {"s": "ready.ago.s", "m": "ready.ago.m", "h": "ready.ago.h", "d": "ready.ago.d"}


def _spelled(short: str) -> str:
    """A length of time as the CLI writes it (`20m`, `2h`, `96d`), in words:
    20 minutes, 2 hours, 96 days. The number and the unit stay the CLI's."""
    m = re.fullmatch(r"(\d+)([smhd])", str(short).strip())
    if not m:
        return str(short)
    n = int(m.group(1))
    return Said(_SPAN[m.group(2)], f"{n} {_UNIT[m.group(2)]}{'' if n == 1 else 's'}", n=n)


def _ago(epoch: float | None) -> str | None:
    """`when.ago` in words: "96 days ago", and "just now" under a minute,
    where "0 seconds ago" was said of a report made that moment (#1534).
    None for a time that is not known."""
    said = when.ago(epoch)
    if not said.endswith(" ago"):
        return None
    m = re.fullmatch(r"(\d+)([smhd])", said[:-4].strip())
    if not m:
        return f"{said[:-4]} ago"
    if m.group(2) == "s" and int(m.group(1)) < 60:
        return Said("ready.ago.just_now", "just now")
    return Said(_AGO[m.group(2)], f"{_spelled(said[:-4])} ago", n=int(m.group(1)))


def _times(n: int) -> str:
    if n == 1:
        return Said("ready.times.once", "once")
    if n == 2:
        return Said("ready.times.twice", "twice")
    return Said("ready.times.many", f"{n} times", n=n)


def _report(path: Path) -> dict[str, Any] | None:
    """A report with its plain reading, or None for a file that is no report.
    One written before those keys existed is read as `report --plain` reads it."""
    try:
        report = report_page._read(cli._load_report(path))
    except (ConfigError, OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return report if isinstance(report.get("verdict"), dict) else None


# How many launches a report was made from, by what one of them is called
# (`plain._Ctx.noun`): one, spelled out, and more.
_RUNS = {"launch": ("ready.runs.one_launch", "ready.runs.launch"), "run": ("ready.runs.one_run", "ready.runs.run"),
         "recording": ("ready.runs.one_recording", "ready.runs.recording")}


# The levels of a check that found something: what the board's open lanes hold.
_FOUND = (plain.NEEDS_ATTENTION, plain.WORTH_A_LOOK)


def report_words(rep: dict, report: dict[str, Any], said: str, *, counts: bool = True) -> str:
    """What `echolot` says of a report in one line of shorthand, as sentences:
    when it was made and from how many launches, how many checks found
    something, and whether the settings changed since. Without `counts`, all
    but how many checks found something, for the board's foot: its lanes say
    that.

    The facts are the ones that line is printed from (`state._report`), a
    detector is a check and a recording a launch or a run, as in the plain
    reading. How many checks found something is the report's own reading,
    the ones that need attention or are worth a look, of every check it
    holds: what the start page's board has in its open lanes and in all of
    them. A check that found only a marker to move found no finding, as the
    rule of the colours says, though the line counts it as fired. Whether
    the config changed since is read off the line itself: the rule is
    `status`'s.
    """
    ctx = plain._Ctx(report)
    made = _ago(when.iso_epoch(rep.get("generated_at")))
    n = int(rep.get("runs") or 1)
    runs = Said(_RUNS.get(ctx.noun, _RUNS["run"])[n != 1], _counted(n, ctx.noun, ctx.plural), n=n)
    out = [Said("ready.report.made_ago", f"Made {made} from {runs}.", made=made, runs=runs) if made
           else Said("ready.report.made", f"Made from {runs}.", runs=runs)]
    levels = [det.get("attention") for det in report.get("detectors") or []]
    if levels:
        total, found = len(levels), sum(level in _FOUND for level in levels)
    else:
        total, found = rep.get("run"), int(rep.get("fired") or 0)
    if isinstance(total, int) and total > 0 and counts:
        if found == 0:
            out.append(Said("ready.report.one_nothing", "The one check found nothing.") if total == 1 else
                       Said("ready.report.none", f"None of the {total} checks found anything.", n=total))
        elif found >= total:
            out.append(Said("ready.report.one_something", "The one check found something.") if total == 1 else
                       Said("ready.report.each", f"Each of the {total} checks found something.", n=total))
        else:
            out.append(Said("ready.report.some", f"{found} of the {total} checks found something.", found=found,
                            n=total))
    if "made with --defaults" in said:
        out.append(Said("ready.report.defaults", "It was made on the built-in thresholds, not the config's."))
    elif "made with an older config" in said:
        out.append(Said("ready.report.older_config", "The settings have changed since."))
    return joined(out)


def latest(st: dict) -> list[dict[str, Any]]:
    """The last report of each scenario: `key` is the scenario when the config
    has several, None for the one report. `plain` is what the page says of
    it, `plain_beside` the same but how many checks found something, for the
    foot of the board, whose lanes say that, `said` the line `echolot` prints, kept
    for "All settings". A report
    that reads also gives what its window is (`noun`: launch, run or
    recording), how long it took (`took_ms`, the median over its repeats),
    its checks as the start page's board holds them (`checks`,
    `report_page.board`), how long ago its recordings were made (`at`,
    words; else when it was written, and None where neither is known), how
    many there are (`runs`), how many of its checks need attention
    (`attention`, as its page counts them), the fastest, the median and the
    slowest of them (`spread`, as `report_page.spread` gives them) and how
    the main thread spent the window (`main_thread`, the report's own, None
    where it has none). A file there that is no report is `unread`; a
    report from before the config named several scenarios says where it is
    and where the next one goes (`old`), in `plain` as well."""
    project, known = st["project"], st.get("config")
    usable = known if known and not known.get("error") else None
    each = ([(sc["name"], state.report_of(st, sc), sc.get("sha")) for sc in st["scenarios"]] if st.get("scenarios")
            else [(None, st.get("report"), (usable or {}).get("sha"))])
    out = []
    for name, rep, sha in each:
        entry = entry_of(project, usable, name, rep, sha)
        if rep and entry.get("path") is not None and name and rep is st.get("old_report"):
            # Made while the config named this scenario alone (#1311).
            at = cli._rel_to(rep["path"], project)
            entry["old"] = Said(
                "ready.latest.old", f"{name}'s report is still at `{at}`, where it was written before the config "
                f"named several scenarios; the next check of {name} compares with it and writes its report to "
                f"`.echolot/out/{name}/`.",
                path=at, scenario=name)
            entry["plain"] = joined([entry["plain"], entry["old"]])
        out.append(entry)
    return out


def entry_of(project: Path, usable: dict | None, name: str | None, rep: dict | None,
             sha: Any = None) -> dict[str, Any]:
    """One report as `latest` lists it, `rep` as `state` finds it (its
    `path`), or None where there is none. `name` is its scenario where the
    config names several."""
    # Each report against what of the config applies to its scenario (#928).
    mine = {**usable, "sha": sha} if usable else None
    entry: dict[str, Any] = {"key": name, "scenario": name or (usable or {}).get("scenario"),
                             "path": None, "verdict": None,
                             "plain": Said("ready.latest.none", "No report yet. It appears here once its "
                                           "recordings are read."),
                             "said": cli._report_text(rep, mine, project, "no report yet")}
    if rep:
        report = None if rep.get("error") else _report(rep["path"])
        if report is None:
            # A file that is there and is no report has no page to open.
            entry["plain"] = Said("ready.latest.unread", "A report file is there and does not read. Run "
                                  "`echolot analyze` again to write it anew.")
            entry["unread"] = True
        else:
            # What the verdict measured and how long it took, for the
            # start page's figures, said as the verdict says them.
            ctx = plain._Ctx(report)
            notes, anchor_notes, anchor_more = report_page.split_notes(report)
            entry.update(verdict=plain.said_verdict(report, ctx), path=rep["path"],
                         plain=report_words(rep, report, entry["said"]),
                         plain_beside=report_words(rep, report, entry["said"], counts=False),
                         notes=notes, anchor_notes=anchor_notes, anchor_more=anchor_more, noun=ctx.noun, took_ms=ctx.window_ms,
                         runs=_runs(report), spread=report_page.spread(report),
                         main_thread=(report.get("window") or {}).get("main_thread") or None,
                         checks=report_page.board(report),
                         attention=sum(1 for c in report_page._checks(report) if c["kind"] == "red"),
                         at=_recorded_ago(report))
    return entry


def _recorded_ago(report: dict[str, Any]) -> str | None:
    """How long ago a report's recordings were made, in words (`_ago`): the
    newest of them where each says when it began (`recorded_at`, one stamp,
    or one for each recording of a set), else when the report was written,
    and None where neither is known."""
    began = report.get("recorded_at")
    stamps = [began] if isinstance(began, str) else began if isinstance(began, list) else []
    epochs = [at for at in map(when.iso_epoch, stamps) if at is not None]
    newest = max(epochs) if epochs and len(epochs) == len(stamps) else None
    return _ago(newest if newest is not None else when.iso_epoch(report.get("generated_at")))


def hunt_words(h: dict[str, Any]) -> str:
    """What `hunt --list` says an investigation did, as sentences: how many
    times the app was recorded, how many reports it kept, and how long it has
    been open or how long it ran. The counts are the record's, and the
    length of time is `hunt._ran_for`. The day it opened is the list's to
    say, as people say a day (`start_page._investigation`), so the sentence
    names no date of its own."""
    recorded, kept = int(h.get("collects") or 0), int(h.get("reports") or 0)
    times = _times(recorded)
    first = (Said("ready.hunt.recorded", f"The app was recorded {times}", times=times) if recorded
             else Said("ready.hunt.not_recorded", "The app was not recorded"))
    first = joined([first, Said("ready.hunt.kept_none", " and no report was kept.") if not kept else
                    Said("ready.hunt.kept_one", " and one report was kept.") if kept == 1 else
                    Said("ready.hunt.kept", f" and {kept} reports were kept.", n=kept)], "")
    ran = hunt_mod._ran_for(h)
    span = _spelled(ran) if ran else None
    if (h.get("status") or "open") == "open":
        second = (Said("ready.hunt.open_for", f"It is open, with {span} of work so far.", span=span) if ran
                  else Said("ready.hunt.open", "It is open."))
    else:
        if ran:
            second = Said("ready.hunt.ended_after", f"It ended, after {span}.", span=span)
        else:
            second = Said("ready.hunt.ended", "It ended.")
    return joined([first, second])


def investigations(project: Path) -> list[dict[str, Any]]:
    """Every investigation, newest first, as `hunt --list` reads them, each
    with the numbers of the reports it filed: `reports` the ones that read,
    `unread` the ones that are there and do not."""
    out = []
    for found in state.investigations(project):
        h, filed = found["hunt"], found["reports"]
        out.append({
            "n": h.get("n"), "current": bool(h.get("current")),
            "opened_at": h.get("opened_at"), "status": h.get("status") or "open",
            "question": h.get("question") or "", "asked": h.get("asked"), "plain": hunt_words(h),
            "conclusion": h.get("conclusion") if isinstance(h.get("conclusion"), str) else None,
            # What its own page shows, for the link to it: the agent's answer
            # (a verdict, or the text it was closed with), the rounds so far
            # of one still open, the rounds of one that was left.
            "page": (Said("ready.inv.answer", "Agent's answer") if isinstance(h.get("verdict"), dict)
                     or h.get("status") == "concluded"
                     else Said("ready.inv.so_far", "The rounds so far") if (h.get("status") or "open") == "open"
                     else Said("ready.inv.rounds", "Its rounds")),
            "reports": [k for k, data in sorted(filed.items()) if data is not None and "detectors" in data],
            "unread": [k for k, data in sorted(filed.items()) if data is None or "detectors" not in data],
        })
    return out


def behind(ready: list[dict[str, Any]], step: dict[str, Any], says: dict[str, list[str]],
           project: Path, any_investigation: bool) -> list[dict[str, Any]]:
    """The rows of "All settings" that are no setting: what `echolot` prints
    behind each sentence the page says in its own words. The three ready
    lines, the next step, the recordings and reports, the investigations."""
    rows = [{"label": line["lead"], "text": _STATE_SAID.get(line["tone"]) or line["state"].capitalize() + ".",
             "behind": line["behind"]} for line in ready]
    if step.get("behind"):
        rows.append({"kind": "next", "label": LABEL["next"], "text": "", "behind": step["behind"]})
    files = [("echolot", f"{key}: {said}") for key in ("traces", "report", "scenario") for said in says.get(key, [])]
    if files:
        rows.append({"kind": "files", "label": LABEL["files"], "text": "", "behind": files})
    hunts = [("echolot", f"hunt: {said}") for said in says.get("hunt", [])]
    if any_investigation:
        hunts += [("echolot hunt --list", " ".join(line.split())) for line in hunt_mod.list_rows(project)]
    if hunts:
        rows.append({"kind": "hunts", "label": LABEL["hunts"], "text": "", "behind": hunts})
    return rows


def archived(project: Path, n: int, k: int) -> tuple[dict[str, Any], Path] | None:
    """Report `k` of investigation `n` and the file it is, or None when there
    is no such report to read."""
    found = state.investigation(project, n)
    home = found["home"] if found else None
    if found is None or home is None:
        return None
    data = found["reports"].get(k)
    if not isinstance(data, dict) or "detectors" not in data:
        return None
    return data, home / "reports" / f"{k:03d}.json"


# ---------------------------------------------------------------------------
# everything the start page shows


def repo_read(src: Sources) -> str | None:
    """When `scan` read the repository, where `src` keeps that reading between
    pages (#931), and what reads it again. None where every page reads it."""
    if src.kept is None or src.kept.read_at is None:
        return None
    ago = _ago(src.kept.read_at)
    if ago is None:
        return None
    return Said("ready.repo_read", f"echolot read the repository {ago}. It reads it again when a build script, a "
                "manifest or the build code changes, when a source file comes or goes, and at Refresh.", ago=ago)


def lines(project: Path, config: str, src: Sources, st: dict | None = None,
          tp_binary: str | None = None) -> list[dict[str, Any]]:
    """The three ready lines alone (this computer, the phone, the app), for
    whoever has to know whether a recording can start and draws no start page."""
    return read(project, config, src, tp_binary, st)["ready"]


def local_file(project: Path, config: str) -> tuple[Path, str]:
    """The `local.yml` beside where `echolot.yml` is or goes, the one
    `collect` lays over it, and how the page names it: from the project's
    folder where it is in it."""
    local = (project / config).parent / "local.yml"
    shown = local.as_posix()
    with contextlib.suppress(ValueError):
        shown = local.relative_to(project).as_posix()
    return local, shown


def _config(st: dict) -> Config | None:
    """The config the project's state names, or None where there is none
    or it does not load."""
    known = st.get("config")
    if known and not known.get("error"):
        with contextlib.suppress(ConfigError):
            return Config.load(known["path"], scenario=known["scenario"])
    return None


def chip_of(line: dict[str, Any], facts: scan_mod.Facts | None) -> dict[str, Any]:
    """The phone line as the top bar's chip says it (`kit.phone_chip`):
    whether it is ready, its model and Android version, and whether adb
    lists any device at all."""
    return {"ready": line["tone"] == GREEN, "model": line.get("model"), "android": line.get("android"),
            "attached": bool(facts is not None and facts.devices)}


def chip(project: Path, config: str, src: Sources, st: dict) -> dict[str, Any]:
    """The phone for the top bar of a page past the start page: the start
    page's Phone line, read from the devices adb lists and not from the
    repository, which only a double of `scan` hands in with them."""
    if src.kept is not None:
        facts: scan_mod.Facts | None = scan_mod.Facts(root=str(project))
        src.kept.ask_devices(facts)
    else:
        try:
            facts = src.scan(project)
        except Exception:  # the chip is beside what a page is about: a reading that falls over leaves it without a phone
            facts = None
    local, shown = local_file(project, config)
    return chip_of(phone(_config(st), facts, scan_says(facts), src, local, shown, android=not recording(st)), facts)


def read(project: Path, config: str, src: Sources, tp_binary: str | None = None,
         st: dict | None = None) -> dict[str, Any]:
    """The start page's whole reading, taken anew every time it is asked for,
    but for the repository where `src` keeps what `scan` read of it while
    nothing it read has changed (#931). `st` is the project's state when the
    caller has just read it."""
    st = st if st is not None else state.project_state(project, config)
    head, says = status_says(config, tp_binary)
    known = st.get("config")
    cfg = _config(st)
    try:
        facts = src.scan(project)
    except (OSError, runner.RunnerError, ValueError):
        facts = None
    said = scan_says(facts)
    local, shown = local_file(project, config)
    on = phone(cfg, facts, said, src, local, shown, android=not recording(st))
    build = None if recording(st) else on_phone(cfg, on, src, facts)
    # The app is named by its kind, as the phone is: the start page heads by it.
    ready = [computer(st, says), on, {**app(cfg, facts, said, build), "kind": "app"}]
    step = next_step(st, says, cfg)
    if step["kind"] in ("init", "setup") and not (facts is not None and (facts.app or facts.looked)) \
            and not app_name(cfg, facts):
        # No app in this folder: `init` here writes echolot's files into the
        # wrong one, and an agent has nothing to set up. The step is the app
        # line's own advice (#556). A project whose modules `scan` read and
        # found no launcher in keeps its step: it is the folder to set up,
        # and an agent can read the build where `scan` cannot (#1101).
        step.update(text=Said("ready.next.no_app", "echolot found no Android app in this folder. Start "
                              "`echolot ui` in the folder of the app's project."), command=None, how=None, note=None)
    if step.get("what") == "collect" and any(line["tone"] == RED for line in ready[1:]):
        # `next` does not ask the phone or the repository. A recording does.
        # Kept apart from the step's own note: a page with the button says
        # this beside the button instead.
        step["red"] = Said("ready.next.red", "Fix what is marked red first: a recording needs the phone, and an "
                           "app that can be measured.")
    past = investigations(project)
    return {
        "project": project, "name": app_name(cfg, facts),
        "scenario": (known or {}).get("scenario") if known and not known.get("error") else None,
        "ready": ready, "next": step,
        # An `echolot.yml` that is there and does not load: the three lines
        # read without it, and are not all that stands before a recording.
        "config_broken": bool(known and known.get("error")),
        "settings": settings(st, head, says, cfg, facts, said),
        "behind": behind(ready, step, says, project, bool(past)),
        "latest": latest(st), "investigations": past,
        # A hunt.json that is there and does not load: said where the open
        # investigation would be, not left out as though there were none (#580).
        "hunt_unreadable": st.get("hunt_unreadable"),
        # What `scan` read, for whoever draws from it beside this reading,
        # and when it read the repository, where that reading is kept.
        "facts": facts,
        "repo_read": repo_read(src) if facts is not None else None,
        # The phone line as the top bar says it.
        "chip": chip_of(on, facts),
    }
