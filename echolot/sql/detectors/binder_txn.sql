-- @id: binder_txn
-- @title: Long binder transactions
-- @why: synchronous IPC into another process is a common hidden cost at startup
-- @needs: atrace:binder_driver
-- @module: android.binder
-- @param: min_txn_ms = 10 ms — a thread with one transaction this long is a
--       row
-- @param: max_total_ms = 50 ms — a thread whose transactions add up to this
--       much is a row too, with none of them long. A floor despite its name
-- @param: name_glob = binder transaction* — GLOB over slice names: the
--       transactions counted
-- @param: skip_glob = *async* — GLOB over slice names: those of the above
--       left out. An async transaction does not block the thread that sent it
-- @fires: max_ms >= {{min_txn_ms}} OR total_ms >= {{max_total_ms}}
-- @calibrate: min_txn_ms = top10(max_ms) * 1.5
-- @calibrate: max_total_ms = top10(total_ms) * 1.5
-- @identity: location, thread
-- @calls: count
-- @column: location — the thread that sent the transactions
-- @column: threads — how many threads of that name the row adds up: the
--       kernel cuts a name to fifteen characters, and a pool's workers
--       share one. Their time together is not the window's
-- @column: count — its synchronous transactions in the window
-- @column: total_ms — the time it waited on them, summed
-- @column: max_ms — the longest one
-- @column: thread — `main thread` or `background`
-- @column: detail — `main thread` or `background` again, then where the
--       calls went: the processes that answered them, up to three, each with
--       its share of the row's time and, where the recording names them, the
--       AIDL methods it was asked for, its two longest in parentheses with
--       their shares: `system_server 88% (IWindowSession.relayout 9%,
--       IActivityManager.attachApplication 8%, 50 more)`. One method alone
--       follows its process: `system_server IPackageManager.getPackageInfo
--       89%`. Then what the threads that answered
--       did over the calls, by share of the row's time: `answered: running
--       46%, waiting on its own lock 42%, in another call 8%`. The thread
--       alone when the trace does not say who answered
-- @column: phase — on the main thread's row, where its calls were made,
--       by share of the row's time: `before the app's code` (the platform's
--       own start), `Application`, `activity`, `frames`, `other`. Empty on a
--       background row
-- @plain_title: Calls to the system or to other apps
-- @plain_why: When the app asks the system or another app for something, the
--       thread that asked waits until the answer comes back.
-- @plain_clean: No call to the system or to another app took long.
--
-- Two conditions, not one. On a live cold start (772 ms window) the main
-- thread took 76 transactions totalling 65.9 ms, the longest 9.71 ms: not a
-- single one cleared the 10 ms bar, so the detector stayed silent while
-- synchronous IPC ate 8.5% of startup. Death by a thousand cuts is no less
-- real than one long call.
--
-- 50 ms is roughly three frames of accumulated blocking. The threshold is
-- absolute and therefore brittle: on a ten-second scenario it would fire every
-- time. The proper answer is `echolot calibrate`, which derives thresholds
-- from known-healthy runs.
--
-- Who answered is not in the slice's name: a row used to say which thread of
-- the app waited, and not on what — "something did binder", where the reader
-- needs "the main thread asks system_server". trace_processor ties the two
-- ends of a transaction together with a flow, the caller's `binder
-- transaction` to the server's `binder reply`, and the standard library's
-- `android.binder` reads the server's process off it, and the AIDL method
-- off the slice the server opens inside its reply
-- (`AIDL::java::IPackageManager::getPackageInfo::server`). The server writes
-- that slice only when the recording asked for the `aidl` atrace category,
-- which `collect` does not by default: on such a trace a row names the
-- processes, and no method.
--
-- With the category, the process comes first and its methods inside it.
-- Counted by process and method together, a Kiwix cold start's main thread
-- read "to servicemanager 18%, system_server IWindowSession.relayout 9%,
-- system_server IActivityManager.attachApplication 8%, 52 more": the 88%
-- system_server answered was spread over its methods, a few percent each,
-- and the process asked for one method came first. So the shares are the processes', as without
-- the category, and a process's two longest methods follow it in
-- parentheses, with their own shares of the row's time.
--
-- The module only adds to the evidence. Which transactions count, and the
-- numbers, come from the slices as they always did: a call nobody answered
-- within the trace — its reply fell past the end, or the slices were written
-- by something other than the binder driver's events — is counted the same
-- and names nobody.
--
-- The thread is a column of its own, `thread`, and names the row with
-- `location`; `detail` is evidence, which changes from one repeat to the
-- next. A report written before had the thread in `detail`, and `compare`
-- reads it from there (#514).
--
-- ## Where in the launch
--
-- Who answered does not say whose the call was. On eleven cold starts of
-- Wikipedia's app the main thread's row was 70 ms, 94% of it to
-- system_server, and an agent sent to place it spent a round of markers on
-- it and came back with "I could not place it in app code". About a third
-- of it was the platform's own handshake: `attachApplication`, which
-- `ActivityThread.main` calls inside `ActivityThreadMain` before a single
-- class of the app is loaded — 8.6 to 31.4 ms a start, the median 20.9.
-- Every app pays it, and nothing in the app moves it (#911).
--
-- So the main thread's row says where its calls were made, in `phase`, by
-- the outermost of the platform's sections around each one:
--
--   before the app's code  `ActivityThreadMain`; and `bindApplication` up to
--                          its `makeApplication`, the platform setting the
--                          process up. The platform's own
--   Application            `bindApplication` from `makeApplication` on: the
--                          Application's constructor, the ContentProviders,
--                          `Application.onCreate`. All of `bindApplication`
--                          where the trace has no `makeApplication`: the
--                          platform's part is said only where it is known
--   activity               `activityStart`, `activityResume` and the rest of
--                          an activity's lifecycle, and the
--                          `clientTransactionExecuted` a newer release opens
--                          around them
--   frames                 `Choreographer#doFrame`, where the first frame's
--                          traversal asks for its window (`relayoutWindow`)
--   other                  any other message the looper ran, or none
--
-- The outermost, because the section the looper's message opened says which
-- part of the launch it was, and nothing opened inside it moves the call to
-- another: not an Initializer, not an app's own section that happens to be
-- called `activitySomething`. A section of the app's around them all, as the
-- fixture's `AppStart` is, is none of them, and is looked through. On eight
-- cold starts of the same app the row said: before the app's code 13 to 29
-- ms of 53 to 68, Application 11 to 18, activity 11 to 18, frames 7 to 12,
-- other 2 to 3.
--
-- Only the first is outside the app's reach. The others hold the app's code
-- and the platform's together, and a share there says where to look, not
-- whose the time was. Shares rather than milliseconds, for the reason the
-- callees have them. A column of its own rather than more of `detail`: the
-- report cuts `detail` at 100 characters, and who answered fills most of
-- them. A window that starts later says less: one cut from `bindApplication`
-- has no `ActivityThreadMain` in it, and a scroll's calls are frames and
-- other.

-- ## What the answering thread did
--
-- Who answered a call does not say what it did with the time, and that
-- changes what the row means. "to system_server 89%" reads as an expensive
-- call; system_server asleep on a lock of its own for most of it says the
-- call landed while it was busy with something else, and the app's fix is
-- another one, or none. Measured on 47 recordings of one phone (#599), as
-- shares of the main thread's binder time: on list scrolls system_server
-- slept on its own lock for 15-65% of it, on tab switches 5-46%, on cold
-- starts 0-25%.
--
-- So each reply is split by the answering thread's states over it, and by
-- the innermost slice that thread had open, the way
-- `android.binder_breakdown` splits it and with its reasons, in its order:
--
--   reclaiming memory        `mm_vmscan_direct_reclaim`, the kernel
--                            reclaiming memory for it
--   waiting for a GC         `GC: Wait For …`
--   waiting on its own lock  asleep in a monitor's `monitor contention …`
--                            or `Lock contention …`, or in `Contending for
--                            pthread mutex`: a lock of its process, held by
--                            another of its threads
--   in another call          asleep in a `binder transaction` of its own: it
--                            asked a third process, and waited
--   on the disk              blocked with the kernel's `io_wait`
--   running, waiting for a CPU, in the kernel, asleep  the state itself
--
-- The module's three locks are one here: which kind it was is the other
-- process's business, and the app's reading of it is the same. Shares of the
-- row's time, as the callees' are, so they add up to less than all of it:
-- what is left is the calling side, the call on its way there and the caller
-- waking to the answer. The calling thread's own states over it are
-- `runnable_starvation`'s and the main thread's, and are not said again
-- here. A reply the trace has no state of the thread for is `unknown`, and a
-- row with nothing else says nothing of it.
--
-- Not the module itself. `android.binder_breakdown` splits every
-- transaction of every process in the trace when it is included, and its
-- own macro reads `android_binder_txns` whole, so it cannot be narrowed:
-- including it and reading its table took 0.86-1.72 s a trace there, and
-- 6.4-9.0 s on a 30 s scroll of Kiwix. Only the transactions this detector
-- counts are split here, the app's own: a median 3-11 ms more a trace on
-- cold starts, a search and that scroll of Kiwix and on cold starts of
-- Organic Maps, and on all 40 of those the shares are the module's to the
-- percent (#1023).

-- The transactions this detector counts, each with who answered it and, on
-- the main thread, where in the launch it was made, written down once: the
-- rows and the time they stand for (`@intervals`) are both read from here
-- (#490).
CREATE OR REPLACE PERFETTO TABLE _det_binder_txn AS
WITH txn AS (
    SELECT s.slice_id,
           s.ts,
           s.dur,
           s.tid,
           -- A thread's name under the fold every detector groups by: a
           -- pool's workers are one row, and `threads` counts them all
           -- (#831, #845).
           COALESCE(f.family, s.thread_name)                       AS thread_name,
           s.is_main_thread
    FROM _slice_win s
    LEFT JOIN _name_family f ON f.name = s.thread_name
    -- Trace Processor emits four kinds of binder slice: 'binder transaction',
    -- 'binder reply', 'binder transaction async', 'binder async rcv'. The
    -- mask 'binder transaction*' also covers the async one — where the
    -- sender does not block, so presenting it as the cost of synchronous IPC
    -- would be a lie.
    WHERE (s.name = '{{name_glob}}' OR s.name GLOB '{{name_glob}}')
      AND NOT (s.name = '{{skip_glob}}' OR s.name GLOB '{{skip_glob}}')
),
-- The outermost of the platform's sections a main-thread transaction was
-- made in, if any.
around AS (
    SELECT t.slice_id,
           (SELECT a.id
            FROM ancestor_slice(t.slice_id) a
            WHERE a.name IN ('ActivityThreadMain', 'bindApplication',
                             'clientTransactionExecuted')
               OR a.name GLOB 'activity[A-Z]*'
               OR a.name GLOB 'Choreographer#doFrame*'
            ORDER BY a.depth
            LIMIT 1)                                               AS section_id
    FROM txn t
    WHERE t.is_main_thread = 1
),
-- Where the app's own code starts inside a `bindApplication`.
made AS (
    SELECT parent_id                                               AS bind_id,
           MIN(ts)                                                 AS ts
    FROM slice
    WHERE name = 'makeApplication'
    GROUP BY parent_id
)
SELECT
    t.slice_id,
    t.ts,
    t.dur,
    t.tid,
    t.thread_name,
    t.is_main_thread,
    b.server,
    b.method,
    -- Where in the launch, as a number in launch order: the order `phase`
    -- says them in.
    CASE WHEN t.is_main_thread = 0 THEN NULL
         WHEN a.name = 'ActivityThreadMain' THEN 1
         WHEN a.name = 'bindApplication' AND t.ts < m.ts THEN 1
         WHEN a.name = 'bindApplication' THEN 2
         WHEN a.name GLOB 'Choreographer#doFrame*' THEN 4
         WHEN a.name IS NOT NULL THEN 3
         ELSE 5
    END                                                            AS step
FROM txn t
LEFT JOIN around r ON r.slice_id = t.slice_id
LEFT JOIN slice a  ON a.id = r.section_id
LEFT JOIN made m   ON m.bind_id = a.id
LEFT JOIN (
    -- One line per transaction, whatever the module holds: a duplicate
    -- here would be counted twice in the rows.
    SELECT binder_txn_id, server, method
    FROM (
        SELECT binder_txn_id,
               -- The process without its directory: `/system/bin/surfaceflinger`
               -- is surfaceflinger. A process with no name, by its pid.
               COALESCE(substr(server_process,
                               length(rtrim(server_process,
                                            replace(server_process, '/', ''))) + 1),
                        'pid ' || server_pid)                      AS server,
               interface || '.' || method_name                     AS method,
               ROW_NUMBER() OVER (PARTITION BY binder_txn_id
                                  ORDER BY server_process, server_pid,
                                           interface, method_name) AS k
        FROM android_binder_txns
    )
    WHERE k = 1
) b ON b.binder_txn_id = t.slice_id;

-- The answer to each of those transactions: the reply, on the thread that
-- answered it, with the row it is counted in. One per transaction, whatever
-- the module holds.
CREATE OR REPLACE PERFETTO TABLE _det_binder_txn_reply AS
SELECT txn, reply, utid, ts, dur, thread_name, is_main_thread
FROM (
    SELECT b.binder_txn_id                                         AS txn,
           b.binder_reply_id                                       AS reply,
           b.server_utid                                           AS utid,
           b.server_ts                                             AS ts,
           b.server_dur                                            AS dur,
           t.thread_name,
           t.is_main_thread,
           ROW_NUMBER() OVER (PARTITION BY b.binder_txn_id
                              ORDER BY b.binder_reply_id)          AS k
    FROM android_binder_txns b
    JOIN _det_binder_txn t ON t.slice_id = b.binder_txn_id
    WHERE b.binder_reply_id IS NOT NULL AND b.server_dur > 0
)
WHERE k = 1;

-- The slices the answering thread opened inside each reply, cut at its end.
CREATE OR REPLACE PERFETTO TABLE _det_binder_txn_inner AS
SELECT r.txn,
       d.ts,
       MIN(CASE WHEN d.dur < 0 THEN r.ts + r.dur ELSE d.ts + d.dur END,
           r.ts + r.dur)                                           AS end_ts,
       d.depth,
       d.name
FROM _det_binder_txn_reply r, descendant_slice(r.reply) d
WHERE d.dur != 0 AND d.ts < r.ts + r.dur;

-- Each reply cut where any of those begins or ends, and the innermost one
-- open over each piece: NULL where the reply itself is.
CREATE OR REPLACE PERFETTO TABLE _det_binder_txn_leaf AS
WITH cuts AS (
    SELECT txn, ts FROM _det_binder_txn_reply
    UNION SELECT txn, ts + dur FROM _det_binder_txn_reply
    UNION SELECT txn, ts FROM _det_binder_txn_inner
    UNION SELECT txn, end_ts FROM _det_binder_txn_inner
),
pieces AS (
    SELECT txn, ts, LEAD(ts) OVER (PARTITION BY txn ORDER BY ts) - ts AS dur
    FROM cuts
)
SELECT p.txn,
       p.ts,
       p.dur,
       (SELECT i.name FROM _det_binder_txn_inner i
        WHERE i.txn = p.txn AND i.ts <= p.ts AND i.end_ts > p.ts
        ORDER BY i.depth DESC LIMIT 1)                             AS name
FROM pieces p
WHERE p.dur > 0;

-- The answering thread's states over each reply. Only the ones that closed,
-- as the module reads them: on a cold start of Kiwix a binder thread of
-- system_server had an `R` from the trace's first moment that never closed,
-- under every state it really had, and SPAN_JOIN, fed the overlap, read
-- that `R` in their place. The replies are the outer loop, and CROSS JOIN
-- says so: given `dur > 0` to filter on, the planner began from every state
-- of the trace instead, 1.9 s on a cold start of Organic Maps against 9 ms.
CREATE OR REPLACE PERFETTO TABLE _det_binder_txn_state AS
SELECT r.txn,
       t.ts,
       t.dur,
       t.state,
       t.io_wait,
       r.thread_name,
       r.is_main_thread
FROM _det_binder_txn_reply r
CROSS JOIN thread_state t
WHERE t.utid = r.utid AND t.dur > 0
  AND t.ts < r.ts + r.dur AND t.ts + t.dur > r.ts;

-- The two together, partitioned by transaction.
-- non-overlap-proof: neither overlaps itself inside one. A thread answering
-- two of the app's calls at once, one nested in the other, has each reply
-- read on its own.
DROP TABLE IF EXISTS _det_binder_txn_answer;
CREATE VIRTUAL TABLE _det_binder_txn_answer
USING SPAN_JOIN(_det_binder_txn_state PARTITIONED txn,
                _det_binder_txn_leaf PARTITIONED txn);

-- What the threads that answered a row's calls did over them: each stretch
-- of their states, by the innermost slice the thread had open, under the
-- reason `android.binder_breakdown` gives it, in the order it tries them;
-- and, as reason 10, the time inside the replies the trace has no state of
-- the thread for.
CREATE OR REPLACE PERFETTO TABLE _det_binder_txn_why AS
WITH why AS (
    SELECT thread_name,
           is_main_thread,
           CASE
               WHEN name = 'mm_vmscan_direct_reclaim'              THEN 6
               WHEN name GLOB 'GC: Wait For*'                      THEN 5
               WHEN state = 'S'
                    AND (name GLOB 'monitor contention*'
                         OR name GLOB 'Lock contention*'
                         OR name = 'Contending for pthread mutex')   THEN 3
               WHEN state = 'S'
                    AND name IN ('binder transaction', 'binder reply') THEN 4
               WHEN state != 'S' AND io_wait = 1                   THEN 7
               WHEN state = 'Running'                              THEN 1
               WHEN state IN ('R', 'R+')                           THEN 2
               WHEN state = 'S'                                    THEN 9
               ELSE 8
           END                                                     AS reason,
           SUM(dur)                                                AS ns
    FROM _det_binder_txn_answer
    GROUP BY thread_name, is_main_thread, reason
)
SELECT thread_name, is_main_thread, reason, ns
FROM why
UNION ALL
SELECT r.thread_name,
       r.is_main_thread,
       10                                                          AS reason,
       r.ns - COALESCE(k.ns, 0)                                    AS ns
FROM (SELECT thread_name, is_main_thread, SUM(dur) AS ns
      FROM _det_binder_txn_reply
      GROUP BY thread_name, is_main_thread) r
LEFT JOIN (SELECT thread_name, is_main_thread, SUM(ns) AS ns
           FROM why
           GROUP BY thread_name, is_main_thread) k
       ON k.thread_name IS r.thread_name AND k.is_main_thread = r.is_main_thread;

WITH grouped AS (
    SELECT thread_name,
           is_main_thread,
           -- How many threads of that name the row adds up (#511). The main
           -- thread is one; a background row can be a whole pool.
           COUNT(DISTINCT tid)                                     AS threads,
           COUNT(*)                                                AS count,
           SUM(dur)                                                AS total_ns,
           MAX(dur)                                                AS max_ns
    FROM _det_binder_txn
    GROUP BY thread_name, is_main_thread
),
-- Who answered a row's calls, by the time the thread waited on each: the
-- processes, and inside each the methods the recording names.
servers AS (
    SELECT thread_name,
           is_main_thread,
           server,
           SUM(dur)                                                AS ns,
           TOTAL(CASE WHEN method IS NULL THEN dur END)            AS unnamed_ns,
           ROW_NUMBER() OVER (PARTITION BY thread_name, is_main_thread
                              ORDER BY SUM(dur) DESC, server)      AS k
    FROM _det_binder_txn
    WHERE server IS NOT NULL
    GROUP BY thread_name, is_main_thread, server
),
-- Shares rather than milliseconds: merged, `detail` comes from the worst
-- repeat and `total_ms` is the median, and milliseconds of one beside the
-- other read as a sum that does not add up. A method's share is of the
-- row's time too, as its process's is.
methods AS (
    SELECT m.thread_name,
           m.is_main_thread,
           m.server,
           m.j,
           m.n,
           m.method || ' ' || CASE
               WHEN ROUND(m.ns * 100.0 / g.total_ns) < 1 THEN '<1'
               ELSE CAST(ROUND(m.ns * 100.0 / g.total_ns) AS INT)
           END || '%'                                              AS said
    FROM (SELECT thread_name,
                 is_main_thread,
                 server,
                 method,
                 SUM(dur)                                          AS ns,
                 ROW_NUMBER() OVER (PARTITION BY thread_name, is_main_thread, server
                                    ORDER BY SUM(dur) DESC, method) AS j,
                 COUNT(*) OVER (PARTITION BY thread_name, is_main_thread, server) AS n
          FROM _det_binder_txn
          WHERE server IS NOT NULL AND method IS NOT NULL
          GROUP BY thread_name, is_main_thread, server, method) m
    JOIN grouped g ON g.thread_name IS m.thread_name
                  AND g.is_main_thread = m.is_main_thread
),
-- A process with its share, then its two longest methods and how many
-- more. A process asked for one method alone says the two as one.
shares AS (
    SELECT s.thread_name,
           s.is_main_thread,
           s.k,
           CASE WHEN s.unnamed_ns = 0 AND m1.n = 1 THEN s.server || ' ' || m1.said
                ELSE s.server || ' ' || CASE
                         WHEN ROUND(s.ns * 100.0 / g.total_ns) < 1 THEN '<1'
                         ELSE CAST(ROUND(s.ns * 100.0 / g.total_ns) AS INT)
                     END || '%'
                     || COALESCE(' (' || m1.said
                                 || COALESCE(', ' || m2.said, '')
                                 || CASE WHEN m1.n > 2 THEN ', ' || (m1.n - 2) || ' more'
                                         ELSE '' END
                                 || ')', '')
           END                                                     AS said
    FROM servers s
    JOIN grouped g ON g.thread_name IS s.thread_name
                  AND g.is_main_thread = s.is_main_thread
    LEFT JOIN methods m1 ON m1.thread_name IS s.thread_name
                        AND m1.is_main_thread = s.is_main_thread
                        AND m1.server = s.server AND m1.j = 1
    LEFT JOIN methods m2 ON m2.thread_name IS s.thread_name
                        AND m2.is_main_thread = s.is_main_thread
                        AND m2.server = s.server AND m2.j = 2
),
named AS (
    SELECT thread_name,
           is_main_thread,
           MAX(CASE WHEN k = 1 THEN said END)
           || COALESCE(', ' || MAX(CASE WHEN k = 2 THEN said END), '')
           || COALESCE(', ' || MAX(CASE WHEN k = 3 THEN said END), '')
           || CASE WHEN MAX(k) > 3 THEN ', ' || (MAX(k) - 3) || ' more' ELSE '' END
                                                                   AS callees
    FROM shares
    GROUP BY thread_name, is_main_thread
),
-- Where in the launch the main thread made its calls, by the same shares,
-- in launch order. A phase with no call in it is left out.
phases AS (
    SELECT p.thread_name,
           p.step,
           CASE p.step WHEN 1 THEN 'before the app''s code'
                        WHEN 2 THEN 'Application'
                        WHEN 3 THEN 'activity'
                        WHEN 4 THEN 'frames'
                        ELSE 'other'
           END || ' ' || CASE
               WHEN ROUND(SUM(p.dur) * 100.0 / g.total_ns) < 1 THEN '<1'
               ELSE CAST(ROUND(SUM(p.dur) * 100.0 / g.total_ns) AS INT)
           END || '%'                                              AS said
    FROM _det_binder_txn p
    JOIN grouped g ON g.thread_name IS p.thread_name
                  AND g.is_main_thread = 1
    WHERE p.is_main_thread = 1
    GROUP BY p.thread_name, p.step
),
placed AS (
    SELECT thread_name,
           SUBSTR(COALESCE(', ' || MAX(CASE WHEN step = 1 THEN said END), '')
                  || COALESCE(', ' || MAX(CASE WHEN step = 2 THEN said END), '')
                  || COALESCE(', ' || MAX(CASE WHEN step = 3 THEN said END), '')
                  || COALESCE(', ' || MAX(CASE WHEN step = 4 THEN said END), '')
                  || COALESCE(', ' || MAX(CASE WHEN step = 5 THEN said END), ''),
                  3)                                               AS phase
    FROM phases
    GROUP BY thread_name
),
-- Shares of the row's time, as the callees' are. What they leave is the
-- calling side: the call on its way, and the caller waking to the answer.
reasons AS (
    SELECT u.thread_name,
           u.is_main_thread,
           u.reason,
           CASE u.reason WHEN 1 THEN 'running'
                         WHEN 2 THEN 'waiting for a CPU'
                         WHEN 3 THEN 'waiting on its own lock'
                         WHEN 4 THEN 'in another call'
                         WHEN 5 THEN 'waiting for a GC'
                         WHEN 6 THEN 'reclaiming memory'
                         WHEN 7 THEN 'on the disk'
                         WHEN 8 THEN 'in the kernel'
                         WHEN 9 THEN 'asleep'
                         ELSE 'unknown'
           END || ' ' || CAST(ROUND(u.ns * 100.0 / g.total_ns) AS INT) || '%'
                                                                   AS said
    FROM _det_binder_txn_why u
    JOIN grouped g ON g.thread_name IS u.thread_name
                  AND g.is_main_thread = u.is_main_thread
    WHERE ROUND(u.ns * 100.0 / g.total_ns) >= 1
),
-- A row whose answering threads the trace has no state for says nothing of
-- them.
answered AS (
    SELECT thread_name,
           is_main_thread,
           'answered: ' || SUBSTR(
               COALESCE(', ' || MAX(CASE WHEN reason = 1 THEN said END), '')
               || COALESCE(', ' || MAX(CASE WHEN reason = 2 THEN said END), '')
               || COALESCE(', ' || MAX(CASE WHEN reason = 3 THEN said END), '')
               || COALESCE(', ' || MAX(CASE WHEN reason = 4 THEN said END), '')
               || COALESCE(', ' || MAX(CASE WHEN reason = 5 THEN said END), '')
               || COALESCE(', ' || MAX(CASE WHEN reason = 6 THEN said END), '')
               || COALESCE(', ' || MAX(CASE WHEN reason = 7 THEN said END), '')
               || COALESCE(', ' || MAX(CASE WHEN reason = 8 THEN said END), '')
               || COALESCE(', ' || MAX(CASE WHEN reason = 9 THEN said END), '')
               || COALESCE(', ' || MAX(CASE WHEN reason = 10 THEN said END), ''),
               3)                                                  AS said
    FROM reasons
    GROUP BY thread_name, is_main_thread
    HAVING MIN(reason) < 10
)
SELECT
    g.thread_name                                                  AS location,
    g.threads,
    g.count,
    ROUND(g.total_ns / 1e6, 2)                                     AS total_ms,
    ROUND(g.max_ns / 1e6, 2)                                       AS max_ms,
    CASE WHEN g.is_main_thread = 1 THEN 'main thread' ELSE 'background' END
                                                                   AS thread,
    CASE WHEN g.is_main_thread = 1 THEN 'main thread' ELSE 'background' END
    || COALESCE(' · to ' || n.callees, '')
    || COALESCE(' · ' || x.said, '')                               AS detail,
    w.phase
FROM grouped g
LEFT JOIN named n ON n.thread_name IS g.thread_name
                 AND n.is_main_thread = g.is_main_thread
LEFT JOIN placed w ON w.thread_name IS g.thread_name
                  AND g.is_main_thread = 1
LEFT JOIN answered x ON x.thread_name IS g.thread_name
                    AND x.is_main_thread = g.is_main_thread
ORDER BY total_ms DESC;

-- @intervals
--
-- The main thread's row stands for its transactions, end to end; the
-- background rows are other threads' time and stand for none of the window.

SELECT t.ts, t.dur
FROM _det_binder_txn t
WHERE t.is_main_thread = 1
  AND EXISTS (SELECT 1 FROM _rows r
              WHERE r.location = t.thread_name AND r.thread = 'main thread');

-- @longest
--
-- The longest transaction of each row's threads, main or not as the row
-- says: `max_ms` is the longest of them.

SELECT location, thread, ts, dur, tid
FROM (
    SELECT r.location, r.thread, t.ts, t.dur, t.tid,
           ROW_NUMBER() OVER (PARTITION BY r.location, r.thread
                              ORDER BY t.dur DESC, t.ts) AS k
    FROM _det_binder_txn t
    JOIN _rows r ON r.location IS t.thread_name
                AND r.thread = CASE WHEN t.is_main_thread = 1
                                    THEN 'main thread' ELSE 'background' END
    WHERE t.dur > 0
)
WHERE k = 1;
