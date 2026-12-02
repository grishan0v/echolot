"""Time, said the way a person reads it.

Two functions, and they were in two files. `state.ago` and `hunt._ago` were
the same eleven lines to the character — the same three thresholds, the same
four spellings — and `state.iso_epoch` and `hunt._epoch` the same parse. Both
pairs print into the same screen: `echolot` says when the last report was
made, `echolot hunt --show` says when an investigation was last worked on,
and the two are read one under the other. Edit one copy and they stop
agreeing, silently, because nothing compares them.

The obvious place for shared code is one of the two files, and it is not
available: `state` imports `hunt` to ask what is open, so `hunt` importing
`state` would be a cycle — and a cycle that happens to work depending on
which module is imported first, which is worse than one that does not. So
the shared thing goes below both, the way `table` sits below everything that
prints one.

Whether a file was written since a moment is here for the same reason: it
was asked in four files, with three answers (none, one second, two), and the
one that allowed nothing dropped files a round had just written (#1115).
"""

from __future__ import annotations

import time
from datetime import datetime


def ago(epoch: float | None) -> str:
    """How long ago, in the coarsest unit that still says something.

    Seconds up to a minute and a half, then minutes up to 89, then hours up
    to two days, then days. The thresholds overshoot each unit deliberately:
    "75m ago" reads better than "1h ago" for something that happened an hour
    and a quarter back. From an hour and a half the hours round up, so 90
    minutes is "2h ago".
    """
    if not epoch:
        return "never"
    delta = time.time() - epoch
    if delta < 90:
        return f"{int(delta)}s ago"
    if delta < 5400:
        return f"{int(delta // 60)}m ago"
    if delta < 172800:
        return f"{delta / 3600:.0f}h ago"
    return f"{delta / 86400:.0f}d ago"


# How far before `since` a file's time may sit and the file still count as
# written at `since` or after it. `since` is read off `time.time()`; a file's
# time is stamped by the kernel, and on Linux from a coarse clock that can
# trail `time.time()` by a tick, a few milliseconds: a file written right
# after `since` can carry a time just before it (#1115). A file system that
# keeps whole seconds cuts its times down by up to one more. A second takes
# in both, and nothing old: every `since` is read when a round starts, and
# what an older round wrote was written seconds before that at the least,
# before its build, its install and its tests, into a folder its task
# empties before it writes again.
WRITTEN_SLACK_S = 1.0


def written_since(stamp: float, since: float) -> bool:
    """Whether a file (or a record) stamped at `stamp` was written at
    `since` or after, give or take `WRITTEN_SLACK_S`. Every "written since"
    comparison in echolot asks it here, so they agree on the tolerance and
    on why it is there."""
    return stamp + WRITTEN_SLACK_S >= since


def iso_epoch(ts: object) -> float | None:
    """An ISO-8601 stamp as epoch seconds. None when there is nothing to read.

    Every timestamp echolot writes is its own — `datetime.now(timezone.utc)`
    through `isoformat` — but they are read back out of files a person may
    have edited, so a stamp that does not parse is an absent one rather than
    a crash. So is one that is not text: a number in a report's
    `generated_at` ended `echolot` in an AttributeError (#470), and the
    stamps of `hunt.json` and the run log are read through here too.
    """
    if not isinstance(ts, str) or not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def local(ts: object, seconds: bool = True) -> str:
    """A stamp echolot wrote, in UTC, as the local time with its zone:
    `2026-11-22 13:26:39 CET`, or `2026-11-22 13:26 CET` without the
    seconds. Printed with its zone cut off, the UTC read as local time and
    was off by the offset (#227, #585). A stamp that does not parse is
    printed as it is; one that is not text, as nothing.
    """
    if not isinstance(ts, str) or not ts:
        return ""
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return ts
    shown = "%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M"
    if dt.tzinfo is None:
        return dt.strftime(shown)
    dt = dt.astimezone()
    return f"{dt.strftime(shown)} {dt.tzname() or dt.strftime('%z')}"
