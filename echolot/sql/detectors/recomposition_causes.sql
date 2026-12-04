-- @id: recomposition_causes
-- @title: What made the app recompose
-- @why: `composables` says which of the app's composables held composition
--       time, not why they ran again. Compose 1.13's recomposition tracing
--       records the cause of every recomposition, a state written or a
--       scope invalidated, with the stack that did it, and links it to the
--       recompose groups it set off
-- @needs: recomposition_tracing
-- @param: min_groups = 3 groups — the recompose groups one cause has to set
--       off in the window to be a row
-- @fires: groups >= {{min_groups}}
-- @identity: location
-- @calls: count
-- @column: location — the cause: `State write of <holder>` (`MutableState`,
--       `MutableIntState`, `DerivedState` …) or `Direct invalidation`, then
--       the first frame of its stack in the app's own code, `Class.method
--       (File.kt:line)`. With none of the app's on the stack, `via` the first
--       frame past the Compose runtime, and for a state write the type of
--       the value written, `MutableState<Type>`, where the value names one
-- @column: count — the cause's events in the window: state writes or
--       invalidations
-- @column: groups — the recompose groups its events set off, each once
-- @column: total_ms — bends the contract: those groups end to end, a group
--       nested in another of the same row counted in that one. A group two
--       causes set off is in both rows, so the rows do not add up
-- @column: max_ms — the longest of those groups
-- @column: detail — what recomposed: the first of the app's composables
--       inside the groups, the two most frequent with how many each, and the
--       types of the values written. Never a value
-- @plain_title: What made parts of the screen rebuild
-- @plain_why: A screen rebuilds a part of itself when something it shows
--       changes. This names what changed and where in the app's code it was
--       changed, so that a part rebuilt far more often than it needs to can
--       be followed back to its cause.
-- @plain_clean: Nothing in the app made a part of the screen rebuild often.
--
-- Compose 1.13's `runtime-tracing`, with recomposition tracing switched on
-- (`runner.recomposition_tracing`, #1386), writes three kinds of event on the
-- app's own track, in the category `androidx.compose`:
--   `Recompose group`        a span around each invalidated scope as it runs
--                            again;
--   `State write of …`       an instant: a snapshot state written, named by
--                            the state's `toString()`;
--   `Direct invalidation`    an instant: a scope invalidated with no state
--                            behind it, a lambda that changed among them.
-- Each instant carries the stack it was written from, and a flow from it to
-- every recompose group it set off: the runtime's own record of the cause,
-- not a guess by time. The identity hash in `correlation_id` is not used: it
-- changes from run to run.
--
-- The stack is Tracing 2.0's inline callstack, which trace_processor keeps
-- in `__intrinsic_track_event_callstacks` and the `stack_profile_*` tables.
-- Compose hands it `Exception().stackTrace`, innermost frame first, and it is
-- stored root first: depth 0 is the innermost frame, the runtime's
-- `notifyWrite`, and the event's own callsite the outermost. The first
-- frame from depth 0 outside the libraries is the app's code that wrote the
-- state. On the #1235 spike's recording a direct invalidation named the app
-- composable whose lambda changed, the case `composables` cannot tell from
-- any other recomposition.
--
-- Most state writes come through a library: 355 of 384 on that recording
-- arrived through `collectAsStateWithLifecycle`, whose stack is the
-- collector's and not the producer's. Those rows are named `via` the first
-- frame past the runtime, and carry the value's type in the holder, so that
-- two screens' state flows do not fold into one row. The type is code, the
-- same in every run; the value is not used.
--
-- A state's name carries the app's data: a task's title was in the spike's.
-- Nothing here may print it. The holder is kept only when it reads as a
-- class name followed by `(`. The value's type is kept only where the value
-- is unmistakably an object's own `toString()`: a data class's `Type(field=`,
-- `Type{field=`, or the default `Type@<hex>`, the type an identifier
-- throughout. A string that happens to start with a capital is none of
-- these, and leaves no type.
--
-- `min_groups` has no `@calibrate`: a known-healthy round is a timing round,
-- and no timing round carries recomposition tracing to read it from.
--
-- The rows own none of the main thread's time: it is the composables' and
-- the main thread's already, and `composables` names it. This detector names
-- causes, the way `frame_jank` names frames, and its `@intervals` is empty
-- on purpose.

WITH RECURSIVE
causes AS MATERIALIZED (
    SELECT w.slice_id,
           w.name = 'Direct invalidation'                          AS invalidation,
           -- after `State write of `
           SUBSTR(w.name, 16)                                      AS rest,
           k.callsite_id
    FROM _slice_win w
    JOIN slice s ON s.id = w.slice_id
    LEFT JOIN __intrinsic_track_event_callstacks k ON k.slice_id = w.slice_id
    WHERE s.category = 'androidx.compose'
      AND (w.name GLOB 'State write of *' OR w.name = 'Direct invalidation')
),
-- The holder, the text before the first `(`, and the value after `(value=`.
split AS MATERIALIZED (
    SELECT slice_id, invalidation, callsite_id,
           SUBSTR(rest, 1, INSTR(rest || '(', '(') - 1)            AS holder,
           CASE WHEN INSTR(rest, '(value=') > 0
                THEN SUBSTR(rest, INSTR(rest, '(value=') + 7) END  AS v
    FROM causes
),
-- The value's leading identifier and what follows it.
typed AS MATERIALIZED (
    SELECT *,
           SUBSTR(v, 1, MIN(INSTR(v || '(', '('), INSTR(v || '{', '{'),
                            INSTR(v || '@', '@')) - 1)             AS t
    FROM split
),
named AS MATERIALIZED (
    SELECT slice_id, invalidation, callsite_id,
           CASE WHEN holder GLOB '[A-Z]*' AND NOT holder GLOB '*[^A-Za-z0-9_]*'
                THEN holder ELSE 'State' END                       AS holder,
           CASE WHEN t GLOB '[A-Z]*' AND NOT t GLOB '*[^A-Za-z0-9_]*'
                 AND (
                     -- `Type@1a2b3c`, the default toString()
                     (SUBSTR(v, LENGTH(t) + 1, 1) = '@'
                      AND SUBSTR(v, LENGTH(t) + 2, 1) GLOB '[0-9a-f]')
                     -- `Type(field=` or `Type{field=`, a data class's
                     OR (SUBSTR(v, LENGTH(t) + 1, 1) IN ('(', '{')
                         AND INSTR(SUBSTR(v, LENGTH(t) + 2), '=') > 1
                         AND SUBSTR(v, LENGTH(t) + 2,
                                    INSTR(SUBSTR(v, LENGTH(t) + 2), '=') - 1)
                             GLOB '[a-z]*'
                         AND NOT SUBSTR(v, LENGTH(t) + 2,
                                        INSTR(SUBSTR(v, LENGTH(t) + 2), '=') - 1)
                             GLOB '*[^A-Za-z0-9_]*'))
                THEN t END                                         AS value_type
    FROM typed
),
-- Each cause's stack, walked from its own callsite down to depth 0.
walk(slice_id, callsite_id, depth, frame_id) AS (
    SELECT n.slice_id, cs.parent_id, cs.depth, cs.frame_id
    FROM named n JOIN stack_profile_callsite cs ON cs.id = n.callsite_id
    UNION ALL
    SELECT w.slice_id, cs.parent_id, cs.depth, cs.frame_id
    FROM walk w JOIN stack_profile_callsite cs ON cs.id = w.callsite_id
),
frames AS MATERIALIZED (
    SELECT w.slice_id, w.depth,
           f.name || COALESCE(' (' || sym.source_file || ':' || sym.line_number || ')', '')
                                                                   AS frame,
           NOT (f.name GLOB 'androidx.*' OR f.name GLOB 'android.*'
                OR f.name GLOB 'kotlin.*' OR f.name GLOB 'kotlinx.*'
                OR f.name GLOB 'java.*' OR f.name GLOB 'javax.*'
                OR f.name GLOB 'com.android.*' OR f.name GLOB 'dalvik.*'
                OR f.name GLOB 'com.google.android.*')             AS own,
           NOT f.name GLOB 'androidx.compose.runtime.*'            AS past_runtime
    FROM walk w
    JOIN stack_profile_frame f ON f.id = w.frame_id
    LEFT JOIN stack_profile_symbol sym ON sym.symbol_set_id = f.symbol_set_id
),
placed AS MATERIALIZED (
    SELECT n.slice_id, n.invalidation, n.holder, n.value_type,
           (SELECT frame FROM frames f WHERE f.slice_id = n.slice_id AND f.own
            ORDER BY f.depth LIMIT 1)                              AS own_frame,
           (SELECT frame FROM frames f WHERE f.slice_id = n.slice_id AND f.past_runtime
            ORDER BY f.depth LIMIT 1)                              AS via_frame
    FROM named n
),
-- One row per cause and group it reached: what the rows are counted from.
linked AS MATERIALIZED (
    SELECT p.slice_id, p.value_type,
           CASE WHEN p.invalidation THEN 'Direct invalidation'
                WHEN p.own_frame IS NULL AND p.value_type IS NOT NULL
                     THEN 'State write of ' || p.holder || '<' || p.value_type || '>'
                ELSE 'State write of ' || p.holder END
           || ' · ' || COALESCE(p.own_frame, 'via ' || p.via_frame, 'no stack')
                                                                       AS name,
           g.id AS group_id, g.ts AS group_ts, g.dur AS group_dur, g.track_id AS group_track,
           -- What recomposed: the first of the app's composables inside it.
           (SELECT ch.name FROM slice ch
            WHERE ch.parent_id = g.id AND ch.name GLOB '* ([A-Za-z]*.kt:[0-9]*)'
            ORDER BY ch.ts LIMIT 1)                                    AS recomposed
    FROM placed p
    LEFT JOIN flow fl ON fl.slice_out = p.slice_id
    LEFT JOIN slice g ON g.id = fl.slice_in AND g.name = 'Recompose group'
),
reached AS MATERIALIZED (
    SELECT DISTINCT name, group_id, group_ts, group_dur, group_track, recomposed
    FROM linked
    WHERE group_id IS NOT NULL
),
-- A group inside another group of the same row is that one's time already.
outermost AS (
    SELECT r.name, r.group_dur
    FROM reached r
    WHERE NOT EXISTS (
        SELECT 1 FROM reached o
        WHERE o.name = r.name AND o.group_track = r.group_track
          AND o.group_id != r.group_id
          AND o.group_ts <= r.group_ts
          AND o.group_ts + o.group_dur >= r.group_ts + r.group_dur
          AND (o.group_ts < r.group_ts OR o.group_dur > r.group_dur
               OR o.group_id < r.group_id))
),
per AS (
    SELECT c.name,
           COUNT(DISTINCT c.slice_id)                              AS count,
           COUNT(DISTINCT c.group_id)                              AS groups,
           MAX(c.group_dur)                                        AS max_ns
    FROM linked c
    GROUP BY c.name
),
spent AS (
    SELECT name, SUM(group_dur) AS total_ns FROM outermost GROUP BY name
),
what AS (
    SELECT name, recomposed, COUNT(*) AS n,
           ROW_NUMBER() OVER (PARTITION BY name ORDER BY COUNT(*) DESC, recomposed) AS k
    FROM reached
    WHERE recomposed IS NOT NULL
    GROUP BY name, recomposed
),
types AS (
    SELECT name, GROUP_CONCAT(value_type, ', ') AS types
    FROM (SELECT DISTINCT name, value_type FROM linked
          WHERE value_type IS NOT NULL ORDER BY name, value_type)
    GROUP BY name
)
SELECT p.name                                                      AS location,
       p.count,
       p.groups,
       ROUND(COALESCE(s.total_ns, 0) / 1e6, 2)                     AS total_ms,
       ROUND(COALESCE(p.max_ns, 0) / 1e6, 2)                       AS max_ms,
       -- ' · ' joins what is there; the first three characters drop the lead.
       SUBSTR(COALESCE((SELECT GROUP_CONCAT(' · ' || recomposed || ' ×' || n, '')
                        FROM (SELECT * FROM what w WHERE w.name = p.name AND w.k <= 2
                              ORDER BY w.k)), '')
              || COALESCE(' · value ' || t.types, ''), 4)          AS detail
FROM per p
LEFT JOIN spent s USING (name)
LEFT JOIN types t USING (name)
ORDER BY p.groups DESC, total_ms DESC, location;

-- @intervals
--
-- None of the main thread's own. The groups' time is the composables', which
-- `composables` stands for, and the main thread's, which the window's budget
-- accounts for. A cause is a name for why that time was spent, not a second
-- claim on it.

SELECT NULL AS ts, NULL AS dur LIMIT 0;
