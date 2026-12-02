-- Phase 3: what the platform was doing to the app while we measured it.
--
-- Runs after window.sql and, like it, receives ts_start/ts_end as plain
-- numbers. Nothing here is a detector: there is no finding, no threshold and
-- no judgement, only the measurements every other number in the report is
-- conditional on. A slice is 40 ms partly because of the code in it and
-- partly because of the clock it ran on, and until the clock is written down
-- the report cannot tell those apart — neither can `compare`, which is what
-- these views exist for.
--
-- Every view here is empty when the trace was recorded without the matching
-- data source. That is a state the reader has to be able to see, so the CLI
-- asks each one separately and the report says "not recorded" rather than
-- printing a zero.

-- --- the clock -------------------------------------------------------------
--
-- `power/cpu_frequency` emits one sample per change per CPU, so a sample
-- holds until the next one on that CPU. LEAD gives that next one; the last
-- sample of a CPU holds to the end of the window.
--
-- The window is applied AFTER the interval is built, never before: the sample
-- that decides the frequency at ts_start is almost always the one emitted
-- before the window opened, and filtering by ts first would throw it away and
-- leave the beginning of every scenario unmeasured.
DROP VIEW IF EXISTS _cpu_freq;
CREATE VIEW _cpu_freq AS
SELECT cpu, ts, dur, khz FROM (
    SELECT
        t.cpu                                                     AS cpu,
        MAX(c.ts, {{ts_start}})                                   AS ts,
        MIN(LEAD(c.ts, 1, {{ts_end}})
                OVER (PARTITION BY t.cpu ORDER BY c.ts),
            {{ts_end}}) - MAX(c.ts, {{ts_start}})                 AS dur,
        CAST(c.value AS INT)                                      AS khz
    FROM counter c
    JOIN cpu_counter_track t ON c.track_id = t.id
    WHERE t.name = 'cpufreq'
)
WHERE dur > 0;

-- Where OUR threads were on a CPU. The clock of a core nobody of ours was
-- running on says nothing about our numbers, so the average below is weighted
-- by the time we actually spent there.
--
-- SPAN_JOIN needs intervals that do not overlap inside a partition, and here
-- the partition is the CPU: one core runs one thread at a time, so two
-- Running intervals of the same process cannot overlap on it. That is a
-- property of the scheduler rather than of this query, which is why it is
-- worth writing down.
DROP VIEW IF EXISTS _on_cpu;
CREATE VIEW _on_cpu AS
SELECT cpu, ts, dur
FROM _tstate_win
WHERE state = 'Running' AND cpu IS NOT NULL AND dur > 0;

-- non-overlap-proof: on one CPU, `_on_cpu` holds one Running interval at a
-- time, and `_cpu_freq` one frequency, each lasting until the next sample.
DROP TABLE IF EXISTS _freq_on_cpu;
CREATE VIRTUAL TABLE _freq_on_cpu
USING SPAN_JOIN(_on_cpu PARTITIONED cpu, _cpu_freq PARTITIONED cpu);

-- --- temperature and throttling -------------------------------------------
--
-- Two different facts, and only the second one is evidence. A hot device is
-- not necessarily a slowed device; a cooling device above zero is the kernel
-- saying out loud that it took capacity away.
--
-- A temperature is a value that holds until the next sample too, and the
-- samples come about a second apart. Read only inside the window, a window
-- shorter than that held one by chance: of six hot starts and taps of
-- 394–776 ms, four said the device state was not recorded, though the trace
-- held 3–10 samples a second apart (#617). So the last sample at or before
-- the window opened counts for it, as the cooling level's does below, and
-- `ts` says how old it was.
DROP VIEW IF EXISTS _thermal_win;
CREATE VIEW _thermal_win AS
-- trace_processor names the track after the zone and appends what kind of
-- track it is. The zone is the part a human recognises.
--
-- The tracks are picked first and the last sample before the window is found
-- once per track, by a window function. Asked as a subquery per sample, the
-- question ran for every counter of the trace before the join kept the
-- temperature ones: 20 s of a 22 s analyze on a Macrobenchmark trace with
-- 180,000 counters and no temperature at all (#706).
SELECT zone, celsius, ts FROM (
    SELECT REPLACE(t.name, ' Temperature', '') AS zone,
           c.value / 1000.0 AS celsius, c.ts AS ts,
           MAX(CASE WHEN c.ts <= {{ts_start}} THEN c.ts END)
               OVER (PARTITION BY c.track_id) AS since
    FROM counter_track t
    JOIN counter c ON c.track_id = t.id
    WHERE t.type = 'thermal_temperature'
)
WHERE ts <= {{ts_end}} AND ts >= COALESCE(since, {{ts_start}});

-- A cooling level holds until the device's next sample, as a clock does, and
-- is read the same way: intervals first, the window after. Filtered by ts
-- first, a level raised before the window opened was dropped though it held
-- over the whole scenario, and the report said the round was not throttled.
DROP VIEW IF EXISTS _throttle_win;
CREATE VIEW _throttle_win AS
SELECT device, level FROM (
    SELECT
        REPLACE(t.name, ' Cooling Device', '')                    AS device,
        c.value                                                   AS level,
        MIN(LEAD(c.ts, 1, {{ts_end}})
                OVER (PARTITION BY t.id ORDER BY c.ts),
            {{ts_end}}) - MAX(c.ts, {{ts_start}})                 AS dur
    FROM counter c
    JOIN counter_track t ON c.track_id = t.id
    WHERE t.type = 'cooling_device_counter'
)
WHERE dur > 0;

-- --- memory ----------------------------------------------------------------
--
-- Polled once a second, so a short window holds one sample or none. Free
-- memory holds until the next sample, like a temperature above: the last
-- sample at or before the window opened counts for it, and a recording
-- without the source is what reads as "not recorded" (#617).
DROP VIEW IF EXISTS _meminfo_win;
CREATE VIEW _meminfo_win AS
-- Read the way `_thermal_win` is, and for the same reason (#706).
SELECT key, value, ts FROM (
    SELECT t.name AS key, c.value AS value, c.ts AS ts,
           MAX(CASE WHEN c.ts <= {{ts_start}} THEN c.ts END)
               OVER (PARTITION BY c.track_id) AS since
    FROM counter_track t
    JOIN counter c ON c.track_id = t.id
    WHERE t.type = 'meminfo'
)
WHERE ts <= {{ts_end}} AND ts >= COALESCE(since, {{ts_start}});

-- Major faults are a running total, so the window's cost is the difference
-- across it and needs two samples to exist at all.
DROP VIEW IF EXISTS _vmstat_win;
CREATE VIEW _vmstat_win AS
SELECT t.name AS key, c.value AS value
FROM counter c
JOIN counter_track t ON c.track_id = t.id
WHERE t.type = 'vmstat'
  AND c.ts >= {{ts_start}} AND c.ts <= {{ts_end}};

-- --- callstack samples -------------------------------------------------------
--
-- Not a fact about the device: a fact about the recording, and one that moves
-- every duration above. A sampler interrupts the app on every tick and copies
-- its stack out, so a sampled round runs slower than a plain one on the same
-- code, and `compare` has to know which is which.
--
-- Our own threads only, and inside the window, like everything else here.
-- Without a process filter the sampler visits every process on the device,
-- and all but the profileable ones come back without a stack; counting them
-- would describe the phone rather than the app. A sample without a stack
-- keeps its row with an empty callsite, which is what `with_stack` counts
-- apart.
DROP VIEW IF EXISTS _samples_win;
CREATE VIEW _samples_win AS
SELECT s.ts AS ts, s.utid AS utid, s.callsite_id AS callsite_id
FROM perf_sample s
JOIN thread t ON s.utid = t.utid
JOIN _proc p  ON t.upid = p.upid
WHERE s.ts >= {{ts_start}} AND s.ts <= {{ts_end}};

-- Each sample on its thread's CPU time, with `instrumented` from
-- `_cpu_by_slice`: 1 inside a top-level slice, NULL outside every one. The
-- NULL ones are what ran in a blind spot, and `uninstrumented_cpu` reads them
-- in its `@samples` query.
--
-- A sample is an instant, and SPAN_JOIN needs a length: one nanosecond. The
-- partition by utid holds no overlap for a reason worth writing down, since
-- SPAN_JOIN would double-count one without a word — the sampler visits a
-- thread once per tick, so no two samples of one thread share a nanosecond.
-- A sample that fell outside the thread's Running time drops out, and that is
-- right: nothing says where it was.
DROP VIEW IF EXISTS _sample_span;
CREATE VIEW _sample_span AS
SELECT utid, ts, 1 AS dur, callsite_id
FROM _samples_win;

-- non-overlap-proof: on one thread, no two samples share a nanosecond, and
-- `_cpu_by_slice` splits the thread's Running time, which does not overlap
-- itself, into stretches that do not either.
DROP TABLE IF EXISTS _samples_by_slice;
CREATE VIRTUAL TABLE _samples_by_slice
USING SPAN_JOIN(_sample_span PARTITIONED utid, _cpu_by_slice PARTITIONED utid);
