#!/usr/bin/env python3
"""A minified build's names where samples are not: the slice names, and the folds.

A release build R8 minified, measured with callstack sampling off, and
`project.mapping` naming the build's `mapping.txt`. Three things are pinned:

- the mapping names sampled frames, and nothing was sampled: the report says
  once that it named nothing, and `analyze` does not read it;
- the class and method names the mapping lists come back in the slice names
  that carry them, `JIT compiling …`, the two frames of a monitor contention
  and `Lock contention on …`, while the row keeps the name as recorded, which
  is what repeats and `compare` match by;
- the folds that set a name of one build against another's take R8's
  `r8-map-id-<hex>` as one token, and keep the digits of a name that reads as
  R8's own.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402

from echolot import fixture  # noqa: E402
from echolot import mapping as mapping_mod  # noqa: E402
from echolot import names as names_mod  # noqa: E402
from echolot import place  # noqa: E402
from echolot import render as render_mod  # noqa: E402
from echolot import trace_cache  # noqa: E402
from echolot import tp as tp_mod  # noqa: E402
from echolot.main import main  # noqa: E402

HEX = "4393c57b0c7168f3e64b60a24500a91f013ffb62811e70c4e12a368195dbb312"
OTHER_HEX = "c2d66c23dd18be785acf86ecf50d8d7c1abe10b6de3a101cc4f3f25f7dff18b6"


def _lock(map_id: str = HEX, at: str = "cd3", blocked: str = "ef1") -> str:
    return (f"monitor contention with owner main (4455) at void {at}.f(int)"
            f"(r8-map-id-{map_id}:12) waiters=0 blocking from int {blocked}.b()"
            f"(r8-map-id-{map_id}:3)")


# --- the folds ---------------------------------------------------------------

def test_r8s_map_id_folds_as_one_token() -> None:
    for fold in (names_mod.across_builds, names_mod.slice_across_builds):
        got = fold(_lock())
        check(f"{fold.__name__}: the id is one token, the minified names as written",
              got == "monitor contention with owner main (#) at void cd3.f(int)"
                     "(r8-map-id-#:#) waiters=# blocking from int ef1.b()(r8-map-id-#:#)",
              got)
        check(f"{fold.__name__}: another mapping's id is the same token",
              fold(_lock(OTHER_HEX)) == got, fold(_lock(OTHER_HEX)))
        check(f"{fold.__name__}: a name already folded folds to the same",
              fold(names_mod.runtime_name(_lock())) == got,
              fold(names_mod.runtime_name(_lock())))


def test_minified_classes_that_differ_in_a_digit_stay_apart() -> None:
    for fold in (names_mod.across_builds, names_mod.slice_across_builds):
        check(f"{fold.__name__}: `ab0` and `ab3` are two classes",
              fold("JIT compiling void ab0.run() (kind=Osr)")
              != fold("JIT compiling void ab3.run() (kind=Osr)")
              and fold("JIT compiling void ab0.run() (kind=Osr)")
              == "JIT compiling void ab0.run() (kind=Osr)",
              fold("JIT compiling void ab0.run() (kind=Osr)"))
        check(f"{fold.__name__}: so are two packages' and two nested classes'",
              fold("JIT compiling void a.b1.c() (kind=Osr)")
              != fold("JIT compiling void a.b2.c() (kind=Osr)")
              and fold("JIT compiling void a.b$a1.c() (kind=Osr)")
              == "JIT compiling void a.b$a1.c() (kind=Osr)")
        check(f"{fold.__name__}: the lock's two classes keep theirs",
              fold(_lock(at="cd3")) != fold(_lock(at="cd5")))


def test_the_runtimes_numbers_still_fold() -> None:
    for fold in (names_mod.across_builds, names_mod.slice_across_builds):
        check(f"{fold.__name__}: a pool's worker",
              fold("DefaultDispatcher-worker-2") == fold("DefaultDispatcher-worker-5"))
        check(f"{fold.__name__}: a lock note's tid and line in a class a person named",
              fold("monitor contention with owner Thread-3 (4455) at void "
                   "com.example.Store.put(java.lang.String)(Store.java:41) waiters=0")
              == "monitor contention with owner Thread-# (#) at void "
                 "com.example.Store.put(java.lang.String)(Store.java:#) waiters=#")
        check(f"{fold.__name__}: digits in a named class's name, as before",
              fold("JIT compiling void com.example.Base64.encode() (kind=Osr)")
              == "JIT compiling void com.example.Base#.encode() (kind=Osr)")
        check(f"{fold.__name__}: a vsync id and an address",
              fold("Choreographer#doFrame 55112") == "Choreographer#doFrame #"
              and fold("Lock contention on 0x7f3a2b") == "Lock contention on 0x#")
        check(f"{fold.__name__}: a name that only looks like an id's start",
              fold("r8-loader 12") == "r#-loader #")


# --- the slice names, named back ----------------------------------------------

# R8's mapping for the classes the rows below name.
MAPPING = f"""\
# compiler: R8
# pg_map_id: {HEX}
com.example.app.Feed -> ab0:
# {{"id":"sourceFile","fileName":"Feed.kt"}}
    1:9:void render():30:38 -> run
com.example.app.Store -> cd3:
# {{"id":"sourceFile","fileName":"Store.kt"}}
    10:14:void save(int):40:44 -> f
com.example.app.Disk -> ef1:
# {{"id":"sourceFile","fileName":"Disk.kt"}}
    1:5:int read():20:24 -> b
com.example.app.Model -> gh2:
    1:1:void <init>():5:5 -> <init>
"""

JIT_NAME = ("JIT compiling void ab0.run() (kind=Osr) from "
            "/data/app/~~Zm9v==/com.example.app-YmFy==/base.apk")
LOCK_ON = f"Lock contention on a monitor lock at void cd3.f(gh2)(r8-map-id-{HEX}:11)"


def _report() -> dict:
    return {
        "config": {"mapping": {"path": "/p/mapping.txt", "found": True}},
        "environment": {"sampling": None},
        "detectors": [
            {"id": "monitor_contention", "title": "Monitor contention", "why": "",
             "identity": ["location"], "params": {}, "params_source": "default",
             "error": None,
             "rows": [{"location": "main", "runs": "3/3", "count": 2, "total_ms": 30.0,
                       "detail": _lock() + " · owner: running 60%"}]},
            {"id": "repeated_work", "title": "Repeated work", "why": "",
             "identity": ["location", "detail"], "params": {}, "params_source": "default",
             "error": None,
             "rows": [{"location": JIT_NAME, "runs": "3/3", "count": 2, "total_ms": 20.0,
                       "detail": f"under {JIT_NAME}"},
                      {"location": LOCK_ON, "runs": "3/3", "count": 1, "total_ms": 12.0,
                       "detail": "x"}]},
        ],
    }


def _named(tmp_path: Path, mapping_text: str | None = MAPPING) -> dict:
    rep = _report()
    path = None
    if mapping_text is not None:
        path = tmp_path / "mapping.txt"
        path.write_text(mapping_text, encoding="utf-8")
    place.annotate(rep, tmp_path, path)
    return rep


def _rows(rep: dict) -> list[dict]:
    return [r for d in rep["detectors"] for r in d["rows"]]


def test_the_rows_show_the_names_the_mapping_gives_back(tmp_path: Path) -> None:
    rep = _named(tmp_path)
    lock, jit, lock_on = _rows(rep)
    check("the lock's two frames, by the method and line they came from",
          lock["named"] == {"detail": "monitor contention with owner main (4455) at void "
                                      "com.example.app.Store.save(int)(Store.kt:42) waiters=0 "
                                      "blocking from int com.example.app.Disk.read()(Disk.kt:22)"
                                      " · owner: running 60%"},
          lock.get("named"))
    check("the JIT's method, wherever the row carries it",
          jit["named"] == {"location": JIT_NAME.replace("ab0.run", "com.example.app.Feed.render"),
                           "detail": "under " + JIT_NAME.replace("ab0.run",
                                                                  "com.example.app.Feed.render")},
          jit.get("named"))
    check("and a frame of `Lock contention on …`, the class of its argument too",
          lock_on["named"] == {"location": "Lock contention on a monitor lock at void "
                                           "com.example.app.Store.save(com.example.app.Model)"
                                           "(Store.kt:41)"},
          lock_on.get("named"))
    before = _report()
    check("the row keeps the name as recorded, for matching repeats and `compare`",
          [(r["location"], r["detail"]) for r in _rows(rep)]
          == [(r["location"], r["detail"]) for r in _rows(before)])
    text = "\n".join(render_mod._table(d["rows"]) for d in rep["detectors"])
    check("the table shows the original names, and not R8's",
          "com.example.app.Store.save(int)(Store.kt:42)" in text
          and "com.example.app.Feed.render()" in text
          and "ab0.run()" not in text and "cd3.f(int)" not in text, text[-2500:])


def test_without_the_builds_mapping_the_rows_stay_as_recorded(tmp_path: Path) -> None:
    check("no mapping, nothing named", not any("named" in r for r in _rows(_named(tmp_path, None))))
    other = MAPPING.replace(f"pg_map_id: {HEX}", f"pg_map_id: {OTHER_HEX}")
    rep = _named(tmp_path, other)
    check("another build's mapping, by the id the frames carry: nothing named",
          not any("named" in r for r in _rows(rep)), _rows(rep))
    check("and the header says whose it is", rep.get("retrace", {}).get("map_id"), rep.get("retrace"))


def test_a_name_the_mapping_does_not_list_stays_as_recorded(tmp_path: Path) -> None:
    rep = _report()
    rep["detectors"][1]["rows"] = [{"location": "JIT compiling void zz9.run() (kind=Osr)",
                                    "runs": "1/1", "count": 1, "total_ms": 1.0, "detail": "x"}]
    rep["detectors"][0]["rows"] = []
    path = tmp_path / "mapping.txt"
    path.write_text(MAPPING, encoding="utf-8")
    place.annotate(rep, tmp_path, path)
    check("no `named`", not any("named" in r for r in _rows(rep)), _rows(rep))


# --- the header -----------------------------------------------------------------

def _header(sampling: dict | None, **report) -> list[str]:
    return render_mod._named_nothing_lines({
        "config": {"mapping": {"path": "/p/mapping.txt", "found": True}},
        "environment": {"sampling": sampling}, "detectors": [], **report})


def test_the_line_says_why_the_mapping_named_nothing() -> None:
    never = _header(None)
    check("nothing sampled: one plain line, naming the key that samples",
          len(never) == 1 and not never[0].startswith(">")
          and never[0].startswith("`project.mapping` named nothing in this report")
          and "nothing was sampled (`runner.sampling`)" in never[0], never)
    check("a sampler that never started reads the same",
          _header({"started": False, "runs": "0/3"}) == never)
    lost = _header({"started": True, "samples": 40, "with_stack": 0,
                    "runs": "3/3", "runs_with_stack": "0/3"})
    check("samples without a stack say so",
          len(lost) == 1 and "no sample came back with a stack" in lost[0], lost)


def test_the_line_is_not_said_where_the_mapping_named_something_or_could_not() -> None:
    check("one repeat with stacks", _header({"started": True, "with_stack": 0,
                                             "runs_with_stack": "1/3"}) == [])
    check("a report of one recording with stacks",
          _header({"started": True, "with_stack": 28}) == [])
    check("lock frames named back", _header(None, retrace={"frames": 2, "outside": 0}) == [])
    check("another build's mapping, which its own warning names",
          _header(None, retrace={"frames": 0, "outside": 0,
                                 "map_id": {"frames": "a", "mapping": "b"}}) == [])
    check("a row whose slice names it named back", _header(None, detectors=[
        {"id": "x", "rows": [{"location": "l", "named": {"location": "m"}}]}]) == [])
    check("a mapping not there, which `_mapping_lines` names",
          render_mod._named_nothing_lines(
              {"config": {"mapping": {"path": "/p", "found": False}}}) == [])
    check("and no mapping at all", render_mod._named_nothing_lines({"config": {}}) == []
          and render_mod._named_nothing_lines({}) == [])


# --- end to end: a fixture with a mapping and no samples -----------------------

CONFIG = """\
project:
  package: com.example.app
  process: com.example.app
  mapping: mapping.txt
scenario:
  name: fixture
  start: {name: AppStart}
  end: {name: Screen.firstFrame}
"""

NAMED_NOTHING = "`project.mapping` named nothing in this report"


def _minified_locks(slices):
    """The fixture's slices with the lock's two frames as a minified build writes them."""
    def swap(node):
        if isinstance(node, str):
            return (node.replace("void com.example.Store.put(java.lang.String)(Store.java:41)",
                                 "void a.b.c(java.lang.String)(r8-map-id-3f9a2c1:2)")
                    .replace("java.lang.Object com.example.Store.get()(:-1)",
                             "java.util.List a.b.d()(r8-map-id-3f9a2c1:1)"))
        if isinstance(node, (list, tuple)):
            return type(node)(swap(n) for n in node)
        if isinstance(node, dict):
            return {k: swap(v) for k, v in node.items()}
        return node
    return swap(copy.deepcopy(slices))


def _analyze(tmp_path: Path, monkeypatch, *, sampling: str | None = None,
             mapping: bool = True, locks: bool = False) -> tuple[dict, str, list]:
    if locks:
        monkeypatch.setattr(fixture, "SLICES", _minified_locks(fixture.SLICES))
    trace = tmp_path / "fixture.perfetto-trace"
    trace.write_bytes(fixture.build(sampling=sampling))
    config = CONFIG if mapping else CONFIG.replace("  mapping: mapping.txt\n", "")
    (tmp_path / "echolot.yml").write_text(config, encoding="utf-8")
    (tmp_path / "mapping.txt").write_text(fixture.MAPPING, encoding="utf-8")
    read: list = []
    packet_for, digest = mapping_mod.packet_for, trace_cache.mapping_digest

    def counted_packet(path, project=None):
        read.append(("packet", path))
        return packet_for(path, project)

    def counted_digest(path):
        if path is not None:
            read.append(("digest", path))
        return digest(path)

    monkeypatch.setattr(mapping_mod, "packet_for", counted_packet)
    monkeypatch.setattr(trace_cache, "mapping_digest", counted_digest)
    monkeypatch.chdir(tmp_path)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(["analyze", str(trace)])
    check("the report is made", code == 0, err.getvalue()[-800:])
    report = json.loads((tmp_path / ".echolot/out/report.json").read_text(encoding="utf-8"))
    return report, out.getvalue(), read


def test_a_mapping_without_samples_is_said_to_have_named_nothing(tmp_path: Path,
                                                                   monkeypatch) -> None:
    report, out, read = _analyze(tmp_path, monkeypatch)
    check("the header says so, once, and why", out.count(NAMED_NOTHING) == 1
          and "nothing was sampled (`runner.sampling`)" in out, out[:3000])
    check("and the mapping was not read: no packet, no hash", read == [], read)
    check("report.json still names the mapping", report["config"]["mapping"]["found"] is True,
          report["config"])


def test_no_mapping_configured_says_nothing(tmp_path: Path, monkeypatch) -> None:
    _, out, read = _analyze(tmp_path, monkeypatch, mapping=False)
    check("not a word about a mapping", "project.mapping" not in out, out[:3000])


def test_a_mapping_with_samples_says_what_it_named(tmp_path: Path, monkeypatch) -> None:
    report, out, read = _analyze(tmp_path, monkeypatch, sampling="minified")
    check("no line about naming nothing", NAMED_NOTHING not in out, out[:3000])
    check("the mapping was read for the samples", any(kind == "packet" for kind, _ in read), read)
    check("and named them back", report["environment"]["sampling"]["names"]["renamed"] == 8,
          report["environment"]["sampling"])


def test_a_mapping_that_named_the_lock_slices_named_something(tmp_path: Path,
                                                              monkeypatch) -> None:
    report, out, read = _analyze(tmp_path, monkeypatch, locks=True)
    row = next(r for d in report["detectors"] if d["id"] == "monitor_contention"
               for r in d["rows"] if r["location"] == "LockWaiter")
    check("the row keeps the frames as recorded",
          "a.b.c(java.lang.String)(r8-map-id-3f9a2c1:2)" in row["detail"], row["detail"])
    check("and shows them by their names",
          "void com.example.app.Store.save(java.lang.String)(Store.kt:23)" in row["named"]["detail"]
          and "java.util.List com.example.app.Store.load()(Store.kt:40)" in row["named"]["detail"],
          row.get("named"))
    check("no line about naming nothing", NAMED_NOTHING not in out, out[:3000])
    check("no packet for a recording without samples", not any(k == "packet" for k, _ in read),
          read)


def test_the_recordings_config_says_whether_it_asked_for_samples(tmp_path: Path) -> None:
    plain, sampled, other = (tmp_path / n for n in ("a", "b", "c"))
    plain.write_bytes(fixture.build())
    sampled.write_bytes(fixture.build(sampling="asked"))
    other.write_bytes(b"not a trace")
    check("a config without `linux.perf`, one with it, and no config to read",
          [tp_mod.samples_asked(p) for p in (plain, sampled, other)] == [False, True, None])
