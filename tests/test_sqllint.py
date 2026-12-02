"""The static PerfettoSQL guardrails of `echolot/sqllint.py`, rule by rule.

Each rule is held to a snippet that breaks it and one that does not; the
shipped tree is held to no error by the self-check, and here its advisories
are reported as a warning. `ECHOLOT_SQL_LINT_STRICT=1` makes an advisory fail
the tree's test as well.
"""

from __future__ import annotations

import os
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import sqllint  # noqa: E402

PROOF = "-- non-overlap-proof: one thread runs once at a time.\n"
JOIN = ("CREATE VIRTUAL TABLE _j\n"
        "USING SPAN_JOIN(_a PARTITIONED utid, _b PARTITIONED utid);\n")


def _rules(sql: str) -> list[str]:
    return [f.rule for f in sqllint.lint_text(sql)]


def test_masking_keeps_offsets_and_blanks_comments_and_strings():
    text = "SELECT 'a LIKE ''b''' -- LIKE\n/* LIKE\n*/ FROM t;"
    masked = sqllint.mask(text)
    assert len(masked) == len(text)
    assert masked.count("\n") == text.count("\n")
    assert "LIKE" not in masked
    assert masked.startswith("SELECT ' ") and masked.rstrip().endswith("FROM t;")


def test_a_span_join_dropped_first_with_a_proof_above_is_clean():
    assert _rules(PROOF + "DROP TABLE IF EXISTS _j;\n" + JOIN) == []
    # With no drop right before it, the proof sits right above the join.
    assert "span-join-proof" not in _rules(PROOF + JOIN)


def test_a_span_join_not_dropped_is_an_error():
    found = sqllint.lint_text(PROOF + JOIN, "x.sql")
    assert [(f.rule, f.error, f.line) for f in found] == [("span-join-drop", True, 2)]
    assert str(found[0]).startswith("x.sql:2: error [span-join-drop]")
    # A drop of another table is not its drop.
    assert "span-join-drop" in _rules("DROP TABLE IF EXISTS _k;\n" + PROOF + JOIN)


def test_a_span_join_with_no_proof_right_above_is_an_error():
    assert _rules("DROP TABLE IF EXISTS _j;\n" + JOIN) == ["span-join-proof"]
    # A proof parted from the drop by a blank line is not adjacent.
    assert _rules(PROOF + "\nDROP TABLE IF EXISTS _j;\n" + JOIN) == ["span-join-proof"]
    # The marker inside a string is no comment.
    assert "span-join-proof" in _rules(
        "SELECT '-- non-overlap-proof: no';\nDROP TABLE IF EXISTS _j;\n" + JOIN)


def test_a_span_join_partitioned_by_two_columns_is_an_error():
    left = (PROOF + "DROP TABLE IF EXISTS _j;\nCREATE VIRTUAL TABLE _j\n"
            "USING SPAN_LEFT_JOIN(_a PARTITIONED utid, _b PARTITIONED cpu);\n")
    assert _rules(left) == ["span-join-partition"]
    one_side = (PROOF + "DROP TABLE IF EXISTS _j;\nCREATE VIRTUAL TABLE _j\n"
                "USING SPAN_JOIN(_a, _b PARTITIONED cpu);\n")
    assert _rules(one_side) == []


def test_like_is_an_advisory_and_glob_is_not():
    found = sqllint.lint_text("SELECT * FROM _s WHERE name LIKE 'a%';")
    assert [(f.rule, f.error) for f in found] == [("like", False)]
    assert _rules("SELECT * FROM _s WHERE name GLOB 'a*' OR name = 'LIKE';") == []


def test_raw_dur_math_over_a_trace_table_is_an_advisory():
    assert _rules("SELECT SUM(dur) FROM slice;") == ["open-dur"]
    assert _rules("SELECT s.ts + s.dur FROM slice s;") == ["open-dur"]
    # Guarded, or read from a window view that clipped it, it is not.
    assert _rules("SELECT SUM(dur) FROM slice WHERE dur > 0;") == []
    assert _rules("SELECT SUM(MAX(dur, 0)) FROM slice;") == []
    assert _rules("SELECT ts + dur FROM thread_state WHERE dur != -1;") == []
    assert _rules("SELECT SUM(w.dur) FROM _tstate_win w JOIN thread t USING (utid);") == []
    # A query `WITH` names is not a trace table, with columns or materialized.
    assert _rules("WITH k (ts, dur) AS (SELECT 1, 2), m AS MATERIALIZED (SELECT 1)\n"
                  "SELECT SUM(dur) FROM k, m;") == []
    # A `dur` read through a name none of its tables has says nothing.
    assert _rules("SELECT SUM(q.dur) FROM (SELECT 1 AS dur) q JOIN slice s;") == []


def test_a_start_only_window_filter_is_an_advisory():
    assert _rules("SELECT * FROM _s WHERE ts >= {{ts_start}} AND ts <= {{ts_end}};") \
        == ["start-only-window"]
    assert _rules("SELECT * FROM _s s WHERE s.ts BETWEEN 1 AND 2;") == ["start-only-window"]
    assert _rules("SELECT * FROM _s WHERE ts < {{ts_end}} AND ts + dur > {{ts_start}};") == []
    assert _rules("SELECT SUM(x) OVER (ROWS BETWEEN 1 PRECEDING AND CURRENT ROW) FROM _s;") == []


def test_a_create_that_fails_the_second_run_is_an_advisory():
    assert _rules("CREATE VIEW _v AS SELECT 1;") == ["create-not-idempotent"]
    assert _rules("CREATE PERFETTO TABLE _t AS SELECT 1;") == ["create-not-idempotent"]
    assert _rules("DROP VIEW IF EXISTS _v;\nCREATE VIEW _v AS SELECT 1;") == []
    assert _rules("CREATE OR REPLACE PERFETTO TABLE _t AS SELECT 1;") == []
    assert _rules("CREATE TABLE IF NOT EXISTS _t (x INT);") == []


def test_a_join_on_args_is_an_advisory():
    assert _rules("SELECT a.int_value FROM slice s JOIN args a USING (arg_set_id);") \
        == ["args-join"]
    assert _rules("SELECT EXTRACT_ARG(s.arg_set_id, 'k') FROM slice s;") == []


def test_the_tree_is_read_file_by_file(tmp_path):
    (tmp_path / "sql" / "detectors").mkdir(parents=True)
    (tmp_path / "sql" / "a.sql").write_text("SELECT 1;\n", encoding="utf-8")
    (tmp_path / "sql" / "detectors" / "b.sql").write_text(
        "-- @id: b\nSELECT * FROM _s WHERE name LIKE 'x';\n", encoding="utf-8")
    found = sqllint.lint_tree(tmp_path / "sql")
    assert [(f.where, f.line, f.rule) for f in found] == [("sql/detectors/b.sql", 2, "like")]


def test_the_shipped_sql_has_no_error_and_its_advisories_are_said():
    found = sqllint.lint_tree()
    assert {f.where.split("/")[0] for f in found} <= {"sql"}
    errors = [str(f) for f in found if f.error]
    assert not errors, "\n".join(errors)
    advisories = [str(f) for f in found if not f.error]
    if os.environ.get("ECHOLOT_SQL_LINT_STRICT") == "1":
        assert not advisories, "\n".join(advisories)
    elif advisories:
        warnings.warn(f"{len(advisories)} PerfettoSQL advisories:\n"
                      + "\n".join(advisories), stacklevel=1)
