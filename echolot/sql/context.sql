-- Phase 1: the process, its slices, and the scenario window boundaries.
--
-- Only what is needed to COMPUTE the window lives here. The CLI then reads
-- ts_start/ts_end with a single query and runs window.sql, where they are
-- already plain numbers. The split is not cosmetic: while _window was a view,
-- every reference to _slice_win recomputed it — on a trace with 475k slices
-- that turned a run into tens of minutes.
--
-- Deliberately restricted to the ancient, stable Perfetto tables (process,
-- thread, slice, thread_track, process_track, thread_state, trace_bounds), no
-- stdlib modules.
--
-- {{upid}} is substituted by the CLI: the process is picked in Python before
-- rendering, so we neither pay for a join over every slice in each view nor
-- stay silent when the GLOB matched several processes.

DROP VIEW IF EXISTS _proc;
CREATE VIEW _proc AS
SELECT upid, pid, name
FROM process
WHERE upid = {{upid}};

-- Every slice of our process, tied to its thread.
--
-- A table, built once, and not a view: a view is not kept anywhere, and the
-- join under it ran again for every query that named it — _window, the
-- anchors, _slice_win, and each detector through _slice_win (#486). See the
-- head of window.sql. A PERFETTO TABLE is trace_processor's own columnar
-- table, and scans faster than a plain CREATE TABLE.
--
-- A slice whose end the trace lost (`_lost_end`, made by analyze.py's
-- `_lost_ends` before this runs) ends where the thread's record shows it
-- ended, and everything the thread recorded after that is one level less
-- deep than trace_processor nested it: a frame's lost end put every later
-- frame of the recording inside it, and `depth = 0`, which `anr_risk` and
-- `uninstrumented_cpu` read as "no message open", was never true again.
-- One its thread died inside ends where the thread died, and has nothing
-- after it to move: a frame the process was killed inside ran to the end of
-- the trace, and so did the window (#1071).
-- Only a slice after the first such end is looked up, so a trace with none
-- costs nothing here.
DROP TABLE IF EXISTS _slice;
CREATE PERFETTO TABLE _slice AS
SELECT
    s.id            AS slice_id,
    s.ts            AS ts,
    COALESCE(le.end_ts - s.ts, s.dur) AS dur,
    s.name          AS name,
    CASE WHEN s.ts >= (SELECT MIN(end_ts) FROM _lost_end)
         THEN s.depth - (SELECT COUNT(*) FROM _lost_end l
                         WHERE l.track_id = s.track_id AND l.end_ts <= s.ts
                           AND l.depth < s.depth)
         ELSE s.depth END AS depth,
    t.utid          AS utid,
    t.tid           AS tid,
    t.name          AS thread_name,
    CASE WHEN t.tid = p.pid THEN 1 ELSE 0 END AS is_main_thread
FROM slice s
JOIN thread_track tt ON s.track_id = tt.id
JOIN thread t        ON tt.utid = t.utid
JOIN _proc p         ON t.upid = p.upid
LEFT JOIN _lost_end le ON le.slice_id = s.id;

-- The application's own async sections. `Trace.beginAsyncSection` — what
-- androidx.tracing writes for work that starts on one thread and ends on
-- another, and what a hand-rolled wrapper over it writes for everything —
-- lands on a track owned by the process, not by a thread, and the join
-- above never sees it. On a real project every named marker was that
-- kind: the end anchor matched nothing, the window
-- quietly became the whole trace, and ten detectors fired on a scenario
-- that had not been cut out.
--
-- Kept apart from _slice rather than folded into it. A detector that reads
-- thread slices asks "what was this thread doing", and an async section has
-- no thread to answer for: it would be counted under no thread, at a depth
-- of its own, and every self-time and coverage sum would be wrong by its
-- length. What it is good for is the two things that only need a name and a
-- time — the scenario anchors, and the inventory `names` and `probe` print.
--
-- `atrace_async_slice` is how trace_processor labels the tracks the S/F
-- atrace events go to. The other process-owned tracks are not the app's
-- sections: the frame timeline lives there, named by vsync number, and so
-- do the low-memory-killer events.
DROP VIEW IF EXISTS _aslice;
CREATE VIEW _aslice AS
SELECT
    s.id            AS slice_id,
    s.ts            AS ts,
    s.dur           AS dur,
    s.name          AS name,
    s.depth         AS depth
FROM slice s
JOIN process_track pt ON s.track_id = pt.id
JOIN _proc p          ON pt.upid = p.upid
WHERE pt.type = 'atrace_async_slice';

-- What an anchor may match: a thread's section or an async one. The
-- macrobenchmark's own end marker is usually the second kind — a
-- `beginAsyncSection` from wherever the screen was first drawn, which is
-- rarely the thread that started the scenario.
DROP VIEW IF EXISTS _anchor;
CREATE VIEW _anchor AS
SELECT ts, dur, name FROM _slice
UNION ALL
SELECT ts, dur, name FROM _aslice;

-- The window start is kept separate: the end-anchor lookup refers back to it.
DROP VIEW IF EXISTS _win_start;
CREATE VIEW _win_start AS
SELECT COALESCE(
    (SELECT MIN(ts) FROM _anchor
      WHERE (name = '{{scenario_start}}' OR name GLOB '{{scenario_start}}')),
    (SELECT MIN(ts) FROM _slice)
) AS ts;

-- Scenario boundaries. Start is the first occurrence of the start anchor.
-- End is where the FIRST anchor starting after that ends — first by ts, not
-- smallest by ts+dur: a short but later slice must not cut the window early.
-- With no anchors configured or none matching, the window runs from the
-- process's first slice to where its last one ends.
--
-- A slice still open when the recording stopped (dur = -1) ends with the
-- trace, here as in window.sql; one whose end the trace lost, or whose
-- thread died inside it, has its end from `_lost_end` in `_slice` already,
-- so a process killed in the middle of a frame closes the window where it
-- died rather than where the recording stopped. Read as zero long, an end anchor that never
-- closed cut the window off where the scenario got stuck, with the stall
-- itself outside it; and with no end anchor, a main thread that went into a
-- lock wait as the rest of the process fell quiet got a window that closed
-- as the wait began.
DROP VIEW IF EXISTS _window;
CREATE VIEW _window AS
SELECT
    (SELECT ts FROM _win_start) AS ts_start,
    COALESCE(
        (SELECT CASE WHEN a.dur < 0 THEN (SELECT end_ts FROM trace_bounds)
                     ELSE a.ts + a.dur END
           FROM _anchor a
          WHERE (a.name = '{{scenario_end}}' OR a.name GLOB '{{scenario_end}}')
            AND a.ts >= (SELECT ts FROM _win_start)
          ORDER BY a.ts
          LIMIT 1),
        (SELECT MAX(CASE WHEN dur < 0 THEN (SELECT end_ts FROM trace_bounds)
                         ELSE ts + dur END)
           FROM _slice)
    ) AS ts_end;
