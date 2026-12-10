"""What the repository says about itself, before anybody reads it by hand.

Setup starts with facts an agent used to gather by reading build scripts:
the app module and its applicationId, the flavours and build types and
therefore the variants, which one is the measuring build, the module that
holds a macrobenchmark and what it measures, the gradle task that runs it,
the devices attached. On a real project that reading was the single largest
thing to enter the agent's window during setup — twenty-five thousand
characters of it, part of which was a `.class` file caught by a glob — and
the human still had to step in to say which variant to install.

Every fact here is read off text and says where it came from. Nothing is
evaluated: a build script is Groovy or Kotlin, and this reads it as the
person who wrote it reads it — blocks by name, strings by their quotes. Where
that is not enough the fact is left out and the note says so.
"""

from __future__ import annotations

import functools
import json
import os
import re
import shlex
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from . import benchmodes, mark
from .config import DEFAULT_PREFIX
from .runner import KEEP_INSTALLED, SIGNING, signing_args
from .words import Said
from .sets import CLASS_ARG
from .domains import SKIP_DIRS, constants, declared_constants, gradle_module, kept, once, source_files, submodules

# --- reading a build script as text -------------------------------------------

_STRING = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')
_SPACE = re.compile(r"\s*")


@functools.lru_cache(maxsize=4096)
def _strip(text: str) -> str:
    """Comments out, strings kept: braces inside either must not count.

    Kept by its text: `describe` strips the same script and the same build
    code once for every module that reads it (#1339)."""
    out = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'":
            m = _STRING.match(text, i)
            if m:
                out.append(m.group(0))
                i = m.end()
                continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def block(text: str, name: str) -> str | None:
    """The body of `name { … }`, braces balanced, or None."""
    m = re.search(rf"\b{re.escape(name)}\s*\{{", text)
    if not m:
        return None
    depth, i, start = 1, m.end(), m.end()
    while i < len(text) and depth:
        ch = text[i]
        if ch in "\"'":
            s = _STRING.match(text, i)
            if s:
                i = s.end()
                continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        i += 1
    return text[start:i - 1] if depth == 0 else None


# `beta { … }`, `create("beta") { … }`, `register("beta") { … }`,
# `"beta" { … }`, `getByName("beta") { … }`, `maybeCreate("beta").apply { … }`
_ENTRY = re.compile(
    r'(?:^|[\s;])(?:(?:create|register|getByName|named|maybeCreate)\s*\(\s*["\']([\w-]+)["\']\s*\)'
    r'(?:\s*\.\s*apply)?|["\']([\w-]+)["\']|([A-Za-z_]\w*))\s*\{')


def entries(body: str) -> list[tuple[str, str]]:
    """The named blocks at the top level of a container: (name, body)."""
    return [(name, inner) for name, inner, _ in _entries(body)]


def _entries(body: str) -> list[tuple[str, str, bool]]:
    """`entries`, each with whether it is written as a bare name, `beta { … }`,
    rather than as `create("beta") { … }` or `"beta" { … }`."""
    out = []
    i = 0
    while True:
        m = _ENTRY.search(body, i)
        if not m:
            break
        name = m.group(1) or m.group(2) or m.group(3)
        inner = block(body[m.start():], name) if m.group(3) else _balanced(body, m.end())
        if inner is None:
            break
        out.append((name, inner, bool(m.group(3))))
        i = m.end() + len(inner)
    return out


def _balanced(text: str, start: int) -> str | None:
    depth, i = 1, start
    while i < len(text) and depth:
        ch = text[i]
        if ch in "\"'":
            s = _STRING.match(text, i)
            if s:
                i = s.end()
                continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        i += 1
    return text[start:i - 1] if depth == 0 else None


def _value(body: str, key: str) -> str | None:
    """`key "v"`, `key = "v"`, `key("v")` — the first string after the key."""
    m = re.search(rf'\b{re.escape(key)}\s*(?:=|\(|\s)\s*["\']([^"\']+)["\']', body)
    return m.group(1) if m else None


def android_block(stext: str) -> str:
    """The `android { … }` block, or the whole script when there is none.

    Other plugins have a `defaultConfig` of their own — a publishing plugin
    on a real project declared one before `android` did, and the first
    `defaultConfig` in the file held no applicationId. What Android reads
    is what is under `android`.
    """
    return block(stext, "android") or stext


@dataclass
class Facts:
    root: str
    app: dict[str, Any] | None = None
    flavors: list[dict[str, Any]] = field(default_factory=list)
    build_types: list[dict[str, Any]] = field(default_factory=list)
    variants: list[dict[str, Any]] = field(default_factory=list)
    benchmarks: list[dict[str, Any]] = field(default_factory=list)
    devices: list[dict[str, Any]] | None = None
    allowed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Where no app was found: the folders of the modules read for it, from
    # the root. Empty where an app was found, or no module is here (#1101).
    looked: list[str] = field(default_factory=list)


# --- the app module -----------------------------------------------------------

def _build_script(mdir: Path) -> tuple[Path | None, str]:
    for name in ("build.gradle.kts", "build.gradle"):
        f = mdir / name
        if f.exists():
            return f, f.read_text(encoding="utf-8", errors="replace")
    return None, ""


# --- which module is the app --------------------------------------------------

# A repository that keeps its Gradle build in a folder of its own, `android/`
# beside a C++ core and a `3party/` of git submodules, had a launcher Activity
# in a submodule's example app too. The first in path order was read, and
# `3party` sorts before `android`: the whole draft was the example's, its
# package one no phone had (#1003). The module to read is ranked instead, and
# the Gradle build it belongs to is found the way Gradle finds it.

# Folders whose name says the code in them is another project's, a copy kept
# in the tree rather than a submodule.
_VENDORED = frozenset({"3party", "3rdparty", "third_party", "third-party", "thirdparty",
                       "vendor", "external", "extern"})
_SETTINGS = ("settings.gradle.kts", "settings.gradle")
# `include ':app'`, `include ':a', ':b'`, `include(":app")`, over lines too.
# `includeBuild` is a word of its own, and not this.
_INCLUDE = re.compile(r"""\binclude\b\s*\(?\s*((?:["'][^"'$\n]+["']\s*,\s*)*["'][^"'$\n]+["'])""")
# `project(':x').projectDir = file('libs/x')`, or `new File(rootDir, 'libs/x')`.
_PROJECT_DIR = re.compile(
    r"""\bproject\s*\(\s*["'](:?[\w.:-]+)["']\s*\)\s*\.\s*projectDir\s*=\s*"""
    r"""(?:file\s*\(|(?:new\s+)?File\s*\(\s*\w+\s*,)\s*["']([^"'$]+)["']""")


def settings_file(d: Path) -> Path | None:
    """The `settings.gradle(.kts)` of a folder, or None."""
    return next((d / n for n in _SETTINGS if (d / n).is_file()), None)


def gradle_build_of(root: Path, module_dir: Path) -> Path:
    """The folder of the Gradle build a module belongs to: the nearest one,
    from the module up to the root, that holds a settings file, which is
    where Gradle looks for one. The root where none does."""
    d = module_dir
    while True:
        if settings_file(d):
            return d
        if d == root or d.parent == d or root not in d.parents:
            return root
        d = d.parent


def gradle_dir(root: Path, app: dict[str, Any] | None) -> Path:
    """The folder of the app's Gradle build: the root, or the folder under
    it `app_module` found the build in (`gradle_root`)."""
    sub = (app or {}).get("gradle_root")
    return root / sub if sub else root


def included(settings: Path) -> set[str] | None:
    """The folders of the projects a settings file includes, from its own
    folder: `include ':app'` is `app`, `include ':sdk:car'` is `sdk/car`,
    and a `projectDir` it sets moves one. None when it includes nothing read
    here, a list built in code."""
    try:
        text = _strip(settings.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    names = [n for m in _INCLUDE.finditer(text) for n in re.findall(r"""["']([^"']+)["']""", m.group(1))]
    if not names:
        return None
    moved = {":" + p.lstrip(":"): os.path.normpath(d).replace(os.sep, "/") for p, d in _PROJECT_DIR.findall(text)}
    return {moved.get(":" + n.lstrip(":"), n.strip(":").replace(":", "/")) for n in names}


def _vendored(rel: str, subs: list[str]) -> str | None:
    """Why a module's folder is another project's code, in words, or None."""
    sub = next((s for s in subs if rel == s or rel.startswith(s + "/")), None)
    if sub:
        return f"in the git submodule {sub}"
    folder = next((p for p in rel.split("/")[:-1] if p.lower() in _VENDORED), None)
    return f"under {folder}/, another project's code" if folder else None


def _candidate(root: Path, mf: Path, mdir: Path, text: str, launchers: list[str],
               subs: list[str]) -> dict[str, Any]:
    """A module with a launcher Activity, with what ranks it among the others."""
    build = gradle_build_of(root, mdir)
    rel = mark._rel(mdir, root)
    module = mark.module_name(mdir, build)
    settings = settings_file(build)
    listed = included(settings) if settings else None
    inside = mark._rel(mdir, build)
    # True: its settings file includes it; False: one is there and does
    # not, so Gradle builds no such project; None: nothing says.
    taken = None if listed is None else (inside in listed or inside == ".")
    vendored = _vendored(rel, subs)
    return {"manifest": mf, "text": text, "launchers": launchers, "dir": mdir, "rel": rel,
            "build": build, "module": module, "settings": settings, "included": taken,
            "vendored": vendored,
            # Another project's last, then one its build leaves out; then the
            # shallower, the one named `app` (the template's name), the path.
            "rank": (vendored is not None, taken is False, len(module.strip(":").split(":")),
                     mdir.name != "app", rel)}


def _looked(root: Path, read: list[mark.Manifest]) -> list[str]:
    """Where `app_module` looked for a launcher Activity and found none: the
    folders of the modules whose manifests it read, else of every build
    script here, the root's left out beside the others. Empty where there
    is neither, a folder with no Gradle project in it (#1101)."""
    folders = {m.module for m in read} or {s.parent for s in mark.build_scripts(root)}
    if len(folders) > 1:
        folders.discard(root)
    return sorted(mark._rel(f, root) for f in folders)


def _module_words(c: dict[str, Any], root: Path) -> str:
    """A candidate in words: its module path and folder, and why it is not read."""
    why = c["vendored"]
    if not why and c["included"] is False:
        why = f"which {mark._rel(c['settings'], root)} does not include"
    return f"{c['module']} ({c['rel']}" + (f", {why})" if why else ")")


# --- an application, or a library ----------------------------------------------

# A library module of a multi-app repository declared the launcher Activity,
# and the two applications that depend on it declared none of their own: the
# manifest merger puts the library's in theirs. `scan` read the library as
# the app, took its namespace for the package (#1033's default, which is an
# application's), and the applications were never named (#1100). AGP installs
# an application; a library's launcher counts for the applications that
# depend on it.
_APPLICATION_PLUGINS = frozenset({"com.android.application", "android"})
_LIBRARY_PLUGINS = frozenset({"com.android.library", "android-library", "com.android.kotlin.multiplatform.library"})
# The configuration a dependency is added to: `implementation(…)`,
# `api …`, and in build code `add("implementation", …)` and Kotlin's
# `"implementation"(…)`. One of the three groups holds it.
_CONF = r"""(?:\b([A-Za-z]\w*)\s*\(?|\badd\s*\(\s*["']([A-Za-z]\w*)["']\s*,|["']([A-Za-z]\w*)["']\s*\()\s*"""
# `implementation(project(":x"))`, `api project(path: ':x')`,
# `implementation(projects.appCommon)`: the configuration and the project.
# `project(Modules.CORE)`, a name of the build code's, is the fifth group;
# neither the fourth nor the fifth, a path built in code (`":core:$name"`).
_PROJECT_DEPENDENCY = re.compile(
    _CONF + r"""(?:project\s*\(\s*(?:path\s*[:=]\s*)?(?:["'](:?[\w.:-]+)["']"""
    r"""|([A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*)\s*[,)])?|projects\.([A-Za-z][\w.]*))""")
# The configurations whose manifests go into the app's: a flavour's or a
# build type's too (`debugImplementation`), not a test's.
_MERGED = re.compile(r"\w*?(?:implementation|Implementation|api|Api|compile|Compile|runtimeOnly|RuntimeOnly)")


def module_kind(whole: str, code: BuildCode | None) -> str | None:
    """`application` or `library`: what a module's script applies, itself or
    through the build code it runs, a convention plugin of the build (#1034).
    None where neither or both are read."""
    applied = set(_applied(whole, code))
    if not applied & (_APPLICATION_PLUGINS | _LIBRARY_PLUGINS) and code:
        for _, body, _ in reached(whole, code):
            applied.update(_applied(body, code))
    app, lib = bool(applied & _APPLICATION_PLUGINS), bool(applied & _LIBRARY_PLUGINS)
    return "application" if app and not lib else "library" if lib and not app else None


def _accessor(module: str) -> str:
    """The type-safe accessor Gradle makes for a project: `:app-common` is
    `appCommon`, `:core:data-impl` `core.dataImpl`."""
    def camel(seg: str) -> str:
        head, *rest = re.split(r"[-_]", seg)
        return head[:1].lower() + head[1:] + "".join(p[:1].upper() + p[1:] for p in rest)
    return ".".join(camel(s) for s in module.strip(":").split(":"))


def _merged(conf: str) -> bool:
    """Whether what a configuration adds is built into the app: its code and
    its manifest, a flavour's or a build type's too, and not a test's."""
    return bool(_MERGED.fullmatch(conf)) and not conf.startswith("test") and "Test" not in conf


def project_dependencies(whole: str, code: BuildCode | None = None,
                         unread: list[str] | None = None) -> set[str]:
    """The projects a module's script depends on whose manifests are merged
    into its own: by `project(":x")`, or by accessor (`projects.x`, as its
    accessor is written), in a configuration of the build, not a test's.
    A project named by a constant of the build code, `project(Modules.CORE)`,
    by the path the constant holds; one whose path is not read goes into
    `unread`, as written, where that is given."""
    out = set()
    for m in _PROJECT_DEPENDENCY.finditer(whole):
        if not _merged(m.group(1) or m.group(2) or m.group(3)):
            continue
        if m.group(4):
            out.add(":" + m.group(4).lstrip(":"))
        elif m.group(6):
            out.add("projects." + m.group(6))
        else:
            name = re.sub(r"\s+", "", m.group(5) or "")
            held = (code.qualified if "." in name else code.consts).get(name) if code and name else None
            if held and re.fullmatch(r":?[\w.:-]+", held):
                out.add(":" + held.lstrip(":"))
            elif unread is not None:
                start = whole.index("project", m.start())
                unread.append(re.match(r"[^)\n]*\)?", whole[start:]).group(0))
    return out


@dataclass
class _Modules:
    """The modules of the Gradle builds read for the app, by folder: each
    one's script, the projects it depends on, and the build code its build
    runs, each read once."""
    root: Path
    codes: dict[Path, BuildCode] = field(default_factory=dict)
    scripts: dict[Path, str] = field(default_factory=dict)
    named: dict[Path, dict[str, Path]] = field(default_factory=dict)
    found: list[Path] | None = None

    def code(self, build: Path) -> BuildCode:
        if build not in self.codes:
            self.codes[build] = build_code(self.root, build)
        return self.codes[build]

    def script(self, mdir: Path) -> str:
        if mdir not in self.scripts:
            self.scripts[mdir] = _strip(_build_script(mdir)[1])
        return self.scripts[mdir]

    def kind(self, mdir: Path) -> str | None:
        whole = self.script(mdir)
        return module_kind(whole, self.code(gradle_build_of(self.root, mdir))) if whole else None

    def dirs(self, build: Path) -> list[Path]:
        """The folders of the modules of a Gradle build that have a script,
        but the build's own folder."""
        if self.found is None:
            self.found = [s.parent for s in mark.build_scripts(self.root)]
        return [d for d in self.found if d != build and gradle_build_of(self.root, d) == build]

    def names(self, build: Path) -> dict[str, Path]:
        """A module of a Gradle build by the names a script depends on it
        with: `:core:data`, and its accessor, `projects.core.data`. Where
        the settings file moves a project (`projectDir`), by where it moves
        it to."""
        if build in self.named:
            return self.named[build]
        by_name: dict[str, Path] = {}
        for d in self.dirs(build):
            name = mark.module_name(d, build)
            by_name[name] = by_name["projects." + _accessor(name)] = d
        settings = settings_file(build)
        if settings:
            text = _strip(settings.read_text(encoding="utf-8", errors="replace"))
            for name, where in _PROJECT_DIR.findall(text):
                name = ":" + name.lstrip(":")
                by_name[name] = by_name["projects." + _accessor(name)] = build / where
        self.named[build] = by_name
        return by_name

    def dependents(self, lib: Path) -> list[Path]:
        """The modules of the library's Gradle build that depend on it, the
        way the manifest merger reaches it: directly, or through another
        module that does."""
        build = gradle_build_of(self.root, lib)
        dirs = self.dirs(build)
        by_name = self.names(build)
        needs = {d: {by_name[n] for n in project_dependencies(self.script(d)) if n in by_name} for d in dirs}
        reach, todo = {lib}, [lib]
        while todo:
            on = todo.pop()
            for d, deps in needs.items():
                if on in deps and d not in reach:
                    reach.add(d)
                    todo.append(d)
        return sorted(d for d in reach if d != lib)


def _manifest_of(read: list[mark.Manifest], mdir: Path) -> Path | None:
    return next((m.path for m in read if m.module == mdir), None)


def app_candidates(root: Path, facts: Facts, modules: _Modules | None = None) -> list[dict[str, Any]]:
    """The modules that can be the app, ranked: each whose manifest declares
    a launcher Activity and that applies no library plugin, and each
    application that depends on a library whose manifest declares one
    (`launcher_from`), with the library's manifest and launchers.

    Ranked: the one a settings file of this project includes, not one in a
    git submodule or a third-party folder; then the shallower, then the one
    named `app`, then by path. Where none is, the notes say why, and
    `facts.looked` where no launcher was read at all (#1101)."""
    modules = modules or _Modules(root)
    # Another repository's, by `.gitmodules` (`domains.submodules`).
    top = root.resolve()
    subs = [p.relative_to(top).as_posix() for p in submodules(root)]
    launching = []
    read = mark.manifests(root)
    for mf, mdir in read:
        text = mf.read_text(encoding="utf-8", errors="replace")
        launchers = mark.launcher_activities(text)
        if launchers:
            launching.append((mf, mdir, text, launchers))
    if not launching:
        facts.looked = _looked(root, read)
        facts.notes.append(mark.no_launcher(root, read) + " — a library, or the app lives elsewhere (pass --root)")
        return []
    found: dict[Path, dict[str, Any]] = {}
    libraries = [c for c in launching if modules.kind(c[1]) == "library"]
    for mf, mdir, text, launchers in launching:
        if (mf, mdir, text, launchers) not in libraries:
            found.setdefault(mdir, _candidate(root, mf, mdir, text, launchers, subs))
    # A module's own launcher before one a library merges into it.
    for mf, lib, text, launchers in libraries:
        for mdir in modules.dependents(lib):
            if mdir not in found and modules.kind(mdir) == "application":
                c = _candidate(root, mf, mdir, text, launchers, subs)
                c["launcher_from"], c["launcher_dir"] = mark.module_name(lib, c["build"]), lib
                c["own_manifest"] = _manifest_of(read, mdir)
                found[mdir] = c
    if not found and libraries:
        # Read all the same, for its launcher and its code: with `--root` at
        # the library's folder (#1101), the app that depends on it is outside.
        # Its package is that app's, and nothing here says it: the namespace
        # is no default for it (#1033 is an application's).
        names = ", ".join(f"{mark.module_name(d, gradle_build_of(root, d))} ({mark._rel(d, root)})"
                          for _, d, _, _ in libraries)
        facts.notes.append(f"the launcher Activity is declared by {names}, which applies "
                           "com.android.library, and no application module here depends on it: AGP installs "
                           "an application, never a library, and the package is the application's. If the app "
                           "is elsewhere, --root names its folder")
        for mf, mdir, text, launchers in libraries:
            found[mdir] = {**_candidate(root, mf, mdir, text, launchers, subs), "library": True}
    return sorted(found.values(), key=lambda c: c["rank"])


# What decides between two candidates, by the place in `rank` they first
# differ at.
_RANKED_BY = ("the others are another project's code", "{settings} includes it and not the others",
              "it is the shallowest", "it is named `app`", "it is the first by its path")


def _why_read(chosen: dict[str, Any], other: dict[str, Any], root: Path) -> str:
    at = next(i for i, (a, b) in enumerate(zip(chosen["rank"], other["rank"], strict=True)) if a != b)
    settings = mark._rel(chosen["settings"], root) if chosen.get("settings") else "the settings file"
    return _RANKED_BY[at].format(settings=settings)


def _say_chosen(root: Path, facts: Facts, found: list[dict[str, Any]]) -> None:
    """The notes on which of the candidates is read, where that is not
    plain: several of them, or one that is another project's code."""
    chosen = found[0]
    if len(found) > 1 and not any(c.get("launcher_from") for c in found):
        why = (f": {mark._rel(chosen['settings'], root)} includes it" if chosen["included"] else "")
        facts.notes.append(f"several modules declare a launcher Activity, and {_module_words(chosen, root)} "
                           f"is read{why}. The others: "
                           + ", ".join(_module_words(c, root) for c in found[1:]))
    if chosen["vendored"]:
        facts.notes.append(f"the module read, {chosen['rel']}, is {chosen['vendored']}: no other module "
                           "declares a launcher Activity. If the app is elsewhere, --root names its folder")


def app_module(root: Path, facts: Facts, chosen: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The app module: the first of `app_candidates`, or the candidate
    given. Its module path is its Gradle build's, and where that build is in
    a folder under the root, `gradle_root` says which (#1003). Where its
    launcher is a library's (`launcher_from`), `manifest` is still its own:
    what is added to the app goes there."""
    if chosen is None:
        found = app_candidates(root, facts)
        if not found:
            return None
        _say_chosen(root, facts, found)
        chosen = found[0]
    mf, text, launchers, mdir = chosen["manifest"], chosen["text"], chosen["launchers"], chosen["dir"]
    lib = chosen.get("launcher_dir")
    own = chosen.get("own_manifest") if lib else mf
    own_text = own.read_text(encoding="utf-8", errors="replace") if own and own != mf else text
    script, stext = _build_script(mdir)
    stripped = android_block(_strip(stext))
    default_config = block(stripped, "defaultConfig")
    namespace = _value(stripped, "namespace")
    if lib:
        # Named as the manifest merger names it: from the library's namespace.
        names_from = _value(android_block(_strip(_build_script(lib)[1])), "namespace") \
            or mark.module_package(lib, text)
    else:
        names_from = namespace or mark.module_package(mdir, text)
    started = launcher_components(text, names_from)
    package = mark._MANIFEST_PACKAGE.search(mark._XML_COMMENT.sub("", own_text))
    app = {
        "module": chosen["module"],
        "dir": chosen["rel"],
        "manifest": mark._rel(own or mf, root),
        "build_script": mark._rel(script, root) if script else None,
        "launcher": launchers[0],
        # What `runner.activity` names: the first launcher that is enabled
        # as the manifest has it, by its full name (#930).
        "activity": next((c["name"] for c in started if c["enabled"] and c["name"]), None),
        "launcher_components": [c["name"] for c in started if c["name"]],
        "application_id": _value(default_config or stripped, "applicationId"),
        "namespace": namespace,
        # What AGP installs the app as where neither an applicationId nor a
        # namespace is set, as it did before namespace existed (#1033).
        "manifest_package": package.group(1) if package else None,
        "process": _application_process(own_text) or _application_process(text),
        # The library's manifest is merged into the app's: its tag counts.
        "profileable": profileable_tag(own_text) or profileable_tag(text),
        "application_class": mark.application_class(own_text) or mark.application_class(text),
    }
    if chosen.get("library"):
        app["library"] = True
    if chosen.get("launcher_from"):
        app["launcher_from"] = chosen["launcher_from"]
        app["launcher_manifest"] = mark._rel(mf, root)
    if chosen["build"] != root:
        # The build is in a folder of its own: `./gradlew` runs there, and
        # the module paths are that build's. The paths written into the
        # config stay from the root, where echolot.yml is.
        app["gradle_root"] = mark._rel(chosen["build"], root)
        settings = chosen["settings"]
        facts.notes.append(f"the Gradle build is in {app['gradle_root']}/"
                           + (f" ({mark._rel(settings, root)})" if settings else "")
                           + f": `./gradlew` runs there, and `{app['module']}` is that build's module path. "
                             "The paths in the config below are from this folder, where echolot.yml goes")
    found_expr = None if app["application_id"] or default_config is None \
        else _assignment(default_config, "applicationId")
    if found_expr:
        app["application_id_expr"], app["application_id_written"] = found_expr
    return app


# `<profileable android:shell="true" />`, over lines; `android:enabled="false"`
# turns profiling off whatever `shell` says.
_PROFILEABLE = re.compile(r"<profileable\b([^>]*)>")


def profileable_tag(manifest: str) -> bool:
    """Whether a manifest makes the app profileable from the shell."""
    for m in _PROFILEABLE.finditer(mark._XML_COMMENT.sub("", manifest)):
        if re.search(r'android:shell\s*=\s*"true"', m.group(1)) \
                and not re.search(r'android:enabled\s*=\s*"false"', m.group(1)):
            return True
    return False


def profileable_source_sets(root: Path, app: dict[str, Any] | None) -> dict[str, str]:
    """The app module's source sets other than `main` whose own manifest
    makes the app profileable: name → the manifest, from the root.

    AGP merges `src/<buildType>/AndroidManifest.xml`, a flavour's and a
    variant's into that variant's manifest, and only into it. A build type
    made to measure on, `profileable { initWith release }`, carried the tag
    in its own source set; read off `src/main` alone it was "unknown", and
    `scan` sent the user to a release build that shows no application
    slices (#1006). A test source set is never the app. A set's manifest is
    the file the module's script names with `manifest.srcFile`, where it
    names one (#1101), else `src/<set>/AndroidManifest.xml`.
    """
    if not app:
        return {}
    src = root / app["dir"] / "src"
    try:
        sets = {d.name: d / "AndroidManifest.xml" for d in src.iterdir() if d.is_dir()}
    except OSError:
        sets = {}
    if app.get("build_script"):
        sets.update((name, s.manifest) for name, s in mark.source_sets(root / app["build_script"]).items()
                    if s.manifest is not None)
    out: dict[str, str] = {}
    for name in sorted(sets):
        if name == "main" or name.startswith(_TEST_SOURCE_SETS):
            continue
        mf = sets[name]
        try:
            text = mf.read_text(encoding="utf-8", errors="replace") if mf.is_file() else ""
        except OSError:
            continue
        if profileable_tag(text):
            out[name] = mark._rel(mf, root)
    return out


def launcher_components(manifest: str, namespace: str | None) -> list[dict[str, Any]]:
    """Each component a launcher opens, in the manifest's order: its full
    class name and whether it is enabled.

    By its own `android:name`, an `<activity-alias>` by the alias: that is
    the component `am start -n` starts and the one the device names, where
    `launcher` names the class behind it. A name that starts with a dot, or
    has none, is under the namespace; None when there is no namespace to
    put it under.
    """
    out = []
    for _, attrs in mark.launcher_elements(manifest):
        name = mark._ANDROID_NAME.search(attrs)
        if not name:
            continue
        raw = name.group(1)
        if "." in raw.lstrip("."):
            full = raw if not raw.startswith(".") else (f"{namespace}{raw}" if namespace else None)
        else:
            full = f"{namespace}.{raw.lstrip('.')}" if namespace else None
        if "${" in raw:
            full = None
        out.append({"name": full,
                    "enabled": not re.search(r'android:enabled\s*=\s*"false"', attrs)})
    return out


def _application_process(manifest: str) -> str | None:
    """`android:process` of the `<application>` tag, and of nothing else.

    Over the whole manifest the first one anywhere won — a `<service>`'s
    `:sync` — and was handed to the agent as the app's process.
    """
    tag = mark._APPLICATION_TAG.search(mark._XML_COMMENT.sub("", manifest))
    m = _PROCESS_ATTR.search(tag.group(1)) if tag else None
    return m.group(1) if m else None


_PROCESS_ATTR = re.compile(r'android:process\s*=\s*"([^"]+)"')
_TEST_SOURCE_SETS = ("androidTest", "test", "testFixtures")


def declared_processes(root: Path, skip: set[str], gradle: Path | None = None) -> list[dict[str, str]]:
    """Every `android:process` a manifest of the project declares, and where.

    The app's own processes besides its main one, `:remote` or `:push`, are
    what a mask over the package is for. Read across every module but the
    ones in `skip`, a benchmark module's, and the test source sets: a
    library's manifest is merged into the app's. A library outside the
    project declares its own too, and is not read here; nor is one outside
    the app's Gradle build, `gradle`, the root's by default.
    """
    from .domains import files_named
    out = []
    for mf in files_named(gradle or root, "AndroidManifest.xml"):
        rel = mark._rel(mf, root)
        if any(p in _TEST_SOURCE_SETS for p in mf.relative_to(root).parts):
            continue
        if any(rel.startswith(d + "/") for d in skip if d and d != "."):
            continue
        try:
            text = mf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for name in _PROCESS_ATTR.findall(mark._XML_COMMENT.sub("", text)):
            out.append({"process": name, "manifest": rel})
    return out


def _profileable_note(facts: Facts) -> None:
    """Whether a release-like build will trace with the app's slices, said once.

    Decided with the build types in hand: one that is not debuggable and sets
    `isProfileable = true` is profileable without the manifest's tag, and the
    note used to say no application slices about the very build the scan
    recommended.
    """
    app = facts.app
    if not app or app["profileable"]:
        return
    types = facts.build_types
    by_type = [b["name"] for b in types
               if (b.get("profileable") or b.get("profileable_manifest"))
               and inherited(b, types, "debuggable") is not True]
    # A flavour's or a variant's own manifest makes those variants alone
    # profileable (#1006).
    by_variant = [v["name"] for v in facts.variants
                  if v.get("profileable_manifest") and v["build_type"] not in by_type
                  and v.get("debuggable") is not True]
    if by_type or by_variant:
        app["profileable_by"] = by_type + by_variant
        manifests = {b["name"]: b["profileable_manifest"] for b in types if b.get("profileable_manifest")}
        manifests.update({v["name"]: v["profileable_manifest"] for v in facts.variants
                          if v["name"] in by_variant})
        if manifests:
            app["profileable_manifests"] = {n: manifests[n] for n in app["profileable_by"] if n in manifests}
        return
    facts.notes.append(f"{app['manifest']} has no <profileable android:shell=\"true\" />: "
                       f"a release-like build will show no application slices in the "
                       f"trace. A debuggable build traces without it, and skews everything")


def flavor_dimensions(stext: str) -> list[str]:
    """`flavorDimensions` in order, however the script writes it, or []."""
    m = re.search(r"\bflavorDimensions\b[^\n]*", stext)
    return re.findall(r"[\"']([\w-]+)[\"']", m.group(0)) if m else []


def flavors_of(stext: str, code: BuildCode | None = None) -> list[dict[str, Any]] | None:
    """The flavours `productFlavors` declares, each with its dimension and
    what it sets of the package. A value set to an expression keeps it as
    `<key>_expr`, for `settle`. Flavours registered in a loop over an enum
    are read from the enum (`_enum_flavors`); None when such a loop is not
    one read here, for the caller to say so rather than to name a flavour
    `forEach`, as reading its braces as blocks did."""
    body = block(stext, "productFlavors")
    if body is None:
        return []
    if _ENUM_LOOP.search(body):
        return _enum_flavors(body, code)
    out = []
    for name, inner in entries(body):
        flavor: dict[str, Any] = {"name": name,
                                  "dimension": _value(inner, "dimension"),
                                  "application_id_suffix": _value(inner, "applicationIdSuffix"),
                                  "application_id": _value(inner, "applicationId"),
                                  "default": _is_default(inner)}
        for key, gradle in _GRADLE_KEY.items():
            found = None if flavor[key] is not None else _assignment(inner, gradle)
            if found:
                flavor[key + "_expr"], flavor[key + "_written"] = found
        out.append(flavor)
    return out


_IS_DEFAULT = re.compile(r"\b(?:isDefault\s*(?:=\s*|\(\s*|[ \t]+)|setDefault\s*\(\s*)true\b")


def _is_default(body: str) -> bool:
    """Whether a flavour says `isDefault = true`: the one of its dimension
    Android Studio builds unless told otherwise, and so the one `scan` starts
    from. Taken by its name, `fdroid` came before `google`, the flavour the
    project marked, which on that app is the one with a map to draw (#1006)."""
    return bool(_IS_DEFAULT.search(body))


# `buildTypes.getByName("release") { … }`: one build type, named from outside
# the container. A plugin of the project's build code writes it so as often
# as a script writes the block.
_TYPE_ENTRY = re.compile(
    r"\bbuildTypes\s*\.\s*(?:getByName|named|create|register|maybeCreate)\s*\(\s*[\"']([\w-]+)[\"']\s*\)"
    r"(?:\s*\.\s*(?:apply|configure))?\s*\{")
# Every build type at once, or those a predicate picks: no named block, and
# not read here. Said rather than dropped, and never taken for a build type
# called `all` (#1034).
_ALL_TYPES = ("all", "configureEach", "forEach", "onEach", "whenObjectAdded", "matching", "withType")
_TYPES_WIDE = re.compile(rf"\bbuildTypes\s*\.\s*({'|'.join(_ALL_TYPES)})\b")
# Other blocks of `android` a Kotlin script may write among the entries of
# `buildTypes { }`, whose lambda still reaches `android`: `productFlavors { }`
# there declares flavours, not a build type. A build type of such a name is
# declared only as `create("lint") { }`.
_NOT_TYPES = ("productFlavors", "flavorDimensions", "signingConfigs", "defaultConfig", "sourceSets",
              "buildFeatures", "compileOptions", "packaging", "lint", "testOptions")
# `matchingFallbacks += "release"`, `+= listOf(…)`, `= ['release']`, `.add(…)`.
_FALLBACKS = re.compile(r"\bmatchingFallbacks\b\s*(?:\+=|=|\.\s*(?:add|addAll)\s*\()([^\n;]*)")
# A key a build type sets to something that is no `true` or `false`.
_TYPE_FLAGS = {"debuggable": "debuggable", "profileable": "profileable", "minify": "minifyEnabled"}


def build_type_blocks(text: str) -> tuple[list[tuple[str, str, int]], list[tuple[str, int]]]:
    """The build types a script or a piece of build code configures by name,
    in its order: (name, body, where in the text) for each entry of every
    `buildTypes { … }` and each `buildTypes.getByName("…") { … }`. An entry
    that is another block of `android` written by its bare name,
    `productFlavors { … }`, is none (`_NOT_TYPES`). And how it configures them
    in a way not read, with where: `buildTypes.configureEach`, or an
    `all { … }` among the entries."""
    named: list[tuple[str, str, int]] = []
    wide: list[tuple[str, int]] = []
    for m in re.finditer(r"\bbuildTypes\s*\{", text):
        body = _balanced(text, m.end())
        for name, inner, bare in _entries(body or ""):
            if bare and name in _NOT_TYPES:
                continue
            if name in _ALL_TYPES:
                wide.append((f"buildTypes {{ {name} {{ … }} }}", m.start()))
            else:
                named.append((name, inner, m.start()))
    for m in _TYPE_ENTRY.finditer(text):
        inner = _balanced(text, m.end())
        if inner is not None:
            named.append((m.group(1), inner, m.start()))
    wide += [(f"buildTypes.{m.group(1)} {{ … }}", m.start()) for m in _TYPES_WIDE.finditer(text)]
    named.sort(key=lambda n: n[2])
    return named, wide


def _type_fields(inner: str) -> dict[str, Any]:
    """What one build type's block sets, the keys it does not set left out.

    `unread`: a flag set to an expression, `isMinifyEnabled = target.
    hasProperty("minify")`, quoted as written: set, and not to a value read
    here."""
    out: dict[str, Any] = {}
    for key, gradle in _TYPE_FLAGS.items():
        flag = _flag(inner, gradle)
        if flag is not None:
            out[key] = flag
            continue
        found = _assignment(inner, "is" + _cap(gradle)) or _assignment(inner, gradle)
        if found:
            out.setdefault("unread", []).append(found[1])
    suffix = _value(inner, "applicationIdSuffix")
    if suffix is not None:
        out["application_id_suffix"] = suffix
    else:
        expr = _assignment(inner, "applicationIdSuffix")
        if expr:
            # Read through the build code later (`settle`): set to an
            # expression is set, and the build type it starts from with
            # `initWith` no longer decides.
            out["application_id_suffix_expr"], out["application_id_suffix_written"] = expr
    init = _init_with(inner)
    if init:
        out["init_with"] = init
    signing = _signing(inner)
    if signing:
        out["signing"] = signing
        # After `signing`, which drops the name another block gave (#1225).
        out["signing_config"] = _config_name(inner) if signing == "set" else None
        if signing == _SET_IN_BRANCH:
            out["signing_if"] = _branch_condition(inner)
    fallbacks =[n for m in _FALLBACKS.finditer(inner) for n in re.findall(r"[\"']([\w-]+)[\"']", m.group(1))]
    if fallbacks:
        out["fallbacks"] = fallbacks
    return out


# The keys a later block replaces when it sets one of them: a literal suffix
# and an expression for it are one setting.
_SAME_SETTING = {"application_id_suffix": ("application_id_suffix_expr", "application_id_suffix_written"),
                 "signing": ("signing_config", "signing_if")}


def build_types_of(stext: str, baseline_profile: bool = False,
                   coded: list[tuple[str, str, str, str]] | None = None) -> list[dict[str, Any]]:
    """The build types of a module: those its script declares, `debug` and
    `release`, and, where it applies androidx.baselineprofile, the ones that
    plugin adds (`baseline_profile_types`).

    `coded` are the blocks of the project's build code the script runs, as
    (name, body, file, how it is run): a convention plugin that configures
    `release` (`coded_build_types`). They come first, as such a plugin is
    applied before the script's `android` block, and the script's own keys
    are laid over them. A key taken from the build code says where
    (`set_in`, the file by key, and `set_by`, how the script reaches it).
    Read off the script alone, a `release` that a plugin in `buildSrc`
    minifies was not minified, and the draft named no mapping (#1034).

    What no block sets is AGP's: `debug` is debuggable, and every other
    build type is not unless it says so or starts from one that does.
    """
    found: dict[str, dict[str, Any]] = {}
    script, _ = build_type_blocks(stext)
    for name, inner, file, how in [*(coded or []), *((n, b, None, None) for n, b, _ in script)]:
        bt = found.setdefault(name, {"name": name, "application_id_suffix": None, "debuggable": None,
                                     "profileable": None, "minify": None, "init_with": None})
        fields = _type_fields(inner)
        if fields.get("signing") == _SET_IN_BRANCH and bt.get("signing"):
            # Where the branch is not taken, what the block before it set stands.
            for key in ("signing", *_SAME_SETTING["signing"]):
                fields.pop(key, None)
        for key, value in fields.items():
            if key == "unread":
                bt.setdefault("unread_flags", []).extend(f"`{w}` in buildTypes.{name}"
                                                         + (f" of {file}" if file else "") for w in value)
                continue
            bt[key] = value
            for other in _SAME_SETTING.get(key, ()):
                bt.pop(other, None)
            if key == "application_id_suffix_expr":
                bt["application_id_suffix"] = None
            if file:
                bt.setdefault("set_in", {})[key] = file
                bt.setdefault("set_by", {})[file] = how
            elif key in (bt.get("set_in") or {}):
                del bt["set_in"][key]
    # `debug` and `release` exist whether or not the script names them.
    for name in ("debug", "release"):
        found.setdefault(name, {"name": name, "application_id_suffix": None,
                                "debuggable": None, "profileable": None,
                                "minify": None, "init_with": None, "implicit": True})
    for bt in found.values():
        if bt["debuggable"] is None and not bt.get("init_with"):
            # AGP's own default, at the start of an `initWith` chain: those
            # that start from another take its value (`inherited`).
            bt["debuggable"] = bt["name"] == "debug"
    if baseline_profile:
        baseline_profile_types(found)
    return list(found.values())


_SIGNING = re.compile(r"(?<![.\w])signingConfig\s*(?:=(?!=)\s*|\s+)([^\n;]+)")
# A build type's block that sets a signingConfig only in a branch of an `if`.
_SET_IN_BRANCH = "set in a branch"


def _signing(body: str) -> str | None:
    """How a build type's block sets its signingConfig: `set`, `null` where
    it sets none, `null in a branch` where one branch of an `if` sets none
    and another may set one: inside the `if`'s braces, or as the one
    statement of an `if` or an `else` written without them. `set in a
    branch` where every signingConfig it sets is in the branch of an `if`
    that has no `else` (`_bare_if`): where that branch is not taken the
    block sets none, and what signs the build type otherwise decides
    (`_signer`). None where the block does not say. An unsigned APK
    does not install, and the gradle runner fails on it."""
    found = list(_SIGNING.finditer(body))
    if not found:
        return None
    nulls = [m for m in found if re.search(r"\bnull\b", m.group(1))]
    if not nulls:
        return _SET_IN_BRANCH if all(_bare_if(body, m) is not None for m in found) else "set"
    pos, value = nulls[0].start(), nulls[0].group(1).strip()
    # `signingConfig = if (keys) … else null`, or `= null` inside an `if`.
    nested = (body[:pos].count("{") > body[:pos].count("}") or value != "null"
              or _under_if(body[:pos]))
    return "null in a branch" if nested or len(found) > len(nulls) else "null"


def _under_if(before: str) -> bool:
    """Whether the statement that follows `before` is the one statement of
    an `if (…)` or an `else` written without braces, on its line or the next."""
    return bool(re.search(r"\belse$", before.rstrip())) or _if_condition(before) is not None


def _if_condition(before: str) -> str | None:
    """Where `before` ends with `if (…)`: what the parentheses hold, its
    whitespace made single spaces. None where it ends with anything else."""
    before = before.rstrip()
    if not before.endswith(")"):
        return None
    depth = 0
    for i in range(len(before) - 1, -1, -1):
        depth += {")": 1, "(": -1}.get(before[i], 0)
        if depth == 0:
            return " ".join(before[i + 1:-1].split()) if re.search(r"\bif\s*$", before[:i]) else None
    return None


def _bare_if(body: str, m: re.Match[str]) -> str | None:
    """The condition, as written, of the `if` with no `else` whose branch
    holds the signingConfig `m` sets in `body`: the one statement of an
    `if (…)` written without braces, or one inside the braces of the
    innermost block around it, where that block is an `if`'s. None where
    the statement is not in such a branch: at the top of the block, in an
    `else`, in an `if` that has one, or in a block of another kind
    (`when`, `apply`)."""
    if re.search(r"\belse\b", m.group(1)):
        return None
    before = body[:m.start()]
    condition = _if_condition(before)
    if condition is not None:
        return None if re.match(r"\s*;?\s*else\b", body[m.end():]) else condition
    if re.search(r"\belse$", before.rstrip()):
        return None
    depth = 0
    for i in range(len(before) - 1, -1, -1):
        if before[i] == "}":
            depth += 1
        elif before[i] == "{":
            if depth:
                depth -= 1
                continue
            condition = _if_condition(before[:i])
            inner = _balanced(body, i + 1) if condition is not None else None
            if inner is None or re.match(r"\s*else\b", body[i + 2 + len(inner):]):
                return None
            return condition
    return None


def _branch_condition(body: str) -> str | None:
    """The condition of the `if` a block sets its signingConfig in, where
    it is set in a branch under one condition, as written; None where the
    conditions differ."""
    conditions = {_bare_if(body, m) for m in _SIGNING.finditer(body)}
    return conditions.pop() if len(conditions) == 1 else None


# `signingConfigs.release`, `signingConfigs.getByName("release")`,
# `signingConfigs["release"]`, `signingConfigs.named("release").get()`, from
# `android.` too: the one signingConfig a build type names, and nothing else.
_CONFIG_NAME = re.compile(
    r"""(?:(?:project\s*\.\s*)?android\s*\.\s*)?signingConfigs\s*(?:\.\s*(?:getByName|named|findByName)"""
    r"""\s*\(\s*["']([\w-]+)["']\s*\)(?:\s*\.\s*get\s*\(\s*\))?|\[\s*["']([\w-]+)["']\s*\]|\.\s*([A-Za-z_]\w*))"""
    r"""\s*!*""")


def _config_name(body: str) -> str | None:
    """The signingConfig a build type's block names, where it names one in a
    form read here; None for an expression (`if (…) … else …`)."""
    m = _SIGNING.search(body)
    value = m.group(1).strip().rstrip(";").strip() if m else ""
    found = _CONFIG_NAME.fullmatch(value)
    return (found.group(1) or found.group(2) or found.group(3)) if found else None


def _init_with(body: str) -> str | None:
    """The build type `initWith` starts from: `initWith release`, and the
    Kotlin DSL's `initWith(getByName("release"))`, whose first word is a
    function and was read as the build type, and Groovy's `initWith(
    buildTypes.release)`, whose first word is the container."""
    m = re.search(r"initWith\s*\(\s*(?:\w+\.)?(?:getByName|named)\s*\(\s*[\"']([\w-]+)[\"']", body) \
        or re.search(r"initWith\s*\(?\s*(?:buildTypes\s*\.\s*)?(\w+)", body)
    return m.group(1) if m else None


# A block of build code that configures another kind of module: a convention
# plugin applied to every module, the libraries' among them, configures their
# build types under one of these, and they are not the app's.
_OTHER_MODULE = re.compile(
    r"\b(?:LibraryExtension|TestExtension|DynamicFeatureExtension|LibraryAndroidComponentsExtension"
    r"|TestAndroidComponentsExtension|KotlinMultiplatformAndroidLibrary\w*)\b"
    r"|com\.android\.(?:library|test|dynamic-feature)\b")


def _heads(text: str, pos: int) -> list[str]:
    """What opens each block `pos` is inside, outermost first: the words
    before its brace, back to the line the statement begins on —
    `target.configureExtension<ApplicationExtension>`, `fun configure(
    ext: LibraryExtension)`."""
    stack: list[int] = []
    i = 0
    while i < pos:
        ch = text[i]
        if ch in "\"'":
            s = _STRING.match(text, i)
            if s:
                i = s.end()
                continue
        if ch == "{":
            stack.append(i)
        elif ch == "}" and stack:
            stack.pop()
        i += 1
    heads = []
    for brace in stack:
        start = max(text.rfind(c, 0, brace) for c in "{};") + 1
        depth, k = 0, brace - 1
        while k >= start:
            ch = text[k]
            if ch in ")]>":
                depth += 1
            elif ch in "([<":
                depth -= 1
            elif ch == "\n" and depth <= 0:
                break
            k -= 1
        heads.append(text[k + 1:brace])
    return heads


def coded_build_types(runs: list[tuple[str, str, str | None]],
                      script: str) -> tuple[list[tuple[str, str, str, str]], list[str]]:
    """The build types the project's build code configures for the app, from
    what the app's script runs (`reached`): (name, body, file, how the script
    reaches it) for `build_types_of`, and, in words, each place it configures
    them in a way not read. A block under a library's or a test module's
    extension is another module's."""
    coded: list[tuple[str, str, str, str]] = []
    unread: list[str] = []
    for rel, body, via in runs:
        how = _how(via, script)
        named, wide = build_type_blocks(body)
        for name, inner, pos in named:
            if not any(_OTHER_MODULE.search(h) for h in _heads(body, pos)):
                coded.append((name, inner, rel, how))
        unread += [f"`{w}` in {rel}, which {how} runs" for w, pos in wide
                   if not any(_OTHER_MODULE.search(h) for h in _heads(body, pos))]
    return coded, list(dict.fromkeys(unread))


def _flag(body: str, key: str) -> bool | None:
    """`debuggable true`, `debuggable = false`, and Kotlin's `isDebuggable = …`."""
    kotlin = "is" + key[:1].upper() + key[1:]
    m = re.search(rf"\b(?:{re.escape(kotlin)}|{re.escape(key)})\s*=?\s*(true|false)\b", body)
    return None if not m else m.group(1) == "true"


def _assigned(body: str, key: str) -> str | None:
    """What a block sets `key` to when it is no string: the expression as
    written, `AppBuildType.DEBUG.applicationIdSuffix` of `applicationIdSuffix
    = AppBuildType.DEBUG.applicationIdSuffix`. None where the key is not set.
    `x.key` is read, not set, and `key != null` compares."""
    found = _assignment(body, key)
    return found[0] if found else None


def _assignment(body: str, key: str) -> tuple[str, str] | None:
    """`_assigned`'s expression, and the statement as the script writes it:
    `applicationId rootProject.ext.appId` is quoted so, not with an `=` it
    does not have (#1004)."""
    forms = (rf"(?<![.\w]){re.escape(key)}\s*=(?!=)\s*([^\n;]+)",
             rf"(?<![.\w]){re.escape(key)}\s*\(\s*([^\n;]+?)\s*\)\s*(?:;|\n|$)",
             rf"(?<![.\w]){re.escape(key)}[ \t]+([\w\"'][^\n;]*)")
    found = [m for m in (re.search(f, body) for f in forms) if m]
    if not found:
        return None
    m = min(found, key=lambda m: m.start())
    written = body[m.start():m.end(1)].strip()
    if written.count("(") > written.count(")"):
        written += ")"
    return m.group(1).strip(), " ".join(written.split())


# --- the project's own build code ---------------------------------------------

# A project that keeps its build logic in code of its own — `buildSrc`, or an
# included build such as `build-logic` — leaves part of what decides the
# package there. The app's script sets `applicationIdSuffix = AppBuildType.
# DEBUG.applicationIdSuffix`, and a convention plugin it applies registers the
# product flavours in a loop over an enum. Read off the script alone, every
# variant of such an app installed as its base applicationId and none had a
# flavour: the drafted package was one no phone had (#816).
#
# Nothing is run here either. Three shapes are read, the ones such code has: a
# string constant, the property of an enum's entry, and `productFlavors`
# registered for each entry of an enum. A value set any other way is said to
# be unread, never guessed.

_BUILD_CODE_EXT = (".kt", ".kts", ".gradle", ".groovy", ".java")
_INCLUDE_BUILD = re.compile(r"""\bincludeBuild\s*\(?\s*["']([^"']+)["']""")
_TOML_TABLE = re.compile(r"^\s*\[([\w.-]+)\]\s*$", re.MULTILINE)
_CATALOG_PLUGIN = re.compile(
    r'^\s*([\w.-]+)\s*=\s*(?:\{[^}\n]*?\bid\s*=\s*"([^"]+)"|"([^":]+)(?::[^"]*)?")', re.MULTILINE)
_ENUM = re.compile(r"\benum\s+class\s+(\w+)\s*")
_ENUM_PARAM = re.compile(
    r"^(?:@\w+(?:\([^)]*\))?\s*)*(?:(?:private|internal|public|protected|override|open)\s+)*"
    r"(?:val|var)?\s*(\w+)\s*:\s*[^=]+?(?:=\s*(.+))?$", re.DOTALL)
_ENUM_ENTRY = re.compile(r"^(?:@\w+(?:\([^)]*\))?\s*)*([A-Za-z_]\w*)\s*")
_ENUM_LOOP = re.compile(
    r"([A-Za-z_][\w.]*?)\s*\.\s*(?:values\s*\(\s*\)|entries)\s*\.\s*forEach\s*\{\s*(?:(\w+)\s*->)?")
_FUN = re.compile(r"\bfun\s+(?:<[^>]*>\s*)?(?:[\w.]+\.)?(\w+)\s*\(")
# A call by a bare name, `configureFlavors(this)`: not a declaration, not a member.
_CALL = re.compile(r"(?<!fun )(?<![\w.])([A-Za-z_]\w*)\s*\(")
_APPLIED = re.compile(
    r"""(?<![\w.])id\s*\(?\s*["']([\w.-]+)["']"""
    r"""|\bapply\s*\(?\s*plugin\s*(?::|=)\s*["']([\w.-]+)["']"""
    r"""|\bapply\s*\(\s*["']([\w.-]+)["']\s*\)"""
    r"""|\balias\s*\(\s*(\w+\.plugins\.[\w.]+?)(?:\.asProvider\(\))?\s*\)"""
    # A constant of the build code: `id(SomePlugins.Library.android)`,
    # `apply(plugin = Plugins.APP)`, `pluginManager.apply(Plugins.APP)` (#1250).
    r"""|(?:(?<![\w.])id\s*\(|\bapply\s*\(\s*plugin\s*=|\b(?:pluginManager|plugins)\s*\.\s*apply\s*\()"""
    r"""\s*([A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*)\s*\)""")
_REGISTERED_ID = re.compile(r"\bid\s*=\s*(\w+\.plugins\.[\w.]+?)(?:\.asProvider\(\))?\.get\(\)\.pluginId")
_NO_DEFAULT = ("none", None)
_GRADLE_KEY = {"application_id": "applicationId", "application_id_suffix": "applicationIdSuffix"}


@dataclass
class BuildCode:
    """The project's build logic as text, each file with its comments out:
    `buildSrc`, and the builds its settings include. `catalog` is each
    `libs.plugins.<alias>` of the version catalogs with the plugin id it
    stands for."""
    texts: dict[str, str] = field(default_factory=dict)
    catalog: dict[str, str] = field(default_factory=dict)
    enums: dict[str, dict | None] = field(default_factory=dict)
    consts: dict[str, str | None] = field(default_factory=dict)
    # The same constants by the names a script reaches them with, through the
    # objects they are nested in (`qualified_constants`, #1250).
    qualified: dict[str, str | None] = field(default_factory=dict)
    # The strings the root build script keeps in `ext` (`extra_values`), and
    # that script, from the root (#1004).
    extra: dict[str, str | None] = field(default_factory=dict)
    extra_file: str | None = None
    # What `reached` looks up, made from `texts` and `catalog` once: they
    # are not changed after they are read, and `test_modules` follows the
    # build code from every module's script.
    index: tuple[dict, dict, dict] | None = field(default=None, repr=False, compare=False)
    # What `_applied` found in a text, by the text: `reached` asks it of the
    # same convention plugins from every module's script (#1339).
    applied: dict[str, list[str]] = field(default_factory=dict, repr=False, compare=False)


def build_code_dirs(root: Path, gradle: Path | None = None) -> list[Path]:
    """Where the project's build code is: `buildSrc`, and every build
    `settings.gradle(.kts)` includes — of the Gradle build in `gradle`, the
    root's by default. `echolot ui` watches what is under them to know when
    to read the repository again (#931)."""
    gradle = gradle or root
    dirs = [gradle / "buildSrc"]
    for name in ("settings.gradle.kts", "settings.gradle"):
        settings = gradle / name
        if settings.is_file():
            text = _strip(settings.read_text(encoding="utf-8", errors="replace"))
            dirs += [gradle / d for d in _INCLUDE_BUILD.findall(text)]
    top = root.resolve()
    # Inside the project, and not the project itself: a build included
    # from elsewhere is not this repository's to read.
    return [d for d in dirs if d.is_dir() and top in d.resolve().parents]


def build_code(root: Path, gradle: Path | None = None) -> BuildCode:
    """`buildSrc` and every build `settings.gradle(.kts)` includes, read
    once, with the version catalogs and the `ext` of the root build script:
    of the Gradle build in `gradle`, the root's by default. Inside one
    reading (`domains.once`) the same build's code is read once for all
    who ask (#1339)."""
    gradle = gradle or root
    return kept(("build_code", root, gradle), lambda: _read_build_code(root, gradle))


def _read_build_code(root: Path, gradle: Path) -> BuildCode:
    texts: dict[str, str] = {}
    for d in build_code_dirs(root, gradle):
        for base, subdirs, names in os.walk(d):
            # Gradle's output is a `build` folder of a module; under `src/`
            # one is a package, `com.example.build`, and holds the code.
            sources = "src" in Path(base).relative_to(d).parts
            subdirs[:] = sorted(s for s in subdirs if not s.startswith(".")
                                and (sources or s not in SKIP_DIRS))
            for n in sorted(names):
                if n.endswith(_BUILD_CODE_EXT):
                    path = Path(base) / n
                    try:
                        texts[mark._rel(path, root)] = _strip(path.read_text(encoding="utf-8", errors="replace"))
                    except OSError:
                        continue
    code = BuildCode(texts=texts, catalog=plugin_catalog(gradle))
    code.enums = enums_of(texts)
    code.consts = constants({Path(k): v for k, v in texts.items()})
    code.qualified = qualified_constants(texts)
    script, text = _build_script(gradle)
    if script:
        code.extra, code.extra_file = extra_values(_strip(text)), mark._rel(script, root)
    return code


# A holder of constants: `object Plugins {`, `class Holder {`, Java's `public
# final class Plugins {`, and a `companion object`, whose constants Kotlin
# reaches by the class's name.
_HOLDER = re.compile(r"(?<![\w.])(companion[ \t]+)?(?:object|class|interface)[ \t]+([A-Za-z_]\w*)?")
_PACKAGE = re.compile(r"^[ \t]*package[ \t]+([\w.]+)", re.MULTILINE)
# What may follow a class's header on the next line before its body.
_HEADER_GOES_ON = re.compile(r"\s*(?:[{:,(<]|extends\b|implements\b|where\b)")


def _holder_body(text: str, k: int) -> int | None:
    """Where the body of the holder whose header ends at `k` opens, the `{`,
    past a constructor and supertypes; None where it has none."""
    depth = 0
    while k < len(text):
        ch = text[k]
        if ch in "\"'":
            s = _STRING.match(text, k)
            if s:
                k = s.end()
                continue
        if ch in "(<[":
            depth += 1
        elif ch in ")>]" and depth and not (ch == ">" and text[k - 1] == "-"):
            depth -= 1
        elif not depth:
            if ch == "{":
                return k
            if ch in ";=}" or (ch == "\n" and not _HEADER_GOES_ON.match(text, k)):
                return None
        k += 1
    return None


def qualified_constants(texts: dict[str, str]) -> dict[str, str | None]:
    """Each string constant of the build code by every name a script reaches
    it with: the objects it is nested in and its own name, from the outermost
    in (`SomePlugins.Library.androidCompose`), each shorter tail of that down
    to one object (`Library.androidCompose`, after an import), and the whole
    name after the file's package. Two constants of one simple name in two
    objects are two names; a name two constants that differ end with is
    neither, None, as `constants` has it (#1250)."""
    out: dict[str, str | None] = {}
    for rel, text in texts.items():
        holders: list[tuple[int, int, str | None]] = []
        for m in _HOLDER.finditer(text):
            if not m.group(1) and not m.group(2):
                continue
            brace = _holder_body(text, m.end())
            body = _balanced(text, brace + 1) if brace is not None else None
            if body is not None:
                holders.append((brace, brace + 1 + len(body), None if m.group(1) else m.group(2)))
        package = _PACKAGE.search(text)
        for at, name, value in declared_constants(Path(rel), text):
            path = [h[2] for h in sorted(holders) if h[0] < at < h[1] and h[2]] + [name]
            names = [".".join(path[i:]) for i in range(len(path) - 1)]
            if package:
                names.append(package.group(1) + "." + ".".join(path))
            for n in names:
                out[n] = value if n not in out or out[n] == value else None
    return out


# --- what a build script keeps in `ext` ----------------------------------------

# The older Groovy way to share a value between modules, and still a common
# one: the root build script sets it in `ext`, a module reads it back.
# `rootProject.ext { appId = 'com.example.app' }` and `applicationId
# rootProject.ext.appId` in the app's script: the note quoted the expression
# and the draft said `com.example.app` for want of a file one away (#1004).
_LIT = r"""("(?:[^"\\$]|\\.)*"|'(?:[^'\\]|\\.)*')"""
_EXT_BLOCK = re.compile(r"(?<![\w])ext\s*\{")
_EXT_IN_BLOCK = re.compile(rf"(?:^|[;{{])[ \t]*(\w+)\s*=(?!=)\s*{_LIT}[ \t]*(?=$|[;}}])", re.MULTILINE)
_EXT_SET = (
    # ext.appId = '…', rootProject.ext.appId = '…', project.ext.appId = '…'
    re.compile(rf"(?<![\w])ext\s*\.\s*(\w+)\s*=(?!=)\s*{_LIT}"),
    # ext['appId'] = '…', extra["appId"] = "…"
    re.compile(rf"""(?<![\w])(?:ext|extra)\s*\[\s*["'](\w+)["']\s*\]\s*=(?!=)\s*{_LIT}"""),
    # ext.set('appId', '…'), extra.set("appId", "…")
    re.compile(rf"""(?<![\w])(?:ext|extra)\s*\.\s*set\s*\(\s*["'](\w+)["']\s*,\s*{_LIT}\s*\)"""),
    # val appId by extra("…")
    re.compile(rf"\bval\s+(\w+)\s*(?::\s*String\s*)?by\s+extra\s*\(\s*{_LIT}\s*\)"),
)


def extra_values(text: str) -> dict[str, str | None]:
    """The strings a build script keeps in `ext`, by name: in an `ext { … }`
    block (`rootProject.ext { … }` too), as `ext.name = '…'`, `ext['name']`,
    `ext.set(…)`, and Kotlin's `extra["name"]` and `val name by extra(…)`.

    A value that is no plain string is not one: `versionCode = ver.V1` is
    left out. A name set to two different strings is None, as `constants`
    has it. `def name = …` in the block is a local, and not one either.
    """
    found: list[tuple[str, str]] = []
    for m in _EXT_BLOCK.finditer(text):
        body = _balanced(text, m.end())
        if body:
            found += _EXT_IN_BLOCK.findall(body)
    for pattern in _EXT_SET:
        found += pattern.findall(text)
    out: dict[str, str | None] = {}
    for name, raw in found:
        _, value = _literal(raw)
        out[name] = value if name not in out or out[name] == value else None
    return out


def _extra_read(expr: str) -> tuple[str, str] | None:
    """Whose `ext` an expression reads and the name, or None when it reads
    none: `rootProject.ext.appId`, `rootProject.appId`, `rootProject.extra
    ["appId"] as String` are the root project's (`root`); `ext.appId`,
    `project.ext.appId` the module's own (`own`); `project.appId` and a bare
    `appId` are looked up as Gradle does, the module's then its parents'
    (`any`)."""
    e = expr.strip()
    for _ in range(2):
        # `(rootProject.extra["appId"] as String)`, `….toString()`
        if e.startswith("(") and e.endswith(")"):
            e = e[1:-1].strip()
        e = re.sub(r"(?:\s+as\s+String\??|\.toString\(\))$", "", e).strip()
    e = re.sub(r"""\[\s*["'](\w+)["']\s*\]|\.\s*get\s*\(\s*["'](\w+)["']\s*\)""",
               lambda m: "." + (m.group(1) or m.group(2)), e)
    parts = [p.strip() for p in e.split(".")]
    if not all(re.fullmatch(r"[A-Za-z_]\w*", p) for p in parts):
        return None
    whose = "any"
    if parts[0] == "project" and len(parts) > 1:
        parts = parts[1:]
    if parts[0] == "rootProject" and len(parts) > 1:
        whose, parts = "root", parts[1:]
    if parts[0] in ("ext", "extra") and len(parts) > 1:
        whose, parts = ("root" if whose == "root" else "own"), parts[1:]
    return (whose, parts[0]) if len(parts) == 1 else None


def _extra_value(whose: str, name: str, code: BuildCode | None,
                 script: str) -> tuple[str | None, str | None] | None:
    """What `_extra_read` names holds: (the string, the file it is read
    from, None for the module's own script), or None where it is not read."""
    own = extra_values(script) if script else {}
    if whose in ("own", "any") and name in own:
        return (own[name], None) if own[name] is not None else None
    if whose in ("root", "any") and code is not None and name in code.extra:
        return (code.extra[name], code.extra_file) if code.extra[name] is not None else None
    return None


def plugin_catalog(root: Path) -> dict[str, str]:
    """`libs.plugins.<alias>` → plugin id, by the `[plugins]` of `gradle/*.versions.toml`.

    `app-flavors = { id = "app.flavors" }` is `libs.plugins.app.flavors`,
    the name a script's `alias(…)` uses and the id a convention plugin is
    registered under.
    """
    out: dict[str, str] = {}
    for toml in sorted((root / "gradle").glob("*.versions.toml")):
        try:
            text = toml.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        name = toml.name[:-len(".versions.toml")]
        heads = list(_TOML_TABLE.finditer(text))
        for i, head in enumerate(heads):
            if head.group(1) != "plugins":
                continue
            body = text[head.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)]
            for m in _CATALOG_PLUGIN.finditer(body):
                out[f"{name}.plugins.{re.sub(r'[-_]', '.', m.group(1))}"] = m.group(2) or m.group(3)
    return out


def _inside(text: str, i: int) -> str | None:
    """What is between the bracket at `i` and the one that closes it, strings skipped."""
    depth, k = 0, i
    while k < len(text):
        ch = text[k]
        if ch in "\"'":
            s = _STRING.match(text, k)
            if s:
                k = s.end()
                continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return text[i + 1:k]
        k += 1
    return None


def _split(text: str, sep: str = ",") -> list[str]:
    """`text` cut at each `sep` outside brackets, strings and a type's `<…>`."""
    out, stack, start, k = [], [], 0, 0
    while k < len(text):
        ch = text[k]
        if ch in "\"'":
            s = _STRING.match(text, k)
            if s:
                k = s.end()
                continue
        if ch in "([{":
            stack.append(ch)
        elif ch == "<" and k and (text[k - 1].isalnum() or text[k - 1] == "_"):
            stack.append(ch)
        elif ch in ")]}":
            while stack and stack[-1] == "<":
                stack.pop()
            if stack:
                stack.pop()
        elif ch == ">" and stack and stack[-1] == "<" and text[k - 1] != "-":
            stack.pop()
        elif ch == sep and not stack:
            out.append(text[start:k])
            start = k + 1
        k += 1
    out.append(text[start:])
    return [s.strip() for s in out if s.strip()]


def _literal(raw: str) -> tuple[str, str | None]:
    """An argument as written: ("text", s) for a string with nothing to
    substitute, ("null", None), else ("expr", the expression)."""
    raw = raw.strip()
    m = re.fullmatch(r'"((?:[^"\\$]|\\.)*)"', raw) or re.fullmatch(r"'((?:[^'\\$]|\\.)*)'", raw)
    if m:
        return "text", m.group(1)
    if raw == "null":
        return "null", None
    return "expr", raw


def enums_of(texts: dict[str, str]) -> dict[str, dict | None]:
    """Every `enum class` of the build code: its constructor's parameters
    and, for each entry in order, the value each parameter takes — its own
    argument, by position or by name, else the parameter's default.

    `enum class AppFlavor(val dimension: Dim, val applicationIdSuffix:
    String? = null) { demo(Dim.content, applicationIdSuffix = ".demo"),
    prod(Dim.content) }` gives demo `.demo` and prod null. Two enums of one
    name that differ are neither: None, as `constants` does with two
    constants of one name.
    """
    out: dict[str, dict | None] = {}
    for rel, text in texts.items():
        for m in _ENUM.finditer(text):
            i = m.end()
            params: list[tuple[str, tuple[str, str | None]]] = []
            if text.startswith("(", i):
                inner = _inside(text, i)
                if inner is None:
                    continue
                for raw in _split(inner):
                    p = _ENUM_PARAM.match(raw)
                    if p:
                        params.append((p.group(1), _literal(p.group(2)) if p.group(2) else _NO_DEFAULT))
                i += len(inner) + 2
            j = text.find("{", i)
            body = _balanced(text, j + 1) if j >= 0 else None
            if body is None:
                continue
            entries: dict[str, dict[str, tuple[str, str | None]]] = {}
            for raw in _split((_split(body, ";") or [""])[0]):
                e = _ENUM_ENTRY.match(raw)
                if not e:
                    continue
                args: dict[str, tuple[str, str | None]] = {}
                rest = raw[e.end():]
                if rest.startswith("("):
                    for k, arg in enumerate(_split(_inside(rest, 0) or "")):
                        named = re.match(r"(\w+)\s*=(?!=)\s*(.+)$", arg, re.DOTALL)
                        if named:
                            args[named.group(1)] = _literal(named.group(2))
                        elif k < len(params):
                            args[params[k][0]] = _literal(arg)
                for name, default in params:
                    if name not in args and default != _NO_DEFAULT:
                        args[name] = default
                entries[e.group(1)] = args
            found = {"file": rel, "params": [p for p, _ in params], "entries": entries}
            name = m.group(1)
            out[name] = found if name not in out or out[name] == found else None
    return out


def resolve(expr: str, code: BuildCode | None, script: str = "",
            depth: int = 0) -> tuple[str | None, str | None] | None:
    """The string an expression of a build script holds, and the file of the
    build code that says so (None for the script itself), or None when the
    expression is no shape read here.

    A string; `null`; `Enum.ENTRY.property`, the entry's argument for it,
    and `Enum.ENTRY.name`; a constant, `CONST` or `Holder.CONST`, of the
    build code or a `val` of the script. `(None, file)` is a value read as
    null: `AppBuildType.RELEASE.applicationIdSuffix` of an entry that passes
    none adds no suffix, and that is read, not unread.
    """
    e = re.sub(r"\s*!!$", "", expr.strip().rstrip(";").strip())
    kind, value = _literal(e)
    if kind != "expr":
        return value, None
    extra = _extra_read(e)
    if extra and (extra[0] != "any" or "." in e):
        # Read through `ext` by name, `rootProject.ext.appId` (#1004): there
        # and nowhere else, not a constant of the build code that happens
        # to share the name.
        return _extra_value(*extra, code, script)
    parts = e.split(".")
    if depth > 3 or not all(re.fullmatch(r"[A-Za-z_]\w*", p) for p in parts):
        return None
    if code is not None and len(parts) >= 3:
        enum = code.enums.get(parts[-3])
        entry = (enum or {}).get("entries", {}).get(parts[-2])
        if entry is not None:
            if parts[-1] == "name":
                return parts[-2], enum["file"]
            if parts[-1] in entry:
                kind, value = entry[parts[-1]]
                if kind != "expr":
                    return value, enum["file"]
                deeper = resolve(value or "", code, script, depth + 1)
                return (deeper[0], deeper[1] or enum["file"]) if deeper else None
    simple = parts[-1]
    local = re.search(rf'\b(?:val|var|def)\s+{simple}\s*(?::\s*String\s*)?=\s*(["\'])([^"\'$]*)\1', script)
    if local and len(parts) == 1:
        return local.group(2), None
    # `val appIdVal = rootProject.extra["appId"].toString()`: a `val` of the
    # script set to an expression read here, followed once more (#1100).
    held = re.search(rf"^[ \t]*(?:val|var|def)\s+{simple}\s*(?::\s*String\??\s*)?=\s*([^\n;]+)$", script,
                     re.MULTILINE) if len(parts) == 1 and not local else None
    if held and held.group(1).strip() != e:
        deeper = resolve(held.group(1), code, script, depth + 1)
        if deeper:
            return deeper
    if code is not None and code.consts.get(simple) is not None:
        declared = re.compile(rf"\b(?:const\s+val|static\s+final\s+String|final\s+static\s+String)\s+{simple}\b")
        where = next((rel for rel, text in code.texts.items() if declared.search(text)), None)
        return code.consts[simple], where
    if extra and len(parts) == 1:
        # A bare name a constant does not hold: Gradle looks it up in the
        # project's `ext`, then in its parents'.
        return _extra_value(*extra, code, script)
    return None


def settle(d: dict[str, Any], key: str, code: BuildCode | None, script: str, where: str) -> None:
    """Read `d[key]` through the build code where the script set it to an
    expression (`<key>_expr`): the value it holds and where that was read
    (`<key>_from`), else what was left unread (`<key>_unread`), quoted as
    the script writes it."""
    expr = d.get(key + "_expr")
    if d.get(key) is not None or not expr:
        return
    found = resolve(expr, code, script)
    if found is None:
        written = d.get(key + "_written") or f"{_GRADLE_KEY[key]} = {expr}"
        d[key + "_unread"] = f"`{written}` in {where}"
        return
    d[key] = found[0]
    d[key + "_from"] = f"`{expr}`" + (f" in {found[1]}" if found[1] else "")


def _applied(text: str, code: BuildCode | None) -> list[str]:
    """The plugins a script or a plugin applies, by id: an alias of a version
    catalog, `alias(libs.plugins.app.flavors)`, by the id the catalog gives it,
    and a constant of the build code, `id(SomePlugins.Library.android)`, by the
    id it holds (#1250). A constant not found applies nothing read here."""
    if code is None:
        return _applied_ids(text, None)
    if text not in code.applied:
        code.applied[text] = _applied_ids(text, code)
    return list(code.applied[text])


def _applied_ids(text: str, code: BuildCode | None) -> list[str]:
    out = []
    for m in _APPLIED.finditer(text):
        if m.group(5):
            name = re.sub(r"\s+", "", m.group(5))
            held = (code.qualified if "." in name else code.consts).get(name) if code else None
            pid = held if held and re.fullmatch(r"[\w.-]+", held) else None
        else:
            catalog = code.catalog if code else {}
            pid = m.group(1) or m.group(2) or m.group(3) or catalog.get(m.group(4), m.group(4))
        if pid and pid not in out:
            out.append(pid)
    return out


def _plugins(code: BuildCode) -> dict[str, tuple[str, str]]:
    """Plugin id → (file, text) of the build code that implements it: the
    class a `gradlePlugin { plugins { … } }` registers with its id, and a
    precompiled script plugin, `<id>.gradle.kts` under `src/main`."""
    classes: dict[str, str] = {}
    for text in code.texts.values():
        registry = block(block(text, "gradlePlugin") or "", "plugins") or ""
        for _, body in entries(registry):
            cls = _value(body, "implementationClass")
            pid = _value(body, "id")
            if not pid:
                m = _REGISTERED_ID.search(body)
                pid = code.catalog.get(m.group(1), m.group(1)) if m else None
            if cls and pid:
                classes[pid] = cls.rsplit(".", 1)[-1]
    out: dict[str, tuple[str, str]] = {}
    for pid, cls in classes.items():
        declares = re.compile(rf"\bclass\s+{re.escape(cls)}\b")
        where = next(((rel, text) for rel, text in code.texts.items() if declares.search(text)), None)
        if where:
            out[pid] = where
    for rel, text in code.texts.items():
        name = rel.rsplit("/", 1)[-1]
        if "/src/main/" in "/" + rel and name.endswith((".gradle.kts", ".gradle")):
            out.setdefault(re.sub(r"\.gradle(?:\.kts)?$", "", name), (rel, text))
    return out


def _functions(code: BuildCode) -> dict[str, list[tuple[str, str]]]:
    """Function name → (file, body) of each function of the build code that
    has a block body. Not an `override`: a plugin's `apply` is Gradle's to
    call, and taken by its name every `apply(…)` of a script reached every
    plugin of the build."""
    out: dict[str, list[tuple[str, str]]] = {}
    for rel, text in code.texts.items():
        for m in _FUN.finditer(text):
            if re.search(r"\boverride\b[^\n]*$", text[max(0, m.start() - 80):m.start()]):
                continue
            params = _inside(text, m.end() - 1)
            if params is None:
                continue
            k = m.end() + len(params) + 1
            head = re.match(r"\s*(?::\s*[^{=\n]+)?\s*\{", text[k:])
            body = _balanced(text, k + head.end()) if head else None
            if body is not None:
                out.setdefault(m.group(1), []).append((rel, body))
    return out


# A plugin applied by its class, which `buildSrc` lets a script name:
# `plugins.apply(AppPlugin::class)`, `apply<AppPlugin>()`, Groovy's `apply
# plugin: AppPlugin`.
_APPLIED_CLASS = re.compile(
    r"\bapply\s*(?:<\s*([A-Za-z_]\w*)\s*>\s*\(\s*\)"
    r"|\(\s*(?:plugin\s*=\s*)?([A-Za-z_]\w*)\s*::\s*class(?:\s*\.\s*java)?\s*\)"
    r"|[ \t]+plugin\s*:\s*([A-Z]\w*)\b(?!\s*\.))")
_CLASS_DECL = re.compile(r"(?<![\w.:])class[ \t]+([A-Za-z_]\w*)")


def _classes(code: BuildCode) -> dict[str, tuple[str, str]]:
    """Class name → (file, text) of the build code that declares it. Two
    files that declare one name are neither: which one runs is not read."""
    out: dict[str, tuple[str, str] | None] = {}
    for rel, text in code.texts.items():
        for name in _CLASS_DECL.findall(text):
            out[name] = (rel, text) if name not in out or out[name] == (rel, text) else None
    return {n: v for n, v in out.items() if v is not None}


def reached(script: str, code: BuildCode,
            applied: list[tuple[str, str]] | tuple[()] = ()) -> list[tuple[str, str, str | None]]:
    """The build code a module's script runs, as (file, text, plugin): the
    scripts it applies with `apply from:` (`applied`, from `applied_scripts`),
    the convention plugins it applies, by id or by catalog alias, or by its
    class (`plugins.apply(AppPlugin::class)`), the plugins those apply, the
    functions of the build code any of them calls, and the classes of the
    build code they make (`AppConfigurer()`), each with its file. `plugin` is
    the one the script applied to get there, `APPLY_FROM` for a script it
    applies and what that runs, None for a call of its own
    (`configureFlavors(this)` in the script).

    A plugin applied by its class that hands the app's configuration to a
    class of its own was not followed: what it set of the app's `release`
    was never read (#1034)."""
    if not code.texts and not applied:
        return []
    if code.index is None:
        code.index = (_plugins(code), _functions(code), _classes(code))
    plugins, functions, classes = code.index
    out: list[tuple[str, str, str | None]] = []
    seen: set[tuple[str, str]] = set()
    todo: list[tuple[str, str | None, int]] = [(script, None, 0)]
    for rel, text in applied:
        seen.add((rel, text))
        out.append((rel, text, APPLY_FROM))
        todo.append((text, APPLY_FROM, 1))
    while todo:
        text, via, depth = todo.pop(0)
        if depth > 4:
            continue
        found = [(pid, *plugins[pid]) for pid in _applied(text, code) if pid in plugins]
        found += [(cls, *classes[cls]) for m in _APPLIED_CLASS.finditer(text)
                  for cls in [m.group(1) or m.group(2) or m.group(3)] if cls in classes]
        called = set(_CALL.findall(text))
        found += [(None, rel, body) for name in sorted(called & functions.keys())
                  for rel, body in functions[name]]
        found += [(None, *classes[name]) for name in sorted(called & classes.keys())]
        for pid, rel, body in found:
            if (rel, body) in seen:
                continue
            seen.add((rel, body))
            out.append((rel, body, via or pid))
            todo.append((body, via or pid, depth + 1))
    return out


def _how(via: str | None, script: str) -> str:
    """How a module's script reaches the build code it runs (`reached`), in
    words: `the plugin x app/build.gradle applies`."""
    if via == APPLY_FROM:
        return f"`apply from:` in {script}"
    return f"the plugin `{via}` {script} applies" if via else f"a call in {script}"


# --- the scripts a build script applies with `apply from:` -----------------------

# The older way to share build configuration between modules, and still a
# common one in Groovy projects: `apply from: "../flavors.gradle"` runs that
# script against the module, as if it were written there. A field run's app
# declared its product flavours so; read off the module's script alone, its
# variants were `debug` and `release`, the drafted mapping named a folder R8
# never writes, and the install task one the app does not have (#1103).
#
# Gradle resolves a relative path from the directory of the project the
# script is applied to, in a script that script applies too: not from the
# script's own folder. Only a file of the repository is read; a URL, a file
# outside it and a path built some other way are said, not fetched.

APPLY_FROM = "apply from"  # the `via` of an applied script, and of what it runs
_APPLIED_MAX = 32          # scripts followed from one module, nested ones too
_APPLY_FROM = re.compile(
    r"(?<![\w.])(?:project\s*\.\s*)?apply\s*(?:\(\s*from\s*[:=]|[ \t]+from\s*:|\{\s*from\b\s*\(?)\s*")
_ROOT_DIR = r"(?:project\s*\.\s*)?(?:rootDir|rootProject\s*\.\s*(?:rootDir|projectDir))"
_MODULE_DIR = r"(?:project\s*\.\s*)?projectDir"
_QUOTED = r"""("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')"""
# Each with the folder its path is from, and the literal that names it.
_APPLIED_FORMS = (
    (re.compile(rf"(?:project\s*\.\s*)?rootProject\s*\.\s*file\s*\(\s*{_QUOTED}\s*\)"), "root"),
    (re.compile(rf"(?:project\s*\.\s*)?file\s*\(\s*{_QUOTED}\s*\)"), "module"),
    (re.compile(rf"(?:new\s+)?(?:java\.io\.)?File\s*\(\s*({_ROOT_DIR}|{_MODULE_DIR})\s*,\s*{_QUOTED}\s*\)"),
     None),
    (re.compile(rf"({_ROOT_DIR}|{_MODULE_DIR})\s*\.\s*resolve\s*\(\s*{_QUOTED}\s*\)"), None),
    (re.compile(_QUOTED), "module"),
)
_IN_STRING = re.compile(rf"\$(?:\{{\s*({_ROOT_DIR}|{_MODULE_DIR})\s*\}}|({_ROOT_DIR}|{_MODULE_DIR})(?![\w.]))/?")
_URL = re.compile(r"[A-Za-z][\w+.-]*:(?://|[^\\/])")


def _apply_froms(text: str) -> list[tuple[str, str, int]]:
    """Each `apply from:` of a script, `apply(from = …)` and `apply { from(…) }`
    of the Kotlin DSL: (the statement as written, the expression it names,
    where it starts)."""
    out = []
    for m in _APPLY_FROM.finditer(text):
        depth, k = 0, m.end()
        while k < len(text):
            ch = text[k]
            if ch in "\"'":
                s = _STRING.match(text, k)
                if s:
                    k = s.end()
                    continue
            if ch in "([{":
                depth += 1
            elif depth and ch in ")]}":
                depth -= 1
            elif not depth and ch in ")]},;\n":
                break
            k += 1
        expr = text[m.end():k].strip()
        if expr:
            written = text[m.start():k].strip()
            out.append((written + (")" if written.count("(") > written.count(")") else ""), expr, m.start()))
    return out


def _applied_path(expr: str, mdir: Path, gradle: Path) -> Path | str:
    """The file an `apply from:` names, or why it is not read: a URL, or a
    path built in a way not read here. Relative to the module, `mdir`, or to
    the root of its Gradle build, `gradle`, as the expression says."""
    for form, base in _APPLIED_FORMS:
        m = form.fullmatch(expr)
        if not m:
            continue
        if base is None:
            base = "module" if re.fullmatch(_MODULE_DIR, m.group(1)) else "root"
        path = m.group(m.lastindex)[1:-1]
        interpolated = _IN_STRING.match(path)
        if interpolated:
            named = interpolated.group(1) or interpolated.group(2)
            base = "module" if re.fullmatch(_MODULE_DIR, named) else "root"
            path = path[interpolated.end():]
        if _URL.match(path):
            return "a URL"
        if "$" in path:
            break
        return (mdir if base == "module" else gradle) / path
    return "a path built in a way not read here"


def applied_scripts(root: Path, gradle: Path, script: Path | None, text: str,
                    at: dict[str, int] | None = None) -> tuple[list[tuple[str, str]], list[str]]:
    """The scripts a module's build script, `script` with `text`, applies with
    `apply from:`, and those they apply, in the order Gradle runs them: (file
    from the root, text with its comments out). Each once, never the module's
    own script, and only a file of the repository. Each `apply from:` that is
    not read, in words, with why. `at`, where given, gets for each file where
    in `text` the `apply from:` stands that runs it: what the module's own
    script sets after that, it sets after the file does (#1226)."""
    if script is None:
        return [], []
    top, mdir = root.resolve(), script.parent
    seen = {script.resolve()}
    out: list[tuple[str, str]] = []
    unread: list[str] = []

    def follow(body: str, where: str, depth: int, pos: int = 0) -> None:
        for written, expr, start in _apply_froms(body):
            if depth > 8 or len(out) >= _APPLIED_MAX:
                return
            if not depth:
                pos = start
            found = _applied_path(expr, mdir, gradle)
            if isinstance(found, str):
                unread.append(f"`{written}` in {where}, {found}")
                continue
            path = found.resolve()
            if path in seen:
                continue
            seen.add(path)
            if path != top and top not in path.parents:
                unread.append(f"`{written}` in {where}, a file not in the repository")
                continue
            try:
                applied = _strip(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                unread.append(f"`{written}` in {where}, a file that is not there")
                continue
            rel = path.relative_to(top).as_posix()
            out.append((rel, applied))
            if at is not None:
                at[rel] = pos
            follow(applied, rel, depth + 1, pos)

    follow(text, mark._rel(script, root), 0)
    return out, list(dict.fromkeys(unread))


def _enum_names(text: str, code: BuildCode | None) -> list[str] | None:
    """`flavorDimensions` filled from an enum's entries, in their order: the
    entries' names, or None where no such loop is there."""
    if code is None:
        return None
    for m in _ENUM_LOOP.finditer(text):
        inner = _balanced(text, m.end())
        enum = code.enums.get(m.group(1).rsplit(".", 1)[-1])
        if inner and "flavorDimensions" in inner and enum:
            return list(enum["entries"])
    m = re.search(r"\bflavorDimensions\s*(?:\+=|=|\.addAll\s*\()\s*(?:listOf\s*\()?\s*"
                  r"([A-Za-z_][\w.]*?)\s*\.\s*(?:values\s*\(\s*\)|entries)", text)
    enum = code.enums.get(m.group(1).rsplit(".", 1)[-1]) if m else None
    return list(enum["entries"]) if enum else None


def _enum_flavors(body: str, code: BuildCode | None) -> list[dict[str, Any]] | None:
    """The flavours `productFlavors` registers for each entry of an enum, or
    None where the loop is not the shape read here.

    `AppFlavor.entries.forEach { f -> register(f.name) { dimension =
    f.dimension.name; applicationIdSuffix = f.applicationIdSuffix } }`: a
    flavour per entry, named by it, its dimension and suffix the entry's
    arguments. A suffix set some other way is unread, said for each flavour.
    """
    loop = _ENUM_LOOP.search(body)
    if not loop or code is None:
        return None
    enum = code.enums.get(loop.group(1).rsplit(".", 1)[-1])
    var = loop.group(2) or "it"
    inner = _balanced(body, loop.end())
    reg = re.search(rf"\b(?:register|create|maybeCreate)\s*\(\s*{var}\s*\.\s*name\s*\)\s*(?:\.\s*apply\s*)?\{{",
                    inner or "")
    if not enum or inner is None or reg is None:
        return None
    each = _balanced(inner, reg.end()) or ""
    out = []
    for name, args in enum["entries"].items():
        flavor: dict[str, Any] = {"name": name, "dimension": _value(each, "dimension"),
                                  "application_id_suffix": None, "application_id": None,
                                  "from": f"one for each entry of `{loop.group(1)}`, in {enum['file']}",
                                  "file": enum["file"]}
        for key, gradle in (("dimension", "dimension"), *((k, v) for k, v in _GRADLE_KEY.items())):
            m = re.search(rf"(?<![.\w]){gradle}\s*=(?!=)\s*{var}\s*\.\s*(\w+)(\s*\.\s*name)?\b", each)
            if m and m.group(1) in args:
                kind, value = args[m.group(1)]
                if m.group(2) and kind == "expr":
                    value = (value or "").rsplit(".", 1)[-1]
                elif kind == "expr":
                    got = resolve(value or "", code)
                    value = got[0] if got else None
                    if not got:
                        flavor[key + "_unread"] = (f"`{gradle}` of the flavour {name}, `{args[m.group(1)][1]}` "
                                                   f"in {enum['file']}")
                flavor[key] = value
            elif key != "dimension" and _assigned(each, gradle):
                flavor[key + "_unread"] = (f"`{gradle} = {_assigned(each, gradle)}` for each entry of "
                                           f"`{loop.group(1)}` in {enum['file']}")
        out.append(flavor)
    return out


# --- the androidx.baselineprofile plugin --------------------------------------

# Applied to an app module, the plugin adds build types no script names
# (#906): for `release`, `benchmarkRelease` to measure on and
# `nonMinifiedRelease` to generate profiles with. Applied to a
# `com.android.test` module, it gives that module the same two, which is
# where the benchmark runs. Its `.consumer` part alone adds none. A module
# gets it from its own script or from the build code that script runs, a
# convention plugin's `pluginManager.apply(…)` (#1146).
BASELINE_PROFILE = "androidx.baselineprofile"
BENCHMARK_PREFIX = "benchmark"
NON_MINIFIED_PREFIX = "nonMinified"
_BASELINE_PROFILE_ID = r"androidx\.baselineprofile(?:\.apptarget|\.producer)?"
# By its id: `id("…")` and `apply plugin: "…"` in a script, `apply("…")`
# and `apply(plugin = "…")` there or on a plugin manager in build code.
_PLUGIN_ID = re.compile(rf"""(?:\bid\s*\(?\s*|\bapply\s+plugin\s*:\s*|\bapply\s*\(\s*(?:plugin\s*=\s*)?)"""
                        rf"""["']{_BASELINE_PROFILE_ID}["']""")
# By the name a version catalog gives it: `alias(libs.plugins.bp)` in a
# script; `apply(libs.plugins.bp.get().pluginId)` and
# `apply(libs.findPlugin("bp").get().get().pluginId)` in build code.
_PLUGIN_ALIAS = re.compile(
    r"\balias\s*\(?\s*\w+\.plugins\.([\w.]+)"
    r"|\bapply\s*\(\s*(?:plugin\s*=\s*)?\w+\.plugins\.([\w.]+?)(?:\.asProvider\(\))?\.get\(\)\.pluginId"
    r"""|\bapply\s*\(\s*(?:plugin\s*=\s*)?\w+\.findPlugin\(\s*["']([\w.-]+)["']\s*\)""")
# The names a version catalog usually gives it, for a catalog this does not read.
_USUAL_ALIAS = re.compile(r"(?:[\w.]*\.)?baseline\.?profile(?:\.apptarget|\.producer)?")
_CATALOG_ENTRY = re.compile(
    rf'^\s*([\w.-]+)\s*=\s*(?:\{{[^}}\n]*\bid\s*=\s*)?"{_BASELINE_PROFILE_ID}(?::[^"]*)?"',
    re.MULTILINE)


def catalog_aliases(root: Path) -> set[str]:
    """What `alias(libs.plugins.…)` calls the plugin, by `gradle/*.versions.toml`.

    `baselineprofile = { id = "androidx.baselineprofile", … }` is
    `libs.plugins.baselineprofile`; `androidx-baseline-profile =
    "androidx.baselineprofile:1.3.0"` is `libs.plugins.androidx.baseline.profile`.
    The alias is the catalog's to choose, so it is read there.
    """
    out = set()
    for toml in sorted((root / "gradle").glob("*.versions.toml")):
        try:
            text = toml.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        out.update(re.sub(r"[-_]", ".", m.group(1)) for m in _CATALOG_ENTRY.finditer(text))
    return out


def applies_baseline_profile(script: str, aliases: set[str]) -> bool:
    """Whether a build script or a file of build code, its comments out,
    applies androidx.baselineprofile.

    By its id, `id("androidx.baselineprofile")`, `apply plugin:` or
    `pluginManager.apply("…")`, or by the alias a version catalog gives it:
    `aliases` from `catalog_aliases`, and the names catalogs usually choose.
    """
    if _PLUGIN_ID.search(script):
        return True
    for m in _PLUGIN_ALIAS.finditer(script):
        name = re.sub(r"[-_]", ".", m.group(1) or m.group(2) or m.group(3))
        if name in aliases or _USUAL_ALIAS.fullmatch(name):
            return True
    return False


def gets_baseline_profile(whole: str, runs: list[tuple[str, str, str | None]],
                          aliases: set[str], script: str) -> tuple[bool, str | None]:
    """Whether a module gets androidx.baselineprofile, and from where in
    words when its script `whole` does not apply it itself: the file of the
    build code it runs that does (`runs`, from `reached`), `X, which the
    plugin y <script> applies runs`.

    One reading for both, so a convention plugin that applies it to every
    app and every test module gives each the build types it would give them
    in their own scripts. Before, only the script was read: `scan` started
    from `release` and drafted a benchmark task that did not run on
    `benchmarkRelease` (#1146).
    """
    if applies_baseline_profile(whole, aliases):
        return True, None
    for rel, body, via in runs:
        if applies_baseline_profile(body, aliases):
            return True, _run_by(rel, via, script)
    return False, None


def baseline_profile_types(found: dict[str, dict[str, Any]]) -> None:
    """Add the build types androidx.baselineprofile makes, which no script names.

    For every build type that is not debuggable, `release` whether declared
    or not, and whose name does not already start with either prefix, the
    plugin creates `benchmark<Type>` and `nonMinified<Type>` with
    `initWith(<Type>)`, so both install with its applicationIdSuffix. It
    makes both not debuggable and profileable, and AGP then writes
    `<profileable android:shell="true"/>` into their merged manifest. The
    benchmark one is minified as its build type is, with `-dontobfuscate`
    added. The other is not minified at all: it is built to generate
    profiles, and runs code R8 never touched. A build type of either name
    the script declares itself is configured the same way rather than
    created.

    Neither is ever unsigned: the plugin's `copySigningConfigIfNotSpecified`
    (androidx, `baselineprofile/gradle/utils/BuildTypes.kt`, since commit
    9c2a871 of April 2024; before it, always the debug build's) gives one
    with no signingConfig of its own that of the build type it starts from,
    and the debug build's where that has none. It runs in AGP's
    `finalizeDsl`, after the script, so a `signingConfig = null` the script
    sets on one of them is replaced too. `signs_like` names the build type
    whose signing it takes (#1224).

    Read off the scripts alone they were not there: on an open-source app
    `scan` recommended its `release`, which shows no application slices,
    and said the app was not profileable, while the plugin's
    `benchmarkRelease` was the build to measure (#906).
    """
    types = list(found.values())
    for bt in types:
        if inherited(bt, types, "debuggable") is True \
                or bt["name"].startswith((BENCHMARK_PREFIX, NON_MINIFIED_PREFIX)):
            continue
        for prefix in (BENCHMARK_PREFIX, NON_MINIFIED_PREFIX):
            name = prefix + _cap(bt["name"])
            # `implicit`: there whether or not the script names it, as
            # `debug` and `release` are.
            made = found.setdefault(name, {"name": name, "application_id_suffix": None,
                                           "minify": None, "init_with": bt["name"],
                                           "implicit": True})
            made.update(debuggable=False, profileable=True, added_by=BASELINE_PROFILE, signs_like=bt["name"])
            # A block of the script's that sets `null`, or sets one only in
            # a branch of an `if`, leaves the plugin to give it one.
            if made.get("signing", "set") != "set":
                for key in ("signing", *_SAME_SETTING["signing"]):
                    made.pop(key, None)
            if prefix == NON_MINIFIED_PREFIX:
                made["minify"] = False


def for_profiles(variant: dict) -> bool:
    """A `nonMinified…` variant androidx.baselineprofile makes to generate profiles."""
    return bool(variant.get("added_by")) and variant["build_type"].startswith(NON_MINIFIED_PREFIX)


def flavor_combinations(flavors: list[dict], dimensions: list[str]) -> list[list[dict]] | None:
    """The flavour sets a variant is built from: one flavour of each dimension.

    In the order of `flavorDimensions`. With one dimension, or none named,
    each flavour on its own. None when the flavours span several dimensions
    and their order cannot be read: a variant's name depends on it, and a
    guessed name is a task no variant has.
    """
    if not flavors:
        return [[]]
    used = list(dict.fromkeys(f.get("dimension") for f in flavors if f.get("dimension")))
    if len(used) <= 1:
        return [[f] for f in flavors]
    if not dimensions or set(used) - set(dimensions):
        return None
    combos: list[list[dict]] = [[]]
    for dim in (d for d in dimensions if d in used):
        combos = [c + [f] for c in combos for f in flavors if f.get("dimension") == dim]
    return combos


def inherited(bt: dict, build_types: list[dict], key: str) -> Any:
    """A build type's own `key`, else that of the build type it starts from with `initWith`.

    AGP copies every property along with `initWith`, as `minified` says of
    `minifyEnabled`: a build type that starts from debug installs with
    debug's applicationIdSuffix and is debuggable as debug is. Read off its
    own block alone, such a build type on a large Kotlin app was taken to
    install as the store's package and to be no debug build; both were
    wrong. None where no build type in the chain names it.
    """
    by_name = {b["name"]: b for b in build_types}
    seen: set[str] = set()
    current: dict | None = bt
    while current is not None and current["name"] not in seen:
        seen.add(current["name"])
        if current.get(key) is not None:
            return current[key]
        current = by_name.get(current.get("init_with") or "")
    return None


def minified(bt: dict, build_types: list[dict]) -> tuple[bool | None, str | None]:
    """Whether a build type is minified, and the build type that says so.

    Its own `minifyEnabled` decides. Without one, the build type it starts
    from with `initWith` does, since AGP copies the flag along with the rest:
    a benchmark build type is usually `initWith(release)` and minified when
    release is. (None, None) for a build type that names neither, which AGP
    leaves unminified.
    """
    by_name = {b["name"]: b for b in build_types}
    seen: set[str] = set()
    current: dict | None = bt
    while current is not None and current["name"] not in seen:
        seen.add(current["name"])
        if current.get("minify") is not None:
            return current["minify"], current["name"]
        current = by_name.get(current.get("init_with") or "")
    return None, None


def mapping_path(app: dict[str, Any] | None, variant: str) -> str:
    """Where AGP writes a variant's R8 mapping, from the root.

    `<module>/build/outputs/mapping/<variant>/mapping.txt`, written when the
    variant is built and not before.
    """
    module = (app or {}).get("dir") or ""
    prefix = "" if module in ("", ".") else module.rstrip("/") + "/"
    return f"{prefix}build/outputs/mapping/{variant}/mapping.txt"


def variants_of(app: dict[str, Any] | None, flavors: list[dict], build_types: list[dict],
                dimensions: list[str] | None = None,
                manifests: dict[str, str] | None = None) -> list[dict]:
    """flavours × build type, with the applicationId each one installs as.

    Across dimensions, one flavour of each, as the Android Gradle plugin
    builds them: `freeStagingBenchmark`, never `freeBenchmark` beside
    `stagingBenchmark`. None at all when that cannot be read. A minified one
    carries where its mapping will be. `manifests` are the source sets whose
    own manifest makes the app profileable (`profileable_source_sets`): a
    variant is when one of its own is. The tag in the app's `src/main`
    manifest is merged into every variant, and makes each profileable
    (`profileable_main`): read off the source sets alone, every variant of
    an app whose main manifest has it was not, the measured one included
    (#1034).
    """
    base = (app or {}).get("application_id")
    main = (app or {}).get("manifest") if (app or {}).get("profileable") else None
    combos = flavor_combinations(flavors, dimensions or [])
    sets = manifests or {}
    by_name = {b["name"]: b for b in build_types}
    out = []
    for bt in build_types:
        # What `initWith` copies, read through the chain: see `inherited`.
        setter = _suffix_setter(bt, build_types)
        suffix = (setter or {}).get("application_id_suffix")
        debuggable = inherited(bt, build_types, "debuggable")
        made_from = made_to_measure(bt, build_types)
        for combo in combos or []:
            owner = next((f for f in combo if f.get("application_id") or f.get("application_id_unread")),
                         None)
            app_id = (owner or {}).get("application_id") or base
            if app_id:
                app_id += "".join(f.get("application_id_suffix") or "" for f in combo) \
                    + (suffix or "")
            words = [f["name"] for f in combo] + [bt["name"]]
            name = words[0] + "".join(w[:1].upper() + w[1:] for w in words[1:])
            minify, minified_by = minified(bt, build_types)
            # The source sets AGP merges into this variant's manifest besides
            # `main`, the most particular first: `initWith` copies no source
            # set, so a build type's own is its name's.
            own = [name, bt["name"], _flavor_word([f["name"] for f in combo]) if len(combo) > 1 else "",
                   *(f["name"] for f in combo)]
            manifest = next((sets[s] for s in own if s and s in sets), None)
            made = bool(inherited(bt, build_types, "profileable") or manifest)
            # The build type that says it is minified, and the file of the
            # build code that does, where that is not the script (#1034).
            said = by_name.get(minified_by or "") or {}
            minified_in = (said.get("set_in") or {}).get("minify")
            variant = {"name": name,
                       "flavor": _flavor_word([f["name"] for f in combo]) or None,
                       "flavor_names": [f["name"] for f in combo],
                       "build_type": bt["name"], "application_id": app_id,
                       "debuggable": debuggable,
                       "profileable": made or bool(main),
                       "profileable_manifest": manifest,
                       "profileable_main": None if made else main,
                       "default_flavors": [f["name"] for f in combo if f.get("default")],
                       "measure": _measures({**bt, "debuggable": debuggable,
                                             "profileable_manifest": manifest,
                                             "profileable_main": None if made else main,
                                             "made_from": made_from}),
                       "made_to_measure": bool(made_from),
                       "minified": minify, "minified_by": minified_by,
                       "minified_in": minified_in,
                       "minified_via": (said.get("set_by") or {}).get(minified_in or ""),
                       "mapping": mapping_path(app, name) if minify else None,
                       "added_by": bt.get("added_by")}
            read, unread = _id_parts(app, owner, combo, setter)
            if read:
                variant["id_read"] = read
            if unread:
                variant["unread"] = unread
            out.append(variant)
    return out


def _suffix_setter(bt: dict, build_types: list[dict]) -> dict | None:
    """The build type whose applicationIdSuffix a variant of `bt` takes: its
    own where it sets one, a string or an expression, else the one it
    starts from with `initWith`."""
    by_name = {b["name"]: b for b in build_types}
    seen: set[str] = set()
    current: dict | None = bt
    while current is not None and current["name"] not in seen:
        seen.add(current["name"])
        if current.get("application_id_suffix") is not None or current.get("application_id_suffix_expr"):
            return current
        current = by_name.get(current.get("init_with") or "")
    return None


def _id_parts(app: dict | None, owner: dict | None, combo: list[dict],
              setter: dict | None) -> tuple[list[str], list[str]]:
    """What of a variant's package was read from the project's build code,
    and what was set there in a way not read, each in words for the draft's
    evidence. A part the script writes as a string says nothing: the
    applicationId's evidence names the script already."""
    read: list[str] = []
    unread: list[str] = []
    holder = owner or app or {}
    if holder.get("application_id_unread"):
        unread.append(holder["application_id_unread"])
    elif holder.get("application_id_from"):
        read.append(f"applicationId `{holder['application_id']}`, {holder['application_id_from']}")
    for f in combo:
        if f.get("application_id_suffix_unread"):
            unread.append(f["application_id_suffix_unread"])
        elif f.get("application_id_suffix") and (f.get("file") or f.get("application_id_suffix_from")):
            read.append(f"`{f['application_id_suffix']}` of the flavour {f['name']}, "
                        + (f.get("application_id_suffix_from") or f"in {f['file']}"))
    if setter and setter.get("application_id_suffix_unread"):
        unread.append(setter["application_id_suffix_unread"])
    elif setter and setter.get("application_id_suffix_from") and setter.get("application_id_suffix"):
        read.append(f"`{setter['application_id_suffix']}` of buildTypes.{setter['name']}, "
                    f"{setter['application_id_suffix_from']}")
    return read, unread


def _flavor_word(names: list[str]) -> str:
    """Flavour names as a variant's name joins them: `free`, `paid` → `freePaid`."""
    return "".join(_cap(n) if i else n for i, n in enumerate(names))


def _minify_evidence(variant: dict, script: str) -> str:
    """Why a variant is called minified: the script, the build type and, if
    it inherits the flag, how."""
    bt, by = variant["build_type"], variant["minified_by"]
    # Set by the project's build code, the file and how the script runs it
    # (#1034).
    where = (f"{variant['minified_in']}, run by {variant['minified_via']}" if variant.get("minified_in")
             else script)
    if by == bt:
        return f"minifyEnabled in buildTypes.{bt} of {where}"
    if variant.get("added_by"):
        return f"minifyEnabled in buildTypes.{by} of {where}, which {variant['added_by']}'s {bt} starts from"
    return f"minifyEnabled in buildTypes.{by} of {where}, which {bt} starts from with initWith"


def _measures(bt: dict) -> Said:
    """Whether this build type is one to measure on, and why: a `Said`, so
    that a page says it in its language (#1671)."""
    if bt.get("debuggable"):
        return Said("scan.measure.debuggable", "no — debuggable: the runtime runs slower and differently")
    if bt.get("added_by") and bt["name"].startswith(NON_MINIFIED_PREFIX):
        twin = BENCHMARK_PREFIX + bt["name"][len(NON_MINIFIED_PREFIX):]
        return Said("scan.measure.non_minified", "no — built without R8 to generate profiles, so its code is not what "
                    f"users run: measure on {twin}", twin=twin)
    if bt.get("added_by"):
        return Said("scan.measure.profileable_by", f"yes — release-like, and profileable by {bt['added_by']}",
                    by=bt["added_by"])
    if bt.get("name") == "benchmark" or bt.get("profileable"):
        return Said("scan.measure.profileable", "yes — release-like and profileable")
    if bt.get("profileable_manifest"):
        return Said("scan.measure.own_manifest", "yes — release-like, and profileable by its own manifest, "
                    f"{bt['profileable_manifest']}", path=bt["profileable_manifest"])
    if bt.get("profileable_main") and bt.get("debuggable") is False:
        # The tag in `src/main`, merged into every variant (#1034).
        return Said("scan.measure.profileable_by", f"yes — release-like, and profileable by {bt['profileable_main']}",
                    by=bt["profileable_main"])
    if bt.get("debuggable") is False or bt.get("name") == "release":
        # AGP builds any build type that is not debuggable as it builds
        # release: said "unknown", a `nightly` made to be measured on was
        # neither named nor preferred (#1285).
        made = bt.get("made_from")
        if made:
            return Said("scan.measure.made_to_measure", "release — profileable only if the manifest says so; it turns "
                        f"off the debuggable of {made}, which it starts from with initWith, so it was made to be "
                        "measured on", made=made)
        return Said("scan.measure.release", "release — profileable only if the manifest says so")
    return Said("scan.measure.unknown", "unknown")


def made_to_measure(bt: dict, build_types: list[dict]) -> str | None:
    """The debuggable build type `bt` starts from with `initWith`, where its
    own block turns debuggable off: all of that one but the flag that skews
    a measurement, which no build type is made for but to be measured on
    (#1285). None for any other."""
    if bt.get("debuggable") is not False or not bt.get("init_with") or bt.get("added_by"):
        return None
    base = next((b for b in build_types if b["name"] == bt["init_with"]), None)
    return bt["init_with"] if base and inherited(base, build_types, "debuggable") is True else None


def _rank(variant: dict) -> tuple:
    """Benchmark over the plugin's benchmark build types over any other
    profileable one that is not debuggable over one made to be measured on
    (`made_to_measure`) over release over the rest, debuggable last; then the flavour a benchmark module runs against
    (`_benchmark_targets`), then the flavours `isDefault` marks, then by
    name.

    A build type made profileable by its own flag or its own source set's
    manifest is made to be measured on: release is profileable only where
    the manifest says so, and it ranked over such a build type (#1006). The
    main manifest's tag makes every variant profileable and none of them
    made to measure on: among those, release first, as without the tag
    (#1034).

    A build type that starts from debug and turns debuggable off comes
    before release (#1285). The project made it to be measured on; it signs
    with the debug key, as debug does, where release often signs with keys
    only its maintainers have; and with debug's applicationIdSuffix it
    installs beside the store's app rather than over it. A build type that
    is not debuggable for any other reason is no such sign, and comes after
    release as before.

    A variant no task of the benchmark module runs against, where its
    script turns the others off (`benchmark_off`), comes after all of
    these: the draft's gradle task would install another (#1074).
    """
    bt = variant["build_type"]
    if bt == "benchmark":
        order = 0
    elif variant.get("added_by") and bt.startswith(BENCHMARK_PREFIX):
        order = 1
    elif variant.get("profileable") and not variant.get("profileable_main") \
            and variant.get("debuggable") is not True and not for_profiles(variant):
        order = 2
    elif variant.get("made_to_measure"):
        order = 3
    elif bt == "release":
        order = 4
    else:
        order = 5
    if variant.get("benchmark_off"):
        order += 6
    return (order, variant.get("debuggable") is True, not variant.get("benchmarked"),
            -len(variant.get("default_flavors") or []), variant["name"])


def preferred(variants: list[dict]) -> dict | None:
    """The variant to start from, as `_rank` orders them: a `benchmark` build
    type, then the one androidx.baselineprofile adds, then another
    profileable one, then one made to be measured on, then release; of the
    flavours, the default one."""
    ranked = sorted(variants, key=_rank)
    return ranked[0] if ranked else None


# --- the variants a script turns off ------------------------------------------

# `androidComponents { beforeVariants(selector()…) { v -> v.enable = … } }`, and
# the older `android { variantFilter { v -> if (…) setIgnore(true) } }`: a
# module's script says which of its variants gradle does not build, and a task
# of one of those is one `./gradlew` does not have (#1074).
#
# The condition is read for each variant as the lambda would see it: its
# build type, flavours and name are strings this has, so `variant.buildType
# in ["release", "nonMinifiedRelease"]` is decided rather than guessed. A
# condition on anything else — a property, a file, the project — is not
# read, and the variants it decides are said to be unsure.
_FILTER_CALL = re.compile(r"\b(beforeVariants|variantFilter)\s*(?=[({])")
_SELECTOR_STEP = re.compile(r"\s*\.\s*(all|withBuildType|withFlavor|withName)\s*\(")
_IF = re.compile(r"if\s*\(")
_ELSE = re.compile(r"\s*else\b")
_LET = re.compile(r"(?:def|val|var|final)\s+(\w+)\s*(?::\s*[\w<>?,. ]+?)?\s*=(?!=)")
# A line that goes on into the next: it ends in an operator, or the next
# begins with one.
_GOES_ON = re.compile(r"(?:&&|\|\||[=,(+\-*/]|\bin|\bto)\s*$")
_GOES_ON_NEXT = re.compile(r"\s*(?:&&|\|\||\?:|\?\.|\.(?!\.))")
# What a statement switches, once its receiver is cut off: whether the
# variant is built at all, and its instrumented or local tests. `ignore`
# says the opposite of `enable`.
_SWITCHES = (
    (re.compile(r"(?:enabled?|isEnabled)\s*=(?!=)(.+)", re.S), "enable", False),
    (re.compile(r"setEnabled?\s*\((.+)\)\s*", re.S), "enable", False),
    (re.compile(r"(?:ignore|isIgnore)\s*=(?!=)(.+)", re.S), "enable", True),
    (re.compile(r"setIgnore\s*\((.+)\)\s*", re.S), "enable", True),
    (re.compile(r"(?:enableAndroidTest|androidTest\s*\.\s*enable|deviceTests\s*(?:\[[^\]]*\]|\.\s*get\s*\([^)]*\))"
                r"\s*[?!]*\s*\.\s*enable)\s*=(?!=)(.+)", re.S), "android_test", False),
    (re.compile(r"(?:enableUnitTest|unitTest\s*\.\s*enable|hostTests\s*(?:\[[^\]]*\]|\.\s*get\s*\([^)]*\))"
                r"\s*[?!]*\s*\.\s*enable)\s*=(?!=)(.+)", re.S), "unit_test", False),
)
_TOUCHES = re.compile(r"\b(?:enabled?|isEnabled|setEnabled?|enableAndroidTest|enableUnitTest|ignore|isIgnore|setIgnore)\b"
                      r"|\.\s*enable\b")
_TOKEN = re.compile(r"""\s*(?:("(?:[^"\\$]|\\.)*"|'(?:[^'\\]|\\.)*')|(==|!=|&&|\|\||->|\*\.|\?\.|!!|[!.,()\[\]{}])"""
                    r"""|([A-Za-z_]\w*))""")
_LISTS = frozenset({"listOf", "setOf", "arrayOf", "mutableListOf", "mutableSetOf", "hashSetOf", "listOfNotNull"})
_CLOSURES = frozenset({"map", "collect", "any", "every", "all", "none", "filter", "findAll", "find"})


class _Unread(Exception):
    """A piece of a variant filter not read here."""


class _Variant:
    """The variant a filter's lambda is handed: what it has of it is its
    build type, flavours, flavour name and name, and the switches so far."""

    def __init__(self, v: dict[str, Any], state: dict[str, bool | None]):
        self.v, self.state = v, state

    def get(self, name: str) -> Any:
        v = self.v
        known = {"buildType": v["build_type"], "flavors": list(v.get("flavor_names") or []),
                 "productFlavors": list(v.get("flavor_names") or []),
                 "flavorName": v.get("flavor") or "", "name": v["name"],
                 "enable": self.state.get("enable"), "enabled": self.state.get("enable"),
                 "enableAndroidTest": self.state.get("android_test"),
                 "enableUnitTest": self.state.get("unit_test")}
        if known.get(name) is None:
            raise _Unread(name)
        return known[name]


def _closer(text: str, start: int) -> int | None:
    """Where the bracket opened at `start` closes, strings skipped."""
    depth, i = 0, start
    while i < len(text):
        ch = text[i]
        if ch in "\"'":
            s = _STRING.match(text, i)
            if s:
                i = s.end()
                continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def variant_filters(text: str) -> list[dict[str, Any]]:
    """Each `beforeVariants` and `variantFilter` of a script, comments out:
    its kind, its selector as written and as steps (`select`, None where
    not read), its lambda's parameter and its statements."""
    out = []
    for m in _FILTER_CALL.finditer(text):
        i, selector = m.end(), ""
        if text[i] == "(":
            j = _closer(text, i)
            if j is None:
                continue
            selector, i = text[i + 1:j].strip(), j + 1
            while i < len(text) and text[i].isspace():
                i += 1
        body = _balanced(text, i + 1) if i < len(text) and text[i] == "{" else None
        if body is None:
            # `beforeVariants(selector().all(), callback)`: a lambda passed
            # some other way, read as nothing but there.
            out.append({"kind": m.group(1), "selector": selector, "select": None, "param": None,
                        "stmts": [("do", "enable = ?")], "at": m.start()})
            continue
        param = re.match(r"\s*(\w+)\s*->", body)
        out.append({"kind": m.group(1), "selector": selector,
                    "select": _selector(selector) if selector else [],
                    "param": param.group(1) if param else None,
                    "stmts": _statements(body[param.end():] if param else body), "at": m.start()})
    return out


def _selector(text: str) -> list[tuple[str, str]] | None:
    """The steps of `selector().withBuildType("release").withFlavor("store" to
    "play")`, as (what, value): `withName` with a string is the variant's
    name, with a pattern its `pattern`. None for anything else."""
    m = re.match(r"\s*selector\s*\(\s*\)", text)
    if not m:
        return None
    steps: list[tuple[str, str]] = []
    i = m.end()
    while text[i:].strip():
        s = _SELECTOR_STEP.match(text, i)
        j = _closer(text, s.end() - 1) if s else None
        if not s or j is None:
            return None
        arg, i = text[s.end():j].strip(), j + 1
        strings = [a or b for a, b in re.findall(r'"([^"$\\]*)"|\'([^\'\\]*)\'', arg)]
        what = s.group(1)
        if what == "all" and not arg:
            continue
        if what == "withBuildType" and re.fullmatch(r"([\"']).*\1", arg) and len(strings) == 1:
            steps.append(("build_type", strings[0]))
        elif what == "withFlavor" and len(strings) == 2:
            # `"store" to "play"`, `new kotlin.Pair("store", "play")`: the
            # flavour, its dimension aside, as flavour names are one set.
            steps.append(("flavor", strings[1]))
        elif what == "withName" and re.fullmatch(r"([\"']).*\1", arg) and len(strings) == 1:
            steps.append(("name", strings[0]))
        elif what == "withName" and len(strings) == 1 and re.match(r"(?:[\w.]*Pattern\s*\.\s*compile|~)", arg):
            steps.append(("pattern", strings[0]))
        else:
            return None
    return steps


def _selects(steps: list[tuple[str, str]], v: dict[str, Any]) -> bool:
    for what, value in steps:
        if what == "build_type" and v["build_type"] != value:
            return False
        if what == "flavor" and value not in (v.get("flavor_names") or []):
            return False
        if what == "name" and v["name"] != value:
            return False
        if what == "pattern":
            try:
                if not re.fullmatch(value, v["name"]):
                    return False
            except re.error:
                raise _Unread(value) from None
    return True


def _statements(text: str) -> list[tuple]:
    """A lambda's body as statements: ("if", condition, then, else), ("let",
    name, expression) for a local, ("do", text) for anything else."""
    out = []
    i = 0
    while True:
        stmt, i = _statement(text, i)
        if stmt is None:
            return out
        out.append(stmt)


def _statement(text: str, i: int) -> tuple[tuple | None, int]:
    n = len(text)
    while i < n and (text[i].isspace() or text[i] == ";"):
        i += 1
    if i >= n:
        return None, n
    m = _IF.match(text, i)
    if m:
        j = _closer(text, m.end() - 1)
        if j is None:
            return ("do", text[i:]), n
        cond = text[m.end():j]
        then, k = _branch(text, j + 1)
        orelse: list[tuple] = []
        e = _ELSE.match(text, k)
        if e:
            orelse, k = _branch(text, e.end())
        return ("if", cond, then, orelse), k
    # A stray closing bracket is a statement of its own, so that this
    # always moves on.
    end = max(_statement_end(text, i), i + 1)
    stmt = text[i:end].strip()
    let = _LET.match(stmt)
    if let:
        return ("let", let.group(1), stmt[let.end():]), end
    return ("do", stmt), end


def _branch(text: str, i: int) -> tuple[list[tuple], int]:
    while i < len(text) and text[i].isspace():
        i += 1
    if i < len(text) and text[i] == "{":
        j = _closer(text, i)
        if j is None:
            return [("do", text[i:])], len(text)
        return _statements(text[i + 1:j]), j + 1
    stmt, k = _statement(text, i)
    return ([stmt] if stmt else []), k


def _statement_end(text: str, i: int) -> int:
    """Where a simple statement that starts at `i` ends: a `;` or the end of
    a line outside brackets, unless the line goes on into the next."""
    depth, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'":
            s = _STRING.match(text, i)
            if s:
                i = s.end()
                continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth < 0:
                return i
        elif depth == 0 and ch == ";":
            return i
        elif depth == 0 and ch == "\n":
            line = text[text.rfind("\n", 0, i) + 1:i]
            if not _GOES_ON.search(line) and not _GOES_ON_NEXT.match(text, i + 1):
                return i
        i += 1
    return n


def _tokens(expr: str) -> list[str]:
    out, i, expr = [], 0, expr.strip()
    while i < len(expr):
        m = _TOKEN.match(expr, i)
        if not m:
            raise _Unread(expr)
        out.append(m.group(1) or m.group(2) or m.group(3))
        i = m.end()
    return out


class _Parse:
    """An expression of a filter as a tree: `||` and `&&` over `==`, `!=`,
    `in` and `!in`, over Kotlin's `to`, `!`, then calls, properties and
    closures on strings, lists and the variant."""

    def __init__(self, expr: str):
        self.t, self.i = _tokens(expr), 0

    def peek(self, k: int = 0) -> str | None:
        return self.t[self.i + k] if self.i + k < len(self.t) else None

    def take(self, want: str | None = None) -> str:
        tok = self.peek()
        if tok is None or (want is not None and tok != want):
            raise _Unread(want or "the end")
        self.i += 1
        return tok

    def whole(self) -> tuple:
        node = self.either()
        if self.peek() is not None:
            raise _Unread(self.peek())
        return node

    def either(self) -> tuple:
        node = self.both()
        while self.peek() == "||":
            self.take()
            node = ("or", node, self.both())
        return node

    def both(self) -> tuple:
        node = self.equal()
        while self.peek() == "&&":
            self.take()
            node = ("and", node, self.equal())
        return node

    def equal(self) -> tuple:
        node = self.member()
        if self.peek() in ("==", "!="):
            op = "eq" if self.take() == "==" else "ne"
            node = (op, node, self.member())
        return node

    def member(self) -> tuple:
        node = self.infix()
        if self.peek() == "in":
            self.take()
            node = ("in", node, self.infix())
        elif self.peek() == "!" and self.peek(1) == "in":
            self.take("!")
            self.take("in")
            node = ("not", ("in", node, self.infix()))
        return node

    def infix(self) -> tuple:
        node = self.prefix()
        while self.peek() == "to":
            self.take()
            # A pair is the flavour it names: flavour names are one set
            # across dimensions.
            node = self.prefix()
        return node

    def prefix(self) -> tuple:
        if self.peek() == "!":
            self.take()
            return ("not", self.prefix())
        return self.postfix(self.primary())

    def primary(self) -> tuple:
        tok = self.take()
        if tok[0] in "\"'":
            return ("lit", tok[1:-1])
        if tok in ("true", "false"):
            return ("lit", tok == "true")
        if tok == "null":
            return ("lit", None)
        if tok == "(":
            node = self.either()
            self.take(")")
            return node
        if tok == "[":
            return ("list", self.args("]"))
        if tok == "new":
            return self.primary()
        if tok == "kotlin" and self.peek() == ".":
            self.take()
            tok = self.take()
        if tok == "Pair" and self.peek() == "(":
            self.take()
            items = self.args(")")
            if len(items) != 2:
                raise _Unread("Pair")
            return items[1]
        if tok in _LISTS and self.peek() == "(":
            self.take()
            return ("list", self.args(")"))
        if re.fullmatch(r"[A-Za-z_]\w*", tok):
            return ("var", tok)
        raise _Unread(tok)

    def args(self, close: str) -> list[tuple]:
        items: list[tuple] = []
        while self.peek() != close:
            items.append(self.either())
            if self.peek() == ",":
                self.take()
        self.take(close)
        return items

    def postfix(self, node: tuple) -> tuple:
        while self.peek() in (".", "?.", "*.", "!!"):
            if self.take() == "!!":
                continue
            name = self.take()
            if self.peek() == "(":
                self.take()
                node = ("call", node, name, self.args(")"))
            elif self.peek() == "{" and name in _CLOSURES:
                self.take()
                param = "it"
                if self.peek(1) == "->":
                    param = self.take()
                    self.take("->")
                body = self.either()
                self.take("}")
                node = ("closure", node, name, param, body)
            else:
                node = ("get", node, name)
        return node


def _truth(value: Any) -> bool:
    if not isinstance(value, bool):
        raise _Unread(str(value))
    return value


def _eval(node: tuple, env: dict[str, Any]) -> Any:
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "list":
        return [_eval(n, env) for n in node[1]]
    if kind == "var":
        if node[1] in env:
            if env[node[1]] is _Unread:
                raise _Unread(node[1])
            return env[node[1]]
        # Kotlin's `variantFilter { if (buildType.name == …) ignore = true }`
        # reads the variant as `this`.
        if isinstance(env.get("this"), _Variant):
            return env["this"].get(node[1])
        raise _Unread(node[1])
    if kind in ("or", "and"):
        # Either side that decides alone does, though the other is not
        # read: `buildType == "debug" || project.hasProperty("x")` is true
        # of debug.
        stop = kind == "or"
        try:
            first: bool | None = _truth(_eval(node[1], env))
        except _Unread:
            first = None
        if first is stop:
            return stop
        second = _truth(_eval(node[2], env))
        if second is stop:
            return stop
        if first is None:
            raise _Unread(kind)
        return not stop
    if kind == "not":
        return not _truth(_eval(node[1], env))
    if kind in ("eq", "ne"):
        a, b = _eval(node[1], env), _eval(node[2], env)
        if isinstance(a, _Variant) or isinstance(b, _Variant):
            raise _Unread(kind)
        return (a == b) == (kind == "eq")
    if kind == "in":
        a, b = _eval(node[1], env), _eval(node[2], env)
        if not isinstance(a, str) or not isinstance(b, (str, list)):
            raise _Unread("in")
        return a in b
    on = _eval(node[1], env)
    if kind == "get":
        return _attribute(on, node[2])
    if kind == "call":
        return _method(on, node[2], [_eval(a, env) for a in node[3]])
    if kind == "closure":
        _, _, name, param, body = node
        if not isinstance(on, list):
            raise _Unread(name)
        got = [_eval(body, {**env, param: item}) for item in on]
        if name in ("map", "collect"):
            return got
        if name == "any":
            return any(_truth(g) for g in got)
        if name in ("every", "all"):
            return all(_truth(g) for g in got)
        if name == "none":
            return not any(_truth(g) for g in got)
        kept = [item for item, g in zip(on, got, strict=True) if _truth(g)]
        return kept if name in ("filter", "findAll") else (kept[0] if kept else None)
    raise _Unread(kind)


def _attribute(on: Any, name: str) -> Any:
    if isinstance(on, _Variant):
        return on.get(name)
    # `buildType.name` of the old API, where the build type is an object;
    # `flavors.name` and `flavors*.name`, a list of the names; a pair's
    # `second`, which is its flavour.
    if name in ("name", "second") and isinstance(on, (str, list)):
        return on
    raise _Unread(name)


def _method(on: Any, name: str, args: list[Any]) -> Any:
    getter = re.fullmatch(r"get([A-Z]\w*)", name)
    if getter and not args:
        return _attribute(on, getter.group(1)[:1].lower() + getter.group(1)[1:])
    if isinstance(on, list) and name == "contains" and len(args) == 1:
        return args[0] in on
    if isinstance(on, list) and name in ("isEmpty", "isNotEmpty") and not args:
        return (not on) == (name == "isEmpty")
    if not isinstance(on, str):
        raise _Unread(name)
    if name in ("equals", "contains", "startsWith", "endsWith") and len(args) == 1 \
            and isinstance(args[0], str):
        return {"equals": on == args[0], "contains": args[0] in on,
                "startsWith": on.startswith(args[0]), "endsWith": on.endswith(args[0])}[name]
    if name == "equalsIgnoreCase" and len(args) == 1 and isinstance(args[0], str):
        return on.lower() == args[0].lower()
    if name in ("toLowerCase", "lowercase") and not args:
        return on.lower()
    if name in ("toUpperCase", "uppercase") and not args:
        return on.upper()
    if name in ("isEmpty", "isNotEmpty") and not args:
        return (not on) == (name == "isEmpty")
    raise _Unread(name)


def _evaluate(expr: str, env: dict[str, Any]) -> Any:
    return _eval(_Parse(expr).whole(), env)


def _touched(stmts: list[tuple]) -> set[str]:
    """The switches some statement among these sets."""
    out: set[str] = set()
    for st in stmts:
        if st[0] == "if":
            out |= _touched(st[2]) | _touched(st[3])
        elif st[0] == "do" and _TOUCHES.search(st[1]):
            out.add(_which(st[1]))
    return out


def _strings_in(stmts: list[tuple]) -> set[str]:
    """The quoted names in a filter's statements: the build types and
    flavours it speaks of."""
    out: set[str] = set()
    for st in stmts:
        out |= set(re.findall(r"[\"']([\w-]+)[\"']", st[1] if st[0] == "if" else st[-1]))
        if st[0] == "if":
            out |= _strings_in(st[2]) | _strings_in(st[3])
    return out


def _which(text: str) -> str:
    if re.search(r"AndroidTest|androidTest|deviceTests", text):
        return "android_test"
    if re.search(r"UnitTest|unitTest|hostTests", text):
        return "unit_test"
    return "enable"


def _run(stmts: list[tuple], env: dict[str, Any], state: dict[str, bool | None],
         unread: list[str], receiver: re.Pattern) -> None:
    for st in stmts:
        if st[0] == "let":
            try:
                env[st[1]] = _evaluate(st[2], env)
            except _Unread:
                env[st[1]] = _Unread
        elif st[0] == "if":
            try:
                taken = _truth(_evaluate(st[1], env))
            except _Unread:
                touched = _touched(st[2]) | _touched(st[3])
                if touched:
                    unread.append(f"if ({' '.join(st[1].split())})")
                    for key in touched:
                        state[key] = None
                continue
            _run(st[2] if taken else st[3], env, state, unread, receiver)
        else:
            _switch(st[1], env, state, unread, receiver)


def _switch(text: str, env: dict[str, Any], state: dict[str, bool | None],
            unread: list[str], receiver: re.Pattern) -> None:
    bare = receiver.sub("", text, count=1)
    for pattern, key, negated in _SWITCHES:
        m = pattern.fullmatch(bare)
        if not m:
            continue
        try:
            value: bool | None = _truth(_evaluate(m.group(1), env))
        except _Unread:
            value = None
            unread.append(" ".join(text.split()))
        state[key] = value if value is None or not negated else not value
        return
    if _TOUCHES.search(text):
        unread.append(" ".join(text.split()))
        state[_which(text)] = None


def switches(filters: list[dict[str, Any]], v: dict[str, Any]) -> tuple[dict[str, bool | None], list[str]]:
    """What the filters of a script leave of one variant: whether it is
    built (`enable`), and its instrumented (`android_test`) and local
    (`unit_test`) tests, each True, False or None where a condition not
    read decides; and those conditions, quoted."""
    state: dict[str, bool | None] = {"enable": True, "android_test": True, "unit_test": True}
    unread: list[str] = []
    for f in filters:
        if not f.get("guard"):
            _apply_filter(f, v, state, unread)
            continue
        # In an `if` not read (#1147): the filter may run or not, so what it
        # changes is decided by that `if`, quoted as written.
        ran, why = dict(state), []
        _apply_filter(f, v, ran, why)
        changed = [k for k in state if ran[k] != state[k]]
        for key in changed:
            state[key] = None
        if changed:
            unread += [*why, f["guard"]]
    return state, list(dict.fromkeys(unread))


def _apply_filter(f: dict[str, Any], v: dict[str, Any], state: dict[str, bool | None], unread: list[str]) -> None:
    """What one filter does to one variant, in `state`, the conditions it
    does not read added to `unread`."""
    try:
        chosen = f["select"] is not None and _selects(f["select"], v)
    except _Unread:
        chosen = None
    if f["select"] is None or chosen is None:
        touched = _touched(f["stmts"])
        if touched:
            unread.append(f"{f['kind']}({f['selector']})")
            for key in touched:
                state[key] = None
        return
    if not chosen:
        return
    names = [n for n in (f["param"], "it", "this") if n]
    seen = _Variant(v, state)
    env: dict[str, Any] = dict.fromkeys(names, seen)
    receiver = re.compile(rf"^\s*(?:\(\s*(?:{'|'.join(names)})\s+as\s+[\w.<>?]+\s*\)|(?:{'|'.join(names)}))"
                          rf"\s*[?!]*\.\s*")
    _run(f["stmts"], env, state, unread, receiver)


def turned_off(text: str, variants: list[dict[str, Any]],
               keys: tuple[str, ...] = ("enable",), filters: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Which of `variants` a script's filters turn off: `off`, the names
    whose `keys` some filter sets to false; `unsure`, those a condition not
    read decides; `by`, the kinds of filter the script has; `unread`, those
    conditions quoted. Empty lists where the script has no filter. Of
    `filters` alone where they are given, filters of that script."""
    out: dict[str, Any] = {"off": [], "unsure": [], "by": [], "unread": []}
    filters = [f for f in (variant_filters(text) if filters is None else filters)
               if _touched(f["stmts"]) & set(keys)]
    if not filters:
        return out
    out["by"] = list(dict.fromkeys(f["kind"] for f in filters))
    for v in variants:
        state, unread = switches(filters, v)
        values = [state[k] for k in keys]
        if False in values:
            out["off"].append(v["name"])
        elif None in values:
            out["unsure"].append(v["name"])
            out["unread"] += [u for u in unread if u not in out["unread"]]
    return out


# --- a filter a Gradle property decides ---------------------------------------

# A project whose benchmark variants double its build builds them only when
# asked: the filter that turns them off sits in an `if` on a Gradle property,
# `if (!isBenchmarkEnabled()) { beforeVariants { it.enable = false } }` in a
# convention plugin, and `isBenchmarkEnabled()` reads
# `providers.gradleProperty("benchmark")`. Without `-Pbenchmark=true` the
# module has no task at all, and the draft named one (#1104). The `if` is read
# when it reads one property and nothing else: the filter runs in a build that
# does not pass it, or only in one that does.
_IF_AT = re.compile(r"(?<![\w.$])if\s*\(")
_GRADLE_PROPERTY = re.compile(
    r"""\b(gradleProperty|hasProperty|findProperty|property)\s*\(\s*["']([\w.-]+)["']\s*\)"""
    r"""|\bproperties\s*(?:\[\s*|\.\s*get\s*\(\s*)["']([\w.-]+)["']\s*[\])]""")
# What Android Studio passes on a sync, and a build from the command line
# never has: a side of `||` that reads only these stands for nothing there.
_IDE_PROPERTY = "android.injected."
# What reads a property's value out, and a default where it is not passed:
# none of them changes which value turns the condition on.
_READ_OUT = re.compile(r"\.(?:orNull|getOrNull\(\)|get\(\)|toString\(\))|as\??String\??"
                       r"""|\.(?:getOrElse|orElse)\((?:false|"false"|'false'|""|'')\)|\?:(?:false|"false"|'false')""")
_TO_BOOLEAN = re.compile(r"\.map(?:\((?:String::toBoolean(?:Strict)?|\{it\.toBoolean(?:Strict)?\(\)\})\)"
                         r"|\{it\.toBoolean(?:Strict)?\(\)\})|\.toBoolean(?:Strict)?\(\)")


def _cut(text: str, op: str) -> list[str]:
    """`text` cut at each `op` outside brackets and strings."""
    out, depth, start, k = [], 0, 0, 0
    while k < len(text):
        ch = text[k]
        if ch in "\"'":
            s = _STRING.match(text, k)
            if s:
                k = s.end()
                continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif depth == 0 and text.startswith(op, k):
            out.append(text[start:k])
            k = start = k + len(op)
            continue
        k += 1
    out.append(text[start:])
    return [s.strip() for s in out]


def _span(text: str, i: int) -> tuple[int, int]:
    """Where the branch of an `if` that starts at `i` is: its block, else
    its one statement."""
    while i < len(text) and text[i].isspace():
        i += 1
    if i < len(text) and text[i] == "{":
        j = _closer(text, i)
        return i, len(text) if j is None else j + 1
    return i, _statement_end(text, i)


def _guards(text: str, at: int) -> list[tuple[str, bool]]:
    """The condition of each `if` the statement at `at` is inside, the
    outermost first, and whether it is in that `if`'s `else`."""
    out = []
    for m in _IF_AT.finditer(text, 0, at):
        j = _closer(text, m.end() - 1)
        if j is None or j >= at:
            continue
        then = _span(text, j + 1)
        if then[0] <= at < then[1]:
            out.append((text[m.end():j], False))
            continue
        other = _ELSE.match(text, then[1])
        if other:
            branch = _span(text, other.end())
            if branch[0] <= at < branch[1]:
                out.append((text[m.end():j], True))
    return out


def _returned(name: str, texts: list[str]) -> str | None:
    """What a function with no parameters returns, as written: the
    expression of `fun Project.isX(): Boolean = …`, or of the one `return`
    its block has. None where `texts` declare no such function, or two."""
    head = re.compile(rf"\bfun\s+(?:<[^>]*>\s*)?(?:[\w.]+\.)?{re.escape(name)}\s*\(\s*\)"
                      rf"|\b(?:def|boolean|Boolean)\s+{re.escape(name)}\s*\(\s*\)")
    found: set[str | None] = set()
    for text in texts:
        for m in head.finditer(text):
            body = re.match(r"\s*(?::\s*[^{=\n]+)?\s*([{=])", text[m.end():])
            if not body:
                continue
            i = m.end() + body.end()
            if body.group(1) == "=":
                found.add(" ".join(text[i:_statement_end(text, i)].split()))
                continue
            stmts = _statements(_balanced(text, i) or "")
            ret = re.fullmatch(r"(?:return\b)?\s*(.+)", stmts[0][1], re.S) \
                if len(stmts) == 1 and stmts[0][0] == "do" else None
            found.add(" ".join(ret.group(1).split()) if ret else None)
    return next(iter(found)) if len(found) == 1 else None


def _read_property(expr: str) -> tuple[str, str | None, bool] | None:
    """A condition that reads one Gradle property and nothing else:
    `project.hasProperty("x")`, `providers.gradleProperty("x").isPresent`,
    `….map(String::toBoolean).getOrElse(false)`, `findProperty("x") ==
    "true"`, `….toString().toBoolean()`, `!= null`. The property, the value
    it is compared or converted with (None: any), and whether the condition
    holds when it is passed so."""
    reads = list(_GRADLE_PROPERTY.finditer(expr))
    if len(reads) != 1 or not re.fullmatch(r"(?:\w+\s*\.\s*)*", expr[:reads[0].start()]):
        return None
    m = reads[0]
    how, name = m.group(1) or "properties", m.group(2) or m.group(3)
    rest = _READ_OUT.sub("", re.sub(r"\s+", "", expr[m.end():]).replace("?.", ".").replace("!!", ""))
    value = None
    boolean = _TO_BOOLEAN.match(rest)
    if boolean:
        rest, value = rest[boolean.end():], "true"
    if value is None and how == "gradleProperty" and not rest.startswith((".isPresent", "==", "!=")):
        return None  # a Provider is no condition by itself
    if rest in ("", "==true", "!=false"):
        return name, value, True
    if rest in ("==false", "!=true"):
        return name, value, False
    if value is None and rest in (".isPresent", ".isPresent()", "!=null", "==null"):
        return name, None, rest != "==null"
    same = re.fullmatch(r"""(==|!=|\.equals\()(["'])([^"']*)\2\)?""", rest)
    if value is None and same:
        return name, same.group(3), same.group(1) != "!="
    return None


def _property_condition(cond: str, texts: list[str], depth: int = 0) -> tuple[str, str | None, bool] | None:
    """The Gradle property a condition is decided by, through a function of
    the build code it calls too (`isBenchmarkEnabled()`): the property, the
    value it is passed with, None where any will do, and whether the
    condition holds when it is passed (True) or when it is not. None for a
    condition decided by anything else as well."""
    e, negated = " ".join(cond.split()), False
    while e:
        if e.startswith("(") and _closer(e, 0) == len(e) - 1:
            e = e[1:-1].strip()
        elif e.startswith("!") and not e.startswith("!="):
            negated, e = not negated, e[1:].strip()
        else:
            break
    sides = [s for s in _cut(e, "||") if not (_GRADLE_PROPERTY.search(s) and all(
        (r.group(2) or r.group(3)).startswith(_IDE_PROPERTY) for r in _GRADLE_PROPERTY.finditer(s)))]
    if depth > 4 or len(sides) != 1:
        return None
    call = re.fullmatch(r"(?:[\w.]+\s*\.\s*)?(\w+)\s*\(\s*\)", sides[0])
    if sides[0] != e:
        found = _property_condition(sides[0], texts, depth + 1)
    elif len(_cut(e, "&&")) > 1:
        return None
    elif call and call.group(1) not in ("gradleProperty", "hasProperty", "findProperty", "property"):
        body = _returned(call.group(1), texts)
        found = _property_condition(body, texts, depth + 1) if body else None
    else:
        found = _read_property(e)
    if found is None:
        return None
    return found[0], found[1], found[2] != negated


def _gate(text: str, f: dict[str, Any], texts: list[str]) -> dict[str, Any] | None:
    """The Gradle property that decides whether the variant filter `f` of
    `text` runs: `property`, the `value` to pass it with, and `default`,
    whether the filter runs in a build that does not pass it, with the `if`
    as written. Of the one `if` around the filter, else of the `if` its
    lambda does all its switching in (`_lambda_gate`): the two read alike. None
    where there is neither, or it is decided by anything else; `texts` are
    where a function it calls is looked up."""
    guards = _guards(text, f["at"])
    if not guards:
        inside = _lambda_gate(f, [text, *texts])
        return inside[0] if inside else None
    if len(guards) != 1:
        return None
    return _property_gate(*guards[0], [text, *texts])


def _property_gate(cond: str, other: bool, texts: list[str]) -> dict[str, Any] | None:
    """What an `if` on one Gradle property makes of a filter in its branch,
    in its `else` where `other`, as `_gate` gives it; None for an `if` on
    anything else."""
    found = _property_condition(cond, texts)
    if found is None:
        return None
    name, value, holds = found
    return {"property": name, "value": value or "true", "default": holds == other,
            "if": f"if ({' '.join(cond.split())})"}


def _lambda_gate(f: dict[str, Any], texts: list[str]) -> tuple[dict[str, Any], list[tuple]] | None:
    """A filter whose lambda switches in one branch of one `if` on a Gradle
    property and nowhere else, `beforeVariants { if
    (project.hasProperty("ci")) it.enable = false }`: the gate that `if`
    makes, the same as around the filter, and the lambda's statements as
    they run where it lets that branch run. None for any other filter."""
    touching = [k for k, st in enumerate(f["stmts"]) if _touched([st])]
    if len(touching) != 1 or f["stmts"][touching[0]][0] != "if":
        return None
    k = touching[0]
    _, cond, then, orelse = f["stmts"][k]
    if bool(_touched(then)) == bool(_touched(orelse)):
        return None
    other = not _touched(then)
    gate = _property_gate(cond, other, texts)
    if gate is None:
        return None
    return gate, [*f["stmts"][:k], *(orelse if other else then), *f["stmts"][k + 1:]]


def _guarded(text: str, filters: list[dict[str, Any]], texts: list[str]) -> list[dict[str, Any]]:
    """`filters` of `text` as they run where their gate lets them. One
    inside an `if` not read (`_gate` decides none) carries that `if` as
    written, `guard`: a filter that may not run. One whose `if` on a Gradle
    property is in its lambda (`_lambda_gate`) is the branch that `if` runs."""
    out = []
    for f in filters:
        guards = _guards(text, f["at"])
        if guards and _gate(text, f, texts) is None:
            f = {**f, "guard": " { ".join(f"if ({' '.join(c.split())})" + (" … else" if other else "")
                                          for c, other in guards)}
        inside = None if guards else _lambda_gate(f, [text, *texts])
        if inside:
            f = {**f, "stmts": inside[1]}
        out.append(f)
    return out


def _gated_off(found: list[tuple[str, dict[str, Any]]], texts: list[str],
               passed: list[tuple[str, str]] | tuple[()] = ()
               ) -> tuple[dict[str, Any] | None, list[int], set[int]]:
    """Of filters (each with the text it is in), those an `if` on a Gradle
    property decides (`_gate`): the first that runs in a build without the
    property, which the draft then passes; the filters that property keeps
    from running, by index, `cut`, whose variants exist with it; and those
    that do not run in the drafted build, by index, `left`. The drafted
    build passes that property and those in `passed`, each (property,
    value), which the draft passes already: a filter there runs where its
    property is passed exactly when it runs only with it."""
    gates = [_gate(text, f, texts) for text, f in found]
    first = next((g for g in gates if g and g["default"]), None)
    own = (first["property"], first["value"]) if first else None
    every = {*passed, *([own] if own else [])}
    cut = [k for k, g in enumerate(gates) if g and (g["property"], g["value"]) == own and g["default"]]
    left = {k for k, g in enumerate(gates) if g and ((g["property"], g["value"]) in every) == g["default"]}
    return first, cut, left


# --- the benchmark ------------------------------------------------------------

_TEST = re.compile(r"@Test\b[^\n]*\n\s*(?:public\s+)?(?:fun|void)\s+(\w+)")
# A test method with where its parameters open: `@Test fun cold() = …`, with
# other annotations between, Java's `@Test public void cold() { … }`.
_TEST_FUN = re.compile(
    r"@Test\b(?:\s*\([^)]*\))?(?:\s*@[\w.]+(?:\s*\([^)]*\))?)*\s*"
    r"(?:(?:public|override|open|suspend|final)\s+)*(?:fun|void)\s+(\w+)\s*\(")
# How a test starts the app and how its code is compiled first, as
# Macrobenchmark's `measureRepeated` takes them: a start also as the named
# argument with the value imported on its own, `startupMode = COLD`.
_START_MODE = re.compile(r"\b(?:StartupMode\s*\.\s*|startupMode\s*=\s*)(COLD|WARM|HOT)\b")
_COMPILATION_MODE = re.compile(r"\bCompilationMode\s*\.\s*(\w+)")
_CLASS = re.compile(r"\bclass\s+(\w+)")
_PACKAGE = re.compile(r"^\s*package\s+([\w.]+)", re.MULTILINE)
_METRIC = re.compile(r"TraceSectionMetric\s*\(\s*(?:\"([^\"]+)\"|([\w.]+))")
_RUNNER_ARG = re.compile(
    r'testInstrumentationRunnerArguments\s*(?:\[\s*|\.put\s*\(\s*)["\']([\w.]+)["\']\s*(?:\]\s*=|,)\s*["\']([^"\']*)["\']')
# `missingDimensionStrategy("default", "alpha")`, Groovy's without the
# parentheses, and a list whose first flavour is the one taken.
_MISSING_DIMENSION = re.compile(
    r'missingDimensionStrategy\s*\(?\s*["\']([\w-]+)["\']\s*,\s*(?:listOf\s*\(\s*|\[\s*)?["\']([\w-]+)["\']')


# What a benchmark class measures, by what its own file constructs: the
# metric called, in the code. An import, or a line commented out, measures
# nothing.
_STARTUP_METRIC = re.compile(r"\bStartupTimingMetric\s*\(")
_SECTION_METRIC = re.compile(r"\bTraceSectionMetric\s*\(")
_FRAME_METRIC = re.compile(r"\bFrameTimingMetric\s*\(")
_STARTUP_MODE = re.compile(r"\bStartupMode\b")
# A section the test's own code writes: androidx.tracing's `trace(…)`, a
# project's `traced(…)` helper, `Trace.beginSection(…)`. The test runs in the
# benchmark's process, so each of these is a slice of that process and never
# of the app's, which is the one a window is read from (#517).
_OWN_SECTION = re.compile(
    r'(?<!fun )(?<![\w$])(?:traced?|beginSection|beginAsyncSection)\s*\(\s*'
    r'(?:\w+\s*=\s*)?(?:"([^"$]+)"|([A-Za-z_][\w.]*))')

# The kinds of benchmark class the draft tells apart (#458), in `kind`.
SECTION = "section"            # names a TraceSectionMetric: where "ready" is
LAUNCH = "launch"              # measures the launch, and names no section
FRAMES = "frames"              # measures frames, and not the launch (#517)
STARTUP_MODE = "startup_mode"  # only sets StartupMode: may measure no launch


def _kind(code: str, metrics: list[str]) -> str | None:
    """Which kind of benchmark a class is, read off its own file.

    A class was "startup" when its source had `StartupTimingMetric` or
    `StartupMode`, and the two say different things. The metric says the
    launch is what is measured. The mode says how each repeat begins: a
    scroll benchmark passes `startupMode = StartupMode.COLD` to
    `measureRepeated` and measures frames. So the draft could not tell the
    project best prepared for a launch scenario from one that measures a
    scroll, and left both with a question mark.

    `frames` comes first: a class that constructs `FrameTimingMetric` and
    not `StartupTimingMetric` measures what its measure block does, a
    scroll as a rule, and a `TraceSectionMetric` beside it is a section
    inside that, not where "ready" is. It was taken for a `section`, and a
    scroll benchmark that starts cold was drafted as the cold start (#517).
    Then `section`: a `TraceSectionMetric` is the developer's own statement
    of where "ready" is, and it wins over the launch window, also when its
    name could not be read here. None for a class that names none of these
    in its own file, as one whose metrics are listed in a shared helper.
    """
    if _FRAME_METRIC.search(code) and not _STARTUP_METRIC.search(code):
        return FRAMES
    if metrics or _SECTION_METRIC.search(code):
        return SECTION
    if _STARTUP_METRIC.search(code):
        return LAUNCH
    if _STARTUP_MODE.search(code):
        return STARTUP_MODE
    return None


# What a class's kind is read from (`_kind`). Of a class and those it
# extends, the one that constructs it is the file the draft's evidence names.
_KIND_SAID = {FRAMES: _FRAME_METRIC, SECTION: _SECTION_METRIC, LAUNCH: _STARTUP_METRIC, STARTUP_MODE: _STARTUP_MODE}


def _member_body(code: str, k: int) -> str:
    """The body of the function whose parameters close at `k`: its braces,
    or, for Kotlin's `fun cold() = rule.measureRepeated(…) { … }`, the
    expression up to the line the next member begins on. The expression may
    begin on the line after the `=`."""
    head = re.match(r"\s*(?::\s*[^{=\n]+)?\s*([{=])", code[k:])
    if not head:
        return ""
    i = k + head.end()
    if head.group(1) == "{":
        return _balanced(code, i) or ""
    i = _SPACE.match(code, i).end()
    depth, j = 0, i
    while j < len(code):
        ch = code[j]
        if ch in "\"'":
            s = _STRING.match(code, j)
            if s:
                j = s.end()
                continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                break  # the class's own brace
            depth -= 1
        elif ch == "\n" and depth == 0:
            # A line that goes on with the expression, `.let { … }`, `?: x`.
            more = re.match(r"\s*([.?:+\-*/|&{=])", code[j:])
            if not more:
                break
        j += 1
    return code[i:j]


def _modes_in(body: str) -> tuple[str | None, str | None]:
    """How one body starts the app and how it compiles it first: `COLD`,
    `Partial()`; either None where the body says nothing of it, both of
    several joined by ` or `."""
    starts = list(dict.fromkeys(_START_MODE.findall(body)))
    compiled = []
    for m in _COMPILATION_MODE.finditer(body):
        args = _inside(body, m.end()) if body[m.end():m.end() + 1] == "(" else None
        word = m.group(1) + (f"({' '.join(args.split())})" if args is not None else "")
        if word not in compiled:
            compiled.append(word)
    return (" or ".join(starts) or None, " or ".join(compiled) or None)


def test_modes(code: str) -> list[dict[str, Any]]:
    """Each test of a benchmark class, in the file's order: its name, how it
    starts the app (`start`: COLD, WARM, HOT) and how its code is compiled
    first (`compilation`: `None()`, `Partial()`), as its own body says them,
    else as a function of the same file it calls does: `fun startupNone() =
    startup(CompilationMode.None())` beside a `startup` that passes
    `StartupMode.COLD`. None for what neither says."""
    helpers: dict[str, str] = {}
    for m in _FUN.finditer(code):
        params = _inside(code, m.end() - 1)
        if params is not None:
            helpers.setdefault(m.group(1), _member_body(code, m.end() + len(params) + 1))
    out = []
    for m in _TEST_FUN.finditer(code):
        params = _inside(code, m.end() - 1)
        if params is None:
            continue
        body = _member_body(code, m.end() + len(params) + 1)
        start, compilation = _modes_in(body)
        called = [helpers[n] for n in dict.fromkeys(_CALL.findall(body)) if n in helpers and n != m.group(1)]
        for helper in called:
            more = _modes_in(helper)
            start, compilation = start or more[0], compilation or more[1]
        out.append({"name": m.group(1), "start": start, "compilation": compilation})
    return out


def mixed_starts(cls: dict) -> bool:
    """Whether a benchmark class's tests start the app, or compile it, in
    different ways: a filter by the class runs every one of them, and one
    set of traces would hold cold starts, warm ones and hot ones, of code
    compiled two ways, a median over them none of these (#1045). Told by the
    tests that say either: a test that says neither, `fun scroll() { }`
    beside the startup test, is no other way of starting the app."""
    said = {(t["start"], t["compilation"]) for t in cls.get("modes") or [] if t["start"] or t["compilation"]}
    return len(said) > 1


def _test_order(t: dict) -> tuple:
    """The order the draft takes a class's tests in, closest to what users
    run first (`benchmodes.order`): a cold start first, the one the launch
    window was decided on; of those, the app compiled with its baseline
    profile, as an install from the Play Store has it, before the profile
    left out."""
    return benchmodes.order(t.get("start"), t.get("compilation"))


def _as_glob(section: str) -> str:
    """A `TraceSectionMetric` name as the GLOB echolot matches anchors with.

    `%` is that metric's wildcard, and in a GLOB an ordinary character: an
    anchor copied over unchanged matched nothing, and the window ran to the
    end of the trace.
    """
    escaped = re.sub(r"([*?\[])", r"[\1]", section)
    return escaped.replace("%", "*")


# A class as a source declares it (#1104): whether it can run by itself, and
# what it extends. A test class that cannot run, an abstract one, an
# interface, or one with no test, is where a project keeps the rule and the
# measuring code for the classes that run: `abstract class
# BaseStartupBenchmarks { @get:Rule val rule = MacrobenchmarkRule() … }` in a
# shared library, `class StartupBenchmarks : BaseStartupBenchmarks()` in each
# app's test module.
_DECLARATION = re.compile(r"(?<![\w.:$])(class|interface)\s+([A-Za-z_]\w*)")
_ABSTRACT = re.compile(r"\b(?:abstract|sealed)\b")
# A test JUnit runs: `@Test`, `@org.junit.Test`, not `@TestOnly`.
_HAS_TEST = re.compile(r"@(?:org\.junit\.)?Test(?![\w.])")
_IMPORT = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+(?:\.\*)?)", re.MULTILINE)


def _supertypes(code: str, i: int) -> tuple[list[str], int]:
    """What the class whose name ends at `i` extends and implements, the
    names as written (`Base`, `com.example.Base`), and where its header
    ends: at the `{` of its body, or where the line ends when it has none."""
    n = len(code)
    k = i
    if re.match(r"\s*<", code[k:]):
        depth, j = 0, code.index("<", k)
        while j < n:
            if code[j] == "<":
                depth += 1
            elif code[j] == ">" and code[j - 1] != "-":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        k = j + 1
    # Kotlin's primary constructor, with what may stand before it.
    m = re.match(r"[ \t]*(?:(?:@[\w.]+(?:\([^)]*\))?|public|protected|private|internal)\s+)*"
                 r"(?:constructor\s*)?\(", code[k:])
    if m:
        j = _closer(code, k + m.end() - 1)
        if j is None:
            return [], n
        k = j + 1
    written = ""
    kotlin = re.match(r"\s*:(?!:)", code[k:])
    java = re.match(r"\s*(?:extends\s+([^{;]*?))?\s*(?:implements\s+([^{;]*?))?\s*(?=\{)", code[k:])
    if kotlin:
        k += kotlin.end()
        start, depth = k, 0
        while k < n:
            ch = code[k]
            if ch in "\"'":
                s = _STRING.match(code, k)
                if s:
                    k = s.end()
                    continue
            if ch in "(<[":
                depth += 1
            elif ch in ")]" or (ch == ">" and code[k - 1] != "-"):
                depth -= 1
            elif depth <= 0 and ch == "{":
                break
            elif depth <= 0 and ch == "\n" and not code[start:k].rstrip().endswith((",", ":")) \
                    and not code[k:].lstrip().startswith((",", "{")):
                break
            k += 1
        written = re.split(r"\bwhere\b", code[start:k])[0]
    elif java and (java.group(1) or java.group(2)):
        written = ",".join(g for g in (java.group(1), java.group(2)) if g)
        k += java.end()
    names = []
    for part in _split(written):
        part = re.split(r"\bby\b", part)[0]
        m = re.match(r"\s*(?:@[\w.]+(?:\([^)]*\))?\s*)*([A-Za-z_][\w.]*)", part)
        if m:
            names.append(m.group(1))
    return names, k


def _declarations(code: str) -> list[dict[str, Any]]:
    """Each class and interface a source declares, its comments out: its
    name, whether it cannot run by itself (`abstract`: an abstract or a
    sealed class, an interface), its supertypes as written, and its text,
    the header and the body."""
    out = []
    for m in _DECLARATION.finditer(code):
        line = code[code.rfind("\n", 0, m.start()) + 1:m.start()]
        if re.search(r"\b(?:enum|annotation)\s*$", line):
            continue
        supers, k = _supertypes(code, m.end())
        j = k
        while j < len(code) and code[j] in " \t\r\n":
            j += 1
        end = k
        if j < len(code) and code[j] == "{":
            close = _closer(code, j)
            end = len(code) if close is None else close + 1
        out.append({"name": m.group(2), "abstract": m.group(1) == "interface" or bool(_ABSTRACT.search(line)),
                    "supers": supers, "text": code[m.start():end]})
    return out


def _names_base(written: str, imports: list[str], pkg: str, base: dict[str, Any]) -> bool:
    """Whether a supertype as a source writes it is `base`: by its full
    name, else by its simple name where the source is in its package or
    imports it, the class or its package's `*`. A name alone would tie two
    libraries' `BaseBenchmark` together."""
    if "." in written:
        return written == base["name"]
    if written != base["simple"]:
        return False
    return pkg == base["pkg"] or base["name"] in imports or f"{base['pkg']}.*" in imports


def _heirs(bases: list[dict[str, Any]], texts: dict[Path, str]) -> list[dict[str, Any]]:
    """The classes that run in place of `bases`, classes with a
    MacrobenchmarkRule that cannot run by themselves: each class of the
    sources in `texts` that extends one of them, through others that cannot
    run either, and can run itself. Each with `chain`, the classes it
    extends from the nearest to the one with the rule."""
    found: list[dict[str, Any]] = []
    frontier = bases
    # By file as well: each app's test module has its own `StartupBenchmarks`
    # of one package.
    seen = {(b["path"], b["simple"]) for b in bases}
    for _ in range(4):
        if not frontier:
            break
        word = re.compile(r"\b(?:" + "|".join(sorted({re.escape(b["simple"]) for b in frontier})) + r")\b")
        further = []
        for path, text in texts.items():
            if not word.search(text):
                continue
            code = _strip(text)
            pkg_m = _PACKAGE.search(code)
            pkg = pkg_m.group(1) if pkg_m else ""
            imports = _IMPORT.findall(code)
            for decl in _declarations(code):
                name = f"{pkg}.{decl['name']}" if pkg else decl["name"]
                base = next((b for b in frontier for w in decl["supers"] if _names_base(w, imports, pkg, b)), None)
                if base is None or (path, decl["name"]) in seen:
                    continue
                seen.add((path, decl["name"]))
                chain = [base, *base["chain"]]
                heir = {"name": name, "simple": decl["name"], "pkg": pkg, "path": path, "text": text,
                        "code": decl["text"], "chain": chain}
                runs = not decl["abstract"] and any(_HAS_TEST.search(c["code"]) for c in (heir, *chain))
                (found if runs else further).append(heir)
        frontier = further
    return found


def _cannot_run(code: str, cls: re.Match | None) -> str | None:
    """Why the class a source with a MacrobenchmarkRule declares first
    cannot run by itself, or None where it can: `abstract`, or `no @Test`
    in the source."""
    if cls:
        line = code[code.rfind("\n", 0, cls.start()) + 1:cls.start()]
        if _ABSTRACT.search(line):
            return "abstract"
    if not _HAS_TEST.search(code):
        return "no @Test"
    return None


def benchmarks_of(root: Path, build: BuildCode | None = None,
                  gradle: Path | None = None, variants: list[dict] | None = None,
                  notes: list[str] | None = None,
                  passed: list[tuple[str, str]] | tuple[()] = ()) -> list[dict[str, Any]]:
    """Every class with a MacrobenchmarkRule that runs: the tests, what they measure, who they drive.

    A module's own flavours are read as the app's are (`module_flavors`): a
    benchmark module that calls the build code's flavour function has the
    app's flavours in its task names. Of the Gradle build in `gradle`, the
    root's by default: module paths are that build's, files from the root.
    With the app's `variants`, which of its own variants the module's script
    turns off (`_module_filters`), in a build that passes the Gradle
    properties `passed`, which the draft passes for the app.

    A class that cannot run by itself, abstract or with no `@Test`, is not
    one: a filter by it runs nothing. The classes that extend it and run are,
    each in its own module, the rule, the tests and what they measure read
    from the class and those it extends (#1104). Where none does, `notes`
    says so."""
    gradle = gradle or root
    out = []
    by_module: dict[str, dict] = {}
    sources = source_files(gradle)
    # Every source's text, read once, when it is needed: for a constant a
    # benchmark names from elsewhere, and for the classes that extend one
    # that cannot run.
    read: dict[Path, str] | None = None

    def texts() -> dict[Path, str]:
        nonlocal read
        if read is None:
            read = {}
            for src in sources:
                try:
                    read[src] = src.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
        return read

    # The project's constants, read only when a benchmark names one its own
    # file does not declare. A large app keeps its section names in a
    # constants object of another module (`TraceSectionMetric(AppTraces.
    # LIST_SHOWN)`), and the file alone resolved none of them: the class
    # measured nothing, and the draft's end anchor was "?" (#516). Its own
    # file comes first, as `domains` would see the nearest declaration.
    everywhere: dict[str, str | None] | None = None

    def resolve(ident: str, consts: dict[str, str | None]) -> str | None:
        nonlocal everywhere
        simple = ident.rsplit(".", 1)[-1]
        if simple in consts:
            return consts[simple]
        if everywhere is None:
            everywhere = constants(texts())
        return everywhere.get(simple)

    bases: list[dict[str, Any]] = []
    for path in sources:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "MacrobenchmarkRule" not in text:
            continue
        # In the code, not in a comment: the KDoc Android Studio's template
        # puts above its benchmark says "This test class benchmarks…", and
        # `benchmarks` went into the skeleton's class filter.
        code = _strip(text)
        cls = _CLASS.search(code)
        why = _cannot_run(code, cls)
        if why:
            pkg_m = _PACKAGE.search(code)
            pkg = pkg_m.group(1) if pkg_m else ""
            simple = cls.group(1) if cls else path.stem
            bases.append({"name": f"{pkg}.{simple}" if pkg else simple, "simple": simple, "pkg": pkg,
                          "path": path, "text": text, "code": code, "chain": [], "why": why})
            continue
        _take(by_module, path, text, code, cls.group(1) if cls else path.stem, root, gradle, resolve)
    heirs = _heirs(bases, texts()) if bases else []
    for heir in heirs:
        _take(by_module, heir["path"], "\n".join(c["text"] for c in (heir, *heir["chain"])),
              "\n".join(c["code"] for c in (heir, *heir["chain"])), heir["simple"],
              root, gradle, resolve, heir)
    if notes is not None:
        ran = {h["chain"][-1]["name"] for h in heirs}
        for b in bases:
            if b["name"] not in ran:
                notes.append(f"`{b['name']}` ({mark._rel(b['path'], root)}) has a MacrobenchmarkRule and cannot "
                             f"run by itself ({b['why']}), and no class here that extends it runs: no "
                             "benchmark is drafted from it")
    aliases = catalog_aliases(gradle) if by_module else set()
    for entry in by_module.values():
        spath, stext = _build_script(root / entry["dir"]) if entry["dir"] else (None, "")
        whole = _strip(stext)
        s = android_block(whole)
        entry["runner_args"] = dict(_RUNNER_ARG.findall(s))
        if build is None:
            build = build_code(root, gradle)
        applied, _ = applied_scripts(root, gradle, spath, whole)
        if applied:
            entry["applied"] = [rel for rel, _ in applied]
        flavors, dims = module_flavors(whole, s, build, entry["dir"], [], applied)
        combos = flavor_combinations(flavors, dims) or []
        entry["flavors"] = [_flavor_word([f["name"] for f in c]) for c in combos if c]
        entry["flavor_sets"] = [[f["name"] for f in c] for c in combos if c]
        # The plugin gives a test module `benchmarkRelease` and
        # `nonMinifiedRelease` whatever it declares, and the benchmark runs
        # in the first: its task is `connectedBenchmarkReleaseAndroidTest`.
        # Applied in its script, by a convention plugin it applies or by a
        # script it applies with `apply from:` (#1146).
        runs = reached(whole, build, applied)
        srel = mark._rel(spath, root) if spath else ""
        entry["baseline_profile"], plugin_from = gets_baseline_profile(whole, runs, aliases, srel)
        if plugin_from:
            entry["baseline_profile_from"] = plugin_from
        own_types = [b for b in build_types_of(s, entry["baseline_profile"])
                     if not b.get("implicit") or b.get("added_by")]
        entry["build_types"] = [b["name"] for b in own_types]
        # The app's build type each of its own falls back to where the app
        # has none of that name: `benchmark { matchingFallbacks += "release" }`.
        entry["fallbacks"] = {b["name"]: b["fallbacks"] for b in own_types if b.get("fallbacks")}
        # Its own package, the process its tests run in: its applicationId,
        # else its namespace, which a test module installs as when it names
        # none. Android Studio's template gives `<the app's>.benchmark`, and
        # the app's `com.example.app*` matched it in every trace (#467).
        own_config = block(s, "defaultConfig")
        own_id = _value(own_config, "applicationId") if own_config else None
        entry["own_package"] = own_id or _value(s, "namespace")
        if entry["own_package"] and spath:
            entry["own_package_from"] = (f"{'applicationId' if own_id else 'namespace'} "
                                         f"in {mark._rel(spath, root)}")
        # The app module it runs against, and the flavours it takes from it:
        # a dimension the module names here is one its variants do not have.
        entry["target"] = _value(s, "targetProjectPath")
        entry["missing_dimensions"] = dict(_MISSING_DIMENSION.findall(s))
        if variants is not None and spath:
            _module_filters(entry, whole, srel, runs, variants, build, applied, passed)
        out.append(entry)
    return out


def _take(by_module: dict[str, dict], path: Path, text: str, code: str, simple: str,
          root: Path, gradle: Path, resolve: Callable[[str, dict[str, str | None]], str | None],
          heir: dict[str, Any] | None = None) -> None:
    """One benchmark class into the entry of its module: the class `simple`
    declared in `path`, its tests and what they measure read off `code`,
    with `text` as written. For a class that extends others (`heir`, from
    `_heirs`), both are its own and those of the classes it extends, its own
    first: the tests it inherits run under its name."""
    chain = heir["chain"] if heir else []
    module = gradle_module(path, gradle)
    entry = by_module.setdefault(module, {"module": module, "dir": None, "classes": [],
                                          "metrics": [], "package_name": None,
                                          "startup": False, "runner_args": {}})
    consts = constants({path: text})
    pkg = _PACKAGE.search(text)
    metrics: list[str] = []
    unresolved: list[str] = []
    # From the code: a metric in a comment measures nothing, and its
    # name would otherwise be listed as a constant not found.
    for lit, ident in _METRIC.findall(code):
        name = lit or resolve(ident, consts)
        if name:
            if _as_glob(name) not in metrics:
                metrics.append(_as_glob(name))
        elif ident not in unresolved:
            # Kept by its identifier, so the draft can say which name to
            # look up rather than only that one was not read.
            unresolved.append(ident)
    # The sections the test writes itself, by the name its code gives
    # them: a constant's value where it is found, else the constant as
    # written. A parameter (`trace(name) { … }` in a helper) is no name.
    traced: list[str] = []
    for lit, ident in _OWN_SECTION.findall(code):
        name = lit or resolve(ident, consts) or (
            ident if "." in ident or re.fullmatch(r"[A-Z][A-Z0-9_]*", ident) else None)
        if name and name not in traced:
            traced.append(name)
    # Each class keeps its own metrics, so the skeleton takes the class,
    # its test and its end anchor from one file.
    # Each test with how it starts the app (#1045); the tests by name as
    # before where a test is no shape read for that. A test the class
    # overrides is its own.
    modes = test_modes(code)
    if chain:
        modes = list({t["name"]: t for t in reversed(modes)}.values())[::-1]
    cls = {
        "file": mark._rel(path, root),
        "name": (pkg.group(1) + "." if pkg else "") + simple,
        "tests": [t["name"] for t in modes] or _TEST.findall(text),
        "modes": modes,
        "metrics": metrics,
        "unresolved": unresolved,
        "startup": "StartupTimingMetric" in text or "StartupMode" in text,
        # `StartupTimingMetric` by itself, apart from `StartupMode`:
        # whether the launch is what this class measures.
        "measures_launch": bool(_STARTUP_METRIC.search(code)),
        "measures_frames": bool(_FRAME_METRIC.search(code)),
        "traced": traced,
        "kind": _kind(code, metrics),
    }
    if heir:
        # What it extends, and the class that constructs what its kind is
        # read from, where that is not its own: the files the output and the
        # draft name (#1104).
        cls["inherits"] = [{"name": c["name"], "file": mark._rel(c["path"], root)} for c in chain]
        said = _KIND_SAID.get(cls["kind"])
        measuring = next((c for c in (heir, *chain) if said and said.search(c["code"])), heir)
        if measuring is not heir:
            cls["measured_in"] = {"name": measuring["simple"], "file": mark._rel(measuring["path"], root)}
    entry["classes"].append(cls)
    for name in metrics:
        if name not in entry["metrics"]:
            entry["metrics"].append(name)
    target = (re.search(r'packageName\s*=\s*"([^"]+)"', text)
              or re.search(r'packageName\s*=\s*([\w.]+)', text))
    if target and not entry["package_name"]:
        val = target.group(1)
        entry["package_name"] = val if '"' in target.group(0) else resolve(val, consts)
    if "StartupTimingMetric" in text or "StartupMode.COLD" in text:
        entry["startup"] = True
    mdir = path
    while mdir != gradle and not (mdir / "build.gradle.kts").exists() and not (mdir / "build.gradle").exists():
        mdir = mdir.parent
    entry["dir"] = mark._rel(mdir, root)


def _module_filters(bench: dict, whole: str, script: str,
                    runs: list[tuple[str, str, str | None]], variants: list[dict],
                    code: BuildCode | None = None, applied: list[tuple[str, str]] | tuple[()] = (),
                    passed: list[tuple[str, str]] | tuple[()] = ()) -> None:
    """Which of a benchmark module's variants its script turns off (`off`),
    and which a condition not read decides (`unsure`), with the filter
    that does (`filtered_by`) and those conditions (`filter_unread`).

    A task of a variant turned off is one `./gradlew` does not have. In a
    `com.android.test` module a variant is its tests; in any other its
    instrumented tests can be turned off apart, `enableAndroidTest`.

    A filter in an `if` on a Gradle property (`_gate`), in the script or in
    the build code it runs, is read for the build the draft starts (#1104).
    The variants one turns off where the property is not passed exist with
    it: `needs` says which, and the draft passes it. Then a filter that runs
    only where it is passed runs too, and one on another property runs where
    that is not passed, as a build from the command line has it. The
    properties the draft passes for the app, `passed` (each (property,
    value)), are passed in that build as well, and read so.

    A filter in a script it applies with `apply from:` is its own (#1226)."""
    keys = ("enable",) if _TEST_PLUGIN.search(whole) else ("enable", "android_test")
    texts = [whole, *(t for _, t in applied), *(code.texts.values() if code else ())]
    found_in = [(text, where, f, f"{f['kind']} in {where}")
                for text, where, f in _own_filters(whole, script, applied, keys)]
    for rel, body, via in _not_applied(runs, applied):
        how = _how(via, script)
        text = _strip(body)
        found_in += [(text, rel, f, f"{f['kind']} in {rel}, which {how} runs") for f in variant_filters(text)
                     if _touched(f["stmts"]) & set(keys)]
    first, cut_by, stopped = _gated_off([(text, f) for text, _, f, _ in found_in], texts, passed)
    gated = [(text, f, where) for k, (text, _, f, where) in enumerate(found_in) if k in cut_by]
    left = {(rel, f["at"]) for k, (_, rel, f, _) in enumerate(found_in) if k in stopped}
    # The rest run, those in an `if` not read perhaps (#1147).
    mine_in = [(text, where, g) for text, where in [(whole, script), *((t, rel) for rel, t in applied)]
               for f in variant_filters(text) if (where, f["at"]) not in left
               for g in _guarded(text, [f], texts)]
    own = [f for _, _, f in mine_in]
    # `debug` and `release` the module has whether or not it declares them,
    # and its build types leave out unless declared. One the filter names
    # and keeps is one its tasks run: `variant.buildType in ["release", …]`.
    named = {s for f in own for s in _strings_in(f["stmts"]) | {v for _, v in f["select"] or []}}
    kept = [t for t in ("debug", "release") if t in named and t not in (bench.get("build_types") or [])]
    if kept and bench.get("build_types"):
        extra = _module_variants({**bench, "build_types": kept}, variants)
        probe = turned_off(whole, extra, keys, own)
        bench["build_types"] = [t for t in kept if any(
            v["build_type"] == t and v["name"] not in probe["off"] for v in extra)] + bench["build_types"]
    mine = _module_variants(bench, variants)
    found = turned_off(whole, mine, keys, own)
    bench["off"], bench["unsure"] = found["off"], found["unsure"]
    if found["by"]:
        bench["filtered_by"] = _filters_in([m for m in mine_in if _touched(m[2]["stmts"]) & set(keys)])
    bench["filter_unread"] = [f"`{u}` of {bench['filtered_by']}" for u in found["unread"]]
    coded = _coded_filters(_not_applied(runs, applied), script, keys, left)
    if coded:
        # Every task is unsure then, the module's own turned off aside.
        bench["filter_unread"] += coded
        bench["unsure"] = [v["name"] for v in mine if v["name"] not in bench["off"]]
    cut: set[str] = set()
    for text, f, _ in gated:
        alone = turned_off(text, mine, keys, _guarded(text, [f], texts))
        cut |= set(alone["off"]) | set(alone["unsure"])
    if cut and first:
        bench["needs"] = {"property": first["property"], "value": first["value"], "if": first["if"],
                          "by": " and ".join(dict.fromkeys(where for *_, where in gated)),
                          "variants": [v["name"] for v in mine if v["name"] in cut]}


_ANDROID_TEST = "com.android.test"
# The plugin applied, in every way a build script applies one. `android.test`
# anywhere was taken for it: `useLibrary("android.test.runner")` made the app
# module a test module, and `mark` then refused every site in it.
_TEST_PLUGIN = re.compile(
    r"""\bid\s*\(?\s*["']com\.android\.test["']"""
    r"""|\bapply\s+plugin\s*:\s*["']com\.android\.test["']"""
    r"""|\balias\s*\(?\s*[\w.]*?\bandroid[.-]test\b(?![.\w-])""")
# Gradle's own code: a convention plugin or buildSrc, which never runs on
# the device and is no place for a marker.
_BUILD_LOGIC = re.compile(r"""kotlin-dsl|\bjava-gradle-plugin\b|`kotlin-dsl`""")


def applies_test_plugin(text: str, code: BuildCode | None) -> bool:
    """Whether a build script or a file of build code, its comments out,
    applies `com.android.test`: as `_TEST_PLUGIN` reads it, by an id
    `_applied` reads (`pluginManager.apply("com.android.test")`,
    `apply(plugin = …)`, a catalog alias or a constant of the build code),
    or by the name the version catalog gives it in build code,
    `apply(libs.plugins.android.test.get().pluginId)`."""
    if _TEST_PLUGIN.search(text) or _ANDROID_TEST in _applied(text, code):
        return True
    named = {k.split(".plugins.", 1)[1] for k, v in (code.catalog if code else {}).items() if v == _ANDROID_TEST}
    return any(re.sub(r"[-_]", ".", m.group(2) or m.group(3) or "") in named | {"android.test"}
               for m in _PLUGIN_ALIAS.finditer(text))


def test_modules(root: Path, gradle: Path | None = None) -> set[str]:
    """Module directories that apply the `com.android.test` plugin: in their
    build script, or in the build code it runs (`reached`) — a convention
    plugin it applies, and the plugins that applies, or a script it applies
    with `apply from:`. The build code is that of the Gradle build in
    `gradle`, the root's by default.

    A macrobenchmark lives in one, and its sources are a test's — not a
    place for the app's temporary markers, and not the app's code to map
    findings to.
    """
    from .domains import files_named
    found = set()
    code: BuildCode | None = None
    for name in ("build.gradle.kts", "build.gradle"):
        for script in files_named(root, name):
            try:
                text = _strip(script.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            if not _TEST_PLUGIN.search(text):
                code = code or build_code(root, gradle)
                applied, _ = applied_scripts(root, gradle or root, script, text)
                if not any(applies_test_plugin(body, code) for _, body, _ in reached(text, code, applied)):
                    continue
            found.add(mark._rel(script.parent, root))
    return found


_KMP_ANDROID_LIBRARY = "com.android.kotlin.multiplatform.library"


def applies_kmp_android_library(root: Path, mdir: Path) -> bool:
    """Whether a module applies the Android plugin for Kotlin Multiplatform
    libraries, `com.android.kotlin.multiplatform.library`: in its script,
    by id, catalog alias or a constant of the build code, or in the build
    code it runs (`reached`), a convention plugin it applies. That plugin
    reads the module's manifest from `src/androidMain`, not `src/main`."""
    script, whole = _build_script(mdir)
    if script is None:
        return False
    text = _strip(whole)
    gradle = gradle_build_of(root, mdir)
    code = build_code(root, gradle)
    if _KMP_ANDROID_LIBRARY in _applied(text, code):
        return True
    applied, _ = applied_scripts(root, gradle, script, text)
    return any(_KMP_ANDROID_LIBRARY in _applied(body, code) for _, body, _ in reached(text, code, applied))


def gradle_tasks(bench: dict, variants: list[dict]) -> list[str]:
    """`connected<Variant>AndroidTest` for the variants the benchmark module has.

    A `com.android.test` module mirrors the app's flavours and build types
    it declares for itself; where it declares none, the app's are what
    gradle will name, less the dimensions its `missingDimensionStrategy`
    settles. Its build types include those androidx.baselineprofile gives
    it. Either way `./gradlew :<module>:tasks --all | grep connected` is the
    list that exists. Less the variants the module's script turns off
    (`_module_filters`): their tasks are not in that list (#1074).
    """
    off = set(bench.get("off") or [])
    return [f"{bench['module']}:connected{_cap(v['name'])}AndroidTest"
            for v in _module_variants(bench, variants) if v["name"] not in off]


def _module_variants(bench: dict, variants: list[dict]) -> list[dict]:
    """A benchmark module's own variants, as gradle names them: each build
    type of its own, else of the app, with each set of flavours in its task
    names (`_module_flavors`). In the keys the app's variants have."""
    types = bench.get("build_types") or sorted({v["build_type"] for v in variants})
    sets = _module_flavor_sets(bench, variants) or [[]]
    out = []
    for bt in types:
        for names in sets:
            word = _flavor_word(names)
            out.append({"name": word + _cap(bt) if word else bt, "build_type": bt,
                        "flavor_names": names, "flavor": word or None})
    return out


def _pinned(bench: dict) -> set[str]:
    """The app's flavours a benchmark module's `missingDimensionStrategy` takes."""
    return set((bench.get("missing_dimensions") or {}).values())


def _module_flavor_sets(bench: dict, variants: list[dict]) -> list[list[str]]:
    """The flavours in a benchmark module's task names, as the names of
    each set.

    Its own where it declares them. Else the app's, from the variants it
    can run against, without the flavours `missingDimensionStrategy` picks:
    that dimension is not one of the module's. A module that settles the
    app's only dimension that way has no flavour in its task names, as
    `:baselineprofile:connectedBenchmarkReleaseAndroidTest` on an app whose
    every variant has one.
    """
    if bench.get("flavor_sets"):
        return bench["flavor_sets"]
    if bench.get("flavors"):
        return [[w] for w in bench["flavors"]]
    pinned = _pinned(bench)
    sets = {tuple(n for n in v.get("flavor_names") or [] if n not in pinned)
            for v in variants if pinned <= set(v.get("flavor_names") or [])}
    return [list(s) for s in sorted(sets - {()}, key=lambda s: _flavor_word(list(s)))]


def _module_flavors(bench: dict, variants: list[dict]) -> list[str]:
    """The flavours in a benchmark module's task names, each set as one word."""
    return [_flavor_word(s) for s in _module_flavor_sets(bench, variants)]


def _run_against(bench: dict, variants: list[dict]) -> set[str]:
    """The app's variants a task of the benchmark module runs against, of
    the module's variants its script does not turn off: the app's build
    type of each (`app_build_types`), of the flavours it names and those
    `missingDimensionStrategy` takes."""
    built = app_build_types(bench, variants)
    pinned, off = _pinned(bench), set(bench.get("off") or [])
    out = set()
    for mine in _module_variants(bench, variants):
        if mine["name"] in off:
            continue
        app_type = built.get(mine["build_type"], mine["build_type"])
        out |= {v["name"] for v in variants
                if v["build_type"] == app_type
                and pinned | set(mine["flavor_names"]) <= set(v.get("flavor_names") or [])}
    return out


def measuring_task(bench: dict, variants: list[dict], chosen: dict | None) -> str | None:
    """The benchmark module's task that runs against `chosen`, else its first.

    Built from the chosen variant's flavour, as the module's task names
    carry it, and its build type. A name match was all there was, and a
    variant's whole name is in no task of a module without its flavour
    dimension.
    """
    tasks = gradle_tasks(bench, variants)
    if chosen:
        word = chosen.get("flavor") if bench.get("flavors") else _flavor_word(
            [n for n in chosen.get("flavor_names") or [] if n not in _pinned(bench)])
        want = (f"{bench['module']}:connected{_cap(word) if word else ''}"
                f"{_cap(chosen['build_type'])}AndroidTest")
        if want in tasks:
            return want
    return next((t for t in tasks if chosen and chosen["name"].lower() in t.lower()),
                tasks[0] if tasks else None)


def app_build_types(bench: dict, variants: list[dict]) -> dict[str, str]:
    """The app's build type each build type of a benchmark module builds:
    its own name where the app has one, else the first of its
    `matchingFallbacks` the app has. A `benchmark` build type of the module
    alone, `matchingFallbacks += "release"`, builds the app's `release`."""
    app = {v["build_type"] for v in variants}
    fallbacks = bench.get("fallbacks") or {}
    out = {}
    for t in bench.get("build_types") or []:
        built = t if t in app else next((f for f in fallbacks.get(t, []) if f in app), None)
        if built:
            out[t] = built
    return out


def _driven(bench: dict, variants: list[dict]) -> list[dict]:
    """The app's variants a benchmark module runs against: of the flavours
    its `missingDimensionStrategy` picks, in the build types it has where it
    names its own, or that those fall back to (`app_build_types`)."""
    pinned, types = _pinned(bench), set(bench.get("build_types") or [])
    built = set(app_build_types(bench, variants).values())
    return [v for v in variants if pinned <= set(v.get("flavor_names") or [])
            and (not types or v["build_type"] in types or v["build_type"] in built)]


def _benchmark_targets(facts: Facts) -> None:
    """What the benchmark modules that target the app module say about it.

    The package a benchmark drives is the applicationId of the variant its
    module runs against, `targetProjectPath` naming the module. Where the
    code passes it on at run time, as a benchmark the baselineprofile
    plugin wires does (`InstrumentationRegistry.getArguments()
    .getString("targetAppId")`), no string in the code says it, and the
    module drove `?` (#906). And a module that takes one flavour with
    `missingDimensionStrategy` runs against that flavour only: among
    variants of one build type, the one to start from is of it, or the
    config would name a package the benchmark never starts.

    A module whose script turns some of its variants off names the builds
    it runs against: a variant of the app none of its other tasks runs
    against is `benchmark_off`, and the one to start from is one they do:
    the draft's package and mapping are those of the build its task
    installs.
    """
    app = facts.app
    if not app:
        return
    for bench in facts.benchmarks:
        if not bench.get("target") or bench["target"] != app["module"]:
            continue
        on = _run_against(bench, facts.variants) if bench.get("off") else set()
        for v in facts.variants if on else []:
            if v["name"] not in on:
                v["benchmark_off"] = bench["module"]
        driven = _driven(bench, facts.variants)
        if _pinned(bench):
            # Those turned off too: of them, the one the draft would start
            # from but for the module is of this flavour (`_passed_over`).
            for v in driven:
                v["benchmarked"] = True
        target = preferred([v for v in driven if not v.get("benchmark_off")])
        if not bench.get("package_name") and target and target.get("application_id"):
            bench["package_name"] = target["application_id"]
            bench["package_by"] = {"target": bench["target"], "variant": target["name"]}


def _benchmark_first(facts: Facts) -> None:
    """Of several benchmark modules, the one the draft takes first, and a
    note that says which and why, with the others, as `app_module` says it
    of several modules with a launcher Activity.

    The one whose targetProjectPath names the app module read, else the
    first found. A repository of several apps has a benchmark module for
    each, every one extending the same class of a shared library, and the
    draft took whichever came first (#1104)."""
    if len(facts.benchmarks) < 2:
        return
    app = (facts.app or {}).get("module")
    facts.benchmarks.sort(key=lambda b: not app or b.get("target") != app)
    chosen = facts.benchmarks[0]
    if app and chosen.get("target") == app:
        why = f": its targetProjectPath is `{app}`, the app module read"
    elif app:
        why = f", the first found: none names `{app}`, the app module read, in its targetProjectPath"
    else:
        why = ", the first found"
    facts.notes.append(f"several modules have a macrobenchmark, and `{chosen['module']}` is drafted{why}. "
                       "The others: " + ", ".join(
                           f"`{b['module']}`" + (f" (targetProjectPath `{b['target']}`)" if b.get("target") else "")
                           for b in facts.benchmarks[1:]))


def _passed_over(facts: Facts, chosen: dict) -> dict[str, str] | None:
    """The variant that would be the one to start from but for the
    benchmark module, which turns off its own variant that runs against it
    (#1074): that variant, the module's, the filter, and the task that runs
    against `chosen` and the one that would run against it. None where
    `chosen` is the one anyway, or the module never had such a variant."""
    would = min(facts.variants, key=lambda v: _rank({**v, "benchmark_off": None}))
    if not would.get("benchmark_off") or would["name"] == chosen["name"]:
        return None
    bench = next((b for b in facts.benchmarks if b["module"] == would["benchmark_off"]), None)
    if not bench:
        return None
    built = app_build_types(bench, facts.variants)
    own = next((m["name"] for m in _module_variants(bench, facts.variants)
                if m["name"] in (bench.get("off") or [])
                and built.get(m["build_type"], m["build_type"]) == would["build_type"]
                and set(m["flavor_names"]) <= set(would.get("flavor_names") or [])), None)
    task = measuring_task(bench, facts.variants, chosen)
    if not own or not task:
        return None
    return {"variant": would["name"], "module": bench["module"], "own": own,
            "by": bench.get("filtered_by") or "its script", "task": task,
            "own_task": f"{bench['module']}:connected{_cap(own)}AndroidTest"}


def _unsure_words(bench: dict) -> str:
    """Where the benchmark module's script decides which of its variants are
    built by something not read here."""
    return ("which of its variants gradle builds is decided where this does not read it, "
            + "; ".join(bench.get("filter_unread") or []))


def _signer(name: str, build_types: list[dict]) -> dict | None:
    """The build type whose `signingConfig` the build type `name` is built
    with: its own where it sets one, else the one it starts from with
    `initWith`, which copies it. One that sets it only in a branch of an
    `if` is passed over: where the branch is not taken, the one it starts
    from decides (`_in_branch`). None where none in the chain says."""
    by_name = {b["name"]: b for b in build_types}
    seen: set[str] = set()
    current = by_name.get(name)
    while current is not None and current["name"] not in seen:
        seen.add(current["name"])
        if current.get("signing") not in (None, _SET_IN_BRANCH):
            return current
        current = by_name.get(current.get("init_with") or "")
    return None


def _in_branch(name: str, build_types: list[dict]) -> dict | None:
    """The first build type in the `initWith` chain of `name` that sets a
    signingConfig only in a branch of an `if`; None where none does."""
    by_name = {b["name"]: b for b in build_types}
    seen: set[str] = set()
    current = by_name.get(name)
    while current is not None and current["name"] not in seen:
        seen.add(current["name"])
        if current.get("signing") == _SET_IN_BRANCH:
            return current
        current = by_name.get(current.get("init_with") or "")
    return None


def _unsigned(variant: dict, build_types: list[dict]) -> dict | None:
    """The build type whose `signingConfig = null` a variant is built with,
    its own or the one it starts from with `initWith`; None where it sets
    one or says nothing. A build type androidx.baselineprofile adds is
    never unsigned: it takes the signing of the one it starts from, and the
    debug build's where that has none (`baseline_profile_types`)."""
    by_name = {b["name"]: b for b in build_types}
    if (by_name.get(variant["build_type"]) or {}).get("signs_like"):
        return None
    signer = _signer(variant["build_type"], build_types)
    return signer if signer and signer["signing"].startswith("null") else None


def _signed_by_plugin(variant: dict, facts: Facts) -> tuple[str, dict] | None:
    """For a variant of a build type androidx.baselineprofile adds that
    sets no signingConfig of its own, where the build type it starts from
    is unsigned: that build type's name, and the build type that says so,
    with `signingConfig = null` or with none that anything gives it
    (`_unset`). The plugin signs the variant with the debug build's
    signingConfig there, and the build it starts from does not install
    (#1224)."""
    bt = next((b for b in facts.build_types if b["name"] == variant["build_type"]), None)
    if not bt or not bt.get("signs_like") or bt.get("signing"):
        return None
    signer = _signer(bt["signs_like"], facts.build_types)
    if signer is None:
        unset = _unset({"build_type": bt["signs_like"]}, facts)
        return (bt["signs_like"], unset) if unset else None
    return (bt["signs_like"], signer) if signer["signing"].startswith("null") else None


def _signed_by_plugin_words(base: str, bt: dict, variant: dict, script: str | None) -> str:
    """Why a build the plugin adds is signed where the one it starts from may not be."""
    head = (f"`{variant['name']}` is signed all the same: {BASELINE_PROFILE} gives a build type it adds the "
            f"signingConfig of the one it starts from, `{base}`, and the debug build's where that one has none, as ")
    if not bt.get("signing"):
        return head + f"nothing in {script or 'build.gradle'} or the build code it runs gives buildTypes.{base} one."
    where = _signing_where(bt, script)
    if bt["signing"] == _SET_IN_BRANCH:
        return head + f"{where} may (`signingConfig` only inside {_branch_said(bt)})."
    branch = bt["signing"] == "null in a branch"
    return (head + f"{where} "
            + ("may (`signingConfig = null` in one branch of an `if`)." if branch
               else "does (`signingConfig = null`)."))


def _signing_where(bt: dict, script: str | None) -> str:
    """The build type's block that sets its signingConfig, and the file it is in."""
    return f"buildTypes.{bt['name']} of {(bt.get('set_in') or {}).get('signing') or script or 'build.gradle'}"


def _branch_said(bt: dict, draft: bool = False) -> str:
    """The `if` a build type sets its signingConfig in, with its condition
    as written where it is read: in backticks for the output, bare for the
    draft's evidence."""
    words = f"if ({bt['signing_if']})" if bt.get("signing_if") else None
    if draft:
        return words or "an if"
    return f"`{words}`" if words else "an `if`"


def _unsigned_words(bt: dict, variant: dict, script: str | None, draft: bool = False) -> str:
    """That a variant may be built unsigned, which nothing installs: in the
    output, or for the draft's evidence."""
    where = _signing_where(bt, script)
    branch = bt["signing"] == "null in a branch"
    if draft:
        return (f"{where} sets signingConfig = null"
                + (" in one branch of an if: where that branch is taken," if branch else ":")
                + " the APK is unsigned and does not install")
    if branch:
        return (f"It may be built unsigned: {where} sets `signingConfig = null` in one branch of an `if`, "
                f"and where that branch is taken `{variant['name']}` is unsigned and does not install.")
    return f"It is built unsigned: {where} sets `signingConfig = null`, and an unsigned APK does not install."


def unsigned_said(variant: dict | None, facts: Facts) -> str | None:
    """What the output says of a variant that may be built unsigned, or
    signed with a keystore that is not on this computer (#1225); None where
    its build type signs it or does not say."""
    bt = _unsigned(variant, facts.build_types) if variant else None
    if bt:
        return _unsigned_words(bt, variant, (facts.app or {}).get("build_script"))
    bt = _unset(variant, facts) if variant else None
    if bt:
        return _unset_words(bt, variant, (facts.app or {}).get("build_script"))
    # Signed with a keystore that is not here: it stops at signing, and the
    # same four arguments sign it with the debug key (#1225).
    config = _keystore(variant, facts) if variant else None
    return _keystore_words(config) if config and config["keystore"] == "gone" else None


# --- the keystore a build is signed with (#1225) ------------------------------------

# `signingConfigs.create("release") { … }`, `signingConfigs.getByName("x") { … }`:
# one config, named from outside the container.
_CONFIG_ENTRY = re.compile(
    r"\bsigningConfigs\s*\.\s*(?:getByName|named|create|register|maybeCreate)\s*\(\s*[\"']([\w-]+)[\"']\s*\)"
    r"(?:\s*\.\s*(?:apply|configure))?\s*\{")
# `val config = android.signingConfigs.getByName("release")`, then
# `config.storeFile = …`, as a script that reads its keys after `android { }` writes it.
_CONFIG_VAR = re.compile(r"(?:val|var|def)\s+(\w+)\s*=\s*(?:(?:project\s*\.\s*)?android\s*\.\s*)?signingConfigs\s*\.\s*"
                         r"(?:getByName|named|findByName)\s*\(\s*[\"']([\w-]+)[\"']\s*\)")
# Where a path names the root of the build, or the module's folder.
_ROOT_WORDS = ("rootDir", "rootProject.rootDir", "project.rootDir", "rootProject.projectDir")
_MODULE_WORDS = ("projectDir", "project.projectDir")
_STRING_LITERAL = re.compile(r"\"([^\"\n]*)\"|'([^'\n]*)'")


@dataclass(frozen=True)
class _Where:
    """What a keystore's path is read against: the build's root folder and
    the module's, the Gradle properties and the text of the file the
    config is in, for the variables it names."""
    root: Path
    module: Path
    properties: dict[str, str]
    text: str


def gradle_properties(gradle: Path, module: Path) -> dict[str, str]:
    """The Gradle properties a module's script reads, as Gradle finds them on
    this computer: the build's `gradle.properties`, the module's over it,
    the one in Gradle's user home over both, and `ORG_GRADLE_PROJECT_…` in
    the environment over all."""
    home = Path(os.environ.get("GRADLE_USER_HOME") or Path.home() / ".gradle")
    out: dict[str, str] = {}
    for folder in (gradle, module, home):
        out.update(_read_properties(folder / "gradle.properties") or {})
    prefix = "ORG_GRADLE_PROJECT_"
    out.update({k[len(prefix):]: v for k, v in os.environ.items() if k.startswith(prefix)})
    return out


def _read_properties(path: Path) -> dict[str, str] | None:
    """A `.properties` file's keys, or None where it is not there."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "#!":
            continue
        m = re.match(r"([^=:\s]+)\s*[=:\s]\s*(.*)", line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def _bare(expr: str) -> str:
    """An expression without what changes nothing of its value: `as String?`,
    `.toString()`, `!!`, outer parentheses."""
    expr = expr.strip().rstrip(";").strip()
    while True:
        before = expr
        expr = re.sub(r"\s+as\s+String\??\s*$", "", expr)
        expr = re.sub(r"(?:\?|!!)?\.\s*toString\s*\(\s*\)\s*$", "", expr)
        expr = re.sub(r"!!\s*$", "", expr).strip()
        if expr.startswith("(") and _closing(expr, 1) == len(expr) - 1:
            expr = expr[1:-1].strip()
        if expr == before:
            return expr


def _closing(text: str, start: int) -> int | None:
    """Where the parenthesis open before `start` closes, strings skipped."""
    depth, i = 1, start
    while i < len(text):
        ch = text[i]
        if ch in "\"'":
            s = _STRING.match(text, i)
            if s:
                i = s.end()
                continue
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if depth == 0:
            return i
        i += 1
    return None


def _defined(text: str, name: str) -> str | None:
    """What `val name = …` or `def name = …` sets, where the text says."""
    m = re.search(rf"(?:val|var|def)\s+{re.escape(name)}\s*(?::\s*[\w.?]+\s*)?=\s*([^\n;]+)", text)
    return m.group(1) if m else None


def _value_of(expr: str, where: _Where, depth: int = 0) -> tuple[str, str]:
    """What a string expression comes to: ("value", the string), ("gone",
    where it comes from, which is not here), ("unset", the Gradle property
    it is, with no default, that nothing read here sets), or ("unread", "")."""
    expr = _bare(expr)
    if depth > 4:
        return "unread", ""
    default = None
    m = re.search(r"\?:\s*(\"[^\"\n]*\"|'[^'\n]*')\s*$", expr)
    if m:
        default, expr = m.group(1)[1:-1], _bare(expr[:m.start()])
    literal = _STRING_LITERAL.fullmatch(expr)
    if literal:
        return _interpolated(literal.group(1) if literal.group(1) is not None else literal.group(2), where)
    m = re.fullmatch(r"System\s*\.\s*getenv\s*\(\s*[\"']([\w.]+)[\"']\s*\)", expr)
    if m:
        if os.environ.get(m.group(1)):
            return "value", os.environ[m.group(1)]
        return ("value", default) if default is not None else \
            ("gone", f"by the environment variable `{m.group(1)}`, which is not set here")
    m = re.fullmatch(r"(?:project\s*\.\s*)?(?:getProperties\s*\(\s*\)|properties)\s*\.\s*getOrDefault\s*\(\s*"
                     r"[\"']([\w.-]+)[\"']\s*,\s*(\"[^\"\n]*\"|'[^'\n]*')\s*\)", expr)
    if m:
        name, default = m.group(1), m.group(2)[1:-1]
    else:
        m = re.fullmatch(r"(?:(?:project|rootProject)\s*\.\s*)?(?:findProperty|property)\s*\(\s*[\"']([\w.-]+)[\"']\s*\)"
                         r"|(?:project\s*\.\s*)?properties\s*\[\s*[\"']([\w.-]+)[\"']\s*\]"
                         r"|providers\s*\.\s*gradleProperty\s*\(\s*[\"']([\w.-]+)[\"']\s*\)\s*\.\s*"
                         r"(?:get\s*\(\s*\)|orNull|getOrNull\s*\(\s*\)|getOrElse\s*\(\s*(\"[^\"\n]*\"|'[^'\n]*')\s*\))",
                         expr)
        name = (m.group(1) or m.group(2) or m.group(3)) if m else None
        if m and m.group(4):
            default = m.group(4)[1:-1]
    if name:
        if name in where.properties:
            return "value", where.properties[name]
        # Set nowhere read here, and with no default: Gradle's command line
        # may set it (`-Pname=…`, on CI), so whether it is set is not known.
        return ("value", default) if default is not None else ("unset", name)
    m = re.fullmatch(r"(\w+)\s*(?:\[\s*[\"']([\w.-]+)[\"']\s*\]|\.\s*(?:getProperty|get)\s*\(\s*[\"']([\w.-]+)[\"']\s*\))",
                     expr)
    if m:
        found = _loaded(m.group(1), m.group(2) or m.group(3), where, depth)
        if found[0] == "value" or default is None:
            return found
        return "value", default
    if re.fullmatch(r"[A-Za-z_]\w*", expr):
        defined = _defined(where.text, expr)
        if defined:
            return _value_of(defined, where, depth + 1)
    return "unread", ""


def _interpolated(text: str, where: _Where) -> tuple[str, str]:
    """A string with the root's and the module's folders put in for
    `$rootDir` and `${projectDir}`; unread where it names anything else."""
    def put(m: re.Match) -> str:
        name = (m.group(1) or m.group(2)).strip()
        if name in _ROOT_WORDS:
            return str(where.root)
        if name in _MODULE_WORDS:
            return str(where.module)
        if re.fullmatch(r"System\s*\.\s*getProperty\s*\(\s*[\"']user\.home[\"']\s*\)", name):
            return str(Path.home())
        raise LookupError(name)
    try:
        return "value", re.sub(r"\$\{([^}]*)\}|\$([A-Za-z_][\w.]*)", put, text)
    except LookupError:
        return "unread", ""


def _loaded(var: str, key: str, where: _Where, depth: int) -> tuple[str, str]:
    """`key` of the `Properties` that `var` loads from a file: its value,
    or where the file is not, or has no such key."""
    v = re.escape(var)
    m = (re.search(rf"\b{v}\s*\.\s*load\s*\(\s*(?:new\s+)?FileInputStream\s*\(\s*(.+?)\s*\)\s*\)", where.text)
         or re.search(rf"([\w.()\"']+?)\s*\.\s*(?:withInputStream|withReader)\s*\{{[^}}]*?\b{v}\s*\.\s*load\s*\(",
                      where.text)
         or re.search(rf"([\w.()\"']+?)\s*\.\s*(?:inputStream|newInputStream|reader|newReader|bufferedReader)"
                      rf"\s*\(\s*\)\s*\.\s*use\s*\{{[^}}]*?\b{v}\s*\.\s*load\s*\(", where.text)
         or re.search(rf"\b{v}\s*\.\s*load\s*\(\s*([\w.()\"']+?)\s*\.\s*(?:inputStream|newInputStream|reader|newReader"
                      rf"|bufferedReader)\s*\(\s*\)\s*\)", where.text))
    if not m:
        return "unread", ""
    kind, path = _path_of(m.group(1), where, depth + 1)
    if kind != "value":
        return kind, path
    file = Path(path)
    props = _read_properties(file)
    shown = _shown(file, where.root)
    if props is None:
        return "gone", f"in `{shown}`, which is not on this computer"
    if key not in props:
        return "gone", f"in `{shown}`, which has no `{key}`"
    return "value", props[key]


def _path_of(expr: str, where: _Where, depth: int = 0) -> tuple[str, str]:
    """The file a `File` expression names: ("value", an absolute path),
    ("gone", where its name comes from, which is not here), or ("unread", "").
    `file(…)` is the module's, as Gradle's `project.file` takes it, and
    `rootProject.file(…)` the build's."""
    expr = _bare(expr)
    if depth > 4:
        return "unread", ""
    m = re.fullmatch(r"(.+?)\s*\?\s*\.\s*let\s*(?:\{\s*(?:\w+\s*->\s*)?(file|rootProject\s*\.\s*file)\s*\(\s*(?:it|\w+)"
                     r"\s*\)\s*\}|\(\s*::\s*file\s*\))", expr)
    if m:
        expr = f"{m.group(2) or 'file'}({m.group(1)})"
    m = re.fullmatch(r"((?:project\s*\.\s*)?(?:rootProject\s*\.\s*)?)file\s*\((.*)\)", expr, re.S)
    if m and _closing(expr, expr.index("(") + 1) == len(expr) - 1:
        base = where.root if "rootProject" in m.group(1) else where.module
        inner = m.group(2)
    else:
        m = re.fullmatch(r"(?:new\s+)?(?:java\s*\.\s*io\s*\.\s*)?File\s*\(\s*([\w.]+)\s*,\s*(.+)\)", expr, re.S)
        if m and m.group(1) in _ROOT_WORDS + _MODULE_WORDS:
            base = where.root if m.group(1) in _ROOT_WORDS else where.module
            inner = m.group(2)
        elif re.fullmatch(r"[A-Za-z_]\w*", expr) and _defined(where.text, expr):
            return _path_of(_defined(where.text, expr) or "", where, depth + 1)
        else:
            return "unread", ""
    kind, value = _value_of(inner, where, depth + 1)
    if kind != "value":
        return kind, value
    path = Path(os.path.expanduser(value))
    return "value", str(path if path.is_absolute() else (base / path).resolve())


def _shown(path: Path, root: Path) -> str:
    """A path as the output names it: from the root where it is under it."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


# What a signingConfig names besides its keystore, and the words for each.
_SECRETS = (("storePassword", "store password"), ("keyAlias", "key alias"), ("keyPassword", "key password"))


def _secrets(name: str, found: list[tuple[str, str]], text: str) -> list[tuple[str, str, str]]:
    """The passwords and the alias the config `name` sets, as (words,
    expression, statement): in its blocks among `found`, and on a variable
    the text takes it into (`config.storePassword = …`), which comes later."""
    out = []
    for gradle, what in _SECRETS:
        got = None
        for each, inner in found:
            if each == name:
                got = _assignment(inner, gradle) or got
        for var in _CONFIG_VAR.finditer(text):
            m = re.search(rf"\b{re.escape(var.group(1))}\s*\.\s*{gradle}\s*=(?!=)\s*([^\n;]+)", text) \
                if var.group(2) == name else None
            if m:
                got = (m.group(1).strip(), m.group(0).strip())
        if got:
            out.append((what, *got))
    return out


def signing_configs(scan_root: Path, gradle: Path, module: Path,
                    texts: list[tuple[str, str]]) -> dict[str, dict[str, Any]]:
    """The signingConfigs of the app's script and the build code it runs,
    `texts` as (file, text): for each, the file it is in, its `storeFile`
    as written, and whether it signs on this computer (`keystore`: `here`;
    `gone`, with `missing` saying what is not here; `unset`, with
    `property` the Gradle property that names it, set nowhere read here and
    with no default, which Gradle's command line may set; or `unread`).
    `what` is what that says of: the `keystore`, or a password or the
    alias the config names, whose value is not here (`gone`) or not known
    (`unset`), since signing stops without either. A keystore not here is
    said before them. A config with no `storeFile` is left out: the debug
    one is the computer's debug key, which the first debug build makes.

    A `storeFile` inside an `if` in the debug config is left out as well:
    where the `if` does not hold, the debug key signs."""
    props = gradle_properties(gradle, module)
    out: dict[str, dict[str, Any]] = {}
    for file, text in texts:
        where = _Where(gradle, module, props, text)
        found: list[tuple[str, str]] = []
        for m in re.finditer(r"\bsigningConfigs\s*\{", text):
            found += entries(_balanced(text, m.end()) or "")
        for m in _CONFIG_ENTRY.finditer(text):
            inner = _balanced(text, m.end())
            if inner is not None:
                found.append((m.group(1), inner))
        stores = [(name, _assignment(inner, "storeFile"), inner) for name, inner in found]
        for var in _CONFIG_VAR.finditer(text):
            m = re.search(rf"\b{re.escape(var.group(1))}\s*\.\s*storeFile\s*=(?!=)\s*([^\n;]+)", text)
            if m:
                stores.append((var.group(2), (m.group(1).strip(), m.group(0).strip()), ""))
        for name, store, inner in stores:
            if store is None:
                continue
            expr, written = store
            pos = inner.find(written)
            if name == "debug" and pos >= 0 and inner[:pos].count("{") > inner[:pos].count("}"):
                continue
            kind, value = _path_of(expr, where)
            entry: dict[str, Any] = {"name": name, "file": file, "written": written, "keystore": kind,
                                     "what": "keystore"}
            if kind == "value":
                entry["store"] = _shown(Path(value), scan_root)
                entry["keystore"] = "here" if Path(value).is_file() else "gone"
                if entry["keystore"] == "gone":
                    entry["missing"] = f"`{entry['store']}` is not on this computer"
            elif kind == "gone":
                entry["missing"] = f"is named {value}"
            elif kind == "unset":
                entry["property"] = value
            if entry["keystore"] != "gone":
                said = [(what, w, *_value_of(e, where)) for what, e, w in _secrets(name, found, text)]
                worse = next((s for s in said if s[2] == "gone"), None) or (
                    None if kind == "unset" else next((s for s in said if s[2] == "unset"), None))
                if worse:
                    what, w, k, v = worse
                    entry.update(what=what, written=w, keystore=k)
                    if k == "gone":
                        entry["missing"] = f"is named {v}"
                    else:
                        entry["property"] = v
            out[name] = entry
    return out


def signing_default(script: str, whole: str, stext: str,
                    runs: list[tuple[str, str, str | None]]) -> dict[str, str | None] | None:
    """What signs an app's build type that neither its own block nor the one
    it starts from gives a signingConfig, read from its script (`whole`,
    whose build types are those of its `android` block, `stext`) and the
    build code it runs: `{"config": name, "file": file}` where
    `defaultConfig` names one (`name` None where it is not read), and
    `{"config": None, "file": None}` where nothing does, so that AGP builds
    it unsigned. None where a signingConfig is set somewhere else, in a way
    not read here: a flavour, `buildTypes.all { }`, the variant API. A
    block under another kind of module's extension is not the app's."""
    found: dict[str, str | None] = {"config": None, "file": None}
    for file, text, blocks in [(script, whole, stext), *((rel, body, body) for rel, body, _ in runs)]:
        rest = text
        for _, inner, _ in build_type_blocks(blocks)[0]:
            rest = rest.replace(inner, "", 1)
        for m in re.finditer(r"\bdefaultConfig\s*\{", blocks):
            inner = _balanced(blocks, m.end())
            if inner is None or any(_OTHER_MODULE.search(h) for h in _heads(blocks, m.start())):
                continue
            signing = _signing(inner)
            if signing is None:
                continue
            if signing != "set":
                return None
            found = {"config": _config_name(inner), "file": file}
            rest = rest.replace(inner, "", 1)
        for m in re.finditer(r"\bsigningConfig\b", rest):
            if not any(_OTHER_MODULE.search(h) for h in _heads(rest, m.start())):
                return None
    return found


def _unset(variant: dict, facts: Facts) -> dict | None:
    """The build type of a variant that nothing gives a signingConfig, as
    `signing_default` read the places that can: not its block, not the one
    it starts from with `initWith`, not `defaultConfig`, and its chain does
    not reach debug, which AGP gives the debug key. AGP builds it unsigned
    and makes no install task for it. Where a block in that chain sets one
    only in a branch of an `if`, that block's build type (`_in_branch`):
    where the branch is not taken, it is built unsigned. None where any of
    them gives one, a build type androidx.baselineprofile adds, or where it
    is not known."""
    default = (facts.app or {}).get("signing_default")
    if default is None or default["file"] is not None:
        return None
    bt = next((b for b in facts.build_types if b["name"] == variant["build_type"]), None)
    if bt is None or bt.get("signs_like") or _signer(bt["name"], facts.build_types):
        return None
    if _config_of(variant, facts.build_types) is not None:
        return None
    return _in_branch(bt["name"], facts.build_types) or bt


def _unset_words(bt: dict, variant: dict, script: str | None, draft: bool = False) -> str:
    """That a variant is built unsigned, since nothing gives its build type
    a signingConfig, or may be, where `bt` sets one only in a branch of an
    `if`: in the output, or for the draft's evidence."""
    if bt.get("signing") == _SET_IN_BRANCH:
        where = _signing_where(bt, script)
        if draft:
            return (f"{where} sets signingConfig only inside {_branch_said(bt, draft=True)}: where that branch is "
                    "not taken, the APK is unsigned and does not install")
        return (f"It may be built unsigned: {where} sets `signingConfig` only inside {_branch_said(bt)}, and "
                f"where that branch is not taken `{variant['name']}` is unsigned and does not install.")
    none = f"nothing in {script or 'build.gradle'} or the build code it runs gives buildTypes.{bt['name']} a signingConfig"
    if draft:
        return f"{none}: the APK is unsigned and does not install"
    return f"It is built unsigned: {none}, and an unsigned APK does not install."


def _config_of(variant: dict, build_types: list[dict], default: str | None = None) -> str | None:
    """The signingConfig a variant is signed with, by name: its build type's
    own, else the one it starts from with `initWith`; `debug` where the
    chain reaches debug with none, as AGP gives debug the debug key; else
    `default`, the one `defaultConfig` names. Of a build type
    androidx.baselineprofile adds that names none: the one it starts from,
    else the debug build's (#1224). None where it is unsigned or the name
    is not read."""
    bt = next((b for b in build_types if b["name"] == variant["build_type"]), None)
    if not bt:
        return None
    if bt.get("signs_like") and not bt.get("signing"):
        signer = _signer(bt["signs_like"], build_types)
        if signer and signer["signing"] == "set":
            return signer.get("signing_config")
        # The plugin's `debugSigningConfig`: the one the debug build type signs with.
        signer = _signer("debug", build_types)
        return signer.get("signing_config") if signer and signer["signing"] == "set" else "debug"
    signer = _signer(bt["name"], build_types)
    if signer:
        return signer.get("signing_config") if signer["signing"] == "set" else None
    by_name = {b["name"]: b for b in build_types}
    seen: set[str] = set()
    current: dict | None = bt
    while current is not None and current["name"] not in seen:
        if current["name"] == "debug":
            return "debug"
        seen.add(current["name"])
        current = by_name.get(current.get("init_with") or "")
    return default


def _keystore(variant: dict, facts: Facts) -> dict | None:
    """The signingConfig a variant is signed with, as `signing_configs`
    read it, where it names a keystore; None where it names none or is
    not read."""
    name = _config_of(variant, facts.build_types, ((facts.app or {}).get("signing_default") or {}).get("config"))
    return ((facts.app or {}).get("signing_configs") or {}).get(name or "")


def _keystore_words(config: dict, draft: bool = False) -> str:
    """That a variant's keystore, or a password or the alias its config
    names, is not on this computer: in the output, or for the draft's
    evidence."""
    what = config.get("what", "keystore")
    if draft:
        path = what == "keystore" and config.get("store")
        missing = (config["missing"].removesuffix(" is not on this computer").strip("`")
                   if path else config["missing"])
        return (f"signingConfigs.{config['name']} of {config['file']} signs it with a {what} "
                + (f"that is not on this computer, {missing}" if path else f"that {missing}")
                + ": the build stops at signing")
    return (f"It is signed with `{config['name']}`, whose {what} {config['missing']} (`{config['written']}` in "
            f"signingConfigs.{config['name']} of {config['file']}): the build stops at signing.")


def keystore_unread(variant: dict | None, facts: Facts) -> str | None:
    """That a variant is signed with a keystore set in a form not read here,
    or with a keystore, a password or an alias named by a Gradle property
    that nothing read here sets, which Gradle's command line may: whether it
    signs on this computer is not known, and nothing is guessed."""
    config = _keystore(variant, facts) if variant else None
    if not config or config["keystore"] not in ("unread", "unset"):
        return None
    where = f"`{config['written']}` in signingConfigs.{config['name']} of {config['file']}"
    if config["keystore"] == "unset":
        p = config["property"]
        return (f"It is signed with `{config['name']}`, whose {config.get('what', 'keystore')} is named by the Gradle "
                f"property `{p}`, which no gradle.properties here or `ORG_GRADLE_PROJECT_{p}` sets, so it may come "
                f"with `-P{p}=…` on Gradle's command line ({where}): whether the build signs on this computer is "
                "not known.")
    return (f"It is signed with `{config['name']}`, whose keystore is set by {where}, which this does not read: "
            "whether it is on this computer is not known.")


# --- the rest -----------------------------------------------------------------

def devices_attached() -> list[dict[str, Any]] | None:
    """`adb devices -l`, or None when adb is not there to ask.

    Any other failure of adb's — a server that does not answer within the
    timeout, an error of its own — is raised as the RunnerError that says
    so, for `describe` to pass on. It used to be None as well, and the note
    read "adb is not on PATH" over an adb that was there and had timed out.
    The lines are read by the runner's parser, the one `collect` picks a
    device with, so a Linux `no permissions (…)` is that state rather than
    a device in state `no`.
    """
    from .runner import AdbNotFound, _run, is_emulator, parse_devices
    try:
        out = _run(["adb", "devices", "-l"], timeout=30)
    except AdbNotFound:
        return None
    return [{"serial": d["serial"], "state": d["state"],
             "model": d["props"].get("model"), "device": d["props"].get("device"),
             "emulator": is_emulator(d["serial"])}
            for d in parse_devices(out)]


# --- what the app is built from ----------------------------------------------

# What runs in the app measured is its own module and the modules its build
# puts into it: not another app beside it, a JVM tool, or a test module.
# Every module with sources in `allowed` let `mark` propose the DI
# container's start in a demo app's `Application` for the app's.

# `dynamicFeatures += setOf(":feature:a")`, `dynamicFeatures = [':a']`: a
# dynamic feature depends on the app, not the other way round, and runs in it.
_DYNAMIC = re.compile(r"\bdynamicFeatures\s*(?:\+=|=|\.\s*addAll\s*\(|\.\s*add\s*\()\s*(?:\w+\s*\()?\s*\[?([^)\]]*)")
# A dependency by coordinates, `implementation("com.example:ui:1.0")`, or by
# a version catalog's alias, `implementation(libs.example.ui)`.
_COORDINATES = re.compile(
    _CONF + r"""(?:["']([\w.-]+):([\w.-]+)(?::[^"'$\n]*)?["']"""
    r"""|([A-Za-z]\w*)\s*\.\s*([a-z]\w*(?:\s*\.\s*[a-z]\w*)*)(?![\w(]))""")
_CATALOG_LIBRARY = re.compile(r'^\s*([\w.-]+)\s*=\s*(?:"([\w.-]+):([\w.-]+)(?::[^"]*)?"|\{([^}\n]*)\})',
                              re.MULTILINE)
_GROUP = re.compile(r"""(?<![\w.])group\s*=?\s*["']([\w.-]+)["']""")
_ROOT_NAME = re.compile(r"""\brootProject\s*\.\s*name\s*=\s*["']([^"']+)["']""")
# The `application` plugin of a JVM program, as Kotlin's `plugins { }`
# names it: a bare word, where the Android one is `com.android.application`.
_JVM_APPLICATION = re.compile(r"""(?<![\w.$"'-])application(?![\w"'.-])""")


def library_catalog(gradle: Path) -> dict[str, tuple[str, str]]:
    """`libs.<alias>` → (group, name), by the `[libraries]` of the build's
    `gradle/*.versions.toml`: `ui = "com.example:ui:1.0"`, `{ module =
    "com.example:ui" }` or `{ group = "com.example", name = "ui" }`."""
    out: dict[str, tuple[str, str]] = {}
    for toml in sorted((gradle / "gradle").glob("*.versions.toml")):
        try:
            text = toml.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        name = toml.name[:-len(".versions.toml")]
        heads = list(_TOML_TABLE.finditer(text))
        for i, head in enumerate(heads):
            if head.group(1) != "libraries":
                continue
            body = text[head.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)]
            for m in _CATALOG_LIBRARY.finditer(body):
                inner = m.group(4) or ""
                module = re.search(r'\bmodule\s*=\s*"([\w.-]+):([\w.-]+)"', inner)
                group, named = (re.search(rf'\b{k}\s*=\s*"([\w.-]+)"', inner) for k in ("group", "name"))
                found = (m.group(2), m.group(3)) if m.group(2) else module.groups() if module else \
                    (group.group(1), named.group(1)) if group and named else None
                if found:
                    out[f"{name}.{re.sub(r'[-_]', '.', m.group(1))}"] = (found[0], found[1])
    return out


def _top_level(text: str) -> str:
    """A script without what is inside its blocks: a task's `group = "build"`
    is no project's group."""
    out, depth, i = [], 0, 0
    while i < len(text):
        ch = text[i]
        s = _STRING.match(text, i) if ch in "\"'" else None
        if s:
            out.append("" if depth else s.group(0))
            i = s.end()
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(depth - 1, 0)
        elif not depth:
            out.append(ch)
        i += 1
    return "".join(out)


def included_builds(root: Path, gradle: Path) -> list[Path]:
    """The builds the settings file of `gradle` includes with `includeBuild`,
    inside the repository: not the ones `pluginManagement` includes, which
    are build logic and no code of the app's."""
    settings = settings_file(gradle)
    if not settings:
        return []
    text = _strip(settings.read_text(encoding="utf-8", errors="replace"))
    managed = block(text, "pluginManagement")
    if managed:
        text = text.replace(managed, "")
    top = root.resolve()
    out = []
    for written in _INCLUDE_BUILD.findall(text):
        d = Path(os.path.normpath(gradle / written))
        if d.is_dir() and top in d.resolve().parents and settings_file(d):
            out.append(d)
    return out


def _coordinates(build: Path, modules: _Modules) -> dict[tuple[str, str], Path]:
    """The modules of an included build by the coordinates Gradle substitutes
    them for: (group, name), the name the last part of the module's path, the
    group the one its script or the build's root script sets, else Gradle's
    default, the root project's name and the path of the module's parent."""
    settings = settings_file(build)
    named = _ROOT_NAME.search(_strip(settings.read_text(encoding="utf-8", errors="replace"))) if settings else None
    top = _strip(_build_script(build)[1])
    shared = next((m.group(1) for part in (_top_level(top), block(top, "allprojects") or "",
                                           block(top, "subprojects") or "")
                   for m in [_GROUP.search(part)] if m), None)
    out: dict[tuple[str, str], Path] = {}
    for d in modules.dirs(build):
        path = mark.module_name(d, build).strip(":").split(":")
        own = _GROUP.search(_top_level(modules.script(d)))
        group = own.group(1) if own else shared or ".".join([named.group(1) if named else build.name, *path[:-1]])
        out[(group, path[-1])] = d
    return out


def _named_dir(build: Path, name: str, modules: _Modules) -> Path | None:
    """The folder of a project a script names, `:core:data` or
    `projects.core.data`: by the modules of its build, else, for a module
    with no script of its own, the folder its path names."""
    found = modules.names(build).get(name)
    if found or not name.startswith(":"):
        return found
    d = build.joinpath(*name.strip(":").split(":"))
    return d if d.is_dir() else None


def app_modules(root: Path, app_dir: Path, modules: _Modules | None = None) -> tuple[set[Path] | None, str]:
    """The folders of the app module and of every module its build puts
    into it, transitively: a project dependency of a configuration that
    builds into the app (`implementation`, `api`, `runtimeOnly`, a
    flavour's or a build type's, not a test's), written in the module's
    script or in the build code it runs (a convention plugin's
    `add("implementation", project(":x"))`), by path, by accessor or by a
    constant of the build code; the app's dynamic features; and, of the
    builds its settings include, the module a dependency by coordinates or
    by a catalog's alias names, which Gradle substitutes for it.

    None, and why in words, where that is not read: the app has no script,
    or a project dependency is named in a way not read here."""
    modules = modules or _Modules(root)
    gradle = gradle_build_of(root, app_dir)
    coords: dict[tuple[str, str], Path] = {}
    for b in included_builds(root, gradle):
        coords.update(_coordinates(b, modules))
    catalogs: dict[Path, dict[str, tuple[str, str]]] = {}
    kept, todo = {app_dir}, [app_dir]
    while todo:
        d = todo.pop()
        script, _ = _build_script(d)
        if script is None:
            if d == app_dir:
                return None, f"the app module's folder, {mark._rel(d, root)}, has no build script"
            continue
        build = gradle_build_of(root, d)
        whole, code = modules.script(d), modules.code(build)
        applied, _ = applied_scripts(root, build, script, whole)
        texts = [(mark._rel(script, root), whole), *((rel, body) for rel, body, _ in reached(whole, code, applied))]
        names: set[str] = set()
        for rel, text in texts:
            unread: list[str] = []
            names |= project_dependencies(text, code, unread)
            if unread:
                return None, f"`{unread[0]}` in {rel} names a project in a way not read here"
        if d == app_dir:
            for m in _DYNAMIC.finditer(whole):
                names.update(":" + n.lstrip(":") for n in re.findall(r"""["'](:?[\w.:-]+)["']""", m.group(1)))
        deps = {_named_dir(build, n, modules) for n in names}
        if coords:
            catalog = catalogs.setdefault(build, library_catalog(build))
            for _, text in texts:
                for m in _COORDINATES.finditer(text):
                    if _merged(m.group(1) or m.group(2) or m.group(3)):
                        alias = m.group(6) + "." + re.sub(r"\s+", "", m.group(7)) if m.group(6) else ""
                        key = (m.group(4), m.group(5)) if m.group(4) else catalog.get(alias)
                        deps.add(coords.get(key) if key else None)
        for dep in deps:
            if dep is not None and dep not in kept:
                kept.add(dep)
                todo.append(dep)
    return kept, ""


def _jvm_program(whole: str, code: BuildCode | None) -> bool:
    """Whether a module's script applies Gradle's `application` plugin, itself
    or through the build code it runs: a program of the JVM, which never
    runs on a phone."""
    if _JVM_APPLICATION.search(block(whole, "plugins") or "") or "application" in _applied(whole, code):
        return True
    return code is not None and any("application" in _applied(body, code) for _, body, _ in reached(whole, code))


# Why a module with sources is not in the draft's `allowed`, in the order
# they are told.
_LEFT_OUT = ("other applications", "JVM programs (the `application` plugin)",
             "test modules (`com.android.test`)", "not dependencies of the app")
_NAMED_MAX = 6


def drafted_allowed(root: Path, gradle: Path, facts: Facts) -> list[str]:
    """`instrumentation.allowed` as `scan` drafts it: the app module and
    the modules it depends on (`app_modules`), with a note that names each
    module with sources left out, by why: another application, a JVM
    program, a test module, a module the app does not depend on. Where the
    app or what it depends on is not read, every module with sources but
    test modules and build logic, as `allowed_paths` has them, and a note
    that says why.

    A module the app depends on that gets no line, its sources outside
    `src/` in a folder no script read here names, is named in a note of its
    own, with the `apply from:` not read where its script has one: it was
    left out without a word, and `mark` refused a path no one saw left out
    (#1444)."""
    modules = _Modules(root)
    app = facts.app
    kept, why = app_modules(root, root / app["dir"], modules) if app else (None, "no app module was found")
    tests = test_modules(root, gradle)
    entries, left, unplaced = _allowed(root, gradle, kept, tests)
    if kept is None or app is None:
        facts.notes.append("instrumentation.allowed holds every module here with sources, but test modules and "
                           f"build logic: {why}, so which modules the app is built from is not read")
        return entries
    if left:
        _tell_left(root, left, tests, modules, app, facts)
    if unplaced:
        _tell_unplaced(root, unplaced, facts)
    return entries


def _tell_left(root: Path, left: list[Path], tests: set[str], modules: _Modules, app: dict[str, Any],
               facts: Facts) -> None:
    """The note of `drafted_allowed` that names the modules left out as code
    the app does not run, by why."""
    told: dict[str, list[str]] = {}
    for d in left:
        rel = mark._rel(d, root)
        whole = modules.script(d)
        code = modules.code(gradle_build_of(root, d)) if whole else None
        at = 2 if rel in tests else 0 if modules.kind(d) == "application" else \
            1 if whole and _jvm_program(whole, code) else 3
        told.setdefault(_LEFT_OUT[at], []).append(rel)
    groups = [f"{reason}: " + ", ".join(names[:_NAMED_MAX])
              + (f" and {len(names) - _NAMED_MAX} more" if len(names) > _NAMED_MAX else "")
              for reason in _LEFT_OUT if (names := told.get(reason))]
    facts.notes.append(f"instrumentation.allowed holds the app module, {app['module']}, and the modules it "
                       "depends on, as the build scripts say. Left out, as code the app does not run: "
                       + "; ".join(groups))


def _tell_unplaced(root: Path, unplaced: list[Path], facts: Facts) -> None:
    """The note of `drafted_allowed` that names the modules the app depends
    on that got no line, `_allowed`'s `unplaced`, with the `apply from:` of
    their scripts that were not read."""
    unread: list[str] = []
    for d in unplaced:
        script, text = _build_script(d)
        unread += applied_scripts(root, gradle_build_of(root, d), script, _strip(text))[1]
    names = [mark._rel(d, root) for d in unplaced]
    one = len(names) == 1
    its = "its" if one else "their"
    facts.notes.append(
        f"instrumentation.allowed has no line for {', '.join(names)}, though the app depends on "
        f"{'it' if one else 'them'}. Left out, as {its} sources are outside src/, in a folder no build script "
        "read here names" + (f"; not read: {'; '.join(unread)}" if unread else "")
        + f". Add {its} folders to instrumentation.allowed by hand to have markers there")


# The source sets of a module that are built into the Android app: `main`,
# and a Kotlin Multiplatform module's `commonMain` and `androidMain`. Another
# target's, `iosMain`, `jvmMain` or `desktopMain`, never runs on a phone, and
# a test's never runs in the app.
_APP_SOURCE_SETS = ("main", "commonMain", "androidMain")


def allowed_paths(root: Path, gradle: Path | None = None, only: set[Path] | None = None) -> list[str]:
    """`instrumentation.allowed` as globs over the modules that have sources:
    every one, or the folders in `only`, the modules the app is built from
    (`app_modules`). Test modules, `buildSrc` and build logic never.

    One line per top-level tree rather than one per module: a project with
    a hundred modules under `feature/` gets `feature/*/src/main`, which is
    what a person writes. A glob stands only where every module with sources
    it covers is in: one that would also cover a module left out, a test
    module beside the app's libraries, gives way to a line for each module
    that is in. The modules of the app's Gradle build, `gradle`, the root's
    by default, each glob from the root: a build in `android/` gets
    `android/feature/*/src/main`, and a submodule's example beside it is not
    the app's code (#1003).

    A Kotlin Multiplatform module has its lines for the source sets built
    into the Android app, `src/commonMain` and `src/androidMain`, each globbed
    the same way (`feature/*/src/commonMain`); its other targets' source
    sets, `iosMain` or `desktopMain`, are in no line.

    A folder a module's script names for its `main` sources outside
    `src/main`, `java.srcDirs("src")` in a project laid out the older way,
    is a line of its own where sources are in it (#1101): the library with
    most of an app's code kept it in `src/`, which `domains` counts and no
    `src/main` glob covers.

    The module at the root of the Gradle build, an app with its
    `src/main` beside `settings.gradle`, is one too, where a build script
    is there: its files have nothing before `src`, which read as no
    `src/main`, and with any library beside it the draft kept `mark` out of
    the app's own `onCreate` (#1161).
    """
    return _allowed(root, gradle, only)[0]


def _allowed(root: Path, gradle: Path | None, only: set[Path] | None,
             tests: set[str] | None = None) -> tuple[list[str], list[Path], list[Path]]:
    """`allowed_paths`, the folders of the modules with sources it leaves
    out, but `buildSrc` and build logic: test modules, and the modules not
    in `only`; and the folders of the modules in `only` it has no line for
    though they have sources outside their `src/`, in a folder no script
    read here names (`unplaced`, #1444). `tests`: `test_modules`, where it
    was read."""
    gradle = gradle or root
    base = Path(mark._rel(gradle, root)).parts if gradle != root else ()
    tests = test_modules(root, gradle) if tests is None else tests
    logic: dict[tuple[str, ...], bool] = {}
    named = _source_folders(root, gradle)
    # As parts from the build's folder; one outside it, `..` first, matches no file.
    wanted = None if only is None else {Path(os.path.relpath(d, gradle)).parts for d in only}
    # Each glob with whether each module it covers is in, and the line of
    # each module that is.
    under: dict[str, dict[tuple[str, ...], bool]] = {}
    lines: set[str] = set()
    left: set[tuple[str, ...]] = set()
    placed: set[tuple[str, ...]] = set()
    unread: set[tuple[str, ...]] = set()
    owner: dict[Path, tuple[str, ...] | None] = {}
    for path in source_files(gradle):
        parts = path.relative_to(gradle).parts
        i = parts.index("src") if "src" in parts else None
        if i is not None and len(parts) > i + 2 and parts[i + 1] in _APP_SOURCE_SETS:
            module, kept_set = parts[:i], parts[i + 1]
            entry = "/".join([*base, *module, "src", kept_set])
            glob: str | None = "/".join([*base, *module[:1], *["*"] * (len(module) - 1), "src", kept_set])
        else:
            folder = next((d for d in named if d in path.parents), None)
            if folder is None:
                if wanted is not None:
                    module = _module_of(path.parent, gradle, owner)
                    if module is not None and module in wanted and path.parts[len(gradle.parts) + len(module)] != "src":
                        unread.add(module)
                continue
            module, entry, glob = named[folder], "/".join(base + folder.relative_to(gradle).parts), None
        if module not in logic:
            found, script = _build_script(gradle.joinpath(*module))
            # The root with no script of its own is no module: a `src/main`
            # there is no Android code (#1161).
            logic[module] = module[:1] == ("buildSrc",) or bool(_BUILD_LOGIC.search(_strip(script))) \
                or (not module and found is None)
        test = ("/".join(base + module) or ".") in tests
        keep = not logic[module] and not test and (wanted is None or module in wanted)
        if glob:
            under.setdefault(glob, {})[module] = keep
        if keep:
            lines.add(entry)
            placed.add(module)
        elif not logic[module]:
            left.add(module)
    for glob, covered in under.items():
        if all(covered.values()):
            kept_set = glob.rsplit("/", 1)[1]
            lines -= {"/".join([*base, *m, "src", kept_set]) for m in covered}
            lines.add(glob)
    unplaced = sorted(gradle.joinpath(*m) for m in unread - placed
                      if m[:1] != ("buildSrc",) and ("/".join(base + m) or ".") not in tests
                      and not _BUILD_LOGIC.search(_strip(_build_script(gradle.joinpath(*m))[1])))
    return sorted(lines), sorted(gradle.joinpath(*m) for m in left), unplaced


def _module_of(folder: Path, gradle: Path, owner: dict[Path, tuple[str, ...] | None]) -> tuple[str, ...] | None:
    """The module a folder of `gradle`'s build is in, as parts from it: the
    nearest folder up with a build script. None for the build's own folder
    with none. `owner` keeps each folder asked."""
    if folder not in owner:
        if any((folder / name).is_file() for name in ("build.gradle.kts", "build.gradle")):
            owner[folder] = folder.relative_to(gradle).parts
        else:
            owner[folder] = None if folder == gradle else _module_of(folder.parent, gradle, owner)
    return owner[folder]


def _source_folders(root: Path, gradle: Path) -> dict[Path, tuple[str, ...]]:
    """The folders each module's script, or a script it applies with `apply
    from:`, names for its `main` sources, but the ones under its `src/main`:
    folder → the module, as parts from
    `gradle`. The outer first, so a file in two is counted under the one
    that holds the other."""
    out: dict[Path, tuple[str, ...]] = {}
    for script in mark.build_scripts(gradle):
        module = script.parent.relative_to(gradle).parts
        for folder in mark.source_sets(script, root).get("main", mark.SourceSet()).sources:
            try:
                rel = folder.relative_to(gradle).parts
            except ValueError:
                continue
            if rel[len(module):len(module) + 2] != ("src", "main"):
                out.setdefault(folder, module)
    return dict(sorted(out.items(), key=lambda item: (len(item[0].parts), item[0])))


def _app_and_variants(root: Path, facts: Facts, chosen: dict[str, Any] | None = None,
                      modules: _Modules | None = None) -> BuildCode:
    """The app module, its flavours and build types, and the variants they
    make, with what of them the project's build code sets (#816), the root
    build script's `ext` (#1004) and the source sets' own manifests (#1006).
    The build code it read, of the app's Gradle build, for the rest of
    `describe` to read with. Of the candidate given, or of the first of
    `app_candidates`; where the others are applications that merge a
    library's launcher, a note names them with their packages (#1100)."""
    modules = modules or _Modules(root)
    others: list[dict[str, Any]] = []
    if chosen is None:
        found = app_candidates(root, facts, modules)
        if found:
            _say_chosen(root, facts, found)
            chosen, others = found[0], found[1:]
    at = len(facts.notes)
    facts.app = app_module(root, facts, chosen) if chosen else None
    gradle = gradle_dir(root, facts.app)
    whole = ""
    if facts.app and facts.app.get("build_script"):
        whole = _strip((root / facts.app["build_script"]).read_text(encoding="utf-8", errors="replace"))
    stext = android_block(whole)
    code = modules.code(gradle)
    script = (facts.app or {}).get("build_script") or "build.gradle"
    applied_at: dict[str, int] = {}
    applied, unread_applied = applied_scripts(root, gradle, root / script if whole else None, whole, applied_at)
    if applied and facts.app:
        # For the page to read the repository again when one changes.
        facts.app["applied"] = [rel for rel, _ in applied]
    if unread_applied:
        facts.notes.append(f"{script} applies scripts this does not read: " + "; ".join(unread_applied)
                           + ". What they set of flavours and build types is not in the variants below")
    flavors, dims = module_flavors(whole, stext, code, script, facts.notes, applied, applied_at)
    facts.flavors = flavors
    runs = reached(whole, code, applied) if whole else []
    # In its script, or in the build code it runs: a convention plugin, or a
    # script it applies with `apply from:` (#1146).
    plugin, plugin_from = gets_baseline_profile(whole, runs, catalog_aliases(gradle), script) \
        if whole else (False, None)
    if facts.app and plugin:
        facts.app["plugins"] = [BASELINE_PROFILE]
        if plugin_from:
            facts.app["baseline_profile_from"] = plugin_from
    coded, unread_types = coded_build_types(runs, script)
    facts.build_types = build_types_of(stext, plugin, coded)
    if facts.app and whole:
        facts.app["signing_configs"] = signing_configs(root, gradle, (root / script).parent,
                                                       [(script, whole), *((rel, body) for rel, body, _ in runs)])
        default = None if unread_applied else signing_default(script, whole, stext, runs)
        if default is not None:
            facts.app["signing_default"] = default
    if facts.app:
        id_text, id_where = applied_application_id(facts.app, whole, applied, applied_at) or (whole, script)
        settle(facts.app, "application_id", code, id_text, f"defaultConfig of {id_where}")
        default_application_id(facts.app, whole, script, runs)
    for bt in facts.build_types:
        where = (bt.get("set_in") or {}).get("application_id_suffix_expr") or script
        settle(bt, "application_id_suffix", code, whole, f"buildTypes.{bt['name']} of {where}")
    if unread_types and facts.app:
        # For the draft too: the mapping and the package it names stand on them.
        facts.app["build_types_unread"] = unread_types
    if unread_types:
        facts.notes.append("the project's build code configures build types in a way not read here: "
                           + "; ".join(unread_types) + ". What the variants below say of debuggable, "
                           "minified and the package may be incomplete")
    flags = [u for bt in facts.build_types if inherited(bt, facts.build_types, "debuggable") is not True
             for u in bt.get("unread_flags") or []]
    if flags:
        facts.notes.append("set to something not read here: " + "; ".join(flags)
                           + ". The variants below take AGP's default for it, which that may change")
    for f in facts.flavors:
        for key in _GRADLE_KEY:
            settle(f, key, code, whole, f"productFlavors.{f['name']} of {script}")
    manifests = profileable_source_sets(root, facts.app)
    for bt in facts.build_types:
        if bt["name"] in manifests:
            bt["profileable_manifest"] = manifests[bt["name"]]
    facts.variants = variants_of(facts.app, facts.flavors, facts.build_types, dims, manifests)
    _variants_built(facts, whole, script, runs, code, applied)
    if facts.flavors and flavor_combinations(facts.flavors, dims) is None:
        facts.notes.append("the flavours span several dimensions and flavorDimensions could "
                           "not be read, so no variant is named: `./gradlew :app:tasks --all` "
                           "lists them")
    unread = list(dict.fromkeys(u for v in facts.variants for u in v.get("unread") or []))
    if unread and facts.app:
        base = facts.app.get("application_id") or "<the applicationId>"
        facts.notes.append(
            "what decides the package is set where this does not read it: " + "; ".join(unread)
            + f". The variants that take it install under a name not shown here — on a phone, "
              f"`adb shell pm list packages {base}` lists the installed ones")
    if chosen and others and any(c.get("launcher_from") for c in [chosen, *others]):
        facts.notes.insert(at, _several_apps(root, facts, chosen, others, modules))
    return code


def _packages(variants: list[dict[str, Any]]) -> list[str]:
    """What an app's variants install as, each once, in order."""
    return sorted({v["application_id"] for v in variants if v.get("application_id")})


def _several_apps(root: Path, facts: Facts, chosen: dict[str, Any], others: list[dict[str, Any]],
                  modules: _Modules) -> str:
    """The application modules that can be the app, each with the packages
    its variants install as, and which one is read and why: the note, with
    the others kept in `facts.app["others"]` (#1100)."""
    rows = []
    for c in others:
        sub = Facts(root=str(root))
        _app_and_variants(root, sub, c, modules)
        rows.append({"module": c["module"], "dir": c["rel"], "packages": _packages(sub.variants)})
    assert facts.app is not None
    facts.app["others"] = rows

    def words(module: str, rel: str, packages: list[str]) -> str:
        return (f"{module} ({rel}), installing as " + ", ".join(f"`{p}`" for p in packages)
                if packages else f"{module} ({rel}), whose packages are not read")
    merged = sorted({c["launcher_from"] for c in [chosen, *others] if c.get("launcher_from")})
    lead = ""
    if merged:
        lead = (f" (the library {merged[0]} declares it" if len(merged) == 1
                else f" (the libraries {', '.join(merged)} declare one") + ", and the manifest merger puts it in theirs)"
    return (f"several application modules have a launcher Activity{lead}: "
            + "; ".join([words(chosen["module"], chosen["rel"], _packages(facts.variants))]
                        + [words(r["module"], r["dir"], r["packages"]) for r in rows])
            + f". {chosen['module']} is read: {_why_read(chosen, others[0], root)}. The draft below measures "
              f"it; to measure another, change project.package to one of its packages, and the draft's "
              f"{chosen['rel']}/ paths to its folder")


def _own_filters(whole: str, script: str, applied: list[tuple[str, str]] | tuple[()],
                 keys: tuple[str, ...]) -> list[tuple[str, str, dict[str, Any]]]:
    """The variant filters of a module's script that set one of `keys`, and
    those of the scripts it applies with `apply from:`, which Gradle runs
    against the module as if they were written in it (#1226): (the text it
    is in, its file, the filter)."""
    return [(text, where, f) for text, where in [(whole, script), *((t, rel) for rel, t in applied)]
            for f in variant_filters(text) if _touched(f["stmts"]) & set(keys)]


def _filters_in(found: list[tuple[str, str, dict[str, Any]]]) -> str:
    """Filters in words, by the file each is in: `beforeVariants in
    app/build.gradle and variantFilter in variants.gradle`."""
    by: dict[str, list[str]] = {}
    for _, where, f in found:
        by.setdefault(where, []).append(f["kind"])
    return " and ".join(" and ".join(dict.fromkeys(kinds)) + f" in {where}" for where, kinds in by.items())


def _not_applied(runs: list[tuple[str, str, str | None]],
                 applied: list[tuple[str, str]] | tuple[()]) -> list[tuple[str, str, str | None]]:
    """The build code a module's script runs less the scripts it applies with
    `apply from:`, which are read as its own: what those apply or call stays."""
    own = set(applied)
    return [r for r in runs if not (r[2] == APPLY_FROM and (r[0], r[1]) in own)]


def _variants_built(facts: Facts, whole: str, script: str,
                    runs: list[tuple[str, str, str | None]], code: BuildCode | None = None,
                    applied: list[tuple[str, str]] | tuple[()] = ()) -> None:
    """The app's variants less those its script turns off, which gradle
    does not build (#1074). A variant a condition not read decides stays,
    and the note says so; so does a filter in the build code the script
    runs, which is not read, and one in an `if` not read (#1147). A filter
    in a script it applies with `apply from:` is its own (#1226).

    A filter in an `if` on a Gradle property is read as in the benchmark
    module's script (`_module_filters`, #1104): one that runs only where the
    property is passed runs in no build the draft starts, and the variants
    one turns off where it is not passed exist with it: `needs` says which,
    and the draft passes it."""
    app = facts.app
    if not app:
        return
    texts = [whole, *(t for _, t in applied), *(code.texts.values() if code else ())]
    found_in = _own_filters(whole, script, applied, ("enable",))
    first, cut_by, stopped = _gated_off([(text, f) for text, _, f in found_in], texts)
    running = [(text, where, g) for k, (text, where, f) in enumerate(found_in) if k not in stopped
               for g in _guarded(text, [f], texts)]
    found = turned_off(whole, facts.variants, filters=[f for _, _, f in running])
    by = _filters_in(running)
    cut: set[str] = set()
    for k in cut_by:
        alone = turned_off(whole, facts.variants, filters=_guarded(found_in[k][0], [found_in[k][2]], texts))
        cut |= set(alone["off"]) | set(alone["unsure"])
    if cut and first:
        app["needs"] = {"property": first["property"], "value": first["value"], "if": first["if"],
                        "by": _filters_in([found_in[k] for k in cut_by]),
                        "variants": [v["name"] for v in facts.variants if v["name"] in cut]}
    tasks = f"`./gradlew {'' if app['module'] == ':' else app['module']}:tasks --all` lists those that are"
    if found["off"]:
        app["variants_off"] = {"names": found["off"], "by": by}
        facts.variants = [v for v in facts.variants if v["name"] not in found["off"]]
    if found["unsure"]:
        facts.notes.append(f"{by} turns variants off by a condition not "
                           "read here, " + "; ".join(f"`{u}`" for u in found["unread"]) + ": "
                           + ", ".join(found["unsure"][:6]) + (" …" if len(found["unsure"]) > 6 else "")
                           + f" may not be built — {tasks}")
    coded = _coded_filters(_not_applied(runs, applied), script, ("enable",))
    if coded:
        facts.notes.append("; ".join(coded) + ", decides which variants are built in a way not read "
                           f"here: the variants below may include some that are not — {tasks}")


def _coded_filters(runs: list[tuple[str, str, str | None]], script: str,
                   keys: tuple[str, ...], left: set[tuple[str, int]] = frozenset()) -> list[str]:
    """The build code a script runs that turns variants off, in words:
    `beforeVariants in X, which the plugin y that script applies runs`. Not
    read: a convention plugin is applied to modules of every kind, and
    which of them its filter is for is not in its text. Less those `left`
    names by their file and where they are in it, read elsewhere."""
    out = []
    for rel, body, via in runs:
        kinds = [f["kind"] for f in variant_filters(_strip(body))
                 if _touched(f["stmts"]) & set(keys) and (rel, f["at"]) not in left]
        if kinds:
            out.append(" and ".join(dict.fromkeys(kinds)) + f" in {_run_by(rel, via, script)}")
    return list(dict.fromkeys(out))


def _run_by(rel: str, via: str | None, script: str) -> str:
    """A file of build code a script runs, in words: `X, which the plugin y
    <script> applies runs`, `X, which `apply from:` in <script> runs`."""
    return f"{rel}, which {_how(via, script)} runs"


def module_flavors(whole: str, stext: str, code: BuildCode, script: str, notes: list[str],
                   applied: list[tuple[str, str]] | tuple[()] = (),
                   at: dict[str, int] | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """A module's flavours and their dimensions: those its script declares
    and those the scripts it applies with `apply from:` declare (`applied`),
    merged as Gradle runs them, where the `apply from:` stands (`at`, #1226);
    else those the build code it runs registers for it.

    A flavour from the build code or an applied script says where (`from`)
    and how the script reaches it (`via`, the plugin it applies,
    `APPLY_FROM` for an applied script, None for a call of its own).
    Flavours registered in a way not read are said in `notes`, and the
    variants have none: a guess would be a variant no build has.
    """
    flavors = flavors_of(stext, code)
    dims = flavor_dimensions(stext) or _enum_names(stext, code) or []
    if flavors is None:
        notes.append(f"productFlavors in {script} registers its flavours in a loop this does not "
                     f"read, so the variants below have none: `./gradlew :app:tasks --all` lists them")
        return [], dims
    own = re.search(r"\b(?:productFlavors|flavorDimensions)\b", whole)
    parts: list[tuple[int, str | None, list[dict[str, Any]], list[str]]] = \
        [(own.start() if own else -1, None, flavors, dims)]
    for rel, text in applied:
        body = android_block(text)
        if block(body, "productFlavors") is None and not flavor_dimensions(body):
            continue
        found = flavors_of(body, code)
        if found is None:
            notes.append(f"productFlavors in {rel}, which `apply from:` in {script} runs, registers its "
                         "flavours in a loop this does not read, so the variants below may lack flavours: "
                         "`./gradlew :app:tasks --all` lists them")
            continue
        parts.append(((at or {}).get(rel, 0), rel, found, flavor_dimensions(body) or _enum_names(body, code) or []))
    if len(parts) > 1:
        return _merged_flavors(sorted(parts, key=lambda p: p[0]), script)
    if flavors or block(stext, "productFlavors") is not None:
        return flavors, dims
    for rel, body, via in _not_applied(reached(whole, code, applied), applied):
        if block(body, "productFlavors") is None:
            continue
        found = flavors_of(body, code)
        how = _how(via, script)
        if not found:
            notes.append(f"productFlavors in {rel}, which {how} runs, is not read here, so the "
                         f"variants below may lack flavours: `./gradlew :app:tasks --all` lists them")
            return [], dims
        for f in found:
            f.setdefault("from", f"in {rel}")
            f.setdefault("file", rel)
            f["via"] = how
        return found, flavor_dimensions(body) or _enum_names(body, code) or dims
    return [], dims


def _merged_flavors(parts: list[tuple[int, str | None, list[dict[str, Any]], list[str]]],
                    script: str) -> tuple[list[dict[str, Any]], list[str]]:
    """The flavours and dimensions of a module's script (file None) and of
    the scripts it applies, as one. A flavour the module's script declares
    is its own, first; one only an applied script declares says the file.
    What two of them set of one flavour, and the dimensions, are taken in
    the order Gradle runs them, `parts`' order: the later sets over the
    earlier."""
    flavors: dict[str, dict[str, Any]] = {}
    for _, rel, found, _ in sorted(parts, key=lambda p: p[1] is not None):
        for f in found:
            if f["name"] not in flavors:
                flavors[f["name"]] = {"name": f["name"]} | (
                    {"from": f"in {rel}", "file": rel, "via": _how(APPLY_FROM, script)} if rel else {})
    dims: list[str] = []
    for _, rel, found, found_dims in parts:
        dims += [d for d in found_dims if d not in dims]
        for f in found:
            had = flavors[f["name"]]
            for key, value in f.items():
                if key not in had or (value is not None and value is not False):
                    had[key] = value
            for key in _GRADLE_KEY:
                if f.get(key) is None and not f.get(key + "_expr"):
                    continue
                if f.get(key) is not None:
                    for gone in ("_expr", "_written"):
                        had.pop(key + gone, None)
                if rel and had.get("file") != rel:
                    had[key + "_from"] = f"set in {rel}"
                else:
                    had.pop(key + "_from", None)
    return list(flavors.values()), dims


# More tasks than this is a list nobody picks from: a large Kotlin app whose
# flavours all install as one package had twelve.
INSTALL_TASKS_SHOWN = 3


def to_install(variant: dict, package: str | None) -> bool:
    """Whether `variant` is a build to put on the phone for a recording of
    `package`: it installs as that package; it is not debuggable, since a
    debug build runs slower and differently than the one measured; it is not
    the `nonMinified…` build androidx.baselineprofile makes to generate
    profiles, whose code R8 never touched; and its package was read whole,
    since with a part not read its name here is not the one it has."""
    return (bool(package) and variant.get("application_id") == package
            and variant.get("debuggable") is not True and not for_profiles(variant)
            and not variant.get("unread"))


def install_task(app: dict, variant: dict) -> str:
    """The gradle task that installs `variant` of the app module `app`:
    `:app:installPlayBenchmark`, or `:installRelease` for an app module at
    the root of its build."""
    module = app["module"]
    return f"{'' if module == ':' else module}:install{_cap(variant['name'])}"


@dataclass(frozen=True)
class Install:
    """A build to put on the phone for a recording, and the words that do it.

    `task` installs it (`install_task`). `unsigned` is what `scan` says of
    the build where it may come out unsigned on this computer
    (`unsigned_said`), None where it is signed. A phone installs no APK that
    is not signed, and AGP makes no install task for such a build: the bare
    task is one `./gradlew` does not have. So `line`, what follows
    `./gradlew`, is the task alone for a signed build, and for one that may
    be unsigned the task with the four arguments that sign it with this
    computer's debug key (`runner.signing_args`), quoted as a shell reads
    them. The setup page, the last line of `mark --apply`, the stop of
    `collect` and the report all give it from here, so a person copies the
    same words from each (#1214). Beside a line with the arguments they say
    what the arguments assume, from here too: that the debug key takes the
    place of any key the build script signs with (`DEBUG_KEY_SAID`), and,
    where the keystore they name is not on this computer, how it gets made
    (`no_debug_key`).

    `guess` is said where the build is one of more than anyone picks from,
    all installing as the package, and nothing in the project says which of
    them is measured (`guess_said`): every place that names the build says
    it is a guess, in these words (#1215)."""

    task: str
    unsigned: str | None = None
    guess: str | None = None

    @property
    def line(self) -> str:
        return shlex.join([self.task, *signing_args()]) if self.unsigned else self.task


# What the four arguments of an install line do, said beside it. They sign
# with the debug key wherever the build script names another key, so a phone
# that holds the app signed with the script's key refuses the build.
DEBUG_KEY_SAID = (
    "the four `-P` arguments sign the build with this computer's debug key, since its build script may not sign "
    "it on this computer; where the script does sign it here, the debug key takes the place of the script's own "
    "key, and a phone that has the app signed with another key refuses the build "
    "(`INSTALL_FAILED_UPDATE_INCOMPATIBLE`) until the app is uninstalled, which deletes its data")


def no_debug_key(line: str) -> str | None:
    """Where the keystore the signing arguments of an install line name
    (`Install.line`, or a line `report.json` kept) is not on this computer:
    how it gets made, to do before the command. None where it is there, or
    where the line names none."""
    try:
        words = shlex.split(line)
    except ValueError:
        return None
    flag = f"-P{SIGNING[0]}="
    store = next((Path(w.removeprefix(flag)) for w in words if w.startswith(flag)), None)
    if store is None or store.exists():
        return None
    return (f"this computer has no debug key yet: `{store}` is not there, and the first debug build makes it, "
            "so build any debug variant once first")


def install_of(facts: Facts, variant: dict) -> Install:
    """How `variant` of the app `facts` read is put on the phone."""
    return Install(install_task(facts.app, variant), unsigned_said(variant, facts))


def guess_said(app: dict, chosen: dict, among: list[dict], package: str) -> str:
    """That `chosen` is a guess, of the builds `among` that all install as
    `package`: why this one, and how to list the others. A flavour marked
    `isDefault` is the one Android Studio builds, so the guess takes it; with
    none marked, the first by name, and the words say a mark makes the
    choice (#1215)."""
    types = {v["build_type"] for v in among}
    of = f" `{next(iter(types))}`" if len(types) == 1 else ""
    marked = chosen.get("default_flavors") or []
    why = ((f"the one of the flavour{'s' if len(marked) > 1 else ''} `isDefault = true` marks") if marked
           else "the first by name")
    module = app["module"]
    listed = f"`./gradlew {'' if module == ':' else module}:tasks --group install` lists the others"
    return (f"a guess: {len(among)}{of} builds install as `{package}`, and nothing in the project says which "
            f"one you measure, so this is {why}; {listed}"
            + ("" if marked else ", and a flavour marked `isDefault = true` is named first"))


def install_tasks(root: Path, package: str | None, facts: Facts | None = None) -> list[str]:
    """The gradle tasks of the builds `installs` names, in its order."""
    return [found.task for found in installs(root, package, facts)]


def installs(root: Path, package: str | None, facts: Facts | None = None) -> list[Install]:
    """The builds `to_install` for `package`, the one the config measures
    first, each with how it is put on the phone (`Install`). In launch and
    command modes `collect` records the build on the phone, and a change to
    the code reaches a recording only through one of these; which of them
    is on the phone is not written anywhere this can read. They are ranked
    as `preferred` ranks the variants, on the reading `describe` starts
    from, benchmark modules included (`_app_and_benchmarks`): the builds of
    the flavour a benchmark module runs against come before the others, and
    the first is the variant `ready.measured` names, which the setup page
    names too. `facts` is `describe`'s reading where the caller has it.
    Where more than INSTALL_TASKS_SHOWN install as the package, only those
    of the best build type, as `_rank` orders them, and of those, where
    still more, the ones a benchmark module runs against. Where still more
    do, the first of them alone, which is the variant `ready.measured`
    names, with `guess` saying so: the setup page named it while the lines
    named none (#1215). None where nothing installs as the package, or where
    the app module or its applicationId cannot be read: the caller says it
    in words."""
    if not package:
        return []
    if facts is None:
        facts = _app_and_benchmarks(root)
    if not facts.app:
        return []
    found = _to_name(facts, package)
    if len(found) > INSTALL_TASKS_SHOWN:
        chosen = min(found, key=_rank)
        return [replace(install_of(facts, chosen), guess=guess_said(facts.app, chosen, found, package))]
    return [install_of(facts, v) for v in sorted(found, key=_rank)]


def _to_name(facts: Facts, package: str) -> list[dict]:
    """The variants `installs` names, or guesses one of where they are more
    than INSTALL_TASKS_SHOWN: those `to_install` for `package`, narrowed to
    the build type to measure on, then to those a benchmark module runs
    against, while they are still more."""
    found = [v for v in facts.variants if to_install(v, package)]
    # Too many: those of the build type to measure on, then those a
    # benchmark module runs against, while they are more than anyone picks
    # from. The plugin's build types doubled what installs as one package,
    # and three flavours that installed as the store's named their release
    # builds before it and nothing after.
    for narrow in (lambda v: _rank(v)[0], lambda v: not v.get("benchmarked")):
        if len(found) > INSTALL_TASKS_SHOWN:
            best = min(map(narrow, found))
            found = [v for v in found if narrow(v) == best]
    return found


def guessed_among(facts: Facts, package: str) -> list[dict]:
    """The variants `installs` guesses one of, where it guesses: more than
    INSTALL_TASKS_SHOWN, all installing as `package`, with nothing in the
    project to choose between them. None where it names them all, or where
    `facts` has no app."""
    if not package or not facts.app:
        return []
    found = _to_name(facts, package)
    return found if len(found) > INSTALL_TASKS_SHOWN else []


def built_apks(root: Path, app: dict[str, Any] | None) -> dict[str, list[Path]]:
    """The APKs this computer has built of the app module `app`, by the
    variant AGP names in the `output-metadata.json` it writes beside them:
    under `build/outputs/apk`, where `assemble…` puts them, and
    `build/intermediates/apk`, where Android Studio's Run does. Only files
    that are there; a metadata file that does not read adds none."""
    module = (app or {}).get("dir") or ""
    build = root / module / "build" if module not in ("", ".") else root / "build"
    out: dict[str, list[Path]] = {}
    for where in ("outputs/apk", "intermediates/apk"):
        folder = build / where
        if not folder.is_dir():
            continue
        for meta in sorted(folder.rglob("output-metadata.json")):
            try:
                data = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            name = data.get("variantName") if isinstance(data, dict) else None
            if not isinstance(name, str):
                continue
            for element in data.get("elements") or []:
                file = element.get("outputFile") if isinstance(element, dict) else None
                if isinstance(file, str) and (meta.parent / file).is_file():
                    out.setdefault(name, []).append(meta.parent / file)
    return out


# Where a script or the build code sets the applicationId, in any form: a
# string read already, an expression, `defaultConfig.applicationId = …`,
# `applicationId.set(…)`. A read of it, `variant.applicationId.get()`, sets
# nothing.
_SETS_ID = re.compile(
    r"(?<![\w.])applicationId\s*(?:=(?!=)|\(\s*\S)|(?<![\w.])applicationId[ \t]+[\"'\w]"
    r"|\.\s*applicationId\s*(?:=(?!=)|\.\s*set\s*\()")
# How the draft and the output say where an applicationId AGP decided came from.
_ID_BY = {"namespace": "the namespace: no applicationId is set, and AGP installs the app as its namespace",
          "manifest": "the manifest's package: no applicationId or namespace is set, and AGP installs "
                      "the app as the package its manifest names"}


# `applicationId "…"`, `applicationId = "…"`, `applicationId("…")`, or set to an expression.
_ID_SET = re.compile(r"(?<![.\w])applicationId\b(?!\s*\.)\s*(?:=(?!=)|\(|[ \t]+[\w\"'])")


def applied_application_id(app: dict[str, Any], whole: str, applied: list[tuple[str, str]] | tuple[()],
                           at: dict[str, int]) -> tuple[str, str] | None:
    """The applicationId `defaultConfig` of a script the module applies with
    `apply from:` sets, as the module's own (#1226): Gradle runs that script
    where the `apply from:` stands, so of it and the module's own the one
    that runs last is the app's. A string is taken, with the file it is set
    in (`application_id_from`); an expression is kept for `settle`, which is
    handed back the applied text and its file to read it from."""
    own = _ID_SET.search(android_block(whole)) if app.get("application_id") or app.get(
        "application_id_expr") else None
    own_at = whole.find(android_block(whole)) + own.start() if own else -1
    last = None
    for rel, text in applied:
        config = block(android_block(text), "defaultConfig")
        if config is None or not _ID_SET.search(config) or at.get(rel, 0) < own_at:
            continue
        last = (rel, text, config)
    if last is None:
        return None
    rel, text, config = last
    for key in ("application_id_expr", "application_id_written", "application_id_from"):
        app.pop(key, None)
    app["application_id"] = _value(config, "applicationId")
    if app["application_id"] is not None:
        app["application_id_from"] = f"set in {rel}"
        return None
    found = _assignment(config, "applicationId")
    if found:
        app["application_id_expr"], app["application_id_written"] = found
    return text, rel


def default_application_id(app: dict[str, Any], whole: str, script: str,
                           runs: list[tuple[str, str, str | None]]) -> None:
    """The applicationId AGP gives an app that sets none: its namespace, and
    where there is none either, its manifest's `package` (`application_id_by`).

    That is AGP's documented default, and an app that relies on it installs
    as its namespace. Read for the applicationId alone, such an app's was
    `?`, every variant installed as `?`, and the draft said `com.example.app`
    while the module line printed the namespace beside it (#1033). Taken
    only where nothing sets one: not the script outside its flavours, not
    the build code it runs. Where something does in a way not read, that is
    kept for the note (`application_id_seen`) and nothing is taken."""
    if app.get("application_id") or app.get("application_id_expr") or app.get("library"):
        # A library is never installed: its namespace is no package (#1100).
        return
    flavors = block(whole, "productFlavors")
    own = whole.replace(flavors, "") if flavors else whole
    seen = [(f"`{_line_of(own, m.start())}` in {script}") for m in _SETS_ID.finditer(own)][:1]
    seen += [f"`{_line_of(body, m.start())}` in {rel}" for rel, body, _ in runs
             for m in _SETS_ID.finditer(body)][:1]
    if seen:
        app["application_id_seen"] = seen[0]
        return
    if app.get("namespace"):
        app["application_id"], app["application_id_by"] = app["namespace"], "namespace"
    elif app.get("manifest_package"):
        app["application_id"], app["application_id_by"] = app["manifest_package"], "manifest"


def _line_of(text: str, i: int) -> str:
    """The line of `text` at `i`, its spaces closed up."""
    start = text.rfind("\n", 0, i) + 1
    end = text.find("\n", i)
    return " ".join(text[start:end if end >= 0 else len(text)].split())


def _read_id(facts: Facts) -> str | None:
    """The applicationId the draft config names: the chosen variant's, else the module's."""
    chosen = preferred(facts.variants)
    return (chosen or {}).get("application_id") or (facts.app or {}).get("application_id")


def _id_unread(app: dict[str, Any]) -> str:
    """Why the applicationId was not read, in words: what sets it where it
    is not read, else that nothing names the package at all."""
    where = app.get("build_script") or "build.gradle"
    if app.get("application_id_unread"):
        return f"it is set to an expression not read here, {app['application_id_unread']}"
    if app.get("application_id_seen"):
        return f"it is set where this does not read it, {app['application_id_seen']}"
    if app.get("library"):
        return (f"{app['module']} is a library, which AGP never installs: the package is that of the "
                "application that depends on it")
    return (f"neither an applicationId nor a namespace is read from {where}, nor a package from "
            f"{app.get('manifest') or 'the manifest'}")


def _id_note(facts: Facts) -> None:
    """Say when an app module was found and its applicationId was not read.

    Added here, with the other notes, so `render` prints it under "## Notes".
    `skeleton` used to add it, and `render` calls `skeleton` after it has
    printed that section: the note was never shown, and every further
    `skeleton` of the same facts added it once more (#550). It says what
    sets it: "a constant or a convention plugin" was said of an app where
    nothing did (#1033).
    """
    if facts.app and not _read_id(facts):
        facts.notes.append(f"the applicationId could not be read: {_id_unread(facts.app)}. "
                           "The config below holds a placeholder")


def _app_and_benchmarks(root: Path) -> Facts:
    """The app module and its variants, and the benchmark modules with what
    they say of the variants they run against (`_benchmark_targets`): all
    `_rank` reads of a project, so which of its variants a recording
    measures. `describe` starts from it, and `install_tasks` reads it alone,
    without the walk of the sources' folders and the notes `describe` adds."""
    facts = Facts(root=str(root))
    code = _app_and_variants(root, facts)
    # The app's Gradle build, which need not be the root (#1003): its
    # benchmarks, the paths from the root.
    needs = (facts.app or {}).get("needs")
    facts.benchmarks = benchmarks_of(root, code, gradle_dir(root, facts.app), facts.variants, facts.notes,
                                     [(needs["property"], needs["value"])] if needs else [])
    _benchmark_targets(facts)
    return facts


def describe(root: Path, *, devices: bool = True) -> Facts:
    """What the repository says about itself, read in one walk of the tree
    (`domains.once`, #1339), with the devices adb lists when `devices`."""
    with once():
        facts = _describe(root)
    if devices:
        ask_devices(facts)
    return facts


def _describe(root: Path) -> Facts:
    # Before the notes: which flavour a benchmark module runs against
    # decides the variant the applicationId note reads.
    facts = _app_and_benchmarks(root)
    # The app's Gradle build: its processes and its sources, the paths from
    # the root.
    gradle = gradle_dir(root, facts.app)
    _benchmark_first(facts)
    read_id = _read_id(facts)
    if facts.app and read_id and _beside(facts, read_id):
        # Whether the draft can name the app's process exactly, and leave
        # the benchmark's own (#467) and the other variants' (#1113) out of
        # the mask.
        facts.app["processes"] = declared_processes(
            root, {b["dir"] for b in facts.benchmarks if b.get("dir")}, gradle)
    _profileable_note(facts)
    _id_note(facts)
    facts.allowed = drafted_allowed(root, gradle, facts)
    return facts


def ask_devices(facts: Facts) -> None:
    """The devices adb lists, into the facts, with a note where adb could
    not be asked. Apart from the repository: `echolot ui` keeps what it read
    of that between two pages, and asks for the devices on each (#931)."""
    from .runner import RunnerError
    try:
        facts.devices = devices_attached()
    except RunnerError as e:
        facts.notes.append(f"adb is on PATH but did not list the devices: {e.gist}")
    else:
        if facts.devices is None:
            facts.notes.append("adb is not on PATH, so no device was asked")


# --- the output ---------------------------------------------------------------

def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


# How a drafted launch window ends its evidence, whoever starts the launch:
# nobody picks the end, and the report says which one the trace gave.
_THE_TRACE_DECIDES = ("the trace decides the end: the launch's end as the platform records it, "
                      "or the app's reportFullyDrawn when that comes later, and the report says "
                      "which (window.defined_by)")


def _ordered(bench: dict | None) -> list[dict]:
    """A benchmark module's classes in the order the draft takes them.

    A cold start's first, for a window that opens at bindApplication; then
    one that measures a section. Among those that name no section, one that
    measures the launch comes before one that only sets `StartupMode`: its
    window needs nothing picked (#458). A class that measures frames comes
    last whatever else it sets: a scroll that starts cold and names a
    section was taken for the cold start (#517). The first is the scenario
    `collect` and `analyze` take when none is named.
    """
    if not bench:
        return []
    return sorted(bench["classes"], key=lambda c: (c.get("kind") == FRAMES,
                                                   not c.get("startup"),
                                                   not c.get("metrics"),
                                                   c.get("kind") != LAUNCH))


def _units(bench: dict | None) -> list[dict]:
    """What the draft makes a scenario of, in its order: each class as
    `_ordered` takes them, and in place of a class whose tests start the app
    in different ways (`mixed_starts`), each of its tests, a cold start
    first: the class with `test`, `start` and `compilation` of that test.

    One filter by the class ran all four tests of such a class, ten cold
    starts with no compiled code, ten cold, ten warm and ten hot, under the
    name of the first: 26 minutes on a phone, and a set no window read as
    one (#1045). A test's filter is `<class>#<test>`, which runs it alone.
    """
    out = []
    for cls in _ordered(bench):
        if mixed_starts(cls):
            out += [{**cls, "test": t["name"], "start": t["start"], "compilation": t["compilation"]}
                    for t in sorted(cls["modes"], key=_test_order)]
        else:
            out.append(cls)
    return out


def _unit_filter(unit: dict) -> str:
    """The instrumentation filter that runs one scenario's tests and no other's."""
    return unit["name"] + (f"#{unit['test']}" if unit.get("test") else "")


def _scenario_names(classes: list[dict]) -> list[str]:
    """One scenario name for each class: its simple name, which a trace's
    file name carries, or the test's for one test of a class; a second of
    the same name gets a number."""
    seen: set[str] = set()
    out = []
    for c in classes:
        base = re.sub(r"[^A-Za-z0-9_.-]", "_", c.get("test") or c["name"].rsplit(".", 1)[-1]) or "benchmark"
        name, n = base, 2
        while name in seen:
            name, n = f"{base}_{n}", n + 1
        seen.add(name)
        out.append(name)
    return out


def _process_mask(facts: Facts, read_id: str) -> tuple[str, str]:
    """`project.process` for the draft, and what it adds to `_evidence`.

    `<package>*` matched the benchmark's own process too wherever that
    module's package begins with the app's, as the template's
    `com.example.app.benchmark` does: `analyze` took the app, the larger,
    and said so in every report's header, the first thing a newcomer read
    being about a process they had never heard of (#467). A GLOB cannot
    leave one name out and keep the rest, so where no manifest of the
    project declares another process of the app the draft names the app's
    exactly. Where one does, the mask is what reaches it, and stays.

    The app's own variants are the same case (#1113): a debug build with
    `applicationIdSuffix ".debug"` installs beside the release one as
    `com.example.app.debug`, and when its process ran during a recording
    `analyze` could take it for the app. The suffixed packages the variant
    table lists count as the benchmark's does.
    """
    parts = _beside(facts, read_id)
    if not parts:
        return f"{read_id}*", ""
    declared = (facts.app or {}).get("processes") or []
    if declared:
        (who, what, many), *rest = parts
        them = ", and ".join([f"{who} process{'es' if many else ''} too, {what}",
                              *(f"{w}, {t}" for w, t, _ in rest)])
        return (f"{read_id}*",
                f"; the mask matches {them}, and analyze takes "
                f"the one with more slices: it stays a mask for the app's other processes, "
                f"`{declared[0]['process']}` in {declared[0]['manifest']}")
    them = ", and ".join(f"{who}, {what}" for who, what, _ in parts)
    one = len(parts) == 1 and not parts[0][2]
    return (read_id,
            f"; the process by its exact name, not `{read_id}*`: {them}, "
            f"{'begins' if one else 'begin'} with it, and no manifest here declares another "
            f"process of the app")


def _beside(facts: Facts, read_id: str) -> list[tuple[str, str, bool]]:
    """What else of the project installs under a package that begins with
    the app's, which `<package>*` would match: the benchmark's own package,
    then the other variants' (#1113). Each is (whose, the packages and where
    they were read, more than one)."""
    out = []
    own = next((b for b in facts.benchmarks
                if (b.get("own_package") or "").startswith(read_id)
                and b["own_package"] != read_id), None)
    if own:
        out.append(("the benchmark's own",
                    f"`{own['own_package']}` ({own.get('own_package_from') or own['module']})",
                    False))
    by_id: dict[str, list[str]] = {}
    for v in facts.variants:
        pkg = v.get("application_id") or ""
        if pkg.startswith(read_id) and pkg != read_id and not v.get("unread"):
            by_id.setdefault(pkg, []).append(v["name"])
    if by_id:
        many = len(by_id) > 1
        out.append(("other variants'" if many else "another variant's",
                    ", ".join(f"`{pkg}` ({', '.join(names)})" for pkg, names in sorted(by_id.items())),
                    many))
    return out


def _id_evidence(facts: Facts, chosen: dict | None) -> str:
    """Where the draft's package comes from, as its evidence begins: the
    script's applicationId, or AGP's default where none is set (#1033). A
    flavour with an applicationId of its own is the script's again."""
    app = facts.app or {}
    where = app.get("build_script") or "build.gradle"
    by = app.get("application_id_by")
    own = set((chosen or {}).get("flavor_names") or [])
    if any(f.get("application_id") for f in facts.flavors if f["name"] in own):
        by = None
    if by == "namespace":
        return (f"no applicationId in {where} or in the build code it runs, and AGP installs the app "
                f"as its namespace, `{app['namespace']}` in {where}")
    if by == "manifest":
        return (f"no applicationId or namespace in {where}, and AGP installs the app as the package "
                f"its manifest names, `{app['manifest_package']}` in {app['manifest']}")
    return f"applicationId in {where}"


def _measured(cls: dict) -> str:
    """The file a class's measuring code is in, as its evidence names it:
    its own, or that of a class it extends, by name (#1104)."""
    base = cls.get("measured_in")
    if not base:
        return cls["file"]
    return f"{base['file']} ({base['name']}, which {cls['name'].rsplit('.', 1)[-1]} extends)"


def _rule_in(cls: dict) -> str:
    """Where a class's MacrobenchmarkRule is, as the runner's evidence names
    it: its own file, or the class it extends that holds the rule, with the
    class that runs (#1104)."""
    chain = cls.get("inherits")
    if not chain:
        return cls["file"]
    return (f"{chain[-1]['file']} ({chain[-1]['name'].rsplit('.', 1)[-1]}), which "
            f"{cls['name'].rsplit('.', 1)[-1]} in {cls['file']} extends")


def _frames_evidence(cls: dict, own: str | None) -> str:
    """Why a class that measures frames gets the whole trace for a window.

    The sections the test writes itself, as `traced(PHASE_SCROLL) { … }`,
    are where a person would look for the scroll's ends, and they are in the
    benchmark's process: a window is read from the app's alone, and an
    anchor of theirs matched nothing (#517).
    """
    words = (f"FrameTimingMetric in {_measured(cls)}, and no StartupTimingMetric: the benchmark "
             "measures the frames of its measure block, not the launch, and each trace it "
             "writes holds one repeat of that block, so the window is the whole trace")
    if cls.get("metrics"):
        words += ("; " + ", ".join(f"`{m}`" for m in cls["metrics"])
                  + " (TraceSectionMetric) is a section inside it, not where it ends")
    if cls.get("traced"):
        words += ("; " + ", ".join(f"`{m}`" for m in cls["traced"])
                  + ", which the test writes itself, "
                  + ("is a slice" if len(cls["traced"]) == 1 else "are slices")
                  + " of the benchmark's own process"
                  + (f", `{own}`," if own else "")
                  + " not of the app's, which a window is read from")
    return words


def _window(pick: dict | None, bench: dict | None, facts: Facts, pad: str) -> list[str]:
    """Where one class's scenario starts and ends, each line indented by `pad`."""
    start = f'{pad}start: {{name: "bindApplication", _source: default}}'
    if pick and pick.get("kind") == FRAMES:
        # A scroll, as a rule (#517). Its sections are no window's ends:
        # one the app writes lies inside the scroll, and one the test
        # writes is in another process.
        return [f'{pad}window: {{name: whole, _source: derived, _evidence: "'
                + _frames_evidence(pick, (bench or {}).get("own_package")) + '"}']
    if pick and pick.get("metrics"):
        pattern = "; a pattern, `%` read as `*`" if "*" in pick["metrics"][0] else ""
        return [start,
                f'{pad}end: {{name: "{pick["metrics"][0]}", _source: derived, '
                f'_evidence: "TraceSectionMetric in {_measured(pick)}{pattern}; '
                f'confirm against a probe"}}']
    if pick and pick.get("kind") == LAUNCH:
        # A startup macrobenchmark, the project best prepared for the same
        # scenario (#458): the benchmark drives the launch and writes one
        # trace for each repeat, and the launch window reads such traces as
        # it reads the ones `launch` mode records. Only for a class that
        # measures the launch and names no section. `StartupMode` alone may
        # be a scroll that starts cold, and a report about the launch would
        # answer a person who asked about the scroll.
        if pick.get("test"):
            # One test of a class whose tests start the app differently
            # (#1045): which start this one is, and what a hot one may lack.
            how = ", ".join(w for w in (f"StartupMode.{pick['start']}" if pick.get("start") else None,
                                        f"CompilationMode.{pick['compilation']}" if pick.get("compilation")
                                        else None) if w)
            hot = ("; a hot start brings back an activity that is still there, and the platform may "
                   "record no launch for it: analyze then says it found none"
                   if pick.get("start") == "HOT" else "")
            return [f'{pad}window: {{name: launch, _source: derived, _evidence: "StartupTimingMetric '
                    f'in {_measured(pick)}, in {pick["test"]}' + (f" ({how})" if how else "")
                    + ': the benchmark measures the launch, and the runner runs this test alone'
                    + hot + '; ' + _THE_TRACE_DECIDES + '"}']
        return [f'{pad}window: {{name: launch, _source: derived, _evidence: "StartupTimingMetric '
                f'in {_measured(pick)}: the benchmark measures the launch, and the runner below runs '
                f'it; ' + _THE_TRACE_DECIDES + '"}']
    if not bench and facts.app:
        # How the app opens, the one scenario whose window nobody has to
        # name (#446): the runner below starts the launcher Activity, and the
        # window is that launch as the platform records it. Where it ends is
        # the trace's to say, so there is no anchor to pick and no question
        # mark: a person can record this before any trace exists.
        return [f'{pad}window: {{name: launch, _source: derived, _evidence: "the launcher '
                f'Activity {facts.app["launcher"]} in {facts.app.get("launcher_manifest") or facts.app["manifest"]}, started by the '
                f'runner below; ' + _THE_TRACE_DECIDES + '"}']
    if pick and pick.get("unresolved"):
        return [start,
                f'{pad}end: {{name: "?", _source: default, _evidence: "TraceSectionMetric('
                f'{pick["unresolved"][0]}) in {_measured(pick)}: its value was not read here. '
                'Put the string it holds, or pick from `echolot probe`"}']
    return [start,
            f'{pad}end: {{name: "?", _source: default, _evidence: "pick from `echolot probe` — '
            'the longest slice that means ready"}']


_CLASS_ARG = CLASS_ARG
# The connected test task removes the app it tested when it ends, passed or
# failed, its data with it, and the next launch, the agent and a look by hand
# found nothing to open (#524). Every list of gradle_args the draft writes
# keeps the build the round measured on the phone instead (#1170); deleting
# the line gives the plugin's default back.
_KEEP = f'"-P{KEEP_INSTALLED}=true"'


def skeleton(facts: Facts, *, own_runner: bool = False) -> list[str]:
    """An echolot.yml to start from, every value with where it came from.

    With `own_runner`, echolot's own launch runner opens the app even where
    the project has a macrobenchmark: the build on the phone is measured,
    and nothing is built. The runner's evidence names the benchmark it
    stands in for: "no MacrobenchmarkRule in the tree" was written beside
    one. Everything else is drafted as for the benchmark: the same
    variant, package and mapping."""
    app = facts.app or {}
    chosen = preferred(facts.variants)
    read_id = _read_id(facts)
    where = app.get("build_script") or "build.gradle"
    others = [v["name"] for v in facts.variants if chosen and v["name"] != chosen["name"]]
    bench = facts.benchmarks[0] if facts.benchmarks and not own_runner else None
    aside = facts.benchmarks[0] if facts.benchmarks and own_runner else None
    # One class for each scenario: its test, its filter and its window from
    # one file. The pieces used to come from different classes of one
    # module. One class is `scenario:`, as it always was; several are one
    # scenario each under `scenarios:`, so that a scroll benchmark beside
    # the startup one is drafted rather than listed and left (#517). A class
    # whose tests start the app differently is one scenario for each test
    # (#1045).
    classes = _units(bench)
    pick = classes[0] if classes else None
    # The Gradle property the module's variants exist only with, which each
    # list of gradle_args below passes (#1104).
    needs = (bench or {}).get("needs")
    # And the one the app's own variants exist only with (#1147).
    app_needs = app.get("needs") if bench else None
    flag = list(dict.fromkeys(f'"-P{n["property"]}={n["value"]}"' for n in (needs, app_needs) if n))
    # A minified variant's frames come back as R8 named them, and the first
    # round would go on reading `a.b.c`. So its mapping is named, built or
    # not: AGP writes the file when the variant is built, which in gradle
    # mode the first collect does.
    minify = chosen if chosen and chosen.get("minified") else None
    mapping = [f"  mapping: {minify['mapping']}"] if minify else []
    why = (f"; the mapping, written when the variant is built: {_minify_evidence(minify, where)}"
           if minify else "")
    # A build type no script names says where it came from.
    plugin = (f', whose {chosen["build_type"]} {chosen["added_by"]} adds'
              if chosen and chosen.get("added_by") else "")
    plugin += "".join(f"; {part}" for part in (chosen or {}).get("id_read") or []).replace('"', "'")
    # Build types the build code configures where this does not read them:
    # what the variant is said to be may lack what they set (#1034).
    why += "".join(f"; not read: {u}" for u in app.get("build_types_unread") or []).replace('"', "'")
    # A build that nothing installs, where the keys are not (#1074).
    unsigned = _unsigned(chosen, facts.build_types) if chosen else None
    if unsigned:
        why += "; " + _unsigned_words(unsigned, chosen, where, draft=True)
    unset = _unset(chosen, facts) if chosen and not unsigned else None
    if unset:
        why += "; " + _unset_words(unset, chosen, where, draft=True).replace('"', "'")
    keystore = _keystore(chosen, facts) if chosen and not unsigned else None
    if keystore and keystore["keystore"] == "gone":
        why += "; " + _keystore_words(keystore, draft=True).replace('"', "'")
    named = _id_evidence(facts, chosen)
    # Where the rounds record the build on the phone, the command that puts
    # the measured build there: the line every other place names first, so
    # the agent and the screen before it starts say the same. None drafted
    # where that line is a guess of many, or where nothing installs as the
    # package.
    found = installs(Path(), read_id, facts) if read_id and not bench else []
    install = ([f"  install: {json.dumps('./gradlew ' + found[0].line, ensure_ascii=False)}"]
               if found and not found[0].guess else [])
    if read_id and chosen and chosen.get("unread"):
        # Part of the package is set where this does not read it (#816): the
        # name below may lack a suffix, and a person picks theirs from what
        # the phone has rather than taking a guess written as derived.
        out = ["project:",
               f"  package: {read_id}",
               f'  process: "{read_id}*"',
               *mapping,
               "  _source: default",
               f'  _evidence: "{named}, variant {chosen["name"]}{plugin}; not read: '
               + "; ".join(chosen["unread"]).replace('"', "'")
               + f' — the package may be longer: `adb shell pm list packages {read_id}` lists the '
                 f'installed ones; put yours' + why + '"']
    elif read_id:
        mask, narrowed = _process_mask(facts, read_id)
        out = ["project:",
               f"  package: {read_id}",
               f'  process: "{mask}"',
               *mapping,
               *install,
               "  _source: derived",
               f'  _evidence: "{named}'
               + (f', variant {chosen["name"]}{plugin}' if chosen else "")
               + (f' — the others: {", ".join(others[:6])}' if others else "")
               + narrowed + why + '"']
    else:
        # Not read is not derived: a placeholder written as `derived` was
        # taken on trust. The note that says so is `describe`'s: this reads
        # the facts, never adds to them.
        out = ["project:",
               "  package: com.example.app",
               '  process: "com.example.app*"',
               *mapping,
               "  _source: default",
               '  _evidence: "applicationId not read: ' + _id_unread(app).replace('"', "'")
               + '; find it there, or in `adb shell pm list packages`' + why + '"']
    if len(classes) > 1:
        # Each with its own window and its own class filter, laid over the
        # one runner below. The first is the one taken when none is named.
        out += ["", "scenarios:"]
        for name, cls in zip(_scenario_names(classes), classes, strict=True):
            out.append(f"  {name}:")
            out += _window(cls, bench, facts, "    ")
            out += ["    runner:", "      gradle_args:", *(f"        - {f}" for f in flag),
                    f'        - "{_CLASS_ARG}{_unit_filter(cls)}"', f"        - {_KEEP}"]
    else:
        # The name says what the filter below runs: its one test, else the
        # class, whose tests all run.
        tests = (pick or {}).get("tests") or []
        name = (pick.get("test") or (tests[0] if len(tests) == 1 else _scenario_names([pick])[0])) \
            if pick and tests else "coldStart"
        out += ["",
                "scenario:",
                f"  name: {name}",
                ]
        out += _window(pick, bench, facts, "  ")
    out.append("")
    if bench:
        task = measuring_task(bench, facts.variants, chosen)
        out += ["runner:",
                "  mode: gradle",
                f'  gradle_task: "{task}"' if task else '  gradle_task: "?"',
                ]
        if app.get("gradle_root"):
            # `./gradlew` is in the build's folder, not beside echolot.yml (#1003).
            out.append(f'  project_root: "{app["gradle_root"]}"')
        if pick and len(classes) == 1:
            out.append("  gradle_args:")
            out += [f"    - {f}" for f in flag]
            out.append(f'    - "{_CLASS_ARG}{_unit_filter(pick)}"')
            out.append(f"    - {_KEEP}")
        # No `iterations`: the benchmark's measureRepeated sets the count, and
        # collect warns that the key does not reach it.
        if bench.get("baseline_profile"):
            frm = bench.get("baseline_profile_from")
            whose = (f"; {BASELINE_PROFILE}, applied in {frm}, gives the module its build types" if frm
                     else f"; {BASELINE_PROFILE} in its build script gives the module its build types")
        elif bench.get("flavors") or bench.get("build_types"):
            whose = "; the module declares its own variants"
        else:
            whose = ""
        if _pinned(bench):
            whose += "; missingDimensionStrategy runs it against " + ", ".join(sorted(_pinned(bench)))
        # The variants its script turns off have no task (#1074).
        passed = _passed_over(facts, chosen) if chosen else None
        if passed:
            whose += (f"; {passed['by']} turns its {passed['own']} off, so the task runs against "
                      f"{chosen['name']}, not {passed['variant']}")
        elif bench.get("off") and not task:
            whose += f"; {bench['filtered_by']} turns off every variant of the module: no task runs it"
        if task and any(task == f"{bench['module']}:connected{_cap(n)}AndroidTest" for n in bench.get("unsure") or []):
            whose += ("; " + _unsure_words(bench) + f" — `./gradlew {bench['module']}:tasks --all | grep "
                      "connected` lists the tasks there are").replace('"', "'")
        if needs:
            whose += (f"; gradle_args pass -P{needs['property']}={needs['value']}: without it, {needs['by']}, turns "
                      f"the module's variants off ({needs['if']})").replace('"', "'")
        if app_needs:
            whose += (f"; gradle_args pass -P{app_needs['property']}={app_needs['value']}: without it, "
                      f"{app_needs['by']} turns the app's " + ", ".join(app_needs["variants"][:6])
                      + f" off ({app_needs['if']})").replace('"', "'")
        if app.get("gradle_root"):
            whose += f"; the Gradle build is in {app['gradle_root']}/, where gradle mode runs"
        whose += (f"; -P{KEEP_INSTALLED}=true in gradle_args keeps the build the round measured on the phone "
                  "after it (Android Gradle plugin 8.2 and later): without it the connected test task removes "
                  "the app it tested when it ends, and the app's data with it")
        files = list(dict.fromkeys(c["file"] for c in classes))
        if len(classes) > 1 and len(files) == 1:
            rule = (f"MacrobenchmarkRule in {_rule_in(classes[0])}: its tests start the app in different ways, and "
                    "each scenario above runs its own test")
        elif len(classes) > 1:
            rule = (f"MacrobenchmarkRule in {len(files)} classes of {bench['module']}: each "
                    "scenario above runs its own")
        else:
            rule = f'MacrobenchmarkRule in {_rule_in(pick) if pick else bench["module"]}'
        out += [f'  _evidence: "{rule}' + whose + '"']
    else:
        if aside:
            first = (_units(aside) or [None])[0]
            why = (f"echolot's own runner, in place of the MacrobenchmarkRule in "
                   f"{_rule_in(first) if first else aside['module']}: ")
            built = "; it opens the build installed on the phone, and builds and installs nothing"
        else:
            why, built = "no MacrobenchmarkRule in the tree; ", ""
        if app.get("activity"):
            # The launcher by name, not left for the device to resolve: a
            # debug build with a leak detector has its launcher too, and the
            # device then answers with its chooser (#930). A class name, so
            # that the line holds for every variant's package.
            out += ["runner:", "  mode: launch", f'  activity: "{app["activity"]}"',
                    "  iterations: 5", "  duration_ms: 20000",
                    f'  _evidence: "{why}force-stop + am start of the '
                    f'launcher in {app.get("launcher_manifest") or app["manifest"]}, by name: a build with a second launcher, a leak '
                    f"detector's in a debug build, would otherwise start the system's chooser{built}\""]
        else:
            out += ["runner:", "  mode: launch", "  iterations: 5", "  duration_ms: 20000",
                    f'  _evidence: "{why}force-stop + am start{built}"']
    out += ["", "instrumentation:", "  allowed:"]
    # Every one: cut to twelve, the rest dropped out of the list a person
    # confirms, and `mark` refused every site in them.
    out += [f'    - "{p}"' for p in facts.allowed]
    out += [f"  temp_prefix: {DEFAULT_PREFIX}", "  cleanup: always"]
    return out


def _build_code_words(facts: Facts) -> list[str]:
    """What of the variants the project's build code says, under their table:
    the flavours it registers, and each value of the script it was read for."""
    app = facts.app or {}
    script = app.get("build_script") or "build.gradle"
    out: list[str] = []
    coded = [f for f in facts.flavors if f.get("via")]
    if coded:
        # A script it applies with `apply from:` is no build code of the
        # project's: it is the module's, kept in a file of its own (#1226).
        by = "a script it applies" if coded[0]["via"] == _how(APPLY_FROM, script) else "the project's build code"
        out += ["", ", ".join(f"`{f['name']}`" for f in coded)
                + f" {'is' if len(coded) == 1 else 'are'} not in {script}: {by} "
                f"registers {'it' if len(coded) == 1 else 'them'}, {coded[0]['from']}"
                + ("." if by.startswith("a script") else f", run by {coded[0]['via']}.")]
    said = []
    for where, d in ([("defaultConfig", app)] + [(f"buildTypes.{b['name']}", b) for b in facts.build_types]
                     + [(f"productFlavors.{f['name']}", f) for f in facts.flavors]):
        for key, gradle in _GRADLE_KEY.items():
            if d.get(key + "_from"):
                said.append(f"{gradle} of {where} is {d[key + '_from']}: "
                            + (f"`{d[key]}`" if d.get(key) is not None else "null, so none"))
    # What the build code sets of a build type besides its suffix (#1034).
    words = {"debuggable": ("debuggable", "not debuggable"), "profileable": ("profileable", "not profileable"),
             "minify": ("minified", "not minified")}
    for b in facts.build_types:
        by_file: dict[str, list[str]] = {}
        for key, (yes, no) in words.items():
            file = (b.get("set_in") or {}).get(key)
            if file:
                by_file.setdefault(file, []).append(yes if b.get(key) else no)
        for file, set_there in by_file.items():
            said.append(f"buildTypes.{b['name']} in {file}, run by {b['set_by'][file]}: " + ", ".join(set_there))
    if said:
        out += ["", "Read from the project's build code: " + "; ".join(said) + "."]
    return out


def _kind_words(cls: dict, own: str | None = None) -> str:
    """Which kind a benchmark class is, in words, and what that leaves for its window.

    Said for every class, so the draft below explains itself: why one class
    got the launch as its window, another its section, a third the whole
    trace and a fourth the question mark. A class that names none of them
    is said too. Its metrics may be listed in a shared helper, which this
    did not read. `own` is the benchmark module's own package, the process
    the sections its test writes are in.
    """
    kind = cls.get("kind")
    if kind == FRAMES:
        words = ("measures frames (`FrameTimingMetric`) and not the launch: its window is the "
                 "whole trace, one repeat of its measure block")
        if cls.get("metrics"):
            words += ("; " + ", ".join(f"`{m}`" for m in cls["metrics"])
                      + " (`TraceSectionMetric`) is a section inside it")
        if cls.get("traced"):
            words += ("; " + ", ".join(f"`{m}`" for m in cls["traced"])
                      + ", written by the test itself, "
                      + ("is" if len(cls["traced"]) == 1 else "are")
                      + f" in the benchmark's own process{f' `{own}`' if own else ''}, "
                        "not the app's, and no window's end")
        return words
    if kind == SECTION:
        named = ", ".join(f"`{m}`" for m in cls.get("metrics") or [])
        unread = ", ".join(f"`{m}`" for m in cls.get("unresolved") or [])
        words = ("measures a section (`TraceSectionMetric`): "
                 + (f"{named}, where its window can end" if named
                    else "its name is set elsewhere and was not read"))
        if unread:
            words += (f"; {unread}: " if named else f", by {unread}: ") + (
                "a constant whose value was not found in the project")
        if cls.get("measures_launch"):
            words += ("; it measures the launch too (`StartupTimingMetric`), and the "
                      "section comes first")
        return words
    if kind == LAUNCH:
        return ("measures the launch (`StartupTimingMetric`): its window can be the launch, "
                "with no end to pick")
    if kind == STARTUP_MODE:
        return ("sets `StartupMode` and names no `StartupTimingMetric`: it may measure no "
                "launch, so its window needs an end picked from a probe")
    return ("names no `StartupTimingMetric`, `TraceSectionMetric` or `StartupMode` in its own "
            "file: its window needs an end picked from a probe")


def _starts_word(cls: dict) -> str:
    """The starts a startup class measures, in words: `a cold start`, or
    each kind its tests make, `cold, warm and hot starts`."""
    starts = sorted({t["start"] for t in cls.get("modes") or [] if t.get("start") in benchmodes.START_ORDER},
                    key=benchmodes.START_ORDER.get)
    if not starts:
        return "a cold start"
    if len(starts) == 1:
        return f"a {starts[0].lower()} start"
    return ", ".join(s.lower() for s in starts[:-1]) + f" and {starts[-1].lower()} starts"


def _mixed_words(cls: dict) -> str:
    """For a class whose tests start the app differently, which test is
    which, and that the draft makes a scenario of each (#1045)."""
    if not mixed_starts(cls):
        return ""
    each = "; ".join(f"`{t['name']}` " + ", ".join(w for w in (t.get("start"), t.get("compilation")) if w)
                     if t.get("start") or t.get("compilation") else f"`{t['name']}` neither read"
                     for t in cls["modes"])
    return (f". Its tests start the app in different ways ({each}): the draft has a scenario for each, "
            "its filter that test alone — a filter by the class runs them all into one set")


def render(facts: Facts) -> str:
    out = ["# The repository", ""]
    app = facts.app
    if app:
        out.append(f"App module `{app['module']}` ({app['dir']})"
                   + (f" · Gradle build in `{app['gradle_root']}/`" if app.get("gradle_root") else "")
                   + f" · applicationId `{app.get('application_id') or '?'}`"
                   + (f" ({_ID_BY[app['application_id_by']]})" if app.get("application_id_by") else "")
                   + (f" · namespace `{app['namespace']}`" if app.get("namespace") else "")
                   + (f" · process `{app['process']}`" if app.get("process") else "")
                   + f" · launcher `{app['launcher']}`"
                   + (f" (from `{app['launcher_from']}`)" if app.get("launcher_from") else ""))
        if app["profileable"]:
            line = "yes — `<profileable android:shell=\"true\"/>` in " + app["manifest"]
        elif app.get("profileable_by"):
            added = {b["name"]: b["added_by"] for b in facts.build_types if b.get("added_by")}
            manifests = app.get("profileable_manifests") or {}
            own = [b for b in app["profileable_by"] if b not in added and b not in manifests]
            made = [b for b in app["profileable_by"] if b in added]
            said = []
            if own:
                said.append(", ".join(f"`{b}`" for b in own) + ", which sets `isProfileable`")
            if made:
                said.append(", ".join(f"`{b}`" for b in made) + f", which {added[made[0]]} "
                            "makes profileable")
            for b in (b for b in app["profileable_by"] if b in manifests and b not in added):
                # Its own source set's manifest has the tag (#1006).
                said.append(f"`{b}`, by its own manifest, {manifests[b]}")
            line = "yes for " + "; ".join(said) + f"; {app['manifest']} has no tag"
        else:
            line = "**no** — release-like builds will trace without application slices"
        out.append("profileable: " + line)
    if facts.variants:
        out += ["", "## Variants", ""]
        out.append("| variant | installs as | debuggable | measure on it |")
        out.append("|---|---|---|---|")
        for v in facts.variants:
            # `+ ?`: part of the name is set where this does not read it.
            out.append(f"| {v['name']} | `{v.get('application_id') or '?'}`{' + ?' if v.get('unread') else ''} | "
                       f"{'yes' if v.get('debuggable') else ('no' if v.get('debuggable') is False else '?')} | {v['measure']} |")
        out += _build_code_words(facts)
        added = [b["name"] for b in facts.build_types if b.get("added_by") and b.get("implicit")]
        if added and app:
            # Applied in the app's script, or by build code it runs (#1146).
            where = f"in {app['baseline_profile_from']}" if app.get("baseline_profile_from") else "there"
            out.append("")
            out.append(", ".join(f"`{b}`" for b in added)
                       + f" {'is' if len(added) == 1 else 'are'} not in {app.get('build_script')}: "
                       f"{BASELINE_PROFILE}, applied {where}, adds them for each build type that is "
                       "not debuggable — not debuggable and profileable, the benchmark one "
                       "minified as its build type is, the other built without R8 to generate "
                       "profiles.")
        gone = (app or {}).get("variants_off")
        if gone:
            # Not in the table: gradle does not build them (#1074).
            names = gone["names"]
            out.append("")
            out.append(", ".join(f"`{n}`" for n in names[:6]) + (" …" if len(names) > 6 else "")
                       + f" {'is' if len(names) == 1 else 'are'} not built: {gone['by']} turns "
                       + f"{'it' if len(names) == 1 else 'them'} off.")
        needs = (app or {}).get("needs")
        if needs:
            # In the table: they exist with the property (#1147).
            names = needs["variants"]
            one = len(names) == 1
            out.append("")
            out.append(", ".join(f"`{n}`" for n in names[:6]) + (" …" if len(names) > 6 else "")
                       + f" {'exists' if one else 'exist'} only with `-P{needs['property']}={needs['value']}`: "
                       f"without it, {needs['by']} turns {'it' if one else 'them'} off (`{needs['if']}`)"
                       + (", and the draft's gradle_args pass it." if facts.benchmarks
                          else ": a build without it has none of them." if not one
                          else ": a build without it does not have it."))
        chosen = preferred(facts.variants)
        if chosen:
            out.append("")
            out.append(f"Start from **{chosen['name']}**: {chosen['measure']}.")
            passed = _passed_over(facts, chosen)
            if passed:
                out.append(f"`{passed['module']}` turns its `{passed['own']}` off ({passed['by']}), so none "
                           f"of its tasks runs against `{passed['variant']}`: the draft starts from "
                           f"`{chosen['name']}`, which `{passed['task']}` runs against. To measure "
                           f"`{passed['variant']}`, let that script build `{passed['own']}` too; "
                           f"`{passed['own_task']}` then runs against it.")
            unsigned = unsigned_said(chosen, facts) or keystore_unread(chosen, facts)
            if unsigned:
                out.append(unsigned)
            plugin_signed = _signed_by_plugin(chosen, facts)
            if plugin_signed:
                # Its install line is the bare task, where the build it
                # starts from needs the four arguments (#1224).
                out.append(_signed_by_plugin_words(*plugin_signed, chosen, app.get("build_script")))
            flavours = {v.get("flavor") for v in facts.variants}
            if chosen.get("default_flavors") and len(flavours) > 1:
                # Of its flavours, the one the project marks (#1006).
                marked = chosen["default_flavors"]
                out.append(", ".join(f"`{f}`" for f in marked)
                           + f" {'is the flavour' if len(marked) == 1 else 'are the flavours'} "
                             "`isDefault = true` marks, the one Android Studio builds.")
            packages = list(dict.fromkeys(v["application_id"] for v in facts.variants
                                          if v.get("application_id") and not v.get("unread")))
            if chosen.get("application_id") and len(packages) > 1:
                # Which one is on the phone is not written anywhere this
                # reads: the draft names the one to start from, and says how
                # to see the others (#816).
                out.append(f"It installs as `{chosen['application_id']}`"
                           + (" and a part not read" if chosen.get("unread") else "")
                           + f"; the variants install as {len(packages)} packages in all, "
                           + ", ".join(f"`{p}`" for p in packages)
                           + " — `adb shell pm list packages` on the phone says which are there, "
                             "and `project.package` below is the one to change for another.")
            if chosen.get("minified"):
                there = (Path(facts.root) / chosen["mapping"]).is_file()
                script = (app or {}).get("build_script") or "build.gradle"
                out.append(f"It is minified ({_minify_evidence(chosen, script)}), so the config below "
                           f"names its R8 mapping, `{chosen['mapping']}`"
                           + (" — there now." if there else
                              " — not there yet: AGP writes it when the variant is built."))
    out += ["", "## Benchmarks", ""]
    if not facts.benchmarks:
        out.append("_no MacrobenchmarkRule in the tree — `runner.mode: launch` drives a cold start by itself_")
    for b in facts.benchmarks:
        # What its classes measure, each kind once: a scroll beside the
        # startup benchmark was summed up as "a cold start" (#517).
        kinds = list(dict.fromkeys(
            "frame timing" if c.get("kind") == FRAMES else _starts_word(c)
            for c in _ordered(b) if c.get("kind") == FRAMES or c.get("startup")))
        out.append(f"`{b['module']}` — drives `{b.get('package_name') or '?'}`"
                   + (", " + " and ".join(kinds) if kinds else "")
                   + (f"; its own process is `{b['own_package']}`" if b.get("own_package") else ""))
        falls = {own: app_type for own, app_type in app_build_types(b, facts.variants).items() if own != app_type}
        if falls and app:
            # Which build of the app the gradle runner installs (#1045), the
            # module's build types that fall back to one in one clause (#1151).
            onto: dict[str, list[str]] = {}
            for own, t in falls.items():
                onto.setdefault(t, []).append(f"`{own}`")
            out.append("- installs the app's " + ", ".join(
                f"`{t}` build, which its "
                + (f"{', '.join(owns[:-1])} and {owns[-1]} build types fall back to"
                   if len(owns) > 1 else f"{owns[0]} build type falls back to")
                for t, owns in onto.items())
                + " (`matchingFallbacks`)")
        if b.get("package_by"):
            by = b["package_by"]
            out.append(f"- no string in its code names the package: `{b['package_name']}` is what "
                       f"`{by['variant']}` of `{by['target']}`, the module its targetProjectPath "
                       "names, installs as")
        for c in b["classes"]:
            # What it extends, where the rule and the tests it runs are (#1104).
            out.append(f"- `{c['name']}` ({c['file']})"
                       + "".join(f", which extends `{i['name']}` ({i['file']})" for i in c.get("inherits") or [])
                       + ": " + (", ".join(c["tests"]) or "no @Test")
                       + " — " + _kind_words(c, b.get("own_package")) + _mixed_words(c))
        if b["metrics"]:
            out.append("- measures the sections: " + ", ".join(f"`{m}`" for m in b["metrics"])
                       + " — anchor candidates, and `domains` entries")
        if b.get("runner_args"):
            out.append("- runner arguments in its build script: "
                       + ", ".join(f"`{k}={v}`" for k, v in b["runner_args"].items()))
        tasks = gradle_tasks(b, facts.variants)
        needs = b.get("needs")
        flag = f"-P{needs['property']}={needs['value']}" if needs else ""
        if tasks:
            out.append("- gradle tasks, by the variants: " + ", ".join(f"`{t}`" for t in tasks[:6])
                       + (" …" if len(tasks) > 6 else "")
                       + f" — `./gradlew {b['module']}:tasks --all{' ' + flag if flag else ''} | grep connected` "
                         "lists what exists")
        if needs:
            # A filter in an `if` on a Gradle property turns them off in a
            # build that does not pass it (#1104).
            names = needs["variants"]
            every = set(names) >= {n for n in (m["name"] for m in _module_variants(b, facts.variants))
                                   if n not in (b.get("off") or [])}
            which = ("its variants exist" if every else ", ".join(f"`{n}`" for n in names[:6])
                     + (" …" if len(names) > 6 else "") + (" exists" if len(names) == 1 else " exist"))
            out.append(f"- {which} only with `{flag}`: without it, {needs['by']}, turns "
                       f"{'it' if len(names) == 1 and not every else 'them'} off (`{needs['if']}`), "
                       "and the draft passes it")
        if b.get("off"):
            # Their tasks are not in that list (#1074).
            out.append(f"- {b['filtered_by']} turns off " + ", ".join(f"`{n}`" for n in b["off"][:6])
                       + (" …" if len(b["off"]) > 6 else "") + ": gradle has no "
                       + ", ".join(f"`{b['module']}:connected{_cap(n)}AndroidTest`" for n in b["off"][:3])
                       + (" …" if len(b["off"]) > 3 else ""))
        if b.get("unsure"):
            out.append(f"- {_unsure_words(b)}: of the tasks above, those of "
                       + ", ".join(f"`{n}`" for n in b["unsure"][:6]) + (" …" if len(b["unsure"]) > 6 else "")
                       + " may not exist")
    out += ["", "## Devices", ""]
    if facts.devices is None:
        out.append("_not asked_")
    elif not facts.devices:
        out.append("_none attached — `adb devices` is empty_")
    else:
        for d in facts.devices:
            out.append(f"- `{d['serial']}` {d['state']}"
                       + (f" · {d['model']}" if d.get("model") else "")
                       + (" · emulator" if d.get("emulator") else ""))
    if facts.notes:
        out += ["", "## Notes", ""] + [f"- {n}" for n in facts.notes]
    probe = ("echolot collect -c echolot.yml" if facts.benchmarks
             else "echolot collect -c echolot.yml -n 1")
    out += ["", "## A config to start from", "",
            "Every value says where it came from; confirm the anchors against a probe "
            f"trace (`{probe}`, then `echolot probe`).", "",
            "```yaml", *skeleton(facts), "```"]
    return "\n".join(out)


def to_json(facts: Facts) -> dict[str, Any]:
    return asdict(facts)
