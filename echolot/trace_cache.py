"""Each trace's own report, kept on disk, so that a trace read again runs no SQL (#571).

`analyze` read every trace it was given from the start, every time. What it
works out of one trace does not depend on the other traces of the set: the
report of one repeat is the same whether the trace is read alone, in a set of
five or in a set of fifteen, and two readings give the same bytes. Yet a hunt
reads the same set again and again — plain, with `--defaults`, with `--set`,
then a few more repeats added to it, then half of it for the noise of the
scenario — and every one of those paid for every trace again.

So the report of one trace, as `analyze_trace` builds it before the repeats
are merged — its window, its environment, each detector's rows — is kept as
JSON in the project's `.echolot/cache/traces/`, under a key that changes
whenever the report could:

- **the trace**: its bytes, by SHA-256, and the account `collect` kept beside
  it (`<trace>.recording.json`), which the report reads too. Not its path: a
  set copied under another directory, or a trace `collect` set aside, is the
  same recording and a hit, and its report names the path it was given now;
- **echolot**: its version and the code of the whole package, every `.py` and
  every `.sql`, so that an upgrade or an edited detector never serves the
  rows of the one before;
- **trace_processor**: the `toolchain` block the report carries — the pinned
  version, or the binary named and the version it gives;
- **what the step reads of the config**: `KEYED` below, each by its value;
  each detector's thresholds as this run resolved them, with where they came
  from, which also says which detectors run (`--set`, `--defaults` and a
  detector turned off are each another key); and the build's mapping, by its
  contents, for a recording whose config may have asked for samples: the
  mapping names sampled frames and nothing else the step reads.

`KEYED` and `ELSEWHERE` together are every read of the config the step makes,
and a check holds them to the code of analyze.py: a read added there without
a line here fails `doctor`, and so does a config handed to code outside it
that `HANDED` does not name (see `config_reads`).

Two answers come from the checkout rather than from the trace or the config:
which composables are the project's, and which packages its sources declare,
for whose frames a sampled row's stacks are. They are not in the key, since
walking the checkout for the key would cost every hit what a miss costs. The
entry keeps what the checkout answered, where the trace asked it at all, and
the checkout is asked again before the report is handed back
(`analyze.checkout_holds`); a different answer is a miss.

An entry that does not decompress, does not parse, is of another `FORMAT`, or
names another key than its file's is read past and made again; one is
written to a temporary file and renamed into place, so a kill leaves the
entry before it or none. What the reading printed is kept with it and printed
again on a hit, so that a hit says what the miss said. The report itself is
the one a miss gives, byte for byte, but for `generated_at`, which is when it
was handed back; a check pins it.

The folder keeps `KEEP_BYTES`; past that the entries used longest ago go,
once a run. Deleting the folder costs one reading of each trace again, and
`analyze --no-cache` neither reads nor writes it.
"""

from __future__ import annotations

import ast
import contextlib
import functools
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import parallel
from . import recording as recording_mod
from .config import PACKAGE

# Under the project's `.echolot/`, beside the mapping's packets (#558).
FOLDER = Path("cache") / "traces"
SUFFIX = ".json.z"
# What the folder may hold. An entry is 18 to 33 KB compressed, a cold start
# or a scroll of forty seconds alike: some ten thousand traces.
KEEP_BYTES = 256 << 20
# A temporary file older than this is a write that was killed.
_STALE_PART_S = 3600
# The shape of an entry. Raised when it changes: an entry of another shape is
# read past rather than misread.
FORMAT = 1

# What the per-trace step reads of the config and keys by its value, as
# `config_reads` names the reads: `cfg.process`, `cfg.value(PACKAGE)`,
# `cfg.get('domains')`.
KEYED: dict[str, Callable[[Any], Any]] = {
    "process": lambda c: c.process,
    "scenario_name": lambda c: c.scenario_name,
    "scenario_start": lambda c: c.scenario_start,
    "scenario_end": lambda c: c.scenario_end,
    "scenario_window": lambda c: c.scenario_window,
    "scenario_budget_ms": lambda c: c.scenario_budget_ms,
    # `analyze --range` (#1256): the bounds, and as they were typed, which
    # the report's header repeats.
    "range": lambda c: None if c.range is None else [c.range.start, c.range.end,
                                                     c.range.unit, c.range.text],
    "temp_prefix": lambda c: c.temp_prefix,
    "value:PACKAGE": lambda c: c.value(PACKAGE),
    "get:domains": lambda c: c.get("domains"),
}

# What it reads and keys some other way, or decides nothing by, with why.
ELSEWHERE: dict[str, str] = {
    "detector_overrides": "the plan: each detector's thresholds and where they came from",
    "scenario_overrides": "the plan: whether a threshold is the scenario's",
    "disabled_detectors": "the plan: which detectors run",
    "unknown_detectors": "refuses a config before a trace is opened; decides no row",
    "context_params": "scenario_start and scenario_end, keyed by value",
    "mapping": "the mapping file, by its contents, for a recording that may hold samples",
    "path": "the checkout whose packages tell the project's frames, asked again on a hit; "
            "and where the mapping's packet is kept, which decides nothing",
    "root_override": "the checkout whose files tell the project's composables, asked again on a hit",
    "sources": "the same checkout",
}

# Where the step hands the config to code outside analyze.py, whose reads
# `config_reads` does not see, with why that is no read it misses.
HANDED: dict[str, str] = {
    "cache.report": "this module, which reads what KEYED and ELSEWHERE name",
}


def config_reads(source: str, entry: str = "analyze_trace") -> tuple[set[str], set[str]]:
    """What the code of `source` reads of a config from `entry` on, and to
    which functions outside it a config is handed.

    Read off the code rather than off a run, so that a branch the fixture
    does not take counts as well: every function of the module `entry`
    calls, and every function those call, and in each the attributes and the
    methods of `cfg`, and of any parameter annotated as a Config. A method
    called with a value is named with it, `get:domains`. A config handed to
    a function this module does not define is read where this cannot see,
    and is named for whoever adds it to `KEYED`.
    """
    tree = ast.parse(source)
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    seen: set[str] = set()
    todo = [entry]
    reads: set[str] = set()
    handed: set[str] = set()
    while todo:
        name = todo.pop()
        if name in seen or name not in funcs:
            continue
        seen.add(name)
        fn = funcs[name]
        cfgs = {"cfg"} | {a.arg for a in fn.args.args + fn.args.kwonlyargs
                          if a.annotation is not None and "Config" in ast.unparse(a.annotation)}
        called = set()
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            if isinstance(f, ast.Name) and f.id in funcs:
                todo.append(f.id)
            args = [*node.args, *(k.value for k in node.keywords)]
            if any(isinstance(a, ast.Name) and a.id in cfgs for a in args) and not (
                    isinstance(f, ast.Name) and f.id in funcs):
                handed.add(ast.unparse(f))
            if (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                    and f.value.id in cfgs and node.args):
                first = node.args[0]
                said = first.value if isinstance(first, ast.Constant) else ast.unparse(first)
                reads.add(f"{f.attr}:{said}")
                called.add(f)
        for node in ast.walk(fn):
            if (isinstance(node, ast.Attribute) and node not in called
                    and isinstance(node.value, ast.Name) and node.value.id in cfgs):
                reads.add(node.attr)
    # `context_params(upid)` is one read whatever it is handed.
    reads = {r.split(":")[0] if r.startswith("context_params:") else r for r in reads}
    reads = {"unknown_detectors" if r.startswith("unknown_detectors:") else r for r in reads}
    return reads, handed


# --- the key ----------------------------------------------------------------

def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def code_files() -> list[Path]:
    """Every `.py` and `.sql` of the package, in one order."""
    root = Path(__file__).resolve().parent
    return sorted((p for ext in ("*.py", "*.sql") for p in root.rglob(ext)
                   if "__pycache__" not in p.parts),
                  key=lambda p: p.relative_to(root).as_posix())


@functools.lru_cache(maxsize=1)
def code_digest() -> str:
    """echolot's version and its code, every file of `code_files` by its
    path and its bytes: the detectors, the step that reads them, and an edit
    made in a checkout of echolot that the version does not show. About 4 MB,
    read once a run."""
    from . import __version__
    root = Path(__file__).resolve().parent
    digest = hashlib.sha256(__version__.encode("utf-8"))
    for path in code_files():
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


@functools.lru_cache(maxsize=4)
def _mapping_digest(path: Path, mtime_ns: int, size: int) -> str:
    return _file_digest(path)


def mapping_digest(path: Path | None) -> str | None:
    """The build's mapping by its contents, read once a run while the file
    stays the same: a set of fifteen traces asks fifteen times."""
    if path is None:
        return None
    st = path.stat()
    return _mapping_digest(path.resolve(), st.st_mtime_ns, st.st_size)


@functools.lru_cache(maxsize=4)
def toolchain(tp_binary: str | None, tp_source: str | None) -> dict[str, Any]:
    """The `toolchain` block a report carries, asked once a run: a binary of
    one's own is asked its version by starting it."""
    from .tp import toolchain_info
    return toolchain_info(tp_binary, tp_source)


# What every trace's key shares is worked out by one worker while the others
# wait for it. An `lru_cache` holds back no one while its first call runs: with
# a set read side by side (#488), every worker asked at once, and twelve
# hashed a mapping of 77 MB twelve times over, at the moment their
# trace_processors were starting (#560).
_shared = threading.Lock()


def key(trace, cfg, plan, tp_binary: str | None = None, tp_source: str | None = None) -> str:
    """What names a trace's kept report. Raises OSError for a trace that
    cannot be read."""
    path = Path(trace)
    beside = recording_mod.sidecar(path)
    # The mapping only for a recording that may hold samples: `analyze` reads
    # it for nothing else, and a recording whose config asked for no sampler
    # is the same report whatever mapping the config names.
    from .tp import samples_asked
    mapped = cfg.mapping if samples_asked(path) is not False else None
    with _shared:
        code, chain, mapping = (code_digest(), toolchain(tp_binary, tp_source),
                                mapping_digest(mapped))
    body = {
        "format": FORMAT,
        "code": code,
        "trace": _file_digest(path),
        "beside": _file_digest(beside) if beside.is_file() else None,
        "toolchain": chain,
        "config": {name: read(cfg) for name, read in KEYED.items()},
        "detectors": [[d.id, overrides, source] for d, overrides, source in plan],
        "mapping": mapping,
    }
    text = json.dumps(body, sort_keys=True, ensure_ascii=False, default=repr)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


# --- the entries ------------------------------------------------------------

class Kept:
    """One project's kept reports, for one run of `analyze`: what it took
    from them and what it kept. Shared by the run's workers."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.hits = 0
        self.written = 0
        self._lock = threading.Lock()

    @classmethod
    def of(cls, cfg) -> Kept | None:
        """The project's, in the project its config belongs to
        (`project.owner`); none for a config in memory."""
        if not cfg.path:
            return None
        from .project import owner
        return cls(owner(Path(cfg.path).resolve()) / ".echolot" / FOLDER)

    def report(self, trace, cfg, plan, tp_binary: str | None, tp_source: str | None, *,
               read: Callable[[dict], dict], holds: Callable[[dict], bool]) -> dict:
        """The trace's report: the kept one where the key and the checkout
        say it is still the answer, else `read` it and keep it.

        `read` fills the dict it is handed with what the checkout answered;
        `holds` asks the checkout again.
        """
        try:
            name = key(trace, cfg, plan, tp_binary, tp_source)
        except OSError:
            return read({})   # a trace that cannot be read: its reading says why
        entry = self._entry(name)
        if entry is not None and holds(entry["checkout"]):
            for text in entry["said"]:
                sys.stderr.write(text)
            rep = entry["report"]
            # Made now, and stamped as `report.build` stamps a report.
            rep["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            rep["trace"] = str(trace)
            with self._lock:
                self.hits += 1
            return rep
        # The pinned trace_processor's download is said once, by the first
        # reading, and is no part of the trace's.
        from .tp import resolve_binary_path
        resolve_binary_path(tp_binary)
        checkout: dict = {}
        with parallel.heard() as said:
            rep = read(checkout)
        self._keep(name, {"format": FORMAT, "key": name, "said": said,
                          "checkout": checkout, "report": rep})
        return rep

    def _entry(self, name: str) -> dict | None:
        """The entry kept under `name`, or None: none kept, or one that
        cannot be trusted to be what a reading of the trace gives."""
        file = self.folder / f"{name}{SUFFIX}"
        try:
            entry = json.loads(zlib.decompress(file.read_bytes()).decode("utf-8"))
        except (OSError, zlib.error, UnicodeDecodeError, ValueError):
            return None
        if not (isinstance(entry, dict) and entry.get("format") == FORMAT
                and entry.get("key") == name
                and isinstance(entry.get("checkout"), dict)
                and isinstance(entry.get("said"), list)
                and all(isinstance(s, str) for s in entry["said"])
                and isinstance(entry.get("report"), dict)
                and isinstance(entry["report"].get("detectors"), list)
                and "trace" in entry["report"] and "generated_at" in entry["report"]):
            return None
        with contextlib.suppress(OSError):
            os.utime(file)   # kept longest by the last use, not the first
        return entry

    def _keep(self, name: str, entry: dict) -> None:
        """Keeps an entry, written whole or not at all. A report that is no
        JSON, or a folder that cannot be written, keeps nothing: the report
        is handed on as it was read."""
        try:
            data = zlib.compress(json.dumps(entry, ensure_ascii=False,
                                            separators=(",", ":")).encode("utf-8"), 1)
        except (TypeError, ValueError):
            return
        tmp = None
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.folder, prefix=".", suffix=".part")
            with os.fdopen(fd, "wb") as out:
                out.write(data)
            os.replace(tmp, self.folder / f"{name}{SUFFIX}")
            tmp = None
            with self._lock:
                self.written += 1
        except OSError:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)

    def prune(self, keep_bytes: int = KEEP_BYTES) -> int:
        """Drops the entries used longest ago while the folder holds more
        than `keep_bytes`, and what killed writes left. Returns how many
        entries went."""
        try:
            found = [(f, f.stat()) for f in self.folder.iterdir()]
        except OSError:
            return 0
        now = time.time()
        entries = []
        for f, st in found:
            if f.name.endswith(".part"):
                if now - st.st_mtime > _STALE_PART_S:
                    with contextlib.suppress(OSError):
                        f.unlink()
            elif f.name.endswith(SUFFIX):
                entries.append((f, st))
        total = sum(st.st_size for _, st in entries)
        gone = 0
        for f, st in sorted(entries, key=lambda e: e[1].st_mtime_ns):
            if total <= keep_bytes:
                break
            with contextlib.suppress(OSError):
                f.unlink()
                total -= st.st_size
                gone += 1
        return gone
