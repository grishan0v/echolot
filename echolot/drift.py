"""Whether a set's runs drift from the first to the last (#508).

A set's runs are read as one state of the device measured again and again:
`analyze` takes their medians and `compare` pairs every run after with every
run before. Neither asks whether the runs were alike in the first place. A
device that warms up, heats, settles its caches or catches up with
background work between the first run and the last makes them a slope, and
the median of a slope is no one state of it. A comparison then reads that
slope: two sets of fifteen cold starts of one build on an SM-A515F, each
split in two, held 12 and 7 rows past the floor first half against second
half, where a random split of the same sets held 3 and 1. A before and an
after are always recorded one after the other, so they get it in full.

The window did not show it. Its own trend against the run's index was
weak in two of three such sets, and with the first two runs left out it
was gone in all three, while the halves still differed. Nor did any one
row: tested row by row, a few dozen rows a set, none survived a
correction for testing that many. What moved was many rows a little,
together. So the test here is one test of the whole set: for every row
found in every run, how closely its values follow the order of the runs
(Spearman's ρ: ranks, so one slow run moves it no more than any other),
squared so that a row that grew and a row that shrank both count, and
averaged over the rows — `score`. With nothing tied to the order it
averages 1 / (runs − 1), `chance`. How often an order of the runs drawn
at random scores as high as the real one is `p`: the same orders for
every row, so rows that move together because one run was slow in all of
them move together under every order too, and the test does not mistake
them for a hundred separate findings. A set drifts when `p` is 5% or
less, the same 95% the Holds column asks for.

On the two sets above it gives 0.031 and 0.026, and 0.105 on a third of
the same hour, whose halves held 6 rows, as many as random halves of it
held about one time in eight. Shuffled, forty-nine real sets of 10 to 60 runs
came out at or under 5% in 52 tries of 980: 5.3%, as a test at 95%
should.

The order is the set's, the order the recordings were made in, by each
trace's own clock (`main._in_recording_order`, #848); by directory, then by
name, numbers as numbers, for a set whose traces do not all say when
(`main.run_order`). The orders are
drawn from a fixed seed, so the same report gives the same answer every
time. Rows below `FLOOR_MS` are left out: `compare` calls no move there,
whatever their order.

A set that drifts is then asked where (#1423), because the remedy differs.
A device still settling makes only the first few runs stand apart, and
the set without them is one state: `runner.warmup` leaves them unrecorded
next time, and the traces already recorded can be read without them. A
device that heats or fills its caches all the way through makes a slope
from end to end, and no run can be left out of it: the two sides of a
comparison have to be recorded by turns, so that both see the same drift,
or the device held with `runner.cooldown`. A comparison of 30 runs against
30 drifted at p = 0.01, and the person reading it had to work out which of
the two it was before re-recording.
"""

from __future__ import annotations

import math
import random
from operator import mul
from pathlib import Path
from statistics import median
from typing import Any

from . import stats

# Fewer runs than this are not judged: eight are the fewest `compare` splits
# four against four, and with fewer a slope cannot be told from chance by
# a test of a few dozen rows.
MIN_RUNS = 8

# `compare.FLOOR_MS`: a row under it is never called moved, so its order
# cannot mislead a comparison. Not imported, since compare imports the
# report; a test holds the two equal.
FLOOR_MS = 5.0

# How many orders of the runs the real one is placed among, and the seed
# they are drawn from. A thousand puts `p` in steps of 0.001; the seed is
# the issue's number and nothing else.
ORDERS = 999
SEED = 508

# The bar: the 95% the Holds column asks for, as the share left over.
LEVEL = (100 - stats.CONFIDENCE_PCT) / 100

# How many of the rows that follow the order best are named.
NAMED = 3

# The most of a drifting set's first runs `head` leaves out, as a share:
# a third. More than that is no longer a head the device settled in but
# most of the set, and the rest is judged only while it has `MIN_RUNS`.
HEAD_SHARE = 3


def of(report: dict[str, Any]) -> dict[str, Any] | None:
    """The drift block of a merged report: whether its runs drift, and how.

    None for one trace, which has no order. `drifts` is None, with no `p`,
    when there are fewer than `MIN_RUNS` runs or no row to read; otherwise
    True or False, and when True, `most` names the rows that follow the
    order closest, with the median of their first and last third of runs,
    and `where` says where the set drifts (`head`). Works on any merged
    report, old ones included: it reads nothing but the rows' `spread`
    values.
    """
    from .merge import metric_of
    from .report import identity_of

    runs = report.get("runs")
    if not isinstance(runs, int) or isinstance(runs, bool):
        runs = len(report.get("traces") or [])
    if runs < 2:
        return None
    rows = []
    for det in report.get("detectors") or []:
        identity = identity_of(det)
        for row in det.get("rows") or []:
            values = _values(row, metric_of(row), runs)
            if values is not None:
                rows.append((det.get("id"), _name(row, identity), values))
    out: dict[str, Any] = {"runs": runs, "rows": len(rows)}
    if runs < MIN_RUNS or not rows:
        out["drifts"] = None
        return out
    score, p, rhos = test([v for _, _, v in rows])
    out["score"] = round(score, 3)
    out["chance"] = round(1 / (runs - 1), 3)
    out["p"] = round(p, 3)
    out["drifts"] = p <= LEVEL
    if out["drifts"]:
        third = max(1, runs // 3)
        closest = sorted(zip(rows, rhos, strict=True), key=lambda x: -abs(x[1]))[:NAMED]
        out["most"] = [{"detector": det_id, "location": name,
                        "rho": round(rho, 2) + 0.0,
                        "first_ms": round(median(values[:third]), 1),
                        "last_ms": round(median(values[-third:]), 1)}
                       for (det_id, name, values), rho in closest]
        out.update(head([v for _, _, v in rows]))
    return out


def head(rows: list[list[float]]) -> dict[str, Any]:
    """Where a drifting set drifts: `where` is `head` when the set without
    its first `head` runs no longer drifts (`rest_p`, that test's `p`),
    `through` when it still does without any number of them up to a third
    of the set, and None when the set is too short to leave one out and
    still judge the rest.

    The fewest first runs that do it, from one: the advice keeps as many
    runs as it can. Each is the same test with the same orders and the
    same bar as the set's own, on the same runs less some, so a second
    look at data that already failed the first, chosen because it did.
    It reads one way, and only that way: a rest that clears the bar has
    not been shown to drift, with fewer runs to show it by, which is not
    the same as shown steady. A set barely over the bar can clear it by
    the runs it lost alone. So what it gives is the likely reading, and
    the words say so; the set's own `drifts` and `p` are not touched.
    """
    runs = len(rows[0])
    most = _heads(runs)
    if most < 1:
        return {"where": None}
    for k in range(1, most + 1):
        _, p, _ = test([v[k:] for v in rows])
        if p > LEVEL and continues(rows, k) > LEVEL:
            # Clearing the bar takes the head only so far: one slow run
            # left at the front of the rest is one run out of order, which
            # no test of orders can tell from chance (the slowest run lands
            # first one order in n). Three slow runs then read as two, or
            # one. So the head takes each run after it that sits nearer
            # the head than the rest, as long as there is room: of 27
            # seeded sets of twelve whose first three runs were slow and
            # drifted, 7 read as a head of three without this, 24 with it.
            while k < most and _with_head(rows, k):
                k += 1
                _, p, _ = test([v[k:] for v in rows])
            return {"where": "head", "head": k, "rest_p": round(p, 3)}
    return {"where": "through"}


def _heads(runs: int) -> int:
    """The most first runs `head` leaves out of a set of `runs`."""
    return min(runs // HEAD_SHARE, runs - MIN_RUNS)


def _with_head(rows: list[list[float]], k: int) -> bool:
    """Whether run `k`, the first after a head of `k`, sits with the head:
    in the median row, more than halfway from the median of the runs after
    it to the median of the head."""
    shares = []
    for v in rows:
        first, rest = median(v[:k]), median(v[k + 1:])
        if first != rest:
            shares.append((v[k] - rest) / (first - rest))
    return bool(shares) and median(shares) > 0.5


def continues(rows: list[list[float]], k: int, orders: int = ORDERS,
              seed: int = SEED) -> float:
    """`p` that the runs after the first `k` keep going the way those `k`
    stood apart: falling where the head stood above them, climbing where
    it stood below.

    `head`'s guard. Its first test asks of the rest what the set's own
    asked of the set, and on fewer runs: a steady slope of twelve runs
    less four is eight runs of the same slope, which that test, made to
    find any order in any direction, passes too often: of forty seeded
    sets of twelve runs growing 2% a run, twelve read as a head by it
    alone, and two with this guard beside it. This one
    asks a narrower question, the one a slope answers and a settling
    device does not: each row's way is set by its head, which the rest
    does not contain, and the rest's ranks are read along it, one
    direction for the whole set. The same seeded orders of the rest, the
    same bar.
    """
    n = len(rows[0]) - k
    b = _unit([float(i) for i in range(n)])
    c = [0.0] * n
    for v in rows:
        a = _unit(_ranks(v[k:]))
        step = median(v[:k]) - median(v[k:])
        if a is None or not step:
            continue
        way = -1.0 if step > 0 else 1.0
        c = [x + way * y for x, y in zip(c, a, strict=True)]
    if b is None or not any(c):
        return 1.0

    def along(order: list[int]) -> float:
        return sum(b[i] * x for i, x in zip(order, c, strict=True))

    order = list(range(n))
    seen = along(order)
    rng = random.Random(seed)
    tie = 1e-9 * max(1.0, abs(seen))
    as_high = 0
    for _ in range(orders):
        rng.shuffle(order)
        if along(order) >= seen - tie:
            as_high += 1
    return (as_high + 1) / (orders + 1)


def _values(row: dict[str, Any], metric: str, runs: int) -> list[float] | None:
    """A row's value in each run, in the set's order, or None when it cannot
    be read by run: not found in every run (`spread` keeps only the runs that
    found it, without saying which), under the floor, or the same in all."""
    if str(row.get("runs")) != f"{runs}/{runs}":
        return None
    values = ((row.get("spread") or {}).get(metric) or {}).get("values")
    if not isinstance(values, list) or len(values) != runs:
        return None
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
        return None
    if median(values) < FLOOR_MS or min(values) == max(values):
        return None
    return [float(v) for v in values]


def _name(row: dict[str, Any], identity: tuple[str, ...]) -> str:
    """The row as its detector names it: the location, then the rest of its
    identity, as `compare` prints it."""
    parts = [row.get("location")] + [row.get(c) for c in identity if c != "location"]
    return " · ".join(str(p) for p in parts if p not in (None, ""))


def test(rows: list[list[float]], orders: int = ORDERS,
         seed: int = SEED) -> tuple[float, float, list[float]]:
    """`score`, `p` and each row's ρ, for rows of one length, in run order.

    Each row's ranks, centred and scaled to length one, are `a`; the runs'
    indices the same way are `b`. ρ is a·b, and the score, the mean of the
    squares, is bᵀMb with M the mean of the rows' aaᵀ: the rows fold into
    one matrix of runs × runs, and each order drawn costs that much
    arithmetic rather than a pass over every row.
    """
    n = len(rows[0])
    units = [_unit(_ranks(r)) for r in rows]
    unit = [u for u in units if u is not None]
    b = _unit([float(i) for i in range(n)])
    if not unit or b is None:
        return 0.0, 1.0, [0.0] * len(rows)
    k = len(unit)
    m = [[sum(a[i] * a[j] for a in unit) / k for j in range(n)] for i in range(n)]

    def score(order: list[int]) -> float:
        bp = [b[i] for i in order]
        return sum(x * sum(map(mul, row, bp)) for x, row in zip(bp, m, strict=True))

    order = list(range(n))
    seen = score(order)
    rng = random.Random(seed)
    # One order equals another in exact arithmetic — the reversed one always
    # does — and may differ from it in the last bit of a float: equal counts.
    tie = 1e-9 * max(1.0, abs(seen))
    as_high = 0
    for _ in range(orders):
        rng.shuffle(order)
        if score(order) >= seen - tie:
            as_high += 1
    rhos = [sum(map(mul, a, b)) if a is not None else 0.0 for a in units]
    return seen, (as_high + 1) / (orders + 1), rhos


def _ranks(values: list[float]) -> list[float]:
    """Ranks from 0, ties sharing the mean of theirs."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for t in range(i, j + 1):
            ranks[order[t]] = (i + j) / 2
        i = j + 1
    return ranks


def _unit(values: list[float]) -> list[float] | None:
    """Centred and scaled to length one; None when all are equal."""
    mean = sum(values) / len(values)
    centred = [v - mean for v in values]
    length = math.sqrt(sum(v * v for v in centred))
    return [v / length for v in centred] if length else None


# --- what the report and the comparison say -----------------------------------

def _most(block: dict[str, Any]) -> str:
    """The rows that follow the order closest, as a reader checks them."""
    said = []
    for r in block.get("most") or []:
        said.append(f"`{r['detector']}` {r['location']} {r['first_ms']:g} → "
                    f"{r['last_ms']:g} ms (ρ {r['rho']:+.2f})")
    return "; ".join(said)


def _placed(block: dict[str, Any] | None,
            report: dict[str, Any] | None) -> dict[str, Any] | None:
    """The block, with `where` worked out from the report's rows when it
    drifts and was written before `where` existed (#1423)."""
    if block and block.get("drifts") and "where" not in block and report:
        return of(report) or block
    return block


def _first_kept(block: dict[str, Any], report: dict[str, Any] | None) -> str | None:
    """The file name of the first run after the head, from the report's
    `traces`, which are in the set's order; None when it does not keep them."""
    traces = (report or {}).get("traces")
    k = block.get("head")
    if not isinstance(traces, list) or len(traces) != block.get("runs") or not isinstance(k, int):
        return None
    return Path(str(traces[k])).name


def _times(k: int) -> str:
    return "once" if k == 1 else f"{k} times"


def _runs(k: int) -> str:
    return "run" if k == 1 else f"{k} runs"


TURNS = ("by turns, a few runs each (before, after, before, …), so that both "
         "see the same drift")


def advice(block: dict[str, Any], report: dict[str, Any] | None = None) -> str:
    """What to do about a set that drifts, by where it drifts: the report's
    words. Worded as the likely reading `head` gives, not as a finding."""
    where, runs = block.get("where"), block.get("runs")
    if where == "head":
        k = block["head"]
        name = _first_kept(block, report)
        read = (f"by naming to `analyze` the traces from `{name}` on"
                if name else f"by naming to `analyze` every trace but the first {_runs(k)}")
        return (f"Without its first {_runs(k)} the set no longer drifts (p = "
                f"{block['rest_p']:g} for the other {runs - k}): likely a device "
                f"still settling. `runner.warmup: {k}` launches the app "
                f"{_times(k)} before the next round "
                f"{'without recording it' if k == 1 else 'and records none of them'}; "
                f"the runs already recorded are read without "
                f"{'it' if k == 1 else 'them'} {read}.")
    if where == "through":
        return (f"Without its first runs, up to {_heads(runs)}, it still "
                f"drifts: likely a drift from end to end, which leaving runs out "
                f"does not cure. Record the two sides of a comparison {TURNS}, "
                f"or hold the device to one temperature with `runner.cooldown`.")
    return (f"{runs} runs are too few to leave the first out and still judge the "
            f"rest, so where it drifts is not said. Record the two sides of a "
            f"comparison {TURNS}, which serves either kind, or hold the device "
            f"to one temperature with `runner.cooldown`.")


def lines(block: dict[str, Any] | None, report: dict[str, Any] | None = None) -> list[str]:
    """The report's warning, above its findings, when its runs drift."""
    block = _placed(block, report)
    if not block or not block.get("drifts"):
        return []
    most = _most(block)
    return [
        f"> ⚠️ The runs drift from the first to the last: the {block['rows']} "
        f"rows found in every run follow the order of the runs more closely "
        f"than {block['runs']} runs in a random order would (p = {block['p']:g})."
        + (f" Closest: {most}." if most else "")
        + " A median over them is no one state of the device, and a comparison "
          "with this set can read the drift as a move. "
        + advice(block, report)
    ]


def _side_advice(side: str, block: dict[str, Any], report: dict[str, Any]) -> str:
    """What to do about one side that drifts: `compare`'s words, the same
    reading as the report's. `side` is `before`, `after` or, for two sides
    that drift alike from end to end, `both sides`."""
    where = block.get("where")
    one = side != "both sides"
    if where == "head":
        k = block["head"]
        name = _first_kept(block, report)
        read = (f"name to `analyze` the {side} traces from `{name}` on"
                if name else f"name to `analyze` every {side} trace but the first {_runs(k)}")
        return (f"{side} no longer drifts without its first {_runs(k)} (p = "
                f"{block['rest_p']:g}), likely a device still settling: set "
                f"`runner.warmup: {k}` for the next round, or {read}")
    if where == "through":
        return (f"{side} {'drifts' if one else 'drift'} from end to end, leaving "
                f"out the first runs or not: record the two sides {TURNS}, or "
                f"hold the device with `runner.cooldown`")
    return (f"{side} {'has' if one else 'have'} too few runs to say where "
            f"{'it drifts' if one else 'they drift'}: record the two sides "
            f"{TURNS}, or hold the device with `runner.cooldown`")


def warnings(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, str]]:
    """`compare`'s warning when the runs of either side drift, with what to
    do about each, as the report says it.

    A report written before the block existed, or before `where` did, is
    read on the spot, from the rows it already keeps. Only said: the
    verdicts stand, as for every condition `compare` names.
    """
    sides = []
    for side, report in (("before", before), ("after", after)):
        block = _placed(report.get("drift") if "drift" in report else of(report), report)
        if block and block.get("drifts"):
            sides.append((side, block, report))
    if not sides:
        return []
    named = "; ".join(
        f"{side}, p = {block['p']:g}" + (f" — closest: {_most(block)}" if block.get("most") else "")
        for side, block, _ in sides)
    whose = "on both sides" if len(sides) == 2 else sides[0][0]
    wheres = {block.get("where") for _, block, _ in sides}
    if len(sides) == 2 and len(wheres) == 1 and wheres != {"head"}:
        said = [_side_advice("both sides", *sides[1][1:])]
    else:
        said = [_side_advice(side, block, report) for side, block, report in sides]
    return [{
        "id": "drift",
        "text": f"The runs {whose} drift from the first to the last ({named}). "
                f"A median over such runs is no one state of the device: rows "
                f"that drift with them can read as moved, and hold, with "
                f"nothing changed in the app. Before acting on a row that "
                f"holds: {'; '.join(said)}. Then compare again.",
    }]
