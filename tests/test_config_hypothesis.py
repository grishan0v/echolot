#!/usr/bin/env python3
"""Property-based tests for echolot/config.py.

`merge` is the function `Config.load` uses to layer local.yml over
echolot.yml, and `Config.get` is how every other property on `Config`
reads the merged tree. Both are pure and both are small enough that a
manual fixture only ever exercises the one shape someone thought to write
down; hypothesis builds arbitrary nested config trees instead.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot.config import DECLARED_SECTIONS, Config, declaration, merge  # noqa: E402

leaf = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=10))
key = st.text(alphabet=st.characters(categories=("Ll",)), min_size=1,
              max_size=8)
# Bounded depth: an unbounded recursive strategy can build a tree deep enough
# to make merge's recursion (and this test) unreasonably slow.
nested_dict = st.recursive(
    st.dictionaries(key, leaf, max_size=4),
    lambda children: st.dictionaries(key, children, max_size=4),
    max_leaves=20,
)


@given(nested_dict)
@example({"scenario": {"start": {"name": "Activity.onCreate"}}})
def test_merge_with_empty_overlay_is_identity(base):
    assert merge(base, {}) == base


@given(nested_dict)
@example({"toolchain": {"tp_binary": "/opt/tp"}})
def test_merge_empty_base_is_the_overlay(over):
    assert merge({}, over) == over


@given(nested_dict, nested_dict)
# Both sides hold a dict under the same key: the case merge recurses for.
@example({"scenario": {"name": "a", "start": {"x": 1}}}, {"scenario": {"start": {"y": 2}}})
# A leaf over a dict, and a dict over a leaf.
@example({"scenario": {"start": {"x": 1}}}, {"scenario": None})
@example({"scenario": "cold"}, {"scenario": {"start": {"y": 2}}})
def test_merge_is_idempotent_under_the_same_overlay(base, over):
    """Applying the same overlay twice is the same as applying it once.

    local.yml is read once per run, but this is the property that makes the
    merge safe to reason about at all: re-merging an already-merged config
    with the same overlay must not move anything further.
    """
    once = merge(base, over)
    twice = merge(once, over)
    assert twice == once


@given(nested_dict, nested_dict)
@example({"scenario": {"name": "a", "start": {"x": 1}}}, {"scenario": {"start": {"y": 2}}})
def test_merge_does_not_mutate_its_arguments(base, over):
    base_copy, over_copy = copy.deepcopy(base), copy.deepcopy(over)
    merge(base, over)
    assert base == base_copy
    assert over == over_copy


def test_merge_shares_sub_trees_with_the_overlay_it_was_given():
    """Documented, not fixed here: `merge` copies one level, not the tree.

    The test above says merge does not mutate what it was handed, which is
    true and is the half that matters for `Config.load`. It invites the
    stronger reading, which is not true: a sub-tree the overlay contributed
    whole is the overlay's own dict, not a copy of it, so writing into the
    merged config afterwards writes into the overlay too.

    Nothing does that today — a `Config` is read-only once loaded — so this
    is written down rather than fixed. It is the assumption anything that
    starts editing a merged config would break.
    """
    over = {"toolchain": {"tp_binary": "/opt/tp"}}
    merged = merge({}, over)
    assert merged["toolchain"] is over["toolchain"]
    merged["toolchain"]["tp_binary"] = "/elsewhere"
    assert over["toolchain"]["tp_binary"] == "/elsewhere"


def get_refuses(dotted: str) -> bool:
    """Whether `Config.get` refuses `dotted` before it reads the tree.

    A key of a declared section that nobody declared is a mistake in the
    code, whatever the config holds, so `get` raises for it (#828). The
    section on its own is read, and so are setup's own notes, the keys that
    start with `_`.

    The paths below are drawn from any lowercase words, and hypothesis also
    draws the string literals of echolot's own modules: `project`, `runner`
    and `loop` among them. A drawn path lands in a declared section far
    more often than chance would say, and which test draws one moves with
    every change that adds a literal. So each test that reads a drawn path
    asks this first and holds `get` to both halves of its contract, not to
    the half it was written for (#1019, #1053).
    """
    section, _, rest = dotted.partition(".")
    return (section in DECLARED_SECTIONS and bool(rest)
            and not rest.startswith("_") and declaration(dotted) is None)


@settings(max_examples=50)
@given(st.lists(key, min_size=1, max_size=4, unique=True), leaf)
@example(["toolchain", "tp_binary"], "/opt/tp")
@example(["detectors", "main_thread_block", "min_ms"], 0)
# A declared section and a key nobody declared: refused (#1053).
@example(["project", "a"], None)
# The section on its own, and one of setup's notes in it: read back.
@example(["project"], None)
@example(["project", "_source"], "scan")
def test_config_get_reads_back_a_dotted_path_it_was_given(path_parts, value):
    """Building `{"a": {"b": {"c": value}}}` and asking for "a.b.c" back.

    Any path `get` reads at all: one into a declared section with a key
    nobody declared is refused, whatever the tree holds. The 3.14 leg drew
    `project.a` here on every run of three pull requests that only added
    literals of their own elsewhere (#1053).
    """
    node: dict = value
    for part in reversed(path_parts):
        node = {part: node}
    cfg = Config(node)
    dotted = ".".join(path_parts)
    if get_refuses(dotted):
        with pytest.raises(KeyError, match="is read but not declared"):
            cfg.get(dotted)
        return
    assert cfg.get(dotted) == value


# No dot, so no section for the key to be undeclared in: `get` never
# refuses what this draws.
@given(st.text(alphabet=st.characters(exclude_characters="."), min_size=1,
               max_size=20))
@example("scenario")
@example(" ")
def test_config_get_of_missing_key_is_the_default(missing_key):
    cfg = Config({})
    sentinel = object()
    assert cfg.get(missing_key, sentinel) is sentinel
    assert cfg.get(missing_key) is None


@given(st.lists(key, min_size=2, max_size=4, unique=True), leaf)
@example(["scenario", "start", "name"], None)
# A declared section and a key nobody declared: refused, leaf or not (#1019).
@example(["project", "a"], None)
# A declared key that runs past a leaf: the default.
@example(["project", "package"], "a string, not a mapping")
def test_config_get_stops_at_a_leaf_instead_of_walking_into_it(path_parts, value):
    """A dotted path that runs past the end of the tree is a miss, not a
    crash: `get("scenario.start.name")` on a `scenario.start` that is a
    plain string returns the default rather than raising. A reader asks for
    a path and decides what to do from what comes back.

    Only a path `get` reads at all: `project.a` failed `main` when the test
    expected the default for it (#1019).
    """
    head, rest = path_parts[0], path_parts[1:]
    dotted = ".".join([head, *rest])
    cfg = Config({head: value})
    sentinel = object()
    if get_refuses(dotted):
        with pytest.raises(KeyError, match="is read but not declared"):
            cfg.get(dotted, sentinel)
        return
    assert cfg.get(dotted, sentinel) is sentinel
