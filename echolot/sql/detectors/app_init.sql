-- @id: app_init
-- @title: What ran after the Application was created, before the first Activity
-- @why: every ContentProvider's onCreate and then Application.onCreate run
--       here, and the platform traces neither. What has a name is what
--       libraries write themselves; the rest is one row that says how much
--       nobody named.
-- @needs: atrace:am, process_start
-- @param: min_stretch_ms = 80 ms — how long the stretch from the end of
--       makeApplication to the end of bindApplication has to be for any of
--       its rows to be reported. One bar for the whole result, not per row
-- @fires: stretch_ms >= {{min_stretch_ms}}
-- @identity: location
-- @calls: count
-- @column: location — a section in the stretch by its name, an androidx.startup
--       Initializer opened out of `Startup`; `class initialization (ART)` for
--       ART's section per class; `(no section)` for the time no section holds
-- @column: count — occurrences of that section in the stretch
-- @column: self_ms — its time less the sections inside it; on the
--       `(no section)` row, the stretch less every section in it
-- @column: total_ms — its time with the sections inside it
-- @column: max_ms — its longest occurrence
-- @column: detail — what the row is: an Initializer, one run inside another,
--       ART's classes, a section under bindApplication; on `(no section)`,
--       what runs there and writes nothing
-- @column: stretch_ms — the longest stretch from `makeApplication` to the
--       end of `bindApplication` in the window, the same on every row:
--       what `min_stretch_ms` is held against
-- @plain_title: What runs before the first screen is created
-- @plain_why: Libraries and the app's own setup code run before anything can
--       be shown, so the time they take is added to the time until the first
--       screen.
-- @plain_clean: Nothing took long before the first screen was created.
--
-- ## The stretch
--
-- `bindApplication` is the platform's section around the app's own start in
-- its process. Inside it, `ActivityThread.handleBindApplication` calls
-- `makeApplication` — the Application's constructor and `attachBaseContext`,
-- traced — then `installContentProviders(...)` and `callApplicationOnCreate`,
-- neither of them traced, on AOSP main as on the Android 13 devices this was
-- checked on. So there is no `ContentProvider.onCreate` slice to find, and
-- the stretch from the end of `makeApplication` to the end of
-- `bindApplication` is where the providers and `Application.onCreate` went.
-- Without a `makeApplication` in the trace the stretch is all of
-- `bindApplication`, and the last row says so.
--
-- What has a name in it, on real cold starts:
--
--   androidx.startup   `Startup`, with one child per Initializer
--   Firebase           `Firebase`, `fire-sessions`, `fire-perf-early`, …
--   ART                a section per class it initializes, `Lcom/…/Foo;`,
--                      or `Ll71;` once a release build is obfuscated
--   the platform       binder transactions, lock contention, resources
--
-- A row per name, with `Startup` opened into its Initializers at every
-- depth, because the Initializer is what somebody can move or defer and
-- `Startup` is only the library's own wrapper. One that runs inside another
-- is a row of its own, and the other's self time leaves it out. ART's classes fold into one row, told by their
-- shape — `L`, no space, `;` — since an obfuscated name has no package to
-- go by. One cold start wrote 4,758 of them into this stretch, 331 ms
-- together, and a row each would bury everything else. A name another
-- detector speaks for — `binder transaction`, contention, GC: what
-- `_claimed_name` holds — stays with that detector, as it does for
-- `repeated_work`. Both rules apply under `Startup` too: ART initializes an
-- Initializer's class right there, beside the Initializer's own section.
--
-- ## The row nobody named
--
-- The stretch minus every section in it is the providers and the
-- `Application.onCreate` of code that writes nothing. It can be most of the
-- stretch: on the cold start above it took 2.8 s of a 3.7 s
-- `bindApplication`, and 2.1 s of that sat in no section at all. On another
-- app, whose libraries trace themselves, it was 11 ms.
-- `main_thread_block` sees it too, as part of `bindApplication`'s self time
-- mixed with everything before `makeApplication`; here it is on its own and
-- says where it went.
--
-- ## The threshold
--
-- On a healthy cold start the stretch took 49 to 53 ms, so the default sits
-- above that: a silent detector means the providers and `Application.onCreate`
-- together were short.
--
-- It gates the whole result, so it is a column of every row, `stretch_ms`,
-- and the predicate holds it (#832): every section is measured whatever the
-- stretch. A repeat whose stretch came out at 75 ms once returned no row and
-- read as one where nothing ran: a set said "2/5", its medians were the two
-- longest repeats', and `compare` padded the rest with zeros (#707).

-- The steps that find the stretch and what has a name in it are written
-- down once, as three tables of this detector's own, and both the rows below
-- and the time they stand for (`@intervals`) are read from them (#490).
--
-- The stretch of each `bindApplication`: from the end of its
-- `makeApplication`, or from its start where there is none, to its end.
CREATE OR REPLACE PERFETTO TABLE _det_app_init_stretch AS
WITH bind AS (
    SELECT s.slice_id, s.ts, s.ts + s.dur AS te
    FROM _slice_win s
    WHERE s.is_main_thread = 1
      AND s.name = 'bindApplication'
      AND s.dur > 0
),
kid AS (
    SELECT b.slice_id AS bind_id, s.name, s.ts, s.dur
    FROM _slice_win s
    JOIN slice raw ON raw.id = s.slice_id
    JOIN bind b    ON raw.parent_id = b.slice_id
)
SELECT b.slice_id AS bind_id,
       COALESCE((SELECT MAX(k.ts + k.dur) FROM kid k
                 WHERE k.bind_id = b.slice_id
                   AND k.name = 'makeApplication'), b.ts) AS ts,
       b.te,
       EXISTS (SELECT 1 FROM kid k
               WHERE k.bind_id = b.slice_id
                 AND k.name = 'makeApplication') AS made
FROM bind b;

-- `bindApplication`'s own sections inside the stretch.
CREATE OR REPLACE PERFETTO TABLE _det_app_init_inside AS
SELECT t.bind_id, s.slice_id, s.name, s.ts, s.dur
FROM _slice_win s
JOIN slice raw                 ON raw.id = s.slice_id
JOIN _det_app_init_stretch t   ON raw.parent_id = t.bind_id
WHERE s.ts >= t.ts;

-- What has a name there, one line per section, under the row it belongs to.
--
-- What `Startup` holds, at every depth. An Initializer that another depends
-- on runs inside the other's section: androidx.startup opens the dependent's
-- section, initializes what it depends on, then creates it. Taken from
-- `Startup`'s children alone, such an Initializer had no row wherever it was
-- nested, and its time was its parent's (#512). Below the first level a
-- section of ART's or of another detector stays where it is, in its
-- parent's own time; neither is descended into.
--
-- Only a name shaped like an Initializer's is one. androidx.startup writes
-- the class's simple name, so a name with a space, `#`, `(` or `:` is the
-- platform's, written while the Initializer ran: a vsync request
-- (`Choreographer#scheduleVsyncLocked`), a lock wait (`Lock contention on
-- ClassLinker classes lock (owner tid: …)`), a binder call or an inflate.
-- Taken as Initializers, they were rows that said "an androidx.startup
-- Initializer" or "run inside ProfileInstallerInitializer" (#708). They stay
-- in the time of the Initializer they ran in, as ART's sections do; under
-- `Startup` itself, in the stretch's.
CREATE OR REPLACE PERFETTO TABLE _det_app_init AS
WITH RECURSIVE startup (slice_id, up, name, ts, dur, parent) AS (
    SELECT s.slice_id, NULL, s.name, s.ts, s.dur, NULL
    FROM _slice_win s
    JOIN slice raw                ON raw.id = s.slice_id
    JOIN _det_app_init_inside i   ON raw.parent_id = i.slice_id
    WHERE i.name = 'Startup'
      AND (s.name NOT GLOB '*[ #(:]*'
           OR (s.name GLOB 'L*;' AND s.name NOT GLOB '* *')
           OR s.name GLOB 'VerifyClass *')

    UNION ALL

    SELECT s.slice_id, t.slice_id, s.name, s.ts, s.dur, t.name
    FROM startup t
    JOIN slice raw    ON raw.parent_id = t.slice_id
    JOIN _slice_win s ON s.slice_id = raw.id
    WHERE NOT ((t.name GLOB 'L*;' AND t.name NOT GLOB '* *')
               OR t.name GLOB 'VerifyClass *')
      AND t.name NOT IN (SELECT name FROM _claimed_name)
      AND NOT ((s.name GLOB 'L*;' AND s.name NOT GLOB '* *')
               OR s.name GLOB 'VerifyClass *')
      AND s.name NOT IN (SELECT name FROM _claimed_name)
      AND s.name NOT GLOB '*[ #(:]*'
),
-- Self time is a section less the sections below it that are rows here: an
-- Initializer's own work, apart from the ones it waited for.
candidate AS (
    SELECT i.name, i.ts, i.dur, i.dur AS self, 0 AS initializer, NULL AS parent
    FROM _det_app_init_inside i
    WHERE i.name != 'Startup'

    UNION ALL

    SELECT t.name, t.ts, t.dur,
           t.dur - COALESCE((SELECT SUM(c.dur) FROM startup c
                             WHERE c.up = t.slice_id), 0),
           1, t.parent
    FROM startup t
)
SELECT CASE WHEN (c.name GLOB 'L*;' AND c.name NOT GLOB '* *')
              OR c.name GLOB 'VerifyClass *'
            THEN 'class initialization (ART)'
            -- Under the fold every detector groups by (#831).
            ELSE COALESCE(f.family, c.name)
       END AS location,
       c.ts,
       c.dur,
       c.self,
       CASE WHEN (c.name GLOB 'L*;' AND c.name NOT GLOB '* *')
              OR c.name GLOB 'VerifyClass *'
            THEN 'ART writes a section for every class it initializes'
            WHEN c.initializer AND c.parent IS NOT NULL
            THEN 'under androidx.startup, run inside ' || c.parent
            WHEN c.initializer
            THEN 'an androidx.startup Initializer'
            ELSE 'a section under bindApplication, after makeApplication'
       END AS detail
FROM candidate c
LEFT JOIN _name_family f ON f.name = c.name
WHERE c.name NOT IN (SELECT name FROM _claimed_name);

WITH named AS (
    SELECT location, dur, self, detail
    FROM _det_app_init

    UNION ALL

    SELECT '(no section)',
           (t.te - t.ts) - COALESCE((SELECT SUM(i.dur) FROM _det_app_init_inside i
                                     WHERE i.bind_id = t.bind_id), 0),
           (t.te - t.ts) - COALESCE((SELECT SUM(i.dur) FROM _det_app_init_inside i
                                     WHERE i.bind_id = t.bind_id), 0),
           CASE WHEN t.made
                THEN 'no section holds it: ContentProviders and '
                     || 'Application.onCreate run here and write nothing. '
                     || 'echolot mark can name the app''s own'
                ELSE 'no section holds it, and the trace has no '
                     || 'makeApplication: the stretch is all of '
                     || 'bindApplication, the platform''s part included'
           END
    FROM _det_app_init_stretch t
)
SELECT
    location,
    COUNT(*)                          AS count,
    ROUND(SUM(self) / 1e6, 2)         AS self_ms,
    ROUND(SUM(dur) / 1e6, 2)          AS total_ms,
    ROUND(MAX(dur) / 1e6, 2)          AS max_ms,
    MAX(detail)                       AS detail,
    -- The longest stretch of the trace, the same on every row: whether the
    -- stretch is long enough to look into is a question about all of it.
    ROUND((SELECT MAX(te - ts) FROM _det_app_init_stretch) / 1e6, 2)
                                      AS stretch_ms
FROM named
WHERE dur > 0
GROUP BY location
ORDER BY self_ms DESC;

-- @intervals
--
-- The rows' own time: the Initializers, the sections and ART's classes
-- whole, as the first query wrote them down, and for the row nobody named,
-- the gaps between the sections in the stretch.

WITH inside AS (
    SELECT i.bind_id, i.ts, i.dur,
           LAG(i.ts + i.dur) OVER (PARTITION BY i.bind_id ORDER BY i.ts) AS prev_end
    FROM _det_app_init_inside i
),
gaps AS (
    SELECT COALESCE(i.prev_end, t.ts) AS ts,
           i.ts - COALESCE(i.prev_end, t.ts) AS dur
    FROM inside i
    JOIN _det_app_init_stretch t ON t.bind_id = i.bind_id

    UNION ALL

    SELECT COALESCE(MAX(i.ts + i.dur), t.ts),
           t.te - COALESCE(MAX(i.ts + i.dur), t.ts)
    FROM _det_app_init_stretch t
    LEFT JOIN inside i ON i.bind_id = t.bind_id
    GROUP BY t.bind_id
)
SELECT ts, dur
FROM _det_app_init
WHERE location IN (SELECT location FROM _rows)

UNION ALL

SELECT ts, dur
FROM gaps
WHERE '(no section)' IN (SELECT location FROM _rows);
