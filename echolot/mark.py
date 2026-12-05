"""`echolot mark` — where the first temporary markers go, and putting them there.

A project with no instrumentation gives the detectors nothing to name but
system slices and threads — `bindApplication`, `Compose:recompose`,
`arch_disk_io_0` — and `domains` has nothing to map them to. The agent then
reads the application to decide where the first `AGENTTMP_` markers belong;
in two hunts out of two that reading was half the window. This command does
that step, and it does it the only way that gives the same answer on any
project: it binds to the platform's vocabulary and never to the project's.

    manifest    the launcher Activity is the <intent-filter> with MAIN and
                LAUNCHER; the Application class is android:name on
                <application>. Structure, no names.
    lifecycle   `onCreate` — the method name is the SDK's, whatever the
                class is called.
    api         `setContent {`, `setContentView(`, `Room.databaseBuilder(`,
                `startKoin {`, `@HiltAndroidApp` — exact strings from
                someone else's library.
    call        the composables invoked directly inside `setContent { }`
                — one hop, resolved by an exact `fun Name(` search, kept
                only when the definition is in this project.
    jdk         `--pools`: `Executors.new*`, `ThreadPoolExecutor(`, a bare
                `Thread(` or Kotlin's `Thread { … }` — the places that hand
                the JDK's default factory a thread to name, so the report
                ends up saying
                `pool-7-thread-1`. A different question from the rest, and
                the only one that starts from the report; see `plan_pools`.
    jni         `--pools` as well: `AttachCurrentThread(&env, nullptr)` in C
                or C++ — a native thread attached with no name, which ART
                calls `Thread-N` just as the JDK would.

Nothing here matches `*ViewModel`, `*Repository`, `*Screen` or any other
convention. Every proposal carries its source, so a reader can see how firm
the ground is; what cannot be found is said as not found, never guessed;
the output is sorted and byte-for-byte the same for the same tree.

Applying is mechanical and reversible: each inserted line is a whole line of
its own ending in the tag `// echolot:mark`, put between two lines of the
project's and never into one, and `--remove` deletes exactly those lines.
Both halves of that sentence are load-bearing, so a block that cannot take a
line of its own is refused rather than approximated:

    a `return` in a lambda   its end goes in bare, and would be skipped —
    or a composable          Compose refuses a `try` around composable
                             calls (a function body gets its end in a
                             `finally` and takes a return as it is);
    a body written on one    the begin and end lines would cross, and the
    line                     body would end up inside the begin line's
                             comment — where `--remove` would then delete it;
    code after the `{`, or   the new line could only get in by splitting a
    before the `}`, on the   line of the project's, and `--remove` deletes
    brace's line             lines, it does not join them back.

Each is reported as "mark by hand" and shown with the reason, as is a file
in shared Kotlin source (`src/commonMain` and its kin, where `android.*`
does not resolve) and a marker longer than `Trace.beginSection` takes. A comment
after the `{` is not code: the begin line goes in under it and the comment
stays where it was. Nothing else in the file is touched, its line endings
included, so `--remove` gives back the bytes `--apply` was given.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable, NamedTuple

from .config import DEFAULT_PREFIX, ConfigError
from .domains import (NATIVE_EXT, files_ending, files_named, gradle_module, in_test_set,
                      submodules)
from .domains import source_files as domains_source_files

TAG = "// echolot:mark"
# Exactly what `apply` writes, and nothing else. `remove` deletes whole lines,
# so a rule as loose as "the tag is somewhere in it" takes the line's real code
# along — which is how a one-line block used to be destroyed rather than merely
# mangled. A hand-written tag on a line of code is left alone, and `remove`
# returns it with its line number so the command can say where it is: kept
# without a word, it let "no `echolot:mark` lines found" stand over a tree
# that still had them.
#
# A function body gets its end in a `finally`, so the section closes on every
# way out: a `return`, a `throw`, an exception from a callee, and the end of a
# body Java would call unreachable after a `while (true)`. The `try {` and
# `} finally { … }` lines are written whole and tagged like the others.
_APPLIED_LINE = re.compile(
    r"^\s*(?:android\.os\.Trace\.(?:begin|end)Section\s*\([^)]*\)\s*;?"
    r"|try \{"
    r"|\} finally \{ android\.os\.Trace\.endSection\(\)\s*;?\s*\})\s*"
    + re.escape(TAG) + r"\s*$")
# `android.os.Trace.beginSection` throws for a longer name, and only while the
# app's trace tag is on: the app runs for the developer and crashes during the
# recording.
SECTION_NAME_MAX = 127
CAP = 7   # proposals shown; the rest is a count. Five to seven is a skeleton, not a survey.

# --- the vocabulary -----------------------------------------------------------

# The opening tag of an <activity> or <activity-alias>, the body read
# separately — see `launcher_activities`. A quoted value is taken whole, so a
# `>` inside one does not end the tag, and `closed` is the slash of a tag that
# closes itself.
_ACTIVITY_OPEN = re.compile(
    r"<(?P<tag>activity(?:-alias)?)\b(?P<attrs>(?:[^>\"'/]|\"[^\"]*\"|'[^']*')*)"
    r"(?P<closed>/)?>")
_XML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_ANDROID_NAME = re.compile(r"android:name\s*=\s*\"([^\"]+)\"")
_TARGET_ACTIVITY = re.compile(r"android:targetActivity\s*=\s*\"([^\"]+)\"")
_ACTION_MAIN = re.compile(r"android\.intent\.action\.MAIN")
_CATEGORY_LAUNCHER = re.compile(r"android\.intent\.category\.LAUNCHER")
_APPLICATION_TAG = re.compile(r"<application\b([^>]*)>", re.S)
_MANIFEST_PACKAGE = re.compile(r"<manifest\b[^>]*\bpackage\s*=\s*\"([^\"]+)\"", re.S)
_NAMESPACE = re.compile(r"\b(?:namespace|applicationId)\s*(?:=|\s)\s*[\"']([^\"']+)[\"']")

# Kotlin `override fun onCreate(` / Java `protected void onCreate(`.
# An annotation on the same line (`@Override protected void onCreate(`) and
# `final` count: missing them, the launcher was said not to override onCreate.
_ON_CREATE = re.compile(
    r"^[ \t]*(?:@[\w.]+(?:\([^)]*\))?[ \t]+)*"
    r"(?:(?:override|open|final|public|protected|private)[ \t]+)*"
    r"(?:fun|void)[ \t]+onCreate[ \t]*\(", re.M)
_SET_CONTENT = re.compile(r"\bsetContent\s*(?:\([^)]*\)\s*)?\{")
# What stands before a name on its own line when the line declares it rather
# than calls it: Kotlin's `fun` (a receiver included, `fun ComposeView.`),
# or Java's return type. `public void setContent(int a)` with its brace on the
# next line read as `setContent(…) { … }`, a call with a trailing lambda, and
# a Views-only app was told to add Compose's tracing library (#1005).
_DECLARES = re.compile(
    r"(?:\bfun[ \t]+(?:<[^>]*>[ \t]*)?(?:[\w.<>?]+\.)?"
    r"|(?<![\w.])(?!(?:return|else|do|try|throw|in|is|as)\b)[A-Za-z_][\w.]*(?:<[^>]*>)?(?:\[\])*[ \t]+)$")
_SET_CONTENT_VIEW = re.compile(r"\bsetContentView\s*\(")
_COMPOSABLE = re.compile(r"@Composable\b")
_ROOM_BUILDER = re.compile(r"\bRoom\s*\.\s*(?:databaseBuilder|inMemoryDatabaseBuilder)\s*\(")
_KOIN_START = re.compile(r"\bstartKoin\s*\{")
_HILT_APP = re.compile(r"@HiltAndroidApp\b")
# --- where anonymous threads are born -----------------------------------------
#
# The same rule as everything above: exact strings from somebody else's
# library, here the JDK's. A pool made through `Executors` or a bare `Thread`
# gets the default factory, and the default factory names its threads
# `pool-3-thread-1` and `Thread-12`. Those names reach the trace, every
# detector groups by them, and they say nothing.
#
# `HandlerThread(` is deliberately absent: it takes a name as its first
# argument, so it is already answered. Leaving it in counted fifteen sites on
# a real project where four were the real ones.
_EXECUTORS = re.compile(r"\bExecutors\s*\.\s*new([A-Za-z]+)\s*\(")
_POOL_CTOR = re.compile(r"\b(ThreadPoolExecutor|ScheduledThreadPoolExecutor|ForkJoinPool)\s*\(")
_BARE_THREAD = re.compile(r"(?<![A-Za-z0-9_])Thread\s*\(")
# Kotlin's `Thread { work() }`: the Runnable as a trailing lambda, and no
# parentheses to find. Its thread is `Thread-N` like any other; a return type,
# `fun worker(): Thread {`, is told apart by the colon before it.
_THREAD_LAMBDA = re.compile(r"(?<![A-Za-z0-9_.])Thread\s*\{")
# Already named, and the reason each is not a finding.
_NAMED_ALREADY = re.compile(
    r"\bThreadFactoryBuilder\b|\bsetNameFormat\b|"
    r"\bThread\.currentThread\(\)\s*\.\s*name\s*=|"
    r"\bnewThread\s*\(")
# A native thread attached to the VM with no name. ART gives it a Java peer
# whose name it makes up — `Thread-12` — and writes that over whatever
# `pthread_setname_np` set, so the renderer of a C++ core arrives in the
# trace as `Thread-18` exactly like a bare `new Thread(r)` (#1010). The last
# argument is the `JavaVMAttachArgs` with the name, in C (`(*vm)->
# AttachCurrentThread(vm, &env, NULL)`) as in C++ (`vm->AttachCurrentThread(
# &env, nullptr)`); a null there is the finding, and a variable is taken for
# named, since what it holds is not on the line.
_JNI_ATTACH = re.compile(r"\b(AttachCurrentThread(?:AsDaemon)?)\s*\(")
_NO_ATTACH_ARGS = re.compile(r"(?:nullptr|NULL|0|\(\s*void\s*\*\s*\)\s*(?:0|NULL|nullptr))")
_JVM_EXT = (".kt", ".java")
# Linux truncates a thread's `comm` to 15 characters, and the trace carries
# what is left: `pool-12-thread-` and `m.example.myapp`, the main thread of
# `com.example.myapp`, are both cut. A name longer than this is a name you
# will not read back.
COMM_MAX = 15

_CLASS_DECL = re.compile(r"\b(?:class|object)\s+([A-Za-z_][A-Za-z0-9_]*)")
_FUN_DECL = re.compile(r"\bfun\s+(?:<[^>]*>\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_RUNTIME_TRACING = re.compile(r"runtime[-.]tracing")
# The library runtime-tracing is built on. A project that has it has done the
# Perfetto SDK half of composition tracing already, and telling that project
# it has nothing is both wrong and the fastest way to be ignored.
_TRACING_PERFETTO = re.compile(r"tracing[-.]perfetto")
_CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*(?=[({])")
_KEYWORDS = {"if", "for", "while", "when", "try", "catch", "finally", "return", "else",
             "do", "run", "let", "also", "apply", "with", "repeat", "synchronized",
             "throw", "object", "fun", "class", "val", "var", "super", "this"}


def is_applied_line(line: str) -> bool:
    """A line `--apply` wrote: safe for `--remove` to delete whole."""
    return bool(_APPLIED_LINE.match(line))


def is_kept_line(line: str) -> bool:
    """A line `--remove` leaves where it is and names: it carries the tag in
    any shape but the one `--apply` writes, so something besides the marker
    is on it. `Markers.leftovers` counts these by the same rule (#703)."""
    return TAG in line and not is_applied_line(line)


@dataclass
class Proposal:
    kind: str                 # app_oncreate | activity_oncreate | set_content | set_content_view | compose_root | room_open | di_koin | anr_frame | pool_name | thread_name
    file: str                 # relative to root
    line: int                 # 1-based
    what: str                 # for a human
    marker: str               # AGENTTMP_…
    source: str               # manifest+lifecycle | api | call-from-setContent | anr | jdk | jni
    module: str
    applicable: bool          # --apply can do it mechanically
    reason: str = ""          # why not, or a caveat
    # for --apply: 0-based char offsets into the file's text
    open_at: int | None = None
    close_at: int | None = None
    lambda_body: bool = False
    # A composable's body, or a lambda: the end goes in bare. The Compose
    # compiler refuses a `try` around composable calls.
    composable: bool = False


@dataclass
class Plan:
    root: str
    module: str | None
    package: str | None
    proposals: list[Proposal] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)       # facts worth saying, not sites
    ambiguity: list[str] = field(default_factory=list)   # what needs a human's choice
    hidden: int = 0                                      # proposals beyond CAP
    # Why there is nothing to propose, when the mode knows better than the
    # manifest's sentence: an ANR report whose frames R8 named (#730).
    empty: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for p in d["proposals"]:
            for k in ("open_at", "close_at", "lambda_body", "composable"):
                p.pop(k, None)
        return d


# --- text helpers ---------------------------------------------------------------

def read_source(path: Path, strict: bool = False) -> str:
    """A source file's text as it is on disk, its line endings included.

    `read_text` turns `\\r\\n` into `\\n` on the way in and `write_text` writes
    `\\n` on the way out, so a CRLF file went through `--apply` and `--remove`
    and came back with every line ending changed — from a command whose whole
    promise is that the file comes back as it was. Decoded here with nothing
    translated, the offsets `plan` computes are offsets into the very text
    `apply` edits and writes back.

    `strict` is for the two that write: see `apply` for why a file that is
    not valid UTF-8 must not be read leniently there.
    """
    return path.read_bytes().decode("utf-8", errors="strict" if strict else "replace")


def strip_noise(text: str, strings: bool = True) -> str:
    """Strings and comments replaced by spaces, length and newlines kept.

    Brace matching and `return` detection run on this view, so a `}` inside
    a string literal or a `// return early` comment does not count.

    `strings=False` blanks the comments and leaves the strings: `--pools`
    has to see a string where the code has one — `Thread(r, "io")` is a
    thread with a name — and still not take a quote inside a comment for one.

    The scan goes from one place a comment or string can start to the next
    (`_NOISE_START`), and the text between is copied whole. It used to ask
    `_noise_at` at every character and blank one character at a time: 10
    million calls for `mark` on an app of 1,300 Kotlin and Java files, half
    of what `mark` spent (#559). `_noise_at` still decides, at each of those
    places, what starts there and where it ends.
    """
    out: list[str] = []
    done = 0
    while (start := _NOISE_START.search(text, done)) is not None:
        at = start.start()
        end, is_string = _noise_at(text, at)
        out.append(text[done:at])
        noise = text[at:end]
        out.append(noise if is_string and not strings else _blanked(noise))
        done = end
    out.append(text[done:])
    return "".join(out)


# Where `_noise_at` can find something: a comment's `//` or `/*`, a quote.
_NOISE_START = re.compile(r"""//|/\*|["']""")


def _blanked(noise: str) -> str:
    """Spaces in place of every character but a newline."""
    return "\n".join(" " * len(line) for line in noise.split("\n"))


def _noise_at(text: str, i: int) -> tuple[int | None, bool]:
    """Where the comment or string literal that starts at `i` ends, and
    whether it is a string. None when neither starts there.

    An unclosed comment or triple-quoted string runs to the end of the text;
    a quoted string that meets the end of its line ends there.
    """
    n = len(text)
    if text.startswith("//", i):
        j = text.find("\n", i)
        return (n if j < 0 else j), False
    if text.startswith("/*", i):
        j = text.find("*/", i + 2)
        return (n if j < 0 else j + 2), False
    if text.startswith('"""', i):
        j = text.find('"""', i + 3)
        return (n if j < 0 else j + 3), True
    if text[i] in "\"'":
        return _quoted_end(text, i), True
    return None, False


def _quoted_end(text: str, i: int) -> int:
    """Just past the quote that closes the one opened at `i`, a backslash
    escaping the character after it; or past the end of the line, for a
    string the line ends first."""
    quote, j = text[i], i + 1
    while j < len(text) and text[j] != quote and text[j] != "\n":
        j += 2 if text[j] == "\\" else 1
    return min(len(text), j + 1)


def _blank(out: list[str], start: int, end: int) -> None:
    """Spaces over [start, end), every newline kept where it was."""
    for k in range(start, end):
        if out[k] != "\n":
            out[k] = " "


def match_brace(clean: str, open_at: int) -> int | None:
    """Index of the `}` closing the `{` at open_at, on a noise-free text."""
    depth = 0
    for i in range(open_at, len(clean)):
        c = clean[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
    return None


def line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def one_line_body(text: str, open_at: int | None, close_at: int | None) -> bool:
    """Is this block's `{ … }` all on one source line?

    `apply` puts the begin line under the `{`'s line and the end line over
    the `}`'s, and on one line there is no room between the two. An earlier
    `apply` put them in anyway, and the second insert landed *before* the
    first: the end marker came out above the block, and the body was
    swallowed by the begin line's trailing `// echolot:mark`. `remove` then
    deleted that line whole and the body went with it, which is the one thing
    this module promises never to do.

    `setContent { AppRoot() }` is the shape a great deal of Compose is written
    in, so this is not a corner. Refused and said out loud, the way a `return`
    in the body already is.
    """
    if open_at is None or close_at is None:
        return False
    return "\n" not in text[open_at:close_at]


# What may share a line with a block's brace and still leave that line to
# itself: blanks, and comments that close on the same line — after the `{`
# a `/* … */` or a `// …`, before the `}` only the first. Anything else is
# the project's code.
_OPEN_TAIL = re.compile(r"[ \t]*(?:/\*(?:(?!\*/).)*\*/[ \t]*)*(?://.*)?\r?")
_CLOSE_HEAD = re.compile(r"[ \t]*(?:/\*(?:(?!\*/).)*\*/[ \t]*)*")


def brace_lines(text: str, open_at: int, close_at: int) -> tuple[int, int] | str:
    """Where whole lines go in around a block's body, or why they cannot.

    `(begin_at, end_at)`: the start of the line after the `{`'s, and the
    start of the `}`'s own line. A line put in at either sits between two of
    the project's lines, and deleting it gives back exactly what was there.

    That holds only while the `{` ends its line and the `}` begins its own,
    blanks and comments aside. `apply` used to put the begin line right after
    the `{` whatever followed it: `setContent { AppTheme {` became a begin
    line with `AppTheme {` trailing behind its `// echolot:mark`, commented
    out, and the file stopped compiling — while `--remove`, which deletes only
    lines of the exact applied shape, could not take that line back out. A
    comment after the `{` went the same way and left a begin with no end once
    `--remove` had run. Code before the `}` would have put the end line above
    it, inside whatever block that code closes. `--remove` deletes lines and
    joins none back together, so a block like that is refused, and the reason
    names the line to move.
    """
    eol = text.find("\n", open_at)
    if eol < 0 or eol >= close_at:
        return "the whole body is on one line — split the block, or mark by hand"
    if not _OPEN_TAIL.fullmatch(text, open_at + 1, eol):
        return ("code follows the `{` on its line — move it to a line of its "
                "own, or mark by hand")
    bol = text.rfind("\n", 0, close_at) + 1
    if not _CLOSE_HEAD.fullmatch(text, bol, close_at):
        return ("code comes before the `}` on its line — move it to a line of "
                "its own, or mark by hand")
    return eol + 1, bol


def _why_not(open_at: int | None, has_return: bool, flat: bool,
             close_at: int | None = 0, text: str | None = None) -> str:
    """Why a block cannot take a begin/end pair mechanically. Empty when it can.

    Every refusal has to carry its reason. A row printed with `·` and nothing
    after it reads as the tool declining without saying why, and there is no
    way for a reader to tell that from a bug — which is what the unclosed
    brace below produced: `find_lambda` finds the `{` and `match_brace`
    returns None, so the proposal was not applicable and the reason was the
    empty string.

    With the file's `text`, a block whose braces share their lines with code
    is refused here too — see `brace_lines` — so the plan says so before
    `--apply` has to.
    """
    if open_at is None:
        return "no block body found"
    if close_at is None:
        return "the block's closing brace was not found — the file may not parse"
    if has_return:
        return "has a return in its body — mark by hand"
    if flat:
        return "the whole body is on one line — split the block, or mark by hand"
    if text is not None:
        room = brace_lines(text, open_at, close_at)
        if isinstance(room, str):
            return room
    return ""


def _rel(path: Path, root: Path) -> str:
    """A path relative to root, with `/` on every system.

    `under_allowed` splits on `/`, and `scan` writes these into YAML in
    double quotes: on Windows every site read as outside `allowed`, and a
    `\\s` in a path did not load.
    """
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


# --- discovery -----------------------------------------------------------------

def source_files(root: Path) -> list[Path]:
    """This module's half of the walk: what sits under a `src/`, and in the
    folders the modules' scripts name for their `main` sources
    (`named_source_folders`), tests left out.

    The walk itself is `domains.source_files`, which prunes as it goes
    instead of reading the whole tree and discarding afterwards. A test
    source set does not run in the app being measured: an `androidTest`
    file that builds the Room database was proposed as where it opens, and
    then listed outside `instrumentation.allowed` (#814). What looks for
    markers already planted walks the whole tree, tests included.

    A module whose script says `java.srcDirs("java")` keeps its code beside
    the script, in no `src/`: `scan` drafted that folder into `allowed`
    (#1101), and `mark` proposed nothing there and said the Application
    class had no source (#1162).
    """
    found = set(domains_source_files(root, under_src=True))
    for folder in named_source_folders(root):
        found.update(domains_source_files(folder))
    return sorted(p for p in found if not in_test_set(p, root))


def named_source_folders(root: Path) -> list[Path]:
    """The folders the modules' build scripts name for their `main` sources
    with `java.srcDirs` or `kotlin.srcDirs` (`source_sets`) that lie in no
    `src/` folder and inside the root: what `source_files` walks besides
    every `src/`. A test set's are not read (#814)."""
    out: set[Path] = set()
    for script in build_scripts(root):
        for folder in source_sets(script, root).get("main", SourceSet()).sources:
            if folder.is_dir() and _inside(folder, root) and "src" not in Path(os.path.relpath(folder, root)).parts:
                out.add(folder)
    # The outer first, and one inside another once: the walk of the outer
    # reads it.
    kept: list[Path] = []
    for folder in sorted(out, key=lambda p: (len(p.parts), p)):
        if not any(k in folder.parents for k in kept):
            kept.append(folder)
    return kept


class Manifest(NamedTuple):
    """The manifest the build reads for a module's `main` source set, and the
    module's folder: the one its build script is in, which a manifest the
    script names need not be under."""
    path: Path
    module: Path


def manifests(root: Path) -> list[Manifest]:
    """Every module's `main` manifest, from the pruned walk.

    The one a module's own build script names with `manifest.srcFile`
    (`source_sets`), where it names one; else every manifest under a `main`
    folder, AGP's default being `src/main/AndroidManifest.xml`. A project laid
    out as Android Studio's older ones were keeps a library's manifest beside
    its build script and its code in `src/`, and that manifest declared the
    app's launcher Activity: read off `src/main` alone, `scan` found no app,
    `mark` had nothing to mark, and the start page told the root of the
    project that no Android app was in its folder (#1101). A module whose
    script names another file has its `src/main` one left out, as the build
    leaves it out.

    A Kotlin Multiplatform module that applies the Android plugin for
    multiplatform libraries, `com.android.kotlin.multiplatform.library`, has
    it at `src/androidMain/AndroidManifest.xml`, where that plugin reads it:
    what it declares, an Activity, a provider, the `Application`, is merged
    into the app like a library's. Another target's source set, `iosMain`, or
    a desktop program has none.

    `rglob` found them inside a git worktree parked under `.claude/` too, so
    the app module appeared twice and `plan` asked for `--module` to tell two
    copies of the same manifest apart.
    """
    named: dict[Path, Path] = {}
    for script in build_scripts(root):
        mf = source_sets(script).get("main", SourceSet()).manifest
        if mf is not None and _inside(mf, root) and mf.is_file():
            named[script.parent] = mf
    replaced = {m / "src" / "main" / "AndroidManifest.xml" for m in named}
    every = files_named(root, "AndroidManifest.xml")
    # Relative to the root: a checkout inside a directory named `main` let
    # every `src/debug` manifest through.
    found = {Manifest(p, module_dir_of(p, root)) for p in every
             if "main" in p.relative_to(root).parts and p not in replaced}
    from . import scan   # `scan` reads this module: imported where it is used
    found |= {Manifest(p, p.parents[2]) for p in every
              if p.relative_to(root).parts[-3:-1] == ("src", "androidMain") and p.parents[2] not in named
              and scan.applies_kmp_android_library(root, p.parents[2])}
    return sorted(found | {Manifest(mf, m) for m, mf in named.items()})


def no_launcher(root: Path, read: list[Manifest] | None = None) -> str:
    """That no manifest read here declares a launcher Activity, naming the
    ones read, in the words `scan` and `mark` both say. "Pass --root" after
    a note that named no file sent the reader to a module whose manifest went
    unread again (#1101)."""
    read = manifests(root) if read is None else read
    if not read:
        return ("no manifest here declares a launcher Activity: there is none where echolot reads one, a "
                "module's src/main/AndroidManifest.xml or the file its build script names with manifest.srcFile")
    names = [_rel(m.path, root) for m in read]
    listed = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
    if len(names) == 1:
        return f"the one manifest read here, {listed}, declares no launcher Activity"
    return f"none of the {len(names)} manifests read here declares a launcher Activity: {listed}"


def _inside(path: Path, root: Path) -> bool:
    """Whether a path made whole lies under the root, `..` and all."""
    try:
        rel = os.path.relpath(path, root)
    except ValueError:   # another drive
        return False
    return rel != os.pardir and not rel.startswith(os.pardir + os.sep)


def module_name(module: Path, root: Path) -> str:
    """`:path:module` of a module's folder, by the build script in it or the
    nearest one above."""
    return gradle_module(module / "build.gradle", root)


def build_scripts(root: Path) -> list[Path]:
    """Every module's build script, from the pruned walk."""
    return [p for p in files_ending(root, (".gradle", ".gradle.kts")) if p.name in _BUILD_SCRIPTS]


_BUILD_SCRIPTS = ("build.gradle", "build.gradle.kts")


# --- what a build script sets of its source sets' files -------------------------

class SourceSet(NamedTuple):
    """What a module's build script sets of one source set's files: the
    manifest `manifest.srcFile` names, and the folders `java.srcDirs` and
    `kotlin.srcDirs` name. Each a path made whole from the module's folder."""
    manifest: Path | None = None
    sources: tuple[Path, ...] = ()


# Where a script configures source sets: their container, `sourceSets { … }`,
# or one set through it, `sourceSets.main`, `sourceSets["main"]`,
# `sourceSets.getByName("main")`. Matched on the text with strings blanked.
_SOURCE_SETS = re.compile(r"\bsourceSets\b\s*(?:(?P<open>\{)|\??\.\s*(?=[A-Za-z_])|(?=\[))")
# One set, by how a script names it: `main`, `getByName("main")`,
# `named("main")`, `maybeCreate("free")`, Kotlin's `["main"]`, Groovy's
# `'main'`, then its block, `.apply { … }` or `.configure { … }` included, or
# the rest of a statement that goes through it (`main.manifest.srcFile …`).
_SET = (r"""(?:(?:getByName|named|maybeCreate|create|register|findByName)\s*\(\s*["'](?P<call>[\w-]+)["']\s*\)"""
        r"""|\[\s*["'](?P<index>[\w-]+)["']\s*\]|["'](?P<quoted>[\w-]+)["']|(?P<word>[A-Za-z_]\w*))"""
        r"""(?:\s*\??\.\s*(?:apply|configure|run|also)\b)?\s*(?P<then>[{.])""")
_SET_AFTER = re.compile(_SET)
_SET_ENTRY = re.compile(r"(?<![\w.$])" + _SET)
# Words that open a block or a chain inside the container and name no set.
_NOT_A_SET = frozenset({"all", "configureEach", "forEach", "each", "matching", "whenObjectAdded",
                        "apply", "configure", "run", "also", "let", "with", "it", "this",
                        "getting", "creating", "if", "else", "when", "try", "do", "for", "while",
                        "finally"})
# A set's manifest, called or assigned: `manifest.srcFile("x")`,
# `manifest.srcFile 'x'`, `manifest.srcFile = file("x")`, `manifest { srcFile "x" }`.
_SRC_FILE = re.compile(r"\bmanifest\s*(?:\.\s*srcFile|\{\s*srcFile)\b")
# Its sources: `java.srcDirs("src", "gen")`, `java.srcDir 'src'`,
# `java.srcDirs = ['src']`, `kotlin.setSrcDirs(listOf("src"))`, `java { srcDirs … }`.
_SRC_DIRS = re.compile(r"\b(?:java|kotlin)\s*(?:\.\s*(?:srcDirs?|setSrcDirs)|\{\s*(?:srcDirs?|setSrcDirs))\b")
# A string literal, and where one names a path from another folder than the
# module's: the root project's, the build's output, a parent.
_PATH_LITERAL = re.compile(r"""(["'])((?:(?!\1)[^\\\n]|\\.)*)\1""")
_ELSEWHERE = re.compile(r"\b(?:rootProject|rootDir|settingsDir|buildDir|buildDirectory|parent|parentFile"
                        r"|getParentFile)\b")
_PROJECT_DIR = re.compile(r"^\$(?:\{\s*(?:project\.)?projectDir\s*\}|(?:project\.)?projectDir\b)/*")


def source_sets(script: Path, root: Path | None = None) -> dict[str, SourceSet]:
    """The source sets a module's build script sets files of, by name: one
    reader for `scan` and `mark` (#1101).

    Read off the text as a person reads it, nothing evaluated: the sets a
    script names in `sourceSets { … }` or through it, and in each the paths
    written as strings, from the module's folder (`file("x")`, `"x"`,
    `"$projectDir/x"`). A string under an `if` counts whichever way it goes:
    `java.srcDirs(if (v4) listOf("src", "vlc4/src") else listOf("src",
    "vlc3/src"))` names three folders of the build's sources. A path from
    another folder (`rootProject.file`, `$buildDir`) or built in code is left
    out, and so is a set configured from a convention plugin.

    With `root`, the repository's top, the scripts the module's script
    applies with `apply from:`, and those they apply, are read too, as
    `scan.applied_scripts` finds them: Gradle runs each against the module,
    so a path in one is from the module's folder as well. A library kept its
    sources in `main/src` and named that folder only in a script its script
    applied through another, and `scan` left it out of `allowed` (#1444).
    """
    try:
        text = script.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    texts = [text]
    if root is not None:
        from . import scan   # `scan` reads this module: imported where it is used
        gradle = scan.gradle_build_of(root, script.parent)
        texts += [body for _, body in
                  scan.applied_scripts(root, gradle, script, strip_noise(text, strings=False))[0]]
    module = script.parent
    found: dict[str, SourceSet] = {}
    for one in texts:
        if "sourceSets" in one:
            _read_sets(one, module, found)
    return found


def _read_sets(text: str, module: Path, found: dict[str, SourceSet]) -> None:
    """`source_sets` of one script's text, added to `found`."""
    # Comments out on both; strings kept on one, for the names and the paths,
    # and blanked on the other, for the braces and the words.
    kept, code = strip_noise(text, strings=False), strip_noise(text)
    for name, start, end in _set_spans(kept, code):
        manifest, sources = found.get(name, SourceSet())
        for m in _SRC_FILE.finditer(code, start, end):
            named = _paths(kept[m.end():_statement_end(code, m.end())], module)
            manifest = named[0] if named else manifest
        for m in _SRC_DIRS.finditer(code, start, end):
            sources += tuple(dict.fromkeys(p for p in _paths(kept[m.end():_statement_end(code, m.end())], module)
                                           if p not in sources))
        found[name] = SourceSet(manifest, sources)


def _set_spans(kept: str, code: str) -> list[tuple[str, int, int]]:
    """Each place a script configures a source set: the set's name, and where
    the text that configures it begins and ends."""
    out = []
    for m in _SOURCE_SETS.finditer(code):
        if not m.group("open"):
            one = _SET_AFTER.match(kept, m.end())
            span = _set_span(one, kept, code) if one else None
            out += [span] if span else []
            continue
        close = match_brace(code, m.end() - 1)
        if close is None:
            continue
        for one in _SET_ENTRY.finditer(kept, m.end(), close):
            # The container's own entries, not what their blocks hold.
            if code.count("{", m.end(), one.start()) == code.count("}", m.end(), one.start()):
                span = _set_span(one, kept, code)
                out += [span] if span else []
    return out


def _set_span(one: re.Match, kept: str, code: str) -> tuple[str, int, int] | None:
    """A set named by `_SET`, and the span that configures it: its block, or
    the rest of the statement after it. None where the match is no set, or
    is inside a string."""
    if one.group("word") in _NOT_A_SET:
        return None
    name = one.group("call") or one.group("index") or one.group("quoted") or one.group("word")
    at = one.start("then")
    if code[at] != kept[at]:
        return None
    if kept[at] == ".":
        return name, at, _statement_end(code, at + 1)
    close = match_brace(code, at)
    return None if close is None else (name, at + 1, close)


def _statement_end(code: str, start: int) -> int:
    """Where the statement that runs on from `start` ends: at its line's end,
    a `;` or the `}` around it, past any `(` or `[` it has opened."""
    depth = 0
    for i in range(start, len(code)):
        c = code[i]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
            if depth < 0:
                return i
        elif depth == 0 and c in "\n;}":
            return i
    return len(code)


def _paths(arg: str, module: Path) -> list[Path]:
    """The paths the string literals of an argument name, from the module's
    folder, made whole. A literal is left out when it is built in code (a
    template other than `$projectDir`), absolute, or from another folder:
    after `rootProject`, `$rootDir` or the build directory."""
    out: list[Path] = []
    after = 0
    for m in _PATH_LITERAL.finditer(arg):
        elsewhere = _ELSEWHERE.search(arg, after, m.start())
        after = m.end()
        value = _PROJECT_DIR.sub("", m.group(2), count=1)
        if elsewhere or not value or "$" in value or value.startswith(("/", "\\", "~")) \
                or re.match(r"[A-Za-z]:[\\/]", value):
            continue
        out.append(Path(os.path.normpath(module / value)))
    return out


def launcher_activities(text: str) -> list[str]:
    """Class names of activities whose intent-filter has MAIN and LAUNCHER.

    An element's body runs to its own closing tag and never past the next
    activity's opening one, and a tag that closes itself has no body at all.
    One pattern used to do both jobs, and for `<activity android:name=
    ".SettingsActivity" />` it read on to the next `</activity>` — taking the
    launcher's intent-filter along, so the settings screen was named the
    entry point and `--apply` marked its onCreate. Commented-out elements are
    dropped first: the build does not see them either.

    An `<activity-alias>` names its class by `targetActivity`, and an app that
    switches its icon has several aliases for one activity. Each class is
    listed once, by its simple name — the one every search below uses — or
    the same activity counted twice was "several launcher activities", an
    ambiguity that stopped `--apply` and that no flag could settle.
    """
    out: list[str] = []
    for _, attrs in launcher_elements(text):
        chosen = _TARGET_ACTIVITY.search(attrs) or _ANDROID_NAME.search(attrs)
        if chosen and simple_name(chosen.group(1)) not in {simple_name(n) for n in out}:
            out.append(chosen.group(1))
    return out


def launcher_elements(text: str) -> list[tuple[str, str]]:
    """Each `<activity>` and `<activity-alias>` a launcher opens, as (tag,
    attributes), in the manifest's order: the rule `launcher_activities`
    reads class names by, and `scan` the component `am start` takes."""
    text = _XML_COMMENT.sub("", text)
    opens = list(_ACTIVITY_OPEN.finditer(text))
    out: list[tuple[str, str]] = []
    for i, m in enumerate(opens):
        if m.group("closed"):
            continue
        stop = opens[i + 1].start() if i + 1 < len(opens) else len(text)
        close = re.compile(r"</" + m.group("tag") + r"\s*>").search(text, m.end(), stop)
        body = text[m.end():close.start() if close else stop]
        if _ACTION_MAIN.search(body) and _CATEGORY_LAUNCHER.search(body):
            out.append((m.group("tag"), m.group("attrs")))
    return out


def activity_names(root: Path) -> set[str]:
    """The simple names of the Activities the modules' manifests declare,
    an alias by its target."""
    out: set[str] = set()
    for mf, _ in manifests(root):
        try:
            text = _XML_COMMENT.sub("", mf.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        for m in _ACTIVITY_OPEN.finditer(text):
            named = _TARGET_ACTIVITY.search(m.group("attrs")) or _ANDROID_NAME.search(m.group("attrs"))
            if named:
                out.add(simple_name(named.group(1)))
    return out


def application_class(text: str) -> str | None:
    m = _APPLICATION_TAG.search(text)
    if not m:
        return None
    n = _ANDROID_NAME.search(m.group(1))
    return n.group(1) if n else None


def module_dir_of(manifest: Path, root: Path) -> Path:
    """The folder of the module a manifest is of, inside `root`: the one
    above the nearest `src` (`<module>/src/main/AndroidManifest.xml`), else
    the nearest with a build script (a manifest beside its module's script,
    `manifest.srcFile("AndroidManifest.xml")`, #1101), else the manifest's
    own.

    Both climbs stop at the root. The one to `src` went on to the file
    system's root: in a checkout at `~/src/proj`, a manifest with no `src`
    of its own above it took the folder above `~/src` for its module, which
    has no namespace, and a launcher alias written `.Launcher` was left
    unresolved (#1163)."""
    p = manifest.parent
    while p != root and p.parent != p:
        if p.name == "src":
            return p.parent
        p = p.parent
    p = manifest.parent
    while not any((p / name).is_file() for name in ("build.gradle.kts", "build.gradle")):
        if p == root or p.parent == p:
            return manifest.parent
        p = p.parent
    return p


def module_package(module_dir: Path, manifest_text: str) -> str | None:
    m = _MANIFEST_PACKAGE.search(manifest_text)
    if m:
        return m.group(1)
    for name in ("build.gradle.kts", "build.gradle"):
        f = module_dir / name
        if f.exists():
            t = f.read_text(encoding="utf-8", errors="replace")
            m = _NAMESPACE.search(t)
            if m:
                return m.group(1)
    return None


def module_ids(module_dir: Path, manifest_text: str) -> set[str]:
    """Every id a module is known by: the manifest's package, its namespace
    and its applicationId — what `project.package` can be one of, with a
    suffix after it."""
    ids = set(_MANIFEST_PACKAGE.findall(manifest_text))
    for name in ("build.gradle.kts", "build.gradle"):
        f = module_dir / name
        if f.exists():
            ids.update(_NAMESPACE.findall(f.read_text(encoding="utf-8", errors="replace")))
    return ids


def _installs_as(package: str, ids: set[str], exact: bool) -> bool:
    """Whether a module known by `ids` installs as `package`.

    `project.package` is the package as installed — for a benchmark build
    often `com.example.app.benchmark` — and a module's namespace equalled it
    only without a suffix. A glob, what `project.process` holds, is matched as
    one.
    """
    if any(c in package for c in "*?["):
        return any(fnmatch.fnmatchcase(i, package) for i in ids)
    if exact:
        return package in ids
    return any(package.startswith(i + ".") for i in ids)


def simple_name(class_ref: str) -> str:
    return class_ref.rsplit(".", 1)[-1]


def read_sources(files: list[Path]) -> dict[Path, str]:
    """Every source read once, for the searches below to share.

    `plan` looks for the Application class, then the launcher Activity, then
    a composable per name `setContent` calls, then Room and Koin and Hilt —
    and each search used to open every file in the project again. On a
    checkout of any size that is the whole tree read six or seven times over
    for four answers, and the searches are what `mark` spends its time on.

    Read by `read_source`, so the offsets taken from these texts are good
    for `apply` as they are.
    """
    out: dict[Path, str] = {}
    for p in files:
        try:
            out[p] = read_source(p)
        except OSError:
            continue
    return out


def find_class_file(root: Path, module_dir: Path | None, name: str,
                    sources: dict[Path, str]) -> Path | None:
    """The source file declaring `class <name>`, the manifest's module first."""
    pat = re.compile(r"\b(?:class|object)\s+" + re.escape(name) + r"\b")
    hits = [p for p, text in sources.items() if pat.search(text)]
    if not hits:
        return None
    if module_dir is not None:
        inside = [p for p in hits if module_dir in p.parents]
        if inside:
            return inside[0]
    return hits[0]


# --- a class's declaration ------------------------------------------------------

_WORD = re.compile(r"[A-Za-z_]\w*")
_TYPE_NAME = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
# What may stand between a Kotlin class's name and its primary constructor.
_KOTLIN_BEFORE_PARAMS = {"private", "protected", "internal", "public", "constructor"}
_JAVA_CLAUSES = ("extends", "implements", "permits")


@dataclass
class ClassHeader:
    """A class declaration up to its body, read from text with the noise blanked.

    `supertypes` in the order written, each with what the declaration says
    it is: "class" — Kotlin's written with a constructor call, `Base()`,
    and Java's `extends`; "interface" — Kotlin's delegated with `by`, and
    Java's `implements`, and Kotlin's name alone where a primary constructor
    is written; "bare" — Kotlin's name alone where none is: an interface, or
    the superclass of a class that calls `super` from a secondary
    constructor. `open_at` is the body's `{`; None when the declaration has
    no body.
    """
    supertypes: list[tuple[str, str]]
    open_at: int | None


def _ws(clean: str, i: int) -> int:
    while i < len(clean) and clean[i].isspace():
        i += 1
    return i


def _word_at(clean: str, i: int) -> str:
    m = _WORD.match(clean, i)
    return m.group() if m else ""


def _closing(clean: str, i: int) -> int:
    """Just past the bracket that closes the `(`, `[` or `<` at i.

    Only that kind is counted: a `<` in a default value inside a primary
    constructor is a comparison, and a `(` inside type arguments is a
    function type's. The `>` of an arrow, `->`, closes nothing. The end of
    the text when nothing closes it.
    """
    opening = clean[i]
    closing = {"(": ")", "[": "]", "<": ">"}[opening]
    depth = 0
    for k in range(i, len(clean)):
        c = clean[k]
        if c == opening:
            depth += 1
        elif c == closing and not (c == ">" and clean[k - 1] == "-"):
            depth -= 1
            if depth == 0:
                return k + 1
    return len(clean)


def _past_annotations(clean: str, i: int) -> int:
    """Past the annotations from i — `@Ann`, `@Ann(…)`, `@[A B]` — and the
    whitespace after them."""
    while True:
        i = _ws(clean, i)
        if not clean.startswith("@", i):
            return i
        if clean.startswith("[", i + 1):
            i = _closing(clean, i + 1)
            continue
        m = _TYPE_NAME.match(clean, i + 1)
        if m is None:
            return i
        i = _closing(clean, m.end()) if clean.startswith("(", m.end()) else m.end()


def _past_type(clean: str, i: int) -> tuple[str | None, int]:
    """The type written at i — its name, and where it ends.

    `Base`, `com.example.Base<T>`, `Base?`, annotations before it skipped.
    A function type, `(A) -> B`, has no name to give.
    """
    i = _past_annotations(clean, i)
    if clean.startswith("(", i):
        end = _closing(clean, i)
        if clean.startswith("->", arrow := _ws(clean, end)):
            end = _past_type(clean, arrow + 2)[1]
        return None, end
    m = _TYPE_NAME.match(clean, i)
    if m is None:
        return None, i
    j = m.end()
    if clean.startswith("<", j):
        j = _closing(clean, j)
    if clean.startswith("?", j):
        j += 1
    return m.group(), j


def _past_delegate(clean: str, i: int) -> int:
    """Past the expression after `by`: names, calls, indexing, member access."""
    i = _ws(clean, i)
    while i < len(clean):
        if m := _WORD.match(clean, i):
            i = m.end()
        elif clean[i] in "([<":
            i = _closing(clean, i)
        elif clean[i] in ".?!":
            i += 1
        else:
            break
    return i


def _kotlin_supertypes(clean: str, i: int) -> tuple[list[tuple[str, str]], int]:
    """The list after a Kotlin class's `:`, and where it ends.

    A comma, and the newlines around one, is what continues it; a body-less
    declaration ends at its last supertype, not at the next `{` in the file.
    """
    out: list[tuple[str, str]] = []
    while True:
        name, j = _past_type(clean, i)
        k = _ws(clean, j)
        kind = "bare"
        if clean.startswith("(", k):
            kind, k = "class", _ws(clean, _closing(clean, k))
        elif _word_at(clean, k) == "by":
            kind, k = "interface", _ws(clean, _past_delegate(clean, k + 2))
        if name:
            out.append((name, kind))
        if not clean.startswith(",", k):
            return out, k
        i = k + 1


def _past_constraints(clean: str, i: int) -> int:
    """Past Kotlin's `where T : A, U : B` from i, which holds the `where`."""
    i = _ws(clean, i + len("where"))
    while True:
        j = _past_annotations(clean, i)
        k = _ws(clean, j + len(_word_at(clean, j)))
        if not clean.startswith(":", k):
            return i
        i = _ws(clean, _past_type(clean, k + 1)[1])
        if not clean.startswith(",", i):
            return i
        i = _ws(clean, i + 1)


def _java_supertypes(clean: str, i: int) -> tuple[list[tuple[str, str]], int]:
    """`extends`, `implements` and `permits` from i, and where they end.

    The classes after `permits` are subclasses, not supertypes.
    """
    out: list[tuple[str, str]] = []
    while (clause := _word_at(clean, i)) in _JAVA_CLAUSES:
        i += len(clause)
        while True:
            name, j = _past_type(clean, i)
            if name and clause != "permits":
                out.append((name, "class" if clause == "extends" else "interface"))
            i = _ws(clean, j)
            if not clean.startswith(",", i):
                break
            i += 1
    return out, i


def class_header(clean: str, name: str) -> ClassHeader | None:
    """Class or object `name`'s declaration in `clean`; None when it has none.

    Read token by token from the name: type parameters, whose `T : Bound`
    and `T extends Bound` are not supertypes; Kotlin's annotations,
    visibility and `constructor` before a primary constructor, which is
    stepped over whole, its nested parentheses included; then the
    supertypes, across lines and comments.
    """
    m = re.search(r"\b(?:class|object)\s+" + re.escape(name) + r"\b", clean)
    if m is None:
        return None
    i = _ws(clean, m.end())
    if clean.startswith("<", i):
        i = _ws(clean, _closing(clean, i))
    if _word_at(clean, i) in _JAVA_CLAUSES:
        supertypes, i = _java_supertypes(clean, i)
    else:
        while (word := _word_at(clean, i := _past_annotations(clean, i))) \
                in _KOTLIN_BEFORE_PARAMS:
            i += len(word)
        primary = clean.startswith("(", i)
        if primary:
            i = _ws(clean, _closing(clean, i))
        supertypes = []
        if clean.startswith(":", i):
            supertypes, i = _kotlin_supertypes(clean, i + 1)
        if primary:
            # A primary constructor calls the superclass's in the list: a
            # name without a call next to it is an interface.
            supertypes = [(n, "interface" if kind == "bare" else kind)
                          for n, kind in supertypes]
        if _word_at(clean, i) == "where":
            i = _past_constraints(clean, i)
    return ClassHeader(supertypes, i if clean.startswith("{", i) else None)


def base_classes(text: str, name: str) -> list[str]:
    """What class `name` can inherit from, as its declaration writes it.

    The supertype the declaration says is the class: in Kotlin the one
    written with a constructor call, wherever it stands in the list —
    `class App : HasInjector, BaseApp()` — and in Java the one after
    `extends`. The first name after the colon was taken, so an Application
    that lists an interface first was told it does not override onCreate,
    with no base looked in, though its base does (#1075).

    With no call in the list, the bare supertypes, in order: a Kotlin class
    with no primary constructor writes its superclass bare, as it writes
    its interfaces, and only their declarations say which is which.
    Delegated supertypes (`by`) and Java's `implements` are interfaces and
    are never in it.
    """
    head = class_header(strip_noise(text), name)
    if head is None:
        return []
    called = [n for n, kind in head.supertypes if kind == "class"]
    return called[:1] or [n for n, kind in head.supertypes if kind == "bare"]


def inherited_on_create(root: Path, module_dir: Path | None, name: str, text: str,
                        sources: dict[Path, str]
                        ) -> tuple[Path, str, str, tuple] | list[str]:
    """The onCreate `name` inherits from a base class of this project's own.

    (file, text, base class, what `find_on_create` gives) for the nearest base
    declared in the sources that overrides it; when none does, the bases of
    the project's own that were looked in. An app whose `Application` extends
    an in-repo base that declares `final override fun onCreate()` was told it
    does not override onCreate, and nothing was proposed for bindApplication
    (#924). The walk stops at a base no source declares — `Application`, a
    library's — and at a cycle. Of the bare supertypes a Kotlin class with
    no primary constructor lists, the first the sources declare as a class
    is its base; an interface is never declared as one.
    """
    walked: list[str] = []
    seen = {name}
    while True:
        for base in map(simple_name, base_classes(text, name)):
            if base not in seen and (f := find_class_file(root, module_dir, base,
                                                           sources)) is not None:
                break
        else:
            return walked
        name = base
        seen.add(name)
        walked.append(name)
        text = sources[f]
        oc = find_on_create(text, name)
        if oc is not None:
            return f, text, name, oc


_RETURN = re.compile(r"\breturn\b(?:@(\w+))?")
_JAVA_NESTED = re.compile(r"->\s*\{|\bnew\s+[\w.<>]+\s*\([^()]*\)\s*\{")


def leaves(body: str, name: str, java: bool = False) -> bool:
    """Whether a `return` in this (noise-stripped) body leaves the function `name`.

    Kotlin: a bare `return`, which in an inline lambda leaves the function
    too, and `return@name`; any other label leaves only its lambda —
    `return@setOnClickListener` skipped no end line, and refused a whole
    onCreate. Java: a `return` inside a lambda body or an anonymous class
    leaves only that, so those bodies are blanked out first.
    """
    if java:
        out = list(body)
        for m in _JAVA_NESTED.finditer(body):
            close = match_brace(body, m.end() - 1)
            if close is not None:
                _blank(out, m.end(), close)
        return re.search(r"\breturn\b", "".join(out)) is not None
    return any(m.group(1) in (None, name) for m in _RETURN.finditer(body))


def find_on_create(text: str, cls: str | None = None
                   ) -> tuple[int, int | None, int | None, bool] | None:
    """(line, open_at, close_at, has_return) of `cls`'s own onCreate override.

    The one directly in that class's body, one level deep. The first in the
    file was taken whoever it belonged to: a `RoomDatabase.Callback`'s
    `onCreate(db)` in a property above `App.onCreate`, or the Application's
    where the Activity shares its file, got the marker. And it is looked for
    in the code alone: an old `onCreate` kept in a comment made the next `{`
    in code the block, inside another function. Without a class, or with one
    this file does not declare, the first in the file.

    The body is the `{` that ends `class_header`'s reading. The first `{`
    after the name used to be: a base declared without a body,
    `abstract class Middle : Base()`, took the body of the next class in its
    file for its own, and that class's onCreate with it.
    """
    clean = strip_noise(text)
    body = None
    if cls and (head := class_header(clean, cls)) is not None:
        if head.open_at is None:
            return None
        close = match_brace(clean, head.open_at)
        body = (head.open_at, close) if close is not None else None
    lo, hi = (body[0] + 1, body[1]) if body else (0, len(clean))
    for m in _ON_CREATE.finditer(clean, lo, hi):
        before = clean[lo:m.start()]
        if body is None or before.count("{") == before.count("}"):
            break
    else:
        return None
    # the `{` after the signature's closing paren, allowing an annotation-free
    # single-line signature and a multi-line parameter list
    depth = 0
    i = m.end() - 1   # at "("
    while i < len(clean):
        if clean[i] == "(":
            depth += 1
        elif clean[i] == ")":
            depth -= 1
            if depth == 0:
                break
        i += 1
    j = clean.find("{", i)
    # `override fun onCreate(...) = …` is an expression body: no block to
    # bracket. Between `)` and `{` a block body has at most a return type.
    if j < 0 or "=" in clean[i:j] or ";" in clean[i:j]:
        return (line_of(text, m.start()), None, None, False)
    k = match_brace(clean, j)
    if k is None:
        return (line_of(text, m.start()), None, None, False)
    java = "void" in m.group(0)
    has_return = leaves(clean[j + 1:k], "onCreate", java)
    return (line_of(text, m.start()), j, k, has_return)


# What a launcher that hands over does: starts an Activity named by its class
# (`Intent(this, Main::class.java)`, `new Intent(this, Main.class)`) or by a
# string (`setClassName(this, "com.example.app.Main")`, `ComponentName(this,
# MAIN)`), and finishes.
_START_ACTIVITY = re.compile(r"\bstartActivit(?:y|ies)(?:ForResult)?\s*\(")
_FINISH = re.compile(r"\bfinish(?:Affinity|AndRemoveTask)?\s*\(\s*\)")
_INTENT = re.compile(r"\bIntent\s*\(")
_CLASS_LITERAL = re.compile(r"\b([A-Z]\w*)\s*(?:::\s*class\s*\.\s*java|\.\s*class)\b")
# The calls whose second argument names the class an Intent starts: a string,
# a constant that holds one, or a class literal. `setComponent` takes a
# `ComponentName`, read where it is built.
_NAMES_CLASS = re.compile(r"\b(?:setClassName|setClass|ComponentName)\s*\(")
# In that argument, in the order written: a string literal, a class literal,
# a name that may be a constant.
_CLASS_ARG_TOKEN = re.compile(r'"((?:[^"\\\n]|\\.)*)"'
                              r"|\b([A-Z]\w*)\s*(?:::\s*class\s*\.\s*java|\.\s*class)\b"
                              r"|\b([A-Za-z_]\w*)\b")
# A string constant of the file: Kotlin's `const val`, a companion's included,
# and Java's `static final String`.
_STRING_CONSTANT = re.compile(r'\b(?:const\s+val\s+(\w+)\s*(?::\s*String\s*)?'
                              r"|(?:static\s+final|final\s+static)\s+String\s+(\w+)\s*)"
                              r'=\s*"([^"\\\n]*)"')
_CLASS_NAME = re.compile(r"\.?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
_SOURCE_PACKAGE = re.compile(r"^\s*package\s+([\w.]+)", re.M)
# A test of the Intent's action for one value: `ACTION_SEARCH == action`,
# `action == "x.y.share"`, `Intent.ACTION_SEND.equals(getIntent().getAction())`,
# `action.startsWith("x.y:")`. `!=` is no such test.
_ACTION_TEST = re.compile(
    r"(?:\baction\b|\bgetAction\s*\(\s*\)|\bACTION_\w+)\s*(?:==|\??\.\s*(?:equals|startsWith|contentEquals)\s*\()"
    r"|==\s*[\w.]*?(?:\baction\b|\bACTION_\w+|\bgetAction\s*\(\s*\))")
_ACTION_NAMED = re.compile(r"\baction\b|\bgetAction\s*\(")
_FORWARDS_SHOWN = 3


class Forward(NamedTuple):
    """One place a launcher starts an Activity: the classes it names there,
    in the order written — two when it picks one by a condition, `if (tv)
    TV_MAIN else MAIN` — and, when the place sits in a branch that tests the
    Intent's action, that test as written."""
    names: list[str]
    action: str | None = None


def forwards_to(text: str, cls: str, imported: Callable[[str], str | None] | None = None) -> list[Forward]:
    """The Activities `cls` hands over to: the classes its body starts with
    an `Intent` naming them, where it also finishes. A splash that draws
    nothing and starts the main Activity, a trampoline, a gate that starts
    the sign-in screen when signed out (#1109). A launcher that opens
    another screen on a click and stays has no `finish()`, and nothing it
    starts is listed. Each place an Intent is built, in the order written,
    with the names it holds by simple name, `cls` left out.

    An Intent names its class by a class literal inside `Intent(…)`, or in
    the second argument of `setClassName`, `setClass` or `ComponentName`:
    there also by a string, or by a string constant — of this file, or one
    `imported` finds by its name — where a launcher that picks the screen
    for a TV or a phone keeps the two names (#1252). Every place is listed:
    the caller keeps the names a manifest declares as Activities, then the
    first few places, so a Service or a string that names no class takes
    no place, and two names one call picks between take one.

    A place inside a branch that tests the Intent's action — search, share,
    a link — carries the test: a launch from the icon comes with
    `ACTION_MAIN` and does not take that branch. See `_action_test`."""
    clean = strip_noise(text)
    head = class_header(clean, cls)
    if head is None or head.open_at is None:
        return []
    close = match_brace(clean, head.open_at)
    start, end = head.open_at, close if close is not None else len(clean)
    body = clean[start:end]
    if not _START_ACTIVITY.search(body) or not _FINISH.search(body):
        return []
    found: list[tuple[int, list[str]]] = []
    for m in _INTENT.finditer(body):
        end_at = _call_end(body, m.end() - 1)
        found.append((m.start(), [lit.group(1) for lit in _CLASS_LITERAL.finditer(body, m.end(), end_at)]))
    # The strings are read where the code has them, the comments blanked.
    kept = strip_noise(text, strings=False)
    constants: dict[str, str] | None = None
    for m in _NAMES_CLASS.finditer(body):
        arg = _second_arg(body, m.end() - 1)
        if arg is None:
            continue
        names: list[str] = []
        for tok in _CLASS_ARG_TOKEN.finditer(kept, start + arg[0], start + arg[1]):
            string, literal, word = tok.groups()
            if word is not None:
                if constants is None:
                    constants = {(c.group(1) or c.group(2)): c.group(3) for c in _STRING_CONSTANT.finditer(kept)}
                string = constants.get(word) or (imported(word) if imported else None)
            name = literal or (simple_name(string) if string and _CLASS_NAME.fullmatch(string) else None)
            if name:
                names.append(name)
        found.append((m.start(), names))
    out: list[Forward] = []
    for at, names in sorted(found, key=lambda f: f[0]):
        names = list(dict.fromkeys(n for n in names if n != cls))
        if names:
            out.append(Forward(names, _action_test(body, kept[start:end], at)))
    return out


def _action_test(clean: str, kept: str, at: int) -> str | None:
    """The test of the Intent's action that the branch around `at` stands
    on, as written, or None. A branch of `if (…) {` whose condition tests
    the action for a value other than `ACTION_MAIN` — every part of it an
    `||` joins, none of it negated — or a branch of `when (action) {` or
    `when {` whose label does the same. Anything else, and anything not
    read with confidence — a branch without braces, a build flag, `if (tv)`,
    an extra — is None: a launch from the icon may take it, and the screen
    it opens stays proposed. `clean` has the strings blanked, `kept` has them."""
    depth, i = 0, at
    while i > 0:
        i -= 1
        c = clean[i]
        if c == "}":
            depth += 1
        elif c == "{":
            if depth:
                depth -= 1
                continue
            before = clean[:i].rstrip()
            if before.endswith(")"):
                close = len(before) - 1
                open_at = _opening(clean, close)
                if open_at is not None and _word_before(clean, open_at) == "if" \
                        and _tests_action(clean[open_at + 1:close]):
                    return " ".join(kept[open_at + 1:close].split())
            elif before.endswith("->"):
                label_at = max(before.rfind("\n"), before.rfind(";"), before.rfind("{")) + 1
                label = clean[label_at:len(before) - 2]
                subject = _when_subject(clean, label_at)
                if subject is not None and label.strip() != "else" and "ACTION_MAIN" not in label \
                        and (_tests_action(label) if subject == "" else bool(_ACTION_NAMED.search(subject))):
                    shown = " ".join(kept[label_at:len(before) - 2].split())
                    return f"{' '.join(subject.split())} == {shown}" if subject else shown
    return None


def _tests_action(cond: str) -> bool:
    """Whether a condition holds only when the Intent's action is one value
    other than `ACTION_MAIN`. See `_action_test`."""
    if "ACTION_MAIN" in cond or re.search(r"!\s*\(", cond):
        return False
    parts = cond.split("||")
    for part in parts:
        tests = list(_ACTION_TEST.finditer(part))
        # `!Intent.ACTION_X.equals(action)`: the `!` stands before the name.
        if not any(re.sub(r"[\w.]*$", "", part[:t.start()]).rstrip()[-1:] != "!" for t in tests):
            return False
    return True


def _opening(clean: str, close: int) -> int | None:
    """Where the `(` that the `)` at `close` closes is, within 600 characters."""
    depth = 0
    for i in range(close, max(-1, close - 600), -1):
        if clean[i] == ")":
            depth += 1
        elif clean[i] == "(":
            depth -= 1
            if depth == 0:
                return i
    return None


def _word_before(clean: str, at: int) -> str:
    m = re.search(r"(\w+)\s*$", clean[:at])
    return m.group(1) if m else ""


def _when_subject(clean: str, at: int) -> str | None:
    """The subject of the `when` whose branch starts at `at`: "" for a
    `when {` without one, None when the block around `at` is no `when`."""
    depth, i = 0, at
    while i > 0:
        i -= 1
        if clean[i] == "}":
            depth += 1
        elif clean[i] == "{":
            if depth:
                depth -= 1
                continue
            before = clean[:i].rstrip()
            if before.endswith("when"):
                return ""
            if before.endswith(")"):
                open_at = _opening(clean, len(before) - 1)
                if open_at is not None and _word_before(clean, open_at) == "when":
                    return clean[open_at + 1:len(before) - 1]
            return None
    return None


def imported_constant(text: str, name: str, sources: dict[Path, str]) -> str | None:
    """The string a constant holds that `text` imports by its own name,
    `import com.example.app.MAIN` or `import com.example.app.Names.MAIN`:
    the `const val` or `static final String` of that name in a source of
    the package the import names, or of the one above it for a constant
    an object holds. None when `text` imports no such name or no source
    declares it."""
    m = re.search(r"^\s*import\s+(?:static\s+)?([\w.]+)\.(" + re.escape(name) + r")\b\s*;?\s*$", text, re.M)
    if m is None:
        return None
    owner = m.group(1)
    packages = {owner, owner.rsplit(".", 1)[0]}
    for other in sources.values():
        pkg = _SOURCE_PACKAGE.search(other)
        if pkg is None or pkg.group(1) not in packages or name not in other:
            continue
        for c in _STRING_CONSTANT.finditer(strip_noise(other, strings=False)):
            if (c.group(1) or c.group(2)) == name:
                return c.group(3)
    return None


def _second_arg(clean: str, open_paren: int) -> tuple[int, int] | None:
    """(start, end) in `clean` of a call's second argument at its own level,
    None for a call of fewer."""
    end = _call_end(clean, open_paren) - 1
    depth, commas = 0, []
    for i in range(open_paren + 1, end):
        c = clean[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            commas.append(i)
    if not commas:
        return None
    return commas[0] + 1, commas[1] if len(commas) > 1 else end


def called(clean: str, rx: re.Pattern) -> re.Match | None:
    """The first match of rx that calls its name, not one that declares it.

    `rx` names a call with a trailing lambda, `setContent {`, and the same
    characters open a method of that name: Java's `void setContent(int a)`
    with the brace on the next line, Kotlin's `fun setContent(a: Int) {`.
    What stands before the name on its own line tells them apart — see
    `_DECLARES`.
    """
    for m in rx.finditer(clean):
        line_start = clean.rfind("\n", 0, m.start()) + 1
        if not _DECLARES.search(clean, line_start, m.start()):
            return m
    return None


def find_lambda(text: str, rx: re.Pattern
                ) -> tuple[int, int | None, int | None, bool] | None:
    """(line, open_at, close_at, has_return) of the first `name { … }` matched by rx.

    In the code, not in a comment about it: a KDoc that said "Compose starts
    in setContent { } below" put the pair on the class body. And a call, not
    a declaration of a method by that name (`called`).

    A lambda's end goes in bare (see `Proposal.composable`), so a
    `return@setContent` in it would skip the end and leave the section open:
    the plan refuses that block, and says why.
    """
    clean = strip_noise(text)
    m = called(clean, rx)
    if not m:
        return None
    j = clean.find("{", m.start())
    if j < 0:
        return (line_of(text, m.start()), None, None, False)
    k = match_brace(clean, j)
    has_return = k is not None and re.search(r"\breturn\b", clean[j + 1:k]) is not None
    return (line_of(text, m.start()), j, k, has_return)


def calls_inside(clean_body: str) -> list[str]:
    """Identifiers called inside a lambda body, in order of first appearance.

    `setContent { AppTheme { Surface { AppNavHost() } } }` → [AppTheme,
    Surface, AppNavHost]. Structural: an identifier followed by `(` or `{`,
    keywords dropped, no case rule. Which of these are this project's
    composables is settled afterwards by finding `@Composable fun Name(` in
    the sources — the library ones drop out there.
    """
    out: list[str] = []
    i = 0
    n = len(clean_body)
    while i < n:
        c = clean_body[i]
        if c.isalpha() or c == "_":
            m = _CALL.match(clean_body, i)
            if m:
                name = m.group(1)
                if name not in _KEYWORDS and name not in out:
                    out.append(name)
                i = m.end()
                continue
            j = i
            while j < n and (clean_body[j].isalnum() or clean_body[j] == "_"):
                j += 1
            i = max(j, i + 1)
            continue
        i += 1
    return out


def find_composable_decl(name: str,
                         sources: dict[Path, str]) -> tuple[Path, int] | None:
    """`@Composable fun <name>(` in this project's sources — the annotation is
    the platform's word for it, so a project function that merely shares a
    name with a library call is not mistaken for a screen."""
    pat = re.compile(r"@Composable\b[^{;]*?\bfun\s+(?:<[^>]*>\s*)?" + re.escape(name) + r"\s*\(", re.S)
    for p, text in sources.items():
        m = pat.search(text)
        if m:
            return p, line_of(text, m.end() - 1)
    return None


def allowed_entry(entry: str) -> str:
    """One `instrumentation.allowed` entry, or a path, as the rule reads it:
    forward slashes, no `./` in front, no `/` at the end, no empty segment.

    `./app/src/main`, `app/src/main/` and `app//src/main` are the folder
    `app/src/main`; `.`, `./` and `""` are the whole project, and come back
    as `""`. Compared as written, `./app/src/main` matched nothing: its `.`
    was a segment of its own, held against `app`, and `mark` refused every
    place in the folder the page let the agent edit (#839).
    """
    text = str(entry).strip().replace("\\", "/")
    return "/".join(p for p in text.split("/") if p not in ("", "."))


def under_allowed(rel: str, allowed: list[str]) -> bool:
    """Whether a path sits under one of `instrumentation.allowed`, globs included.

    An empty list allows everything, and so does an entry that names the
    whole project (`.`). Otherwise each root is compared segment by segment,
    every segment a glob over the path's segment at the same depth, and the
    path may go deeper: `feature/*/src/main` covers
    `feature/login/src/main/kotlin/A.kt` and not `feature/login/src/test/…`.
    Both sides go through `allowed_entry` first, so `./app/src/main` is
    `app/src/main`.

    That is the form `scan` writes into the config and the example shows,
    and this used to compare it as a plain prefix — so every site in every
    `feature/*` module was refused as outside. `reflect` and the page read
    the same list through this function (`Markers.allowed`), so the command
    that writes the markers and the readers that audit where they went
    cannot disagree about it.
    """
    if not allowed:
        return True
    parts = allowed_entry(rel).split("/")
    for root in allowed:
        entry = allowed_entry(root)
        if not entry:
            return True
        segs = entry.split("/")
        if len(segs) <= len(parts) and all(
                fnmatch.fnmatchcase(p, s) for p, s in zip(parts, segs, strict=False)):
            return True
    return False


_OUTSIDE = "outside instrumentation.allowed — mark the nearest allowed caller instead"


def _refuse_outside(p: Proposal, allowed: list[str], why: str = _OUTSIDE) -> None:
    """Not applicable, and why, when the site is outside `allowed`.

    Shown rather than dropped: the joint is where it is, and a reader who
    does not see the row cannot know there was one. The reason is added to
    any the site already had, never in place of it.
    """
    if under_allowed(p.file, allowed):
        return
    p.applicable = False
    p.reason = "; ".join(r for r in (p.reason, why) if r)


def shared_source(rel: str) -> str | None:
    """The Kotlin Multiplatform source set a file sits in, when it is not Android's.

    `src/commonMain`, `jvmMain`, `iosMain`, and shared ones such as
    `mobileMain`: no `android.*` resolves there, and a marker written into one
    stopped the shared module compiling.
    """
    parts = PurePosixPath(rel).parts
    for i, part in enumerate(parts[:-1]):
        if part == "src":
            name = parts[i + 1]
            if name.endswith("Main") and name not in ("main", "androidMain"):
                return name
    return None


def _refuse_unfit(p: Proposal) -> None:
    """A row `--apply` cannot write: shared Kotlin source, or a name too long to trace."""
    if not p.applicable:
        return
    shared = shared_source(p.file)
    if shared:
        p.applicable = False
        p.reason = (f"shared Kotlin source ({shared}): android.os.Trace does not resolve "
                    f"here — mark the Android caller, or androidMain")
    elif len(p.marker) > SECTION_NAME_MAX:
        p.applicable = False
        p.reason = (f"the marker is {len(p.marker)} characters and Trace.beginSection takes "
                    f"{SECTION_NAME_MAX} — shorten instrumentation.temp_prefix")


def _build_files(root: Path, mdir: Path) -> tuple[list[Path], list[Path]]:
    """(the app module's build scripts, every other one in the project)."""
    mine = [mdir / n for n in ("build.gradle.kts", "build.gradle") if (mdir / n).exists()]
    others = [p for p in files_named(root, "build.gradle.kts") + files_named(root, "build.gradle")
              if p not in mine]
    return mine, others


def _seen_in(paths: list[Path], pattern) -> Path | None:
    for p in paths:
        try:
            if pattern.search(p.read_text(encoding="utf-8", errors="replace")):
                return p
        except OSError:
            continue
    return None


def _tracing_note(root: Path, mdir: Path) -> str:
    """What composition tracing needs, against what the project already has.

    The check used to read the app module's two build scripts and nothing
    else, so it said "not among the dependencies" about a project that
    declares the library in `gradle/libs.versions.toml` and applies it from a
    convention plugin — and about one that has `androidx.tracing:tracing-perfetto`
    in the catalog, which is what runtime-tracing is built on. Being told to
    start from zero by a tool that did not look is worse than not being told.

    Empty string when there is nothing to say.
    """
    mine, others = _build_files(root, mdir)
    catalogs = files_ending(root, ".versions.toml")
    if _seen_in(mine, _RUNTIME_TRACING):
        return ""
    elsewhere = _seen_in(others, _RUNTIME_TRACING)
    if elsewhere:
        return (f"androidx.compose.runtime:runtime-tracing is in "
                f"{_rel(elsewhere, root)} but not in the app module's build script — "
                f"check that :{_rel(mdir, root)} ends up with it, or composable names "
                f"will not be in the trace")
    if _seen_in(catalogs, _RUNTIME_TRACING):
        return ("androidx.compose.runtime:runtime-tracing is in the version catalog "
                "and not applied in the app module — one line in its dependencies "
                "and composable names appear in the trace with no markers at all")
    perfetto = _seen_in(mine + others + catalogs, _TRACING_PERFETTO)
    where = f" ({_rel(perfetto, root)})" if perfetto else ""
    if perfetto:
        return (f"androidx.tracing:tracing-perfetto is already here{where}, and "
                f"androidx.compose.runtime:runtime-tracing is the artifact on top of "
                f"it that names composables — with it they appear in the trace with "
                f"no markers at all; the one line left to add for a Compose app")
    return ("androidx.compose.runtime:runtime-tracing is not among the app module's "
            "dependencies, the version catalog, or any build script here — with it, "
            "composable names appear in the trace with no markers at all; the first "
            "thing to add for a Compose app")


def _uses_compose(sources: dict[Path, str], mdir: Path,
                  proposals: list[Proposal]) -> bool:
    """Whether the app module uses Compose, by the strings `plan` knows it by.

    runtime-tracing names composables, and an app without any has nothing for
    it to name. The note went to every app all the same, a Views-only one
    included, and told it the Compose library was the first thing to add — a
    line that is on every project's output is a line people learn to skip.

    The launcher's `setContent {` settles it, and `plan` has already looked
    for that one. Past it, any source under the app module that calls
    `setContent {` or declares a `@Composable`: a Compose screen behind a
    launcher written with Views, a `ComposeView` given its content.

    Kotlin sources only, and their code only. The Compose compiler is a
    Kotlin compiler plugin: a composable lambda cannot be written in Java,
    so Compose's `setContent` is never called from there. A Java Views class
    with a `setContent(…)` method of its own, its brace on the next line,
    read as the call and told an app with no Compose in it that the Compose
    tracing library was the first thing to add (#1005). A Kotlin method of
    that name is a declaration, not a call (`called`).
    """
    if any(p.kind == "set_content" for p in proposals):
        return True
    for p, t in sources.items():
        if p.suffix != ".kt" or mdir not in p.parents:
            continue
        if "setContent" not in t and "@Composable" not in t:
            continue
        clean = strip_noise(t)
        if called(clean, _SET_CONTENT) or _COMPOSABLE.search(clean):
            return True
    return False


# --- the plan ------------------------------------------------------------------

def plan(root: Path, package: str | None = None, allowed: list[str] | None = None,
         prefix: str = DEFAULT_PREFIX, module: str | None = None) -> Plan:
    root = root.resolve()
    allowed = list(allowed or [])
    # Read once, searched many times. See `read_sources`.
    sources = read_sources(source_files(root))
    out = Plan(root=str(root), module=None, package=package)

    # 1. the app module: an application whose merged manifest has a launcher
    candidates, found, tied = _app_candidates(root, package, module)
    if not candidates and found:
        # A mistyped --module: the launchers are there.
        out.ambiguity.append(f"--module {module} matches none of: "
                             + ", ".join(c.words(root) for c in found))
        return out
    if not candidates:
        out.notes.append(no_launcher(root) + " — this tree has no app entry point to mark (a library, "
                         "or the app module lives elsewhere: pass --root)")
        return out
    if len(candidates) > 1:
        # project.package can settle it only when the modules are known by
        # different ids; two copies of one module are not.
        distinct = len({c.ids for c in candidates}) == len(candidates)
        out.ambiguity.append(
            "several modules have a launcher Activity: "
            + ", ".join(c.words(root) for c in candidates)
            + (_library_said(module, candidates, root)
               or (" — pass --module, or set project.package so one matches" if distinct else " — pass --module")))
        return out
    app = candidates[0]
    if module and (said := _library_said(module, candidates, root)):
        out.notes.append(said)
    if tied and package:
        out.notes.append(_tie_said(tied, package, root))
    out.module = app.name
    # Without project.package, the id the app installs as (#1251).
    out.package = out.package or _installed_id(root, app) or app.package
    if len(app.launchers) > 1:
        # Two different classes, aliases already folded into their target.
        # `--module` chooses between modules, not between two entry points of
        # one, so it is not offered as the way out.
        out.ambiguity.append(
            f"{_rel(app.manifest, root)} declares {len(app.launchers)} launcher activities: "
            + ", ".join(app.launchers) + " — the proposals below are for the first, and "
            "--apply will not choose between two entry points: mark by hand")

    planner = _Planner(root, sources, prefix, allowed, out)
    planner.application(app)
    planner.activity(app.launcher_module, app.launchers[0])
    planner.apis()

    # 5. what would give names for free — to an app with composables to name
    if _uses_compose(sources, app.module, out.proposals) or (
            app.launcher_module != app.module and _uses_compose(sources, app.launcher_module, out.proposals)):
        note = _tracing_note(root, app.module)
        if note:
            out.notes.append(note)

    # deterministic order: the rows to mark by hand of the Activities the
    # launcher forwards to after every other row, so a screen opened after
    # the launch does not push the app's own rows past the cap; then by kind
    # rank, the launcher's before the forwarded ones and those in the order
    # it forwards in, then path, then line; then the cap
    rank = {k: i for i, k in enumerate(("app_oncreate", "activity_oncreate", "set_content",
                                        "set_content_view", "compose_root", "room_open", "di_koin"))}
    fwd = planner.forwarded
    out.proposals.sort(key=lambda p: (id(p) in fwd and not p.applicable, rank.get(p.kind, 99),
                                      fwd.get(id(p), -1), p.file, p.line))
    if len(out.proposals) > CAP:
        out.hidden = len(out.proposals) - CAP
        out.proposals = out.proposals[:CAP]
    return out


def _installed_id(root: Path, app: AppCandidate) -> str | None:
    """The applicationId `scan` resolves for the module read: through the
    build code, a `val` of the script, the root's `extra` (`settle`, #1100).
    None where it resolves none.

    The header took the module's package from `module_package`, which is
    the namespace: where `applicationId` is an expression, not the id the app
    installs as. Before #1106 the library that held the launcher was read,
    and its manifest's `package=` happened to be that id. `_app_and_variants`
    reads the module's variants and the build code they take, which costs
    time on a large build: read only where no package is configured."""
    from . import scan   # `scan` reads this module: imported where it is used
    facts = scan.Facts(root=str(root))
    scan._app_and_variants(root, facts, app.found)
    return (facts.app or {}).get("application_id")


class AppCandidate(NamedTuple):
    """A module that can be the app, as `scan` reads it (#1100): an
    application with a launcher Activity in its merged manifest, its own or
    a library's it depends on."""
    manifest: Path          # the manifest that declares the launcher
    module: Path            # the application module's folder
    text: str               # that manifest's text
    launchers: list[str]
    package: str | None     # the application's package, as its own manifest or script names it
    ids: frozenset[str]     # every id the application is known by (`module_ids`)
    own_text: str           # the application's own manifest, "" where it has none
    launcher_module: Path   # the folder of the module that declares the launcher
    launcher_from: str | None   # that module's path, where it is a library's
    name: str               # the module's path in its Gradle build, as `scan` names it and `./gradlew`
                            # takes it where that build is: the name `mark` prints for the module
    found: dict[str, Any]   # `scan`'s candidate, for its rank and its words

    def named(self, module: str, root: Path) -> bool:
        """Whether `--module` names this one: by its path from the root, its
        path in its own Gradle build, or its folder."""
        return module in (module_name(self.module, root), self.name) \
            or _rel(self.module, root) == module.strip(":").replace(":", "/")

    def words(self, root: Path) -> str:
        """`:app (com.example.app)`, the folder beside the package where the
        module's Gradle build is not the root's, since two builds can each
        have an `:app`, and where its launcher comes from."""
        where = f", in {self.found['rel']}" if self.found["build"] != root else ""
        return (f"{self.name} ({self.package or 'package unknown'}{where}"
                + (f", launcher from {self.launcher_from})" if self.launcher_from else ")"))


def _app_candidates(root: Path, package: str | None, module: str | None
                    ) -> tuple[list[AppCandidate], list[AppCandidate], list[AppCandidate]]:
    """The modules that can be the app, narrowed by `--module`, and by the
    package when that leaves exactly one; every candidate before
    `--module`, for saying what it matched none of; and, where several
    modules known by different ids install as the package, those, the one
    read first.

    `scan`'s candidates, in its order (#1106): a library's launcher counts
    for the applications that depend on it, and the package is matched
    against the application's ids. `mark` took every module whose own
    manifest declares a launcher, so `--module` could not name an
    application whose launcher is a library's, and `project.package`, the
    application's id, matched no library's namespace.
    """
    from . import scan   # `scan` reads this module: imported where it is used
    found = []
    for c in scan.app_candidates(root, scan.Facts(root=str(root))):
        lib = c.get("launcher_dir")
        own = c.get("own_manifest") if lib else c["manifest"]
        own_text = c["text"] if own == c["manifest"] else _read_or_empty(own)
        found.append(AppCandidate(c["manifest"], c["dir"], c["text"], c["launchers"],
                                  module_package(c["dir"], own_text), frozenset(module_ids(c["dir"], own_text)),
                                  own_text, lib or c["dir"], c.get("launcher_from"), c["module"], c))
    candidates = found
    if module:
        # A library's name stands for the applications that merge its
        # launcher: one is read, several are asked about.
        candidates = [c for c in candidates if c.named(module, root)] \
            or [c for c in candidates if _from_library(c, module, root)]
    if len(candidates) > 1 and package:
        # Exact first: an installed id that is a module's own beats one that
        # merely starts with it.
        tied: list[AppCandidate] = []
        for exact in (True, False):
            narrowed = [c for c in candidates if _installs_as(package, c.ids, exact)]
            if len(narrowed) == 1:
                return narrowed, found, []
            tied = tied or (narrowed if len(narrowed) > 1 else [])
        # Several install as it: a Wear OS app with the phone app's
        # applicationId (#1105). The one `scan` reads is the one the setup
        # page wrote the package for. Two copies of one module, known by the
        # same ids, are left to --module.
        if tied and len({c.ids for c in tied}) == len(tied):
            return tied[:1], found, tied
    return candidates, found, []


def _tie_said(tied: list[AppCandidate], package: str, root: Path) -> str:
    """Why the module read is read where several install as `project.package`:
    `scan`'s reason, in `scan`'s words, and how to read another (#1105)."""
    from . import scan
    chosen, *others = tied
    names = [c.name for c in tied]
    if len(set(names)) < len(names):
        # Two builds each with its `:app`: --module tells them apart by the path from the root.
        names = [module_name(c.module, root) for c in tied]
    both = " and ".join(names) if len(names) == 2 else ", ".join(names[:-1]) + " and " + names[-1]
    return (f"{both} all install as {package}" if len(names) > 2 else f"{both} both install as {package}") + (
        f" (project.package): {names[0]} is read, as scan reads it: "
        f"{scan._why_read(chosen.found, others[0].found, root)}. "
        + " or ".join(f"--module {n}" for n in names[1:]) + " reads the other")


def _read_or_empty(path: Path | None) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path else ""
    except OSError:
        return ""


def _from_library(c: AppCandidate, module: str, root: Path) -> bool:
    """Whether `--module` names the library this candidate's launcher is from."""
    return bool(c.launcher_from) and (
        module == c.launcher_from or module_name(c.launcher_module, root) == module
        or _rel(c.launcher_module, root) == module.strip(":").replace(":", "/"))


def _library_said(module: str, candidates: list[AppCandidate], root: Path) -> str:
    """Where `--module` names a library, why it is not the module read: AGP
    installs the applications that merge its launcher."""
    if not module or not candidates or not all(_from_library(c, module, root) for c in candidates):
        return ""
    lib = candidates[0].launcher_from
    if len(candidates) > 1:
        return (f" — {lib} is a library: its launcher Activity counts for the applications that depend on it, "
                "and --module names one of them")
    return (f"--module {module} is a library: its launcher Activity counts for the application that depends on "
            f"it, {candidates[0].name}, which is read")


@dataclass
class _Planner:
    """What steps 2 to 4 of `plan` share: the tree, its sources, and the plan
    they add to."""

    root: Path
    sources: dict[Path, str]
    prefix: str
    allowed: list[str]
    out: Plan
    # The rows of the Activities the launcher forwards to, by `id`, each
    # with the place of its Activity in the order the launcher forwards in.
    forwarded: dict[int, int] = field(default_factory=dict)

    @property
    def looked(self) -> str:
        """Where the sources were read, in words, for the notes that found
        none: every `src/`, and the folders the scripts name (#1162). Read
        again here, since a note is rare."""
        names = [_rel(f, self.root) for f in named_source_folders(self.root)]
        if not names:
            return "under src/"
        return "under src/ or in " + ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")

    def add(self, p: Proposal) -> None:
        _refuse_outside(p, self.allowed)
        _refuse_unfit(p)
        self.out.proposals.append(p)

    def application(self, app: AppCandidate) -> None:
        """2. Application.onCreate

        The class the merged manifest names: the application's own manifest
        first, then the library's its launcher comes from. Read off the
        library's alone, an app whose own manifest names it was told it had
        no custom Application class (#1106)."""
        root, out = self.root, self.out
        app_cls, mdir = application_class(app.own_text), app.module
        if not app_cls and app.launcher_module != app.module:
            app_cls, mdir = application_class(app.text), app.launcher_module
        if not app_cls:
            out.notes.append("no custom Application class in the manifest — what runs at "
                             "bindApplication is the ContentProviders and library initializers; "
                             "see app_init")
            return
        f = find_class_file(root, mdir, simple_name(app_cls), self.sources)
        if f is None:
            out.notes.append(f"Application class {app_cls} is declared in the manifest but no "
                             f"source declares it {self.looked} (generated, or in a dependency)")
            return
        t = self.sources[f]
        app = owner = simple_name(app_cls)
        oc = find_on_create(t, app)
        if oc is None:
            found = inherited_on_create(root, mdir, app, t, self.sources)
            if isinstance(found, list):
                out.notes.append(f"{_rel(f, root)}: {app} does not override onCreate"
                                 + (f" (nor does {', '.join(found)}, which it inherits from)"
                                    if found else "")
                                 + " — what runs at bindApplication is its constructor, the "
                                 "ContentProviders and library initializers; see app_init")
                return
            f, t, owner, oc = found
        line, o, c, _ = oc
        # A function body: its end goes in a `finally`, so a return in it
        # skips nothing.
        why = _why_not(o, False, one_line_body(t, o, c), c, t)
        self.add(Proposal("app_oncreate", _rel(f, root), line,
                          (f"{owner}.onCreate — what runs inside bindApplication"
                           if owner == app else
                           f"{owner}.onCreate, which {app} inherits — what runs inside "
                           f"bindApplication"),
                          self.prefix + "app_oncreate", "manifest+lifecycle",
                          gradle_module(f, root),
                          applicable=not why, reason=why,
                          open_at=o, close_at=c))

    def activity(self, mdir: Path, act: str) -> None:
        """3. launcher Activity: onCreate, setContent / setContentView"""
        root = self.root
        f = find_class_file(root, mdir, simple_name(act), self.sources)
        if f is None:
            self.out.notes.append(f"launcher Activity {act} is declared in the manifest but no "
                                  f"source declares it {self.looked} (generated, or in a dependency)")
            return
        name = simple_name(act)
        t = self.sources[f]
        self.screen(f, t, name)
        # A launcher that starts another Activity of the app and finishes
        # hands the first screen over: a splash, a trampoline, a sign-in gate.
        # Its onCreate brackets the hand-over and none of that screen's work
        # (#1109).
        # Activities a manifest declares: an Intent for a Service is not a
        # screen.
        # The first few places, where two names one call picks between
        # take one (#1252); a place in a branch on the Intent's action is a
        # screen a launch from the icon does not open, and is said and left.
        declared = activity_names(root)
        files: dict[str, Path | None] = {}

        def found(n: str) -> bool:
            if n not in files:
                files[n] = find_class_file(root, mdir, n, self.sources) if n in declared else None
            return files[n] is not None

        sites = forwards_to(t, name, lambda w: imported_constant(t, w, self.sources))
        places: list[list[str]] = []
        for site in sites:
            names = [n for n in site.names if found(n) and not any(n in p for p in places)]
            if names and site.action is None:
                places.append(names)
        shown = [n for p in places[:_FORWARDS_SHOWN] for n in p]
        more = [n for p in places[_FORWARDS_SHOWN:] for n in p if n not in shown]
        skipped: dict[str, str] = {}
        for site in sites:
            for n in site.names:
                if site.action is not None and found(n) and n not in shown and n not in more:
                    skipped.setdefault(n, site.action)
        targets = [(n, files[n]) for n in shown]
        rel = _rel(f, root)
        if skipped:
            self.out.notes.append(
                f"{rel}: the launcher {name} also starts "
                + "; ".join(f"{n} where it tests the Intent's action ({a})" for n, a in skipped.items())
                + " — a launch from the icon comes with ACTION_MAIN and does not take "
                + ("that branch, so it is not proposed" if len(skipped) == 1 else
                   "those branches, so they are not proposed"))
        if not targets:
            return
        said = " or ".join(n for n, _ in targets)
        self.out.notes.append(f"{rel}: the launcher {name} forwards to {said}: it starts "
                              f"{'it' if len(targets) == 1 else 'one'} and finishes, so the screen after the "
                              f"launch is built in {said}.onCreate, proposed beside {name}.onCreate"
                              + (f"; it also starts {' or '.join(more)}, not proposed: only the first "
                                 f"{_FORWARDS_SHOWN} places where it starts an Activity are" if more else ""))
        for i, (n, tf) in enumerate(targets):
            start = len(self.out.proposals)
            self.screen(tf, self.sources[tf], n, launcher=name)
            self.forwarded.update((id(p), i) for p in self.out.proposals[start:])

    def screen(self, f: Path, t: str, name: str, launcher: str | None = None) -> None:
        """An Activity's onCreate and what builds its screen, setContent or
        setContentView: the launcher's, or with `launcher`, the one it
        forwards to, whose markers carry its name beside the launcher's."""
        root = self.root
        tail = f"_{name}" if launcher else ""
        oc = find_on_create(t, name)
        if oc is None:
            bases = base_classes(t, name)
            self.out.notes.append(
                f"{_rel(f, root)}: {name} does not override onCreate"
                + (f" — it inherits from {'one of ' if len(bases) > 1 else ''}"
                   f"{', '.join(bases)}; the override, if any, is there" if bases else ""))
        else:
            line, o, c, _ = oc
            why = _why_not(o, False, one_line_body(t, o, c), c, t)
            self.add(Proposal("activity_oncreate", _rel(f, root), line,
                              (f"{name}.onCreate — the Activity the launcher {launcher} starts, where the screen "
                               f"after the launch is built" if launcher else
                               f"{name}.onCreate — the launcher Activity, what runs inside activityStart"),
                              self.prefix + "activity_oncreate" + tail, "manifest+lifecycle",
                              gradle_module(f, root),
                              applicable=not why, reason=why,
                              open_at=o, close_at=c))
        # Compose's `setContent` takes a composable lambda, which only Kotlin
        # can write: a Java launcher's `setContent(` is a method of its own.
        sc = find_lambda(t, _SET_CONTENT) if f.suffix == ".kt" else None
        if sc:
            line, o, c, ret = sc
            why = _why_not(o, ret, one_line_body(t, o, c), c, t)
            self.add(Proposal("set_content", _rel(f, root), line,
                              "setContent { } — the root of the Compose tree; recomposition re-enters it",
                              self.prefix + "set_content" + tail, "api", gradle_module(f, root),
                              applicable=not why, reason=why,
                              open_at=o, close_at=c, lambda_body=True, composable=True))
            if o is not None and c is not None:
                self.compose_roots(t, o, c)
            return
        m = _SET_CONTENT_VIEW.search(strip_noise(t))
        if m:
            self.add(Proposal("set_content_view", _rel(f, root), line_of(t, m.start()),
                              "setContentView(…) — the View hierarchy is inflated here",
                              self.prefix + "set_content_view" + tail, "api", gradle_module(f, root),
                              applicable=False, reason="a call, not a block — mark the "
                              "surrounding onCreate instead (proposed above)"))

    def compose_roots(self, t: str, o: int, c: int) -> None:
        """One hop: what setContent calls, when it is this project's code."""
        found = 0
        for name in calls_inside(strip_noise(t)[o + 1:c]):
            hit = find_composable_decl(name, self.sources)
            if hit is None:
                continue
            hf, hl = hit
            self.add(Proposal("compose_root", _rel(hf, self.root), hl,
                              f"@Composable {name}() — called from setContent, defined here",
                              self.prefix + "compose_" + name, "call-from-setContent",
                              gradle_module(hf, self.root), applicable=False,
                              reason="a composable: wrap its call site by hand, or use "
                                     "androidx.compose.runtime:runtime-tracing (see notes)"))
            found += 1
            if found >= 3:
                break

    def apis(self) -> None:
        """4. Room, Koin, Hilt — API strings anywhere in the sources"""
        for p, t in self.sources.items():
            rel = _rel(p, self.root)
            # The code only: a commented-out call is not where anything opens.
            code = strip_noise(t)
            for m in _ROOM_BUILDER.finditer(code):
                self.add(Proposal("room_open", rel, line_of(t, m.start()),
                                  "Room.databaseBuilder — the database is opened here",
                                  self.prefix + "room_open", "api", gradle_module(p, self.root),
                                  applicable=False,
                                  reason="a builder chain — wrap the enclosing function by hand"))
            for m in _KOIN_START.finditer(code):
                self.add(Proposal("di_koin", rel, line_of(t, m.start()),
                                  "startKoin { } — the DI graph is built here",
                                  self.prefix + "di_koin", "api", gradle_module(p, self.root),
                                  applicable=False, reason="mark the enclosing function by hand"))
            if _HILT_APP.search(code) and not any("Hilt" in n for n in self.out.notes):
                self.out.notes.append(f"{rel}: @HiltAndroidApp — the graph is generated; its cost sits "
                                      f"inside Application.onCreate (super.onCreate), nothing separate to mark")


# --- markers from a stack ---------------------------------------------------
#
# The vocabulary above proposes where instrumentation *usually* belongs on a
# project that has none: the launcher Activity, the Application class, one hop
# from setContent. That is a good guess and it is a guess.
#
# A stack from a freeze is not. It names the methods that were on the thread at
# the moment the system gave up, with the file and the line the compiler wrote
# into each frame. Marking those is marking what was measured to be there.

_KOTLIN_FUN = re.compile(
    r"^[ \t]*(?:@[\w.]+(?:\([^)]*\))?[ \t]*)*"
    r"(?:(?:public|private|internal|protected|suspend|inline|override|open|"
    r"final|abstract|tailrec|operator|infix|external|actual|expect)[ \t]+)*"
    r"fun[ \t]+(?:<[^>]*>[ \t]*)?(?:[\w.<>?]+\.)?(?P<name>[\w`]+)[ \t]*\("
)
_JAVA_DECL = re.compile(
    r"^[ \t]*(?:@\w+(?:\([^)]*\))?[ \t]*)*"
    # None of these is required. A method with no modifier is package-private,
    # which is how Java spells "only this package calls it", and requiring one
    # left `void flush() {` in no function at all.
    r"(?:(?:public|private|protected|static|final|abstract|synchronized|"
    r"native|default|strictfp)[ \t]+)*"
    # With no modifier in front, a statement has the same shape as a
    # declaration — `return fetch(`, `new Runnable() {`, `else if (` — and a
    # declaration never opens with one of these words.
    r"(?!(?:return|new|else|throw|yield|assert|case)\b)"
    r"(?:<[^>]*>[ \t]*)?[\w.<>\[\]?]+[ \t]+(?P<name>\w+)[ \t]*\("
)


def _body_of(clean: str, paren_at: int) -> tuple[int | None, int | None]:
    """The `{ … }` of a declaration whose parameter list opens at `paren_at`.

    The parameters are matched first because they may run over several lines,
    and the brace that follows them is the body's. An `=` or a `;` in between
    means there is no body to bracket: an expression-bodied function, or a
    declaration without an implementation.
    """
    depth, i = 0, paren_at
    while i < len(clean):
        if clean[i] == "(":
            depth += 1
        elif clean[i] == ")":
            depth -= 1
            if depth == 0:
                break
        i += 1
    j = clean.find("{", i)
    # A `fun` before the brace is the next declaration: an `abstract fun` or
    # an interface's ends with neither `{` nor `;`, and took the next one's body.
    if j < 0 or "=" in clean[i:j] or ";" in clean[i:j] or re.search(r"\bfun\b", clean[i:j]):
        return (None, None)
    k = match_brace(clean, j)
    return (j, k) if k is not None else (None, None)


def enclosing_block(text: str, suffix: str, line: int):
    """The innermost declaration whose body holds this 1-based line.

    Returns `(name, decl_line, open_at, close_at, has_return)`, or None when
    the line sits in no block this can see — a property initialiser, a field, a
    file whose shape these two patterns do not cover.

    Innermost rather than first: a frame often points inside a lambda, and the
    function around that lambda is the one worth bracketing, while an outer
    function containing both would put the marker around far too much.
    """
    clean = strip_noise(text)
    # Split on `\n` alone, as `line_of` counts and as a compiler does:
    # `splitlines` also breaks at a form feed, and every declaration after
    # one came out a line late.
    lines = re.findall(r"[^\n]*\n|[^\n]+$", text)
    if not 1 <= line <= len(lines):
        return None
    pattern = _KOTLIN_FUN if suffix == ".kt" else _JAVA_DECL

    # By line rather than by offset. A frame can point at the signature line
    # itself, whose offset is before the `{` — `fun brief() { write() }` would
    # then be found to contain nothing, including itself.
    best = None
    offset = 0
    for number, raw in enumerate(lines, 1):
        found = pattern.match(raw)
        if found:
            # The parameter list's own `(`, where the match ends: the line's
            # first one can be an annotation's.
            paren = offset + found.end() - 1
            open_at, close_at = _body_of(clean, paren)
            if open_at is not None and number <= line <= line_of(text, close_at):
                # On a tie the later declaration: the earlier one is a
                # declaration that found nobody's body but this one's.
                if best is None or open_at >= best[2]:
                    name = found.group("name").strip("`")
                    best = (name, number, open_at, close_at,
                            leaves(clean[open_at + 1:close_at], name, suffix != ".kt"))
        offset += len(raw)
    return best


def inlined_into(text: str, suffix: str, line: int, name: str) -> list[int] | None:
    """The declarations of `name`, for a frame whose line is past the end of its file.

    None when the line is in the file. Past its end is where Kotlin numbers
    the body of an `inline fun` it copied into a caller: the lines after the
    caller file's last one, which R8 keeps and a retraced frame carries. On
    the build that froze, every `*JsonFiller.fill` of one app carried such
    a line, and each was read as a line from another build. The frame still
    names the function it ran in, so that is where it is placed: the
    1-based lines that declare `name`, one per overload, none when the file
    declares no such function.
    """
    lines = re.findall(r"[^\n]*\n|[^\n]+$", text)
    if line <= len(lines):
        return None
    pattern = _KOTLIN_FUN if suffix == ".kt" else _JAVA_DECL
    found = []
    for number, raw in enumerate(lines, 1):
        decl = pattern.match(raw)
        if decl and decl.group("name").strip("`") == name:
            found.append(number)
    return found


def inlined_note(line: int, name: str, declared: int) -> str:
    """What a frame placed by `inlined_into` says about its line."""
    if declared == 1:
        return f"line {line} is past the end of the file: inlined code, placed at `{name}`"
    return (f"line {line} is past the end of the file: inlined code, and `{name}` "
            f"is declared {declared} times here")


# What can start a declaration that ends the expression of the one above it.
_NEXT_DECL = re.compile(
    r"^(?P<indent>[ \t]*)(?:@[\w.]+(?:\([^)]*\))?[ \t]*)*(?:[a-z]+[ \t]+)*"
    r"(?:fun|class|object|interface|val|var|typealias|init)\b")


def expression_body(text: str, suffix: str, line: int, name: str) -> int | None:
    """The 1-based line of `fun name(…) = …` whose expression holds this line.

    Kotlin's expression-bodied function — `private fun <T> Task<T>.await() =
    runCatching { … }` — is a function with no block to bracket, and
    `enclosing_block` finds none. Refused as "no function around that line",
    such a frame counted as a sign of another build, and a file of them on
    the build that froze was called someone else's.

    The expression runs from the declaration to the next declaration at its
    indentation or shallower, or to the end of the file.
    """
    if suffix != ".kt":
        return None
    clean = strip_noise(text)
    lines = re.findall(r"[^\n]*\n|[^\n]+$", text)
    offset = 0
    for number, raw in enumerate(lines, 1):
        if number > line:
            break
        found = _KOTLIN_FUN.match(raw)
        if found and found.group("name").strip("`") == name:
            close = _params_end(clean, offset + found.end() - 1)
            # An optional return type, then the `=` that makes it an
            # expression body. A `{` first is a block body, `enclosing_block`'s.
            if close is not None and re.match(r"\s*(?::[^={};]*)?=(?!=)", clean[close + 1:]):
                indent = len(raw) - len(raw.lstrip(" \t"))
                end = next((n for n, later in enumerate(lines[number:], number + 1)
                            if (m := _NEXT_DECL.match(later))
                            and len(m.group("indent")) <= indent), len(lines) + 1)
                if line < end:
                    return number
        offset += len(raw)
    return None


def _params_end(clean: str, paren_at: int) -> int | None:
    """The index of the `)` that closes the parameter list opening at `paren_at`."""
    depth = 0
    for i in range(paren_at, len(clean)):
        if clean[i] == "(":
            depth += 1
        elif clean[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return None


def _annotated_composable(text: str, decl_line: int) -> bool:
    """Whether the declaration at this 1-based line carries `@Composable`."""
    lines = text.splitlines()
    i = decl_line - 1
    if 0 <= i < len(lines) and _COMPOSABLE.search(lines[i]):
        return True
    i -= 1
    while 0 <= i < len(lines) and lines[i].strip().startswith("@"):
        if _COMPOSABLE.search(lines[i]):
            return True
        i -= 1
    return False


# The two ways into a lambda that Kotlin compiled into a class of its own. A
# method a person named is hardly ever one of them on a class numbered last:
# an anonymous object's `onClick` is declared in the source, and is the answer
# as it stands.
_LAMBDA_ENTRY = ("invoke", "invokeSuspend")


def _as_written(member: str) -> str:
    """A method's name with what the compiler added to it taken off.

    javac lifts a lambda into `lambda$<function>$N`. Kotlin compiling with
    invokedynamic writes `<function>$lambda$N` (`$lambda-N` before 1.8), gives
    a function with default arguments a `<function>$default` beside it and an
    open suspend one a `$suspendImpl`, and puts a `-hash` on a name that takes
    an inline class. Neither a `$` nor a `-` belongs in a name a person gives
    — Java keeps the first for generated code, Kotlin allows neither — so
    what comes before the first of them is that name.
    """
    if member.startswith("lambda$"):
        written = member.split("$")[1]
    else:
        written = re.split(r"[$-]", member, maxsplit=1)[0]
    return written or member


def declared_functions(text: str, suffix: str) -> set[str]:
    """The functions a source file declares, by name."""
    pattern = _KOTLIN_FUN if suffix == ".kt" else _JAVA_DECL
    return {m.group("name").strip("`") for m in re.finditer(pattern.pattern, text, re.M)}


def lambda_frame(symbol: str) -> bool:
    """A frame of a class the compiler numbered: a lambda's, or an anonymous object's."""
    owner = symbol.rpartition(".")[0].partition("$$")[0]
    nested = owner.split("$")[1:]
    return bool(nested) and nested[-1].isdigit()


def frame_function(symbol: str, declared: set[str] | None = None) -> str:
    """The source function a frame belongs to, seen through the compiler.

    A plain frame names it directly, and so does a frame of a class nested in
    another: `Repo$Companion.warm` is `warm`, whatever the companion, the
    `ViewHolder` or the `object` around it is called. Reading the first `$`
    segment as the function named the class instead, and `plan_from_anr` then
    refused every such frame as a line the compiler had moved — on a checkout
    that was the build that froze.

    A lambda's frame does not name it. Kotlin compiles one into a class of its
    own, entered through `invoke` or `invokeSuspend` and numbered last, so
    `Handler$updateLocality$2.invokeSuspend` was written inside
    `updateLocality`: the innermost segment that is a name rather than a
    number. Compiled with invokedynamic there is no class, and the method
    carries the function in its own name — see `_as_written`. A class the
    toolchain made rather than anyone here, everything from `$$` on, is read
    the same way as a lambda's.

    An anonymous class is numbered last too, and is entered through a method
    the source declares — `MainActivity$1.onClick`, or `Screen$load$1.onClick`
    for one made inside `load` — so the member is the answer there. A lambda
    compiled into a class for an interface of its own reads exactly like
    that: a `collect { }` block is `Screen$load$1$1.emit`. Its line then falls
    in `load` while this says `emit`, and the frame is refused rather than
    bracketed — the right way to be wrong, since a pair around `load` would
    time the call that set the block up and not the block.
    """
    owner, _, member = symbol.rpartition(".")
    written, made, _ = owner.partition("$$")
    nested = written.split("$")[1:]
    if made or (member in _LAMBDA_ENTRY and nested and nested[-1].isdigit()):
        named = [s for s in nested if s.isidentifier() and s not in _LAMBDA_ENTRY]
        # A lambda in a local variable's initializer is named after the
        # variable: `Repo$updateLocality$fresh$1`. With the file's functions
        # at hand, a segment it does not declare is passed over for the one
        # above it.
        if declared is not None:
            named = [s for s in named if s in declared] or named
        if named:
            return named[-1]
    return _as_written(member)


# What the compiler adds to a generated class's name: a lambda's or a flow
# operator's numbers, `invokeSuspend`, `$$inlined`. Dropped first when a name
# has to be cut.
_COMPILER_PART = re.compile(r"^(?:\d+|invoke|invokeSuspend|inlined|lambda)$")


def through_lambda(symbol: str) -> bool:
    """Whether a frame was entered through a lambda rather than the function
    it was written in.

    `onCreate$lambda$0`, `$lambda-0`, javac's `lambda$flush$0`, or `invoke`
    and `invokeSuspend` on a class numbered last. A lambda with a frame of its
    own was not inlined, and it often runs later — a click listener, `post`,
    `launch` — so the function around it only registers it, and a pair there
    times the registering while the code that froze runs outside it.
    """
    owner, _, member = symbol.rpartition(".")
    nested = owner.partition("$$")[0].split("$")[1:]
    return (member.startswith("lambda$")
            or re.search(r"\$lambda[$-]\d+", member) is not None
            or (member in _LAMBDA_ENTRY and bool(nested) and nested[-1].isdigit()))


def _suspends(text: str, decl_line: int) -> bool:
    """Whether the declaration on this line is a `suspend fun`."""
    lines = text.splitlines()
    head = lines[decl_line - 1] if 0 < decl_line <= len(lines) else ""
    return re.search(r"\bsuspend\b[^(]*\bfun\b", head) is not None


def marker_for(symbol: str, prefix: str) -> str:
    """`pkg.Class$1.method` as `AGENTTMP_Class_1_method`.

    The package is dropped: a trace section name is read in a list of twenty
    and the last two parts are what tell them apart.

    Kept within `SECTION_NAME_MAX`, prefix included. A coroutine's or a flow's
    generated class runs past it: the compiler's own parts go first, and if
    that is not enough the middle is cut and a short hash of the whole keeps
    two cut names apart. A prefix that leaves no room comes back too long,
    and the row is refused for it.
    """
    parts = symbol.split(".")
    tail = ".".join(parts[-2:]) if len(parts) > 1 else symbol
    name = prefix + re.sub(r"\W+", "_", tail).strip("_")
    if len(name) <= SECTION_NAME_MAX:
        return name
    words = [w for w in re.split(r"\W+", tail) if w and not _COMPILER_PART.match(w)]
    body = "_".join(words)
    if len(prefix) + len(body) <= SECTION_NAME_MAX:
        return prefix + body
    digest = hashlib.sha1(tail.encode("utf-8")).hexdigest()[:6]
    room = SECTION_NAME_MAX - len(prefix) - len(digest) - 2
    if room < 8:
        return name
    head = room // 2
    return f"{prefix}{body[:head]}_{digest}_{body[len(body) - (room - head):]}"


def plan_from_anr(root: Path, frames: list[tuple[str, str, int | None]],
                  prefix: str = DEFAULT_PREFIX,
                  allowed: list[str] | None = None,
                  unplaced: int = 0, version: str | None = None,
                  retraced: bool = False) -> Plan:
    """A marker plan whose targets come from a stack rather than the manifest.

    `frames` is `(symbol, file relative to root, line)` — what `echolot anr`
    placed in this checkout. Nothing is searched for here; each frame already
    says where it is, and the work is finding the block around the line and
    deciding whether a begin/end pair can go in mechanically.

    `unplaced` and `version` are only for the note at the end: they are what
    lets a working tree from the wrong build be named as such instead of
    looking like a tool that refuses everything. `retraced` says the build's
    mapping named the frames back, and a line inside a neighbour is then not
    counted towards that note: R8 moved it on the build that froze too.
    """
    out = Plan(root=str(root), module=None, package=None)
    seen: set[str] = set()
    recurs: set[str] = set()
    texts: dict[str, str | None] = {}

    def text_of(rel: str) -> str | None:
        if rel not in texts:
            try:
                texts[rel] = read_source(root / rel)
            except OSError:
                texts[rel] = None
        return texts[rel]

    def lands(symbol: str, rel: str, line: int) -> bool:
        """Whether the line is in a function: a block, or an expression body."""
        text = text_of(rel)
        if text is None:
            return False
        suffix = Path(rel).suffix
        if enclosing_block(text, suffix, line) is not None:
            return True
        wanted = frame_function(symbol, declared_functions(text, suffix))
        return expression_body(text, suffix, line, wanted) is not None

    # A method on the stack twice is not always one that calls itself. The
    # compiler adds a bridge for a generic interface — `create(Context):
    # Object` beside `create(Context): Unit` for `Initializer<Unit>` — and
    # its frame carries the line of the class declaration: no function at
    # all. Such a frame is the bridge and is passed over, rather than read as
    # recursion and as a line from another build.
    by_marker: dict[str, list[int]] = {}
    for i, (symbol, _, line) in enumerate(frames):
        if line is not None:
            by_marker.setdefault(marker_for(symbol, prefix), []).append(i)
    bridges: set[int] = set()
    for same in by_marker.values():
        if len(same) > 1:
            inside = {i for i in same if lands(*frames[i])}
            if inside:
                bridges |= set(same) - inside

    for i, (symbol, rel, line) in enumerate(frames):
        if line is None:
            out.notes.append(f"{symbol} — the frame carries no line, so there "
                             f"is nothing to find the block around")
            continue
        if i in bridges:
            continue
        marker = marker_for(symbol, prefix)
        if marker in seen:
            # A function on the stack twice calls itself, and its one marker
            # will open inside itself. Said once, so the nesting in the trace
            # is not read as a second caller.
            if marker not in recurs:
                recurs.add(marker)
                out.notes.append(
                    f"{symbol} is on the stack more than once: it calls itself, "
                    f"so `{marker}` will open inside itself. The report counts "
                    f"the outermost one")
            continue
        seen.add(marker)

        path = root / rel
        text = text_of(rel)
        if text is None:
            continue
        block = enclosing_block(text, path.suffix, line)
        named = frame_function(symbol, declared_functions(text, path.suffix))
        expression = None if block is not None else expression_body(
            text, path.suffix, line, named)
        # Past the end of the file: an `inline fun`'s body, numbered by
        # Kotlin after the caller's last line. Placed at the function the
        # frame names, which is the one that ran, on the build that froze.
        inlined = ""
        decls = (inlined_into(text, path.suffix, line, named)
                 if block is None and expression is None else None)
        if decls:
            inlined = inlined_note(line, named, len(decls))
            if len(decls) > 1:
                out.proposals.append(Proposal(
                    "anr_frame", rel, decls[0], f"{named} — on the stack when it "
                    f"froze, at line {line}", marker, "anr",
                    gradle_module(path, root), applicable=False,
                    reason=f"{inlined} — mark by hand"))
                continue
            block = enclosing_block(text, path.suffix, decls[0])
            if block is None or block[1] != decls[0]:
                block = None
                expression = expression_body(text, path.suffix, decls[0], named)
        if expression is not None:
            # A function, with nothing to bracket. Not "no function": that
            # reads as a line from another build, and counts as one below.
            out.proposals.append(Proposal(
                "anr_frame", rel, expression, f"{symbol.rsplit('.', 1)[-1]} — on "
                f"the stack when it froze, at line {line}", marker, "anr",
                gradle_module(path, root), applicable=False,
                reason=(f"{inlined}; " if inlined else "")
                + "an expression body: rewrite it as a block, or mark the caller"))
            continue
        if block is None:
            out.proposals.append(Proposal(
                "anr_frame", rel, line, f"{symbol.rsplit('.', 1)[-1]} — on the "
                f"stack when it froze", marker, "anr", gradle_module(path, root),
                applicable=False,
                reason="no function around that line that this can bracket"))
            continue

        name, decl_line, open_at, close_at, has_return = block

        # The line and the symbol can disagree, and when they do the line is
        # the one to distrust. On a live report a frame naming
        # `OrderManagerImpl.getActiveOrders` carried a line that falls inside
        # `getPlacedOrder` — R8 moves them, and inlining moves them further.
        # Bracketing the block the line landed in would have put a marker
        # named after one function around the body of another, and the trace
        # would then say that function took the time.
        declared = declared_functions(text, path.suffix)
        wanted = frame_function(symbol, declared)
        if name == wanted:
            disagree = ""
        elif lambda_frame(symbol) and wanted not in declared:
            # On purpose, and on the right build: see `frame_function`.
            disagree = (f"a lambda the compiler made into a class of its own "
                        f"(`{wanted}`), inside `{name}` — a pair around `{name}` "
                        f"would time the call that set it up; mark inside it by hand")
        elif wanted not in declared:
            disagree = (f"the frame names `{wanted}`, which this file does not "
                        f"declare — mark by hand")
        else:
            disagree = (f"the line falls inside `{name}` while the frame names "
                        f"`{wanted}` — another build, an inlined function, or the "
                        f"compiler moved it; mark by hand")
        flat = one_line_body(text, open_at, close_at)
        # A function body takes its end in a `finally`, and a return then
        # skips nothing. A composable's cannot: the end goes in bare.
        composable = _annotated_composable(text, decl_line)
        why = (disagree
               or (f"a lambda: a pair around `{name}` would time setting it up, "
                   f"and it runs later — mark inside the lambda by hand"
                   if through_lambda(symbol) else "")
               # `beginSection` and `endSection` act on the calling thread,
               # and a suspend function can resume on another: the marker
               # stays open on the first, the end closes someone else's
               # section, and on Main the wait is counted as its own time.
               or ("a suspend function: after it resumes, the end may run on "
                   "another thread — mark a stretch with no suspension point "
                   "by hand" if path.suffix == ".kt" and _suspends(text, decl_line)
                   else "")
               or _why_not(open_at, has_return and composable, flat, close_at, text))
        proposal = Proposal(
            "anr_frame", rel, decl_line,
            f"{name} — on the stack when it froze, at line {line}"
            + (" (past the end of the file: inlined code)" if inlined else ""),
            marker, "anr", gradle_module(path, root),
            applicable=not why, reason=why,
            open_at=open_at, close_at=close_at, composable=composable)
        _refuse_unfit(proposal)
        out.proposals.append(proposal)

    # A frame outside `instrumentation.allowed` was dropped here without a
    # row, while `plan` shows such a site and refuses it. It is still on the
    # stack, and the frame under it may be the allowed caller to mark
    # instead — which a reader cannot see from a list it is missing from.
    for p in out.proposals:
        _refuse_outside(p, list(allowed or []))

    # A frame that lands on an import, or on a blank line between two
    # functions, is not a hard case — it is a line number from another
    # build. Past the end of the file is not one either when the file
    # declares the function the frame names: that is inlined code (see
    # `inlined_into`), placed above, and not counted here. Refusing each one on its own merits and saying
    # nothing about the pattern reads as a tool that cannot do its job, when
    # what happened is that the checkout is not the version that froze.
    # Only what another build explains: a line in no function, a frame
    # naming a function this file does not have, and a line inside another
    # function. A lambda refused on purpose and an expression body happen on
    # the build that froze. So does a line R8 moved into a neighbour, which
    # is why that one counts only when nothing was retraced: on frames the
    # mapping did not have to name back, a line inside another function
    # vanished, all five of them, on a checkout of the build's revision.
    # A Kotlin `inline fun` still does it on the right build; one frame of
    # twelve does not make most of them.
    astray = sum(1 for p in out.proposals if not p.applicable
                 and (p.reason.startswith("no function")
                      or p.reason.startswith("the frame names")
                      or (not retraced and p.reason.startswith("the line falls inside"))))
    total = len(out.proposals) + unplaced
    if total and (astray + unplaced) * 2 > total:
        out.notes.append(
            f"{astray + unplaced} of {total} frames land nowhere this checkout "
            f"recognises — on a line with no function, inside a different one, "
            f"or in a file that is not here. This working tree is probably not "
            f"the build that froze"
            + (f" ({version})" if version else "")
            + ". Check that build out before marking, or the markers measure "
              "something else.")
    return out


# --- naming the threads instead of marking the work ---------------------------
#
# A different question from everything above, and the one the other two cannot
# answer. `plan` asks where instrumentation usually belongs; `plan_from_anr`
# asks what was on the stack when it froze. Both start from a place in the
# code. This one starts from the opposite end: the report says a thread burned
# three seconds, the thread is called `pool-7-thread-1`, and nothing in the
# repository is called that — because the JDK named it, not the project.
#
# Marking the work is the wrong first move there. You do not know what the
# work is; that is the whole complaint. Naming the pool is cheaper and does
# not need to know: one edit at the place the pool is made covers everything
# that will ever run on it, and every detector already groups by thread name,
# so one round turns the whole report from `pool-7-thread-1` into `cart-queue`.
#
# Only then are markers worth placing, and by then you know where.

def _call_end(clean: str, open_paren: int, limit: int = 600, pair: str = "()") -> int:
    """Index just past the `)` closing the call whose `(` is at `open_paren`.

    Bounded: an unbalanced file must not drag the scan to the end of it.
    `pair="{}"` does the same for a lambda's braces.
    """
    opening, closing = pair
    depth = 0
    for i in range(open_paren, min(len(clean), open_paren + limit)):
        if clean[i] == opening:
            depth += 1
        elif clean[i] == closing:
            depth -= 1
            if depth == 0:
                return i + 1
    return min(len(clean), open_paren + limit)


def _with_trailing_lambda(clean: str, end: int) -> int:
    """Past a Kotlin trailing lambda that follows a call, else `end` as it is.

    `Executors.newFixedThreadPool(2) { r -> Thread(r, "io") }` hands over its
    ThreadFactory outside the parentheses, and the factory is what names the
    threads: read up to the `)` alone, that pool looked nameless.
    """
    k = end
    while k < len(clean) and clean[k] in " \t":
        k += 1
    if k < len(clean) and clean[k] == "{":
        return _call_end(clean, k, pair="{}")
    return end


def what_is_a_type(clean: str, m: re.Match) -> bool:
    """Whether a `Thread {` is a return type — `fun worker(): Thread {` — not a call."""
    if not m.group(0).endswith("{"):
        return False
    before = clean[:m.start()].rstrip()
    return before.endswith(":")


# Where each `Executors.new*` takes a ThreadFactory: the second argument of
# the two that take a size first, any argument of the three that take
# nothing else. `newWorkStealingPool` takes none.
_FACTORY_AT = {"FixedThreadPool": 2, "ScheduledThreadPool": 2, "CachedThreadPool": 1,
               "SingleThreadExecutor": 1, "SingleThreadScheduledExecutor": 1}


def _top_level(inside: str) -> list[str]:
    """A call's arguments, split at the commas of its own level, stripped."""
    out, depth, start = [], 0, 0
    for i, c in enumerate(inside):
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            out.append(inside[start:i].strip())
            start = i + 1
    out.append(inside[start:].strip())
    return [a for a in out if a]


def _top_args(clean: str, open_paren: int, end: int) -> int:
    """How many arguments a call's top level holds."""
    return len(_top_level(clean[open_paren + 1:end - 1]))


def _factory_given(clean: str, m: re.Match, end: int) -> bool:
    """Whether an `Executors.new*` call is handed a ThreadFactory, by position."""
    at = _FACTORY_AT.get(m.group(1))
    return at is not None and _top_args(clean, m.end() - 1, end) >= at


def _names_its_thread(clean: str, quoted: str, open_paren: int, end: int) -> bool:
    """Whether a `Thread(…)` call is handed a name among its own arguments.

    Read at the top level of the argument list, where a name goes, on two
    views of the file: `clean` for the structure, and `quoted` — comments
    blanked, strings kept — to see a string where there is one. Everything
    used to be read on `clean` alone, which blanks `"io"` out of
    `Thread(r, "io")` before anything looks for a name, so a thread named in
    plain sight was reported as nameless.

    A string at that level is the name: `Thread("sync")`, `Thread(r, "io-$n")`.
    So is a second argument of any kind — `Thread(r, name)` inside a factory
    that was handed its name — because every constructor of the JDK's that
    takes two or more arguments takes a name, except `(ThreadGroup,
    Runnable)`, which an app rarely has reason to call. A string nested
    deeper, in the Runnable, is not a name, and a Kotlin trailing lambda is
    the Runnable and not an argument counted here.
    """
    depth, args, current = 0, 0, False
    for i in range(open_paren + 1, end - 1):
        c = clean[i]
        if depth == 0 and quoted[i] == '"':
            return True
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            args += 1 if current else 0
            current = False
            continue
        if not c.isspace():
            current = True
    return args + (1 if current else 0) >= 2


def _jdk_rows(root: Path, path: Path, text: str) -> list[Proposal]:
    """The places in one Kotlin or Java file that leave a thread to the JDK's
    default name."""
    # Every pattern below holds one of these words, and most files hold
    # none: blanking a file's comments and strings costs more than the
    # rest of the reading together.
    if "Thread" not in text and "Executors" not in text and "ForkJoinPool" not in text:
        return []
    rel = _rel(path, root)
    clean = strip_noise(text)
    quoted: str | None = None   # made the first time a `Thread(` needs it
    rows: list[Proposal] = []
    for rx, name_of in ((_EXECUTORS, lambda m: f"Executors.new{m.group(1)}"),
                        (_POOL_CTOR, lambda m: m.group(1)),
                        (_BARE_THREAD, lambda m: "Thread"),
                        (_THREAD_LAMBDA, lambda m: "Thread { }")):
        for m in rx.finditer(clean):
            if what_is_a_type(clean, m):
                continue
            # The argument list, not the line. A naming factory is routinely
            # passed on a continuation line — `newFixedThreadPool(\n  2,
            # ThreadFactoryBuilder()…)` — and a per-line check called that an
            # unnamed pool.
            what = name_of(m)
            if what == "Thread { }":
                # The trailing lambda is the Runnable, and nothing names it.
                end = _call_end(clean, m.end() - 1, pair="{}")
            else:
                end = _call_end(clean, m.end() - 1)
            if what.startswith("Executors.new") and _factory_given(clean, m, end):
                # A ThreadFactory handed over: the JDK's default name is not
                # what its threads get, whatever the factory does.
                continue
            if what == "Thread":
                if quoted is None:
                    quoted = strip_noise(text, strings=False)
                if _names_its_thread(clean, quoted, m.end() - 1, end):
                    continue
            elif what != "Thread { }":
                # A factory that builds its threads with `Thread(` is judged
                # by that call, which this loop reaches on its own: named, the
                # pool's threads are named; not, the `Thread(` is the row, and
                # the place to name them. A row for the pool as well would
                # point at the same line with the wrong default name.
                end = _with_trailing_lambda(clean, end)
                if _BARE_THREAD.search(clean, m.end(), end):
                    continue
            if _NAMED_ALREADY.search(clean[m.start():end]):
                continue
            # A thread is `Thread` or `Thread { }`. `ThreadPoolExecutor` starts
            # with the same six letters and is a pool: its threads come from
            # the default factory as `pool-N-thread-M`, and calling them
            # `Thread-N` sent a hunt to it from a row of native threads (#1010).
            kind = "thread_name" if what in ("Thread", "Thread { }") else "pool_name"
            # ForkJoin's worker factory names its own: `ForkJoinPool-1-worker-1`.
            born = ("Thread-N" if kind == "thread_name"
                    else "ForkJoinPool-N-worker-M" if what in ("ForkJoinPool",
                                                                 "Executors.newWorkStealingPool")
                    else "pool-N-thread-M")
            rows.append(Proposal(
                kind, rel, line_of(text, m.start()),
                f"{what} — its threads reach the trace as `{born}`, and the "
                f"report groups by that",
                # There is no marker to write here, and guessing a name is
                # what this refuses to do.
                "(name it)", "jdk", gradle_module(path, root),
                applicable=False, reason=""))
    return rows


def _jni_rows(root: Path, path: Path, text: str) -> list[Proposal]:
    """The places in one C or C++ file that attach a native thread to the VM
    with no name — see `_JNI_ATTACH`."""
    clean = strip_noise(text)
    rows: list[Proposal] = []
    for m in _JNI_ATTACH.finditer(clean):
        end = _call_end(clean, m.end() - 1)
        args = _top_level(clean[m.end():end - 1])
        if not args or not _NO_ATTACH_ARGS.fullmatch(args[-1]):
            continue
        rows.append(Proposal(
            "thread_name", _rel(path, root), line_of(text, m.start()),
            f"{m.group(1)}(…, {args[-1]}) — a native thread attached with no "
            f"name reaches the trace as `Thread-N`, and the report groups by that",
            "(name it)", "jni", gradle_module(path, root),
            applicable=False, reason=""))
    return rows


def plan_pools(root: Path, allowed: list[str] | None = None) -> Plan:
    """Where a thread or pool is left to a name nobody chose.

    Two places do that. The JDK's default factory, behind `Executors.new*`,
    the pool constructors and a bare `Thread(`, names its threads
    `pool-N-thread-M` and `Thread-N`. And ART names a native thread that C or
    C++ attaches to the VM without `JavaVMAttachArgs` `Thread-N` as well:
    on an app with a C++ core those were the hot `Thread-#` row, and the
    list sent the hunt to two Java executors and a vendored library's perf
    tests, none of which named one of them (#1010).

    Nothing here is applicable. The tool can find the site — `Executors.new*`
    is an exact string like `Room.databaseBuilder` — and it cannot write the
    name. A name derived from the surrounding code came out as
    `provideproductr`, `onauthenticatio` and `capacity` on two real projects:
    the enclosing symbol is a Dagger provider or a local variable, and what
    the pool is *for* is in the call it is passed to. That is a sentence to
    read, not a pattern to match.

    A place in a git submodule is counted and not listed: it is another
    repository's code, and its perf tests came first in the list because the
    folder it sat in sorted before the app's. A place outside
    `instrumentation.allowed` is listed after the ones inside, where the
    project can write the name. The JNI rows come first in each: there are
    one or two of them, and each names every native thread that attaches
    through it.
    """
    root = root.resolve()
    allowed = list(allowed or [])
    out = Plan(root=str(root), module=None, package=None)
    vendored = submodules(root)
    left_out: dict[str, int] = {}

    def text_of(path: Path) -> str | None:
        try:
            return read_source(path)
        except OSError:
            return None

    rows: list[tuple[Path, Proposal]] = []
    # The JDK's patterns read Kotlin and Java alone, whatever else the walk
    # comes to return: `Thread(` is a C++ class's constructor as often.
    for path in source_files(root):
        if path.suffix in _JVM_EXT and (text := text_of(path)) is not None:
            rows += [(path, p) for p in _jdk_rows(root, path, text)]
    # Native code lives wherever the build says — `src/main/cpp`, `jni/`, a
    # core at the repository's root — so its walk is not held to `src/`. A
    # C++ core is tens of thousands of files and hundreds of megabytes; the
    # call is looked for in the bytes, and only a file that has it decoded.
    for path in files_ending(root, NATIVE_EXT):
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"AttachCurrentThread" in raw and not in_test_set(path, root):
            text = raw.decode("utf-8", errors="replace")
            rows += [(path, p) for p in _jni_rows(root, path, text)]

    for path, p in rows:
        sub = next((s for s in vendored if s in path.parents), None)
        if sub is not None:
            key = _rel(sub, root)
            left_out[key] = left_out.get(key, 0) + 1
            continue
        # Naming is not a marker, so "the nearest allowed caller" is no
        # advice here; that the place is outside is the whole reason.
        _refuse_outside(p, allowed, "outside instrumentation.allowed")
        out.proposals.append(p)

    out.proposals.sort(key=lambda p: (not under_allowed(p.file, allowed),
                                      p.source != "jni", p.file, p.line))
    jni = any(p.source == "jni" for p in out.proposals)
    if not out.proposals:
        out.notes.append(
            "no thread or pool is created with the JDK's default naming, and no "
            "native thread is attached to the VM without a name, under this "
            "root" + (" outside its git submodules" if left_out else "")
            + " — every thread in the trace already carries a name somebody "
            "chose, so a nameless one comes from a library or from the platform")
    else:
        out.notes.append(
            f"give each one a name of at most {COMM_MAX} characters — Linux "
            f"truncates the rest, and the trace carries what is left")
        out.notes.append(
            "naming a pool is not instrumentation and leaves no `AGENTTMP_` "
            "behind: it changes what the existing report calls a row. Mark the "
            "work inside only after the rows have names")
    if jni:
        out.notes.append(
            "[jni]: ART names a native thread attached with no name `Thread-N`, "
            "over the one `pthread_setname_np` gave it — pass a name in "
            "`JavaVMAttachArgs` (`JavaVMAttachArgs args{JNI_VERSION_1_6, name, "
            "nullptr}; vm->AttachCurrentThread(&env, &args)`). Where one function "
            "attaches every native thread, the name can be the thread's own, from "
            "`pthread_getname_np`, once the code that starts it sets one. A "
            "`Thread-N` row whose slices are native — `queueBuffer`, "
            "`QueuePresentKHR`, a C++ library's own sections — is one of these, "
            "not a thread of the JDK's")
    elif any(p.kind == "thread_name" for p in out.proposals):
        out.notes.append(
            "`Thread-N` is also what ART calls a native thread attached to the VM "
            "with no name. A `Thread-N` row whose slices are native — "
            "`queueBuffer`, `QueuePresentKHR`, a C++ library's own sections — is "
            "one of those, and no `Thread(` above names it: nothing in the C or "
            "C++ under this root attaches a thread without a name, so a prebuilt "
            "library does, or code above this root")
    if left_out:
        out.notes.append(
            f"{sum(left_out.values())} more in git submodules, not listed: "
            + ", ".join(f"{k} ({n})" for k, n in sorted(left_out.items()))
            + " — another repository's code; when one of the report's threads is "
              "born there, its name goes in that repository")
    if len(out.proposals) > CAP:
        out.hidden = len(out.proposals) - CAP
        out.proposals = out.proposals[:CAP]
    return out


# --- apply / remove ------------------------------------------------------------

def _indent_of(text: str, offset: int) -> str:
    start = text.rfind("\n", 0, offset) + 1
    line = text[start:offset]
    return line[:len(line) - len(line.lstrip())]


def _inner_indent(text: str, open_at: int) -> str:
    """The indentation of the first non-empty line after `{`, else +4."""
    nl = text.find("\n", open_at)
    while nl >= 0:
        end = text.find("\n", nl + 1)
        line = text[nl + 1:end if end >= 0 else len(text)]
        if line.strip():
            return line[:len(line) - len(line.lstrip())]
        nl = end
    return _indent_of(text, open_at) + "    "


def _ending_before(text: str, at: int) -> str:
    """The line ending just before `at`, a line start: what a new line there ends with.

    Taken from the line above rather than decided for the whole file, so a
    CRLF file gets CRLF lines and a file that mixes the two gets whatever its
    neighbour has — either way, deleting the line leaves the rest as it was.
    """
    return "\r\n" if text[max(0, at - 2):at] == "\r\n" else "\n"


class Applied(tuple):
    """What `apply` did: (edited files with their markers, files that could
    not be read), unpacked as a pair, and two more lists beside it —
    `unwritable`, the files a write failed on, and `already`, the markers of
    blocks found marked and left as they were."""

    unwritable: list[str]
    already: list[tuple[str, str]]

    def __new__(cls, done, unreadable, unwritable=(), already=()):
        self = super().__new__(cls, (done, unreadable))
        self.unwritable = list(unwritable)
        self.already = list(already)
        return self


def _marked(text: str, begin_at: int, end_at: int) -> bool:
    """Whether this block carries an applied begin under its `{` and an end over its `}`.

    The block itself, not anything inside it: a nested block's marker used
    to make an outer block count as marked, and a second `--apply` after the
    outer one was fixed skipped it without a word.
    """
    stop = text.find("\n", begin_at)
    first = text[begin_at:stop if stop >= 0 else len(text)]
    start = text.rfind("\n", 0, max(end_at - 1, 0)) + 1
    return is_applied_line(first) and is_applied_line(text[start:end_at])


def apply(root: Path, pl: Plan) -> Applied:
    """Insert begin/end pairs for the applicable proposals.

    Returns (edited files with their markers, files that could not be read),
    with the files a write failed on and the blocks already marked beside
    them — see `Applied`.

    A function body gets its end in a `finally`, with `try {` under the begin
    line, so the section closes however the body is left. A lambda's and a
    composable's go in bare: the Compose compiler refuses a `try` around
    composable calls, and the plan refuses such a body when it returns.

    A begin line under the line holding the block's `{`, an end line over
    the line holding its `}`, both tagged so `remove` can find them without
    any bookkeeping. Whole lines only, and only between two of the file's
    own: `brace_lines` refuses a block whose braces share their lines with
    code, and the plan has said so already. The lines are joined in one pass
    from the top, with each one ending the way the line above it ends, and
    the file is written back as bytes — nothing else in it changes, its line
    endings included. Java gets a `;`, Kotlin does not.

    A file that is not valid UTF-8 is skipped and named. `plan` reads with
    `errors="replace"` and computes its offsets on what that produced; this
    used to read the same file strictly and come out of the CLI as a
    `UnicodeDecodeError` traceback. Reading it leniently here instead would be
    worse than the crash: an invalid sequence collapses to one replacement
    character, every offset after it shifts, and the markers would go in at
    the wrong places in a file nobody would think to re-check. `remove`
    already skips such a file; this is the other half of that.
    """
    root = root.resolve()
    by_file: dict[str, list[Proposal]] = {}
    for p in pl.proposals:
        if p.applicable and p.open_at is not None and p.close_at is not None:
            by_file.setdefault(p.file, []).append(p)
    done: list[tuple[str, list[str]]] = []
    unreadable: list[str] = []
    unwritable: list[str] = []
    already: list[tuple[str, str]] = []
    for rel in sorted(by_file):
        path = root / rel
        try:
            text = read_source(path, strict=True)
        except (OSError, UnicodeDecodeError):
            unreadable.append(rel)
            continue
        semi = ";" if path.suffix == ".java" else ""
        # (offset, 0 for a begin and 1 for an end, the line): sorted, a begin
        # and an end at one offset — an empty body — come out in that order.
        edits: list[tuple[int, int, str]] = []
        marked = []
        blocks: set[tuple[int, int]] = set()
        for p in by_file[rel]:
            if (p.open_at, p.close_at) in blocks:
                continue
            room = brace_lines(text, p.open_at, p.close_at)
            if isinstance(room, str):
                continue   # refused, and the plan printed why — see brace_lines
            begin_at, end_at = room
            if _marked(text, begin_at, end_at):
                already.append((rel, p.marker))
                continue
            blocks.add((p.open_at, p.close_at))
            marked.append(p.marker)
            ind = _inner_indent(text, p.open_at)
            begin_end = _ending_before(text, begin_at)
            end_end = _ending_before(text, end_at)
            edits.append((begin_at, 0, f"{ind}android.os.Trace.beginSection(\"{p.marker}\")"
                                       f"{semi} {TAG}{begin_end}"))
            if p.composable or p.lambda_body:
                edits.append((end_at, 2, f"{ind}android.os.Trace.endSection(){semi} {TAG}"
                                         f"{end_end}"))
            else:
                edits.append((begin_at, 1, f"{ind}try {{ {TAG}{begin_end}"))
                edits.append((end_at, 2, f"{ind}}} finally {{ android.os.Trace.endSection()"
                                         f"{semi} }} {TAG}{end_end}"))
        if not edits:
            continue
        pieces, last = [], 0
        for offset, _, line in sorted(edits):
            pieces += [text[last:offset], line]
            last = offset
        pieces.append(text[last:])
        # A file that will not take the write is named and the rest go on:
        # a read-only file used to stop the run with a traceback, the files
        # before it already edited and nothing said about them.
        try:
            path.write_bytes("".join(pieces).encode("utf-8"))
        except OSError:
            unwritable.append(rel)
            continue
        done.append((rel, marked))
    return Applied(done, unreadable, unwritable, already)


def marker_files(root: Path) -> list[Path]:
    """Every file a temporary marker may be in: Kotlin, Java, C and C++,
    the whole tree.

    One walk for every reader of the markers — `remove`, `Markers.leftovers`,
    `named` — so what `--remove` reads is what the others count. It was
    Kotlin and Java alone, and a hunt in an app whose work sits behind a
    JNI call put its last marker in the C++ body: `analyze` called the name
    stale, "nowhere in the code", `hunt` counted the Java markers and not
    that one, and `hunt --verdict` said the sources were clean while it was
    compiled into the library (#1009). `ATrace_beginSection("…")`, a scoped
    `ATRACE_NAME("…")` or a project's own wrapper puts the name in the trace
    the way `android.os.Trace.beginSection` does.
    """
    return domains_source_files(root, native=True)


def text_with(path: Path, needles: tuple[bytes, ...]) -> str | None:
    """The file's text when its bytes hold one of these, else None.

    Read as `read_source(strict=True)` reads it, so a file `remove` would
    not write is one the counts pass over too. The bytes are looked at
    first: the walk takes in C and C++, a vendored library can be tens of
    thousands of files, and decoding each to find nothing in it cost more
    than reading it.
    """
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if not any(n in data for n in needles):
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def remove(root: Path, unwritable: list[str] | None = None, prefix: str | None = None,
           hand: list[tuple[str, int, str]] | None = None
           ) -> tuple[list[tuple[str, int]], list[tuple[str, int, str]]]:
    """Delete every line `apply` wrote, under root.

    Returns (files edited, with the number of lines taken out of each; lines
    that carry the tag and were left in place, as file, line number after
    this pass, and the line itself).

    With a `prefix` and a `hand` list, every other line with the prefix on
    it is added to `hand` the same way: a marker added by hand, without the
    tag, in any of the languages `marker_files` reads. It stays. A marker
    in C or C++ has no one shape — an `ATrace_beginSection` with its
    `ATrace_endSection` and an `#include`, a scoped `ATRACE_NAME`, a
    project's wrapper object inside a block opened for its scope — and
    deleting the line that has the name leaves the rest behind, a block or
    an end with no begin. `--apply` writes none of them; `--remove` deletes
    the shapes it writes and names the others.

    A line goes only when it has exactly the shape `apply` writes — see
    `_APPLIED_LINE` — and it goes whole, line ending and all, so the lines
    around it and their endings are the ones the file had before `--apply`.

    A line that carries the tag in any other shape stays. It is somebody's
    code with the tag typed onto it, or a line an older `apply` mangled —
    `beginSection(…) // echolot:mark AppTheme {` — and deleting it would
    take that code along. It is handed back instead of passed over: kept in
    silence, it let the command say "no `echolot:mark` lines found" about a
    tree that still had them.

    Every source file under root, not only those under a `src/`: `--from-anr`
    marks whatever file `anr.locate` placed a frame in, custom `sourceSets`
    included, and a file `--remove` never opened kept its lines. A file a
    write fails on is added to `unwritable` and the rest go on.
    """
    root = root.resolve()
    touched: list[tuple[str, int]] = []
    kept: list[tuple[str, int, str]] = []
    named_too = bool(prefix) and hand is not None
    needles = (TAG.encode(), str(prefix).encode()) if named_too else (TAG.encode(),)
    for p in marker_files(root):
        text = text_with(p, needles)
        if text is None:
            continue
        lines = text.split("\n")
        rest = [ln for ln in lines if not is_applied_line(ln)]
        rel = _rel(p, root)
        kept += [(rel, n, ln.strip()) for n, ln in enumerate(rest, 1) if is_kept_line(ln)]
        if named_too:
            hand += [(rel, n, ln.strip()) for n, ln in enumerate(rest, 1)
                     if str(prefix) in ln and not is_kept_line(ln)]
        if len(rest) < len(lines):
            try:
                p.write_bytes("\n".join(rest).encode("utf-8"))
            except OSError:
                if unwritable is not None:
                    unwritable.append(rel)
                continue
            touched.append((rel, len(lines) - len(rest)))
    return touched, kept


class Markers:
    """The temporary markers of one project: which are in its code, which
    `--remove` takes out, and where they may go.

    Every command that asks reads the answer here: `hunt` and its cleanup
    check, `status`, the page in `echolot ui`, `mark` and `reflect`. Each
    used to read the tree itself, by its own rule, and they disagreed about
    the same tree: `reflect` looked for the prefix alone and only under
    `allowed` (#749, #838), `mark` compared `./app/src/main` as written
    (#839), and an empty `allowed` meant every place to one and no place to
    another.

    Built from the project's root, the config's prefix (`None` is the
    default one) and `instrumentation.allowed`. An empty `allowed` means
    every place, here and for every caller; the page refuses to hand that
    to an agent (`dig.allowed`), which is a refusal of its own and not a
    second meaning.
    """

    def __init__(self, root: Path, prefix: str | None = None,
                 allowed: list[str] | tuple[str, ...] = ()) -> None:
        self.root = Path(root)
        self.prefix = str(prefix or DEFAULT_PREFIX)
        self.roots = list(dict.fromkeys(allowed_entry(e) for e in allowed))

    @classmethod
    def of(cls, root: Path, cfg: Any) -> Markers:
        """From a loaded `Config`, or None for a project without one."""
        if cfg is None:
            return cls(root)
        # A list of the wrong shape is `mark`'s to refuse, before it writes
        # a line: it reads `cfg.allowed` itself. A count of what is in the
        # code does not wait on it.
        try:
            allowed = cfg.allowed
        except ConfigError:
            allowed = []
        return cls(root, cfg.temp_prefix, allowed)

    def allowed(self, rel: str) -> bool:
        """Whether markers may go into this path, relative to the root."""
        return under_allowed(rel, self.roots)

    def remove(self, unwritable: list[str] | None = None,
               hand: list[tuple[str, int, str]] | None = None
               ) -> tuple[list[tuple[str, int]], list[tuple[str, int, str]]]:
        """`mark --remove`: see `remove`, with this project's prefix."""
        return remove(self.root, unwritable, self.prefix, hand)

    def leftovers(self) -> dict[str, Any]:
        """Temporary markers still in the sources, and whether `--remove` can take them out.

        An investigation that ran out of context leaves its instrumentation
        behind, and the next one then measures a tree nobody meant to ship
        or profile. The whole tree is read, `allowed` or not: an agent edits
        by hand, and a marker outside the allowed folders is still in the
        code (#838). `outside` is the files of these outside them.

        Counted by the prefix, which appears once per instrumentation point
        — on the `beginSection`, while its paired `endSection` carries only
        the tag. Of those points, the ones `mark --apply` wrote are a line
        of their own and `mark --remove` takes them out; ones the agent
        added by hand are not, and have to go by hand. The same predicate
        decides both here and there, so the number is what `--remove` will
        actually do. One number for both would send the human away
        believing the tree was clean.

        `lines` counts every line `--remove` would delete, prefix or not. A
        tagged `endSection()` left after its `beginSection` went by hand has
        no prefix to be found by, and ends whatever section the app has
        open on that thread (#274); its file is listed with the rest.

        `kept` is every line `--remove` leaves where it is and names, as
        `file:line`: the tag in another shape than the one `--apply` writes,
        with something besides the marker on the line, which is why it goes
        by hand. An agent's one-line wrap is one:

            try { work() } finally { android.os.Trace.endSection() } // echolot:mark

        Its `beginSection` was a line of its own and went at the press; the
        wrap has no prefix and is not a line `--remove` deletes, so it was
        counted nowhere, and every reader said the code was clean over an
        `endSection()` that ends whatever section the app has open (#703).
        Its places are its own list: `files` holds the markers and the lines
        `--remove` deletes, which the sentences about those count files by;
        `places` is every file with anything of the markers in it.

        `hand` is where each marker added by hand is, `file:line`: the
        prefix on a line `--remove` neither deletes nor already names in
        `kept`, numbered as the file is now, like `kept`. A count
        alone sent the human to find them, and the one in a `.cpp` file was
        the one nobody found (#1009). Kotlin, Java, C and C++ are read
        alike (`marker_files`).
        """
        prefix = self.prefix
        files: list[str] = []
        kept: list[str] = []
        hand: list[str] = []
        total = tagged = lines = 0
        # The walk `mark --remove` takes and the text it reads, so the count
        # is of what it removes and the lines are the ones it leaves.
        try:
            sources = marker_files(self.root)
        except OSError:
            sources = []
        needles = (prefix.encode(), TAG.encode())
        for p in sources:
            text = text_with(p, needles)
            if text is None:
                continue
            rows = text.split("\n")
            rel = _rel(p, self.root)
            kept += [f"{rel}:{n}" for n, ln in enumerate(rows, 1) if is_kept_line(ln)]
            hits = [ln for ln in rows if prefix in ln]
            applied = sum(1 for ln in rows if is_applied_line(ln))
            if not hits and not applied:
                continue
            files.append(rel)
            total += len(hits)
            tagged += sum(1 for ln in hits if is_applied_line(ln))
            lines += applied
            hand += [f"{rel}:{n}" for n, ln in enumerate(rows, 1)
                     if prefix in ln and not is_applied_line(ln) and not is_kept_line(ln)]
        places = list(dict.fromkeys([*files, *(k.rsplit(":", 1)[0] for k in kept)]))
        return {"files": files, "markers": total, "removable": tagged, "lines": lines,
                "kept": kept, "hand": hand, "places": places,
                "outside": [f for f in places if not self.allowed(f)],
                "prefix": prefix}


def planted(root: Path, prefix: str = DEFAULT_PREFIX) -> dict[str, list[str]]:
    """The temporary markers in the code: each name, with the files it is in.

    The names with the prefix on the lines that carry the tag — the ones
    `--apply` wrote and the ones added by hand in its shape. An end line
    names nothing, so a marker is counted by its begin. `analyze` holds the
    traces against these (#390), and `collect` the build on the phone
    (#393): one made before them holds none.
    """
    return named(root, prefix).planted


# A name the code puts together at run time: a Kotlin template (`$id`,
# `${id}`) or a format (`%s`, `{0}`). Only the part before it is a string of
# its own, in the app's code; the whole name is in no file.
_PUT_TOGETHER = re.compile(r"[$%{]")


def head(name: str) -> str | None:
    """The fixed start of a name put together at run time; None for a whole one."""
    m = _PUT_TOGETHER.search(name)
    return name[:m.start()] if m else None


@dataclass(frozen=True)
class Named:
    """The prefixed names in the code's string literals.

    `planted` is the temporary markers, as `planted()` returns them. `exact`
    is every literal that is a whole name, tagged or not: a marker added by
    hand without the tag is in the code all the same. `heads` is every
    literal a name is put together from at run time — a template's or a
    format's fixed start, a literal joined to more with `+`, a C literal
    the compiler joins to the next one (`"AGENTTMP_" #x`), the prefix on
    its own — and each one makes every name that starts with it. `files` is
    how many Kotlin, Java, C and C++ files there were: none means no code
    to hold anything against. `where` is the first place each of `exact` is written,
    `path:line`, for a line that names a place to look (#500).
    """

    planted: dict[str, list[str]]
    exact: frozenset[str]
    heads: frozenset[str]
    files: int
    where: dict[str, str] = field(default_factory=dict)

    def makes(self, name: str) -> bool:
        """Whether some string in the code can be this name."""
        return name in self.exact or any(name.startswith(h) for h in self.heads)

    def head_of(self, literal: str) -> str | None:
        """The fixed start of the names a literal of the code puts together; None for itself."""
        fixed = head(literal)
        return literal if fixed is None and literal in self.heads else fixed


def named(root: Path, prefix: str = DEFAULT_PREFIX) -> Named:
    """Every prefixed name in the code's string literals, in one walk.

    The walk `remove` takes, over every Kotlin, Java, C and C++ file
    (`marker_files`); a file without the prefix in its bytes is not read
    further. `analyze` wants both halves (#390, #393): the tagged names
    against what the traces lack, and all of them against what the traces
    hold and the code no longer has. A marker in a `.cpp` file, behind a
    JNI call, read as taken out of the code while the build that recorded
    it was the current one (#1009).
    """
    root = root.resolve()
    name = '"(' + re.escape(prefix) + r'[^"\\]*)"'
    joined = r'\s*(?:\+|\.plus\(|\.concat\()'
    literal = re.compile(name + "(" + joined + ")?")
    # C and C++ join more to a literal at compile time: the next literal, a
    # macro's argument made a string (`"AGENTTMP_" #x`), a macro that expands
    # to one. Only there: Kotlin's `"AGENTTMP_a" to 1` is a pair.
    c_literal = re.compile(name + "(" + joined + r'|\s*(?=["#]|[A-Z_][A-Z0-9_]*\b))?')
    needle = prefix.encode()
    found: dict[str, list[str]] = {}
    exact: set[str] = set()
    heads: set[str] = set()
    where: dict[str, str] = {}
    sources = marker_files(root)
    for p in sources:
        try:
            data = p.read_bytes()
        except OSError:
            continue
        if needle not in data:
            continue
        rel = _rel(p, root)
        rx = c_literal if p.name.endswith(NATIVE_EXT) else literal
        for number, line in enumerate(data.decode("utf-8", errors="replace").split("\n"), 1):
            tagged = TAG in line
            for m in rx.finditer(line):
                text = m.group(1)
                if tagged:
                    files = found.setdefault(text, [])
                    if rel not in files:
                        files.append(rel)
                fixed = head(text)
                if fixed is not None:
                    heads.add(fixed)
                elif m.group(2) is not None or text == prefix:
                    heads.add(text)
                else:
                    exact.add(text)
                    where.setdefault(text, f"{rel}:{number}")
    return Named(found, frozenset(exact), frozenset(heads), len(sources), where)


# --- rendering -------------------------------------------------------------------

def render(pl: Plan) -> list[str]:
    out: list[str] = []
    if pl.module:
        out.append(f"# app module {pl.module}" + (f" · package {pl.package}" if pl.package else ""))
    for a in pl.ambiguity:
        out.append(f"! {a}")
    if not pl.proposals and not pl.ambiguity:
        out.append(f"# {pl.empty}" if pl.empty
                   else "# nothing to mark from the platform's vocabulary in this tree")
    if pl.proposals:
        out.append("")
        w_file = max(len(f"{p.file}:{p.line}") for p in pl.proposals)
        w_marker = max(len(p.marker) for p in pl.proposals)
        for p in pl.proposals:
            flag = "+" if p.applicable else "·"
            out.append(f"{flag} {f'{p.file}:{p.line}'.ljust(w_file)}  {p.marker.ljust(w_marker)}  "
                       f"[{p.source}]  {p.what}")
            if p.reason:
                out.append(f"  {' ' * w_file}  {p.reason}")
        if pl.hidden:
            out.append(f"  … and {pl.hidden} more (the cap is {CAP}; a skeleton, not a survey)")
        out.append("")
        n_apply = sum(1 for p in pl.proposals if p.applicable)
        if any(p.kind in ("pool_name", "thread_name") for p in pl.proposals):
            # Nothing here is a begin/end pair, so naming `--apply` would send
            # a reader to a flag with nothing to do.
            out.append("# · = a place to name, by hand — there is no marker to insert")
        else:
            out.append(f"# + = `echolot mark --apply` puts a begin/end pair there ({n_apply}); "
                       f"· = proposed, mark by hand")
    if pl.notes:
        out.append("")
        for n in pl.notes:
            out.append(f"# note: {n}")
    return out
