#!/usr/bin/env python3
"""Generator for a synthetic Perfetto trace with known-in-advance answers.

It lives in echolot/ rather than tests/ on purpose: this is not test
scaffolding but a self-verification asset. `doctor` stands on it, proving that
the pipeline produces correct answers on THIS machine — and that check belongs
to the product, not only to whoever writes it.

The point: detector SQL cannot be verified by staring at it. What is needed is
a trace whose contents we know exactly. Then "the detector fired" turns from a
hope into a checkable fact, and the SQL edit cycle from ten minutes with a
device into one second.

The trace is real: Perfetto protobuf with ProcessTree (process names), ftrace
sched_switch (which yields thread_state) and atrace print (which yields
slices), and the recording's own config at its head. The same format that
arrives from a device.

One planted problem per detector plus negative controls — the things that must
NOT fire. The expected answers live in echolot/selftest.py.

    python -m echolot.fixture out.perfetto-trace
"""

from __future__ import annotations

import fnmatch
import sys
from pathlib import Path

from perfetto.protos.perfetto.trace import perfetto_trace_pb2 as pb
from perfetto.trace_builder.proto_builder import TraceProtoBuilder

# Trace time is nanoseconds since boot. Start at 10 s so it is never confused
# with zero.
BASE_NS = 10_000_000_000


def ms(v: float) -> int:
    return BASE_NS + int(v * 1_000_000)


# --- the target process ----------------------------------------------------

APP_PID = 4100
APP_NAME = "com.example.app"

TID_MAIN = 4100  # tid == pid → main thread
TID_WORKER = 4201
TID_HEAP = 4202
TID_OKHTTP = 4203
TID_INSTR = 4204
TID_BLOCKED = 4205
TID_STUCK = 4206
TID_SEED = 4207
TID_LOCKED = 4208
TID_DISK = 4209
TID_DISK_BG = 4210
TID_ROOM_0 = 4211
TID_ROOM_1 = 4212
TID_JIT = 4213
TID_LOADER = 4215

THREADS = {
    # The main thread's name cut from the front, the way a package name
    # longer than fifteen characters arrives: `com.example.myapp` comes as
    # `m.example.myapp`. `com.example.app` itself would arrive whole.
    TID_MAIN: "m.example.app",
    TID_WORKER: "DefaultDispatcher-worker-1",
    TID_HEAP: "HeapTaskDaemon",
    TID_OKHTTP: "OkHttp Dispatcher",
    TID_INSTR: "WellInstrumented",
    TID_BLOCKED: "BlockingIO-1",
    TID_STUCK: "StuckForever",
    TID_SEED: "SeedWorker",
    TID_LOCKED: "LockWaiter",
    TID_DISK: "DiskWaiter",
    TID_DISK_BG: "OtherBlocked",
    # Room's disk executor, whose threads wake the main thread below.
    TID_ROOM_0: "arch_disk_io_0",
    TID_ROOM_1: "arch_disk_io_1",
    # ART's compiler, whose methods compiled in the window `environment` counts.
    TID_JIT: "Jit thread pool",
    # Loads a native library while the main thread is inside `inflate`, and
    # is the thread that lets it out of the kernel (WAKINGS).
    TID_LOADER: "NativeLoader",
}

# --- a foreign process: the process-isolation control ----------------------

OTHER_PID = 5000
OTHER_NAME = "com.other.app"
# What `build(cut=True)` names the two (#466): the app's process cut from the
# front, and a benchmark's own process, which the app's package begins.
CUT_NAME = "ample.app"
BENCHMARK_PROCESS = "com.example.app.benchmark"
OTHER_THREADS = {OTHER_PID: "m.other.app"}

# --- surfaceflinger: the owner of display frames ---------------------------
# Present so that display frames sit where they really sit. They share a table
# with the app's surface frames, and the only thing keeping them out of the
# report is that they belong to another process.

SF_PID = 600
SF_NAME = "/system/bin/surfaceflinger"
SF_THREADS = {SF_PID: "surfaceflinger"}

# A native daemon, which answers one of the main thread's binder calls
# (BINDER_CALLS) and has no other slice. Not surfaceflinger: its having no
# thread slice at all is what a check of `project.process` stands on.
KS_PID = 700
KS_NAME = "/system/bin/keystore2"
KS_BINDER_TID = 715
KS_THREADS = {KS_PID: "keystore2", KS_BINDER_TID: "binder:700_1"}

# --- the frame timeline ----------------------------------------------------
# Shape: (token, start_ms, expected_ms, actual_ms, jank)
#
# Recorded by SurfaceFlinger since Android 12, not by the app: every frame
# carries the deadline it was given, what it actually took, and why it missed.
# These arrive as their own packets and land on their own track types
# (android_expected_frame_timeline / android_actual_frame_timeline), never on
# a thread track — so the slice-based detectors cannot see them and adding
# them here changes nothing about what those report. A check pins that.
#
# The window is [100, 1105]. Overrun is actual minus expected, and the frame
# rate is deliberately ignored: what matters is which frames the detector
# picks up, not that they form a plausible 60 Hz sequence.

# Starting with Perfetto v58 (google/perfetto#6456), FrameTimelineEvent (field
# 76 on TracePacket) moved out of perfetto_trace.proto into an out-of-tree
# Android extension, so newer perfetto wheels omit pb.FrameTimelineEvent while
# trace_processor still decodes field 76 on the wire. Register it on the
# descriptor pool when the installed perfetto package no longer carries it.
_FT_EXT_NAME = "com.android.internal.frame_timeline_event"


def _frame_timeline_ext():
    from google.protobuf import descriptor_pb2

    pool = pb.DESCRIPTOR.pool
    try:
        return pool.FindExtensionByName(_FT_EXT_NAME)
    except KeyError:
        pass
    T = descriptor_pb2.FieldDescriptorProto
    fdp = descriptor_pb2.FileDescriptorProto(
        name="echolot_frame_timeline_ext.proto",
        package="com.android.internal",
        dependency=[pb.DESCRIPTOR.name],
    )
    msg = fdp.message_type.add()
    msg.name = "FrameTimelineEvent"
    for mname, fields in (
        ("ExpectedDisplayFrameStart", [
            ("cookie", 1, T.TYPE_INT64), ("token", 2, T.TYPE_INT64), ("pid", 3, T.TYPE_INT32)]),
        ("ActualDisplayFrameStart", [
            ("cookie", 1, T.TYPE_INT64), ("token", 2, T.TYPE_INT64), ("pid", 3, T.TYPE_INT32),
            ("present_type", 4, T.TYPE_INT32), ("on_time_finish", 5, T.TYPE_BOOL),
            ("gpu_composition", 6, T.TYPE_BOOL), ("jank_type", 7, T.TYPE_INT32),
            ("prediction_type", 8, T.TYPE_INT32)]),
        ("ExpectedSurfaceFrameStart", [
            ("cookie", 1, T.TYPE_INT64), ("token", 2, T.TYPE_INT64),
            ("display_frame_token", 3, T.TYPE_INT64), ("pid", 4, T.TYPE_INT32),
            ("layer_name", 5, T.TYPE_STRING)]),
        ("ActualSurfaceFrameStart", [
            ("cookie", 1, T.TYPE_INT64), ("token", 2, T.TYPE_INT64),
            ("display_frame_token", 3, T.TYPE_INT64), ("pid", 4, T.TYPE_INT32),
            ("layer_name", 5, T.TYPE_STRING), ("present_type", 6, T.TYPE_INT32),
            ("on_time_finish", 7, T.TYPE_BOOL), ("gpu_composition", 8, T.TYPE_BOOL),
            ("jank_type", 9, T.TYPE_INT32), ("prediction_type", 10, T.TYPE_INT32)]),
        ("FrameEnd", [("cookie", 1, T.TYPE_INT64)]),
    ):
        nested = msg.nested_type.add()
        nested.name = mname
        for fname, num, ftype in fields:
            f = nested.field.add()
            f.name, f.number, f.label, f.type = fname, num, T.LABEL_OPTIONAL, ftype
    for fname, num, tname in (
        ("expected_display_frame_start", 1, "ExpectedDisplayFrameStart"),
        ("actual_display_frame_start", 2, "ActualDisplayFrameStart"),
        ("expected_surface_frame_start", 3, "ExpectedSurfaceFrameStart"),
        ("actual_surface_frame_start", 4, "ActualSurfaceFrameStart"),
        ("frame_end", 5, "FrameEnd"),
    ):
        f = msg.field.add()
        f.name, f.number, f.label, f.type = fname, num, T.LABEL_OPTIONAL, T.TYPE_MESSAGE
        f.type_name = f".com.android.internal.FrameTimelineEvent.{tname}"
    ext = fdp.extension.add()
    ext.name, ext.number, ext.label, ext.type = (
        "frame_timeline_event", 76, T.LABEL_OPTIONAL, T.TYPE_MESSAGE)
    ext.type_name = ".com.android.internal.FrameTimelineEvent"
    ext.extendee = "." + pb.TracePacket.DESCRIPTOR.full_name
    pool.AddSerializedFile(fdp.SerializeToString())
    return pool.FindExtensionByName(_FT_EXT_NAME)


class _FrameTimelineConstants:
    JANK_NONE = 1
    JANK_SF_CPU_DEADLINE_MISSED = 16
    JANK_APP_DEADLINE_MISSED = 64
    JANK_BUFFER_STUFFING = 128
    JANK_DROPPED = 1024
    PRESENT_ON_TIME = 1
    PRESENT_LATE = 2
    PRESENT_DROPPED = 4
    PREDICTION_VALID = 1


FT = getattr(pb, "FrameTimelineEvent", _FrameTimelineConstants)
_FT_EXT = (None if "frame_timeline_event" in pb.TracePacket.DESCRIPTOR.fields_by_name
           else _frame_timeline_ext())


def _frame_timeline(packet):
    return packet.frame_timeline_event if _FT_EXT is None else packet.Extensions[_FT_EXT]


LAYER = "com.example.app/com.example.app.MainActivity#0"

APP_FRAMES = [
    # The finding: 5 frames the app itself was late for, 44 ms over each. Each
    # starts 4 ms after its expected start and lasts 56 ms: the deadline is the
    # expected frame's end, so the late start is part of the overrun. Actual
    # minus expected duration would say 40, and on a real cold start every
    # frame of the app started late, by up to 212 ms.
    *[(1 + i, 200 + i * 50, 16, 56, FT.JANK_APP_DEADLINE_MISSED, 4) for i in range(5)],
    # Negative control: the same jank type, 2 ms over — below min_overrun_ms.
    # They must not swell the count of the row above, which is why the floor
    # is applied per frame and before the grouping.
    *[(10 + i, 450 + i * 20, 16, 18, FT.JANK_APP_DEADLINE_MISSED) for i in range(3)],
    # A second finding, and the one nobody should be sent into the code over:
    # the app finished on time and SurfaceFlinger did not. The platform tags
    # this 'Other Jank' by itself.
    *[(20 + i, 550 + i * 30, 16, 30, FT.JANK_SF_CPU_DEADLINE_MISSED) for i in range(4)],
    # Negative control: healthy frames. They fire nothing and still count in
    # the denominator — "5 of 24 frames" is the honest form of the finding.
    *[(30 + i, 700 + i * 5, 16, 14, FT.JANK_NONE) for i in range(10)],
    # Negative control: 34 ms over, but only twice — below min_frames. Two bad
    # frames are an anecdote.
    *[(50 + i, 800 + i * 20, 16, 50, FT.JANK_BUFFER_STUFFING) for i in range(2)],
    # Negative control: 184 ms over, outside the window. The worst frame in
    # the trace, and none of the detector's business.
    (60, 1200, 16, 200, FT.JANK_APP_DEADLINE_MISSED),
]

# The app's frames of a list that runs a frame behind (#537), in place of the
# ones above with `build(stuffed=True)`. On a device where the render thread
# takes most of every frame the app queues each frame while the one before is
# still waiting to be shown: the platform tags those Buffer Stuffing, and they
# reach the screen late and smoothly. Here they are the most frames and the
# most time past a deadline, 12 of 25 frames 24 ms over each — 288 ms, 29% of
# the window — against the frames the app really missed: 4 of its own, 20 ms
# over each, and 3 that missed while queued, 18 ms over each. Summed as late
# frames, the queued ones were the first row and a level that needed
# attention.
STUFFED_FRAMES = [
    *[(1 + i, 150 + i * 40, 16, 40, FT.JANK_BUFFER_STUFFING) for i in range(12)],
    *[(20 + i, 650 + i * 40, 16, 36, FT.JANK_APP_DEADLINE_MISSED) for i in range(4)],
    *[(30 + i, 820 + i * 30, 16, 34,
       FT.JANK_APP_DEADLINE_MISSED | FT.JANK_BUFFER_STUFFING) for i in range(3)],
    *[(40 + i, 920 + i * 20, 16, 14, FT.JANK_NONE) for i in range(6)],
]

# The app's frames of a scroll whose RenderThread skips draws (#1044), in
# place of the ones above with `build(dropped=True)`. A frame dropped for a
# later one never reached the screen; the timeline's slice of it ends where
# it was dropped, at the later frame, so its end past the deadline is how
# late the replacement came. Here 6 such frames, 30 ms "over" each, 180 ms,
# against 4 the app was late for and showed, 20 ms over each, 80 ms: read as
# late frames, as on a WebView article, the dropped ones were the first row
# and what the plain reading said came late. One more dropped frame carries
# a reason of the platform's, `App Deadline Missed`, which trace_processor
# tags it Self Jank by: what says it was never shown is its present type.
# Negative control: 2 dropped frames whose replacement came 6 ms before
# their deadline, which nobody missed. The 8 healthy frames make 21 in all.
DROPPED = "dropped"
DROPPED_FRAMES = [
    *[(1 + i, 150 + i * 40, 16, 36, FT.JANK_APP_DEADLINE_MISSED) for i in range(4)],
    *[(10 + i, 330 + i * 60, 16, 46, FT.JANK_DROPPED, 0, DROPPED) for i in range(6)],
    (20, 700, 16, 46, FT.JANK_APP_DEADLINE_MISSED, 0, DROPPED),
    *[(30 + i, 760 + i * 30, 16, 10, FT.JANK_DROPPED, 0, DROPPED) for i in range(2)],
    *[(40 + i, 830 + i * 20, 16, 14, FT.JANK_NONE) for i in range(8)],
]

# The app's frames of a build that keeps up (#586), in place of the ones
# above with `build(smooth=True)`: a frame every 16 ms across the window, 60
# of them, 3 the app missed by 8 ms each, 5%. `APP_FRAMES` is the build that
# janks: 24 frames in the same window, 5 the app missed, a fifth. A drag
# recorded for a fixed time takes as long on either, and the share of frames
# the app made late is what tells the two apart.
SMOOTH_FRAMES = [
    *[(1 + i, 105 + i * 16, 16, 14, FT.JANK_NONE) for i in range(57)],
    *[(70 + i, 105 + (57 + i) * 16, 16, 24, FT.JANK_APP_DEADLINE_MISSED) for i in range(3)],
]

# Negative control: another app janking inside our window.
OTHER_LAYER = "com.other.app/com.other.app.Main#0"
OTHER_FRAMES = [
    (100 + i, 300 + i * 40, 16, 90, FT.JANK_APP_DEADLINE_MISSED) for i in range(4)
]

# Negative control: display frames. Same table, no surface token, and owned by
# surfaceflinger rather than by us.
SF_FRAMES = [
    (900 + i, 250 + i * 40, 16, 70, FT.JANK_SF_CPU_DEADLINE_MISSED) for i in range(4)
]

# --- a surface of the app's own (#1011) ------------------------------------
# With `build(surface=…)`. A map, a game or a video drawn by Vulkan or GL into
# a `SurfaceView`, from a thread of the app's own that no Choreographer vsync
# id reaches: its frames go to SurfaceFlinger and never into the frame
# timeline, which holds the 24 frames of the app's window above. Each present
# is the slices a phone writes for one: the call, the two `queueBuffer`s of
# the Surface and its BufferQueue, and the BLAST queue's `onFrameAvailable`
# named after the surface. Thread `Thread-7`, as an app's native thread that
# never named itself arrives.
TID_RENDERER = 4216
TID_RENDER = 4217
SURFACE = "SurfaceView[com.example.app/com.example.app.MainActivity]@0"
# What SurfaceFlinger calls the surface's layer, and the frame timeline its
# frames, when it holds any: `TX - ` and this.
SURFACE_LAYER = f"{SURFACE}(BLAST)#7"
# 60 presents in the window [100, 1105], one each 16 ms from 110 ms, and 3
# after it: the negative control, frames of the surface that are not the
# window's.
SURFACE_PRESENTS_MS = [110 + i * 16 for i in range(60)] + [1150, 1166, 1182]
# The app's window's own queue, presented to by its RenderThread: the frames
# the timeline is about, and a surface that is never listed.
WINDOW_QUEUE = "VRI[MainActivity]@5c1f3e2#1"
# The same queue as a Samsung phone of Android 13 names it, the window's
# identity hash before its title, with `build(window=…)` (#1107).
WINDOW_QUEUE_HASH_FIRST = "ViewRootImpl@5c1f3e2[MainActivity]#0"
WINDOW_PRESENTS_MS = [200 + i * 50 for i in range(5)]
# With `surface="judged"`: an app that hands its surface's frames a vsync id,
# so the timeline holds 40 of the 60, on time.
SURFACE_FRAMES = [(2000 + i, 110 + i * 16, 16, 12, FT.JANK_NONE) for i in range(40)]


def _present(call: str, queue: str, at: float, children=()) -> tuple:
    """One present, as the slices of a thread that made it."""
    queued = (f"onFrameAvailable - {queue}(f:0,a:1)", at + 0.7, 0.5, [])
    return (call, at, 2, [*children, ("queueBuffer", at + 0.5, 1.2,
                                      [("queueBuffer", at + 0.6, 0.8, [queued])])])


def _surface_slices(surface: bool, window: str) -> dict[int, list]:
    """The renderer's presents, with `surface`, and the RenderThread's to the
    window's queue `window`, by thread."""
    out = {TID_RENDERER: [_present("QueuePresentKHR", f"{SURFACE}#2", at)
                          for at in SURFACE_PRESENTS_MS]} if surface else {}
    out[TID_RENDER] = [(f"DrawFrames {i + 1}", at, 4,
                        [_present("eglSwapBuffersWithDamageKHR", window, at + 1)])
                       for i, at in enumerate(WINDOW_PRESENTS_MS)]
    return out

# --- slices ----------------------------------------------------------------
# Shape: (name, start_ms, dur_ms, [children])
# The scenario window is set by the anchors AppStart (start) and
# Screen.firstFrame (end), i.e. [100, 1105].

SLICES = {
    # --- work reached from two places, and three shapes that only look like it -
    #
    # The planted finding is `fill_presets`: the same named work entered once
    # from `stage_first` and once from `stage_again`, costing about the same
    # both times. That is what a migration ladder redoing a rung looks like in
    # a trace — and every other detector reads it as two ordinary slices,
    # because on the axis they all measure (how much) there is nothing wrong
    # with it.
    #
    # The three controls are the shapes that share one feature with it and
    # must stay silent, one per gate:
    #
    #   util_fn        four callers — a shared helper is not a repeat
    #   insert_row     one caller, ten times — a loop is repetition by design
    #   shared_helper  two callers, 5 ms against 80 ms — same name, different
    #                  work; identical work costs an identical amount, and
    #                  that sameness is the whole signal
    #
    # And one that must not stay silent: `AGENTTMP_insert_preset` is
    # `shared_helper`'s shape carrying the temporary prefix, which makes it
    # the hunt's own marker sitting one level too deep. That is a near miss
    # rather than a finding, and the report says so.
    TID_SEED: [
        ("call_a", 110, 16, [("util_fn", 111, 12, [])]),
        ("call_b", 130, 16, [("util_fn", 131, 12, [])]),
        ("call_c", 150, 16, [("util_fn", 151, 12, [])]),
        ("call_d", 170, 16, [("util_fn", 171, 12, [])]),
        ("batch_loop", 200, 120, [
            ("insert_row", 200 + i * 11, 8, []) for i in range(10)
        ]),
        # The near miss: a marker one level too deep. `AGENTTMP_insert_preset`
        # is a loop body reached from two callers, so it clears every gate
        # except the spread — a loop's occurrences vary by what they are
        # given. On a live hunt this was the duplicate seen from one level
        # down: the agent bracketed the insert instead of the unit around it,
        # and a detector built for that finding said nothing at all.
        #
        # `shared_helper` below is its control: two callers and a spread just
        # as wide, without the prefix. Nobody can re-wrap a slice they did not
        # plant, so that one stays silent and this one does not.
        # `AGENTTMP_parse_json` rides along in three of these as the near
        # miss's own control: the same shape from three callers instead of
        # two, which is a helper doing its job rather than a unit somebody
        # ran twice. A finding is allowed three callers because equal cost
        # carries the claim; a near miss has no equal cost to lean on.
        ("AGENTTMP_seed_first", 330, 60, [
            ("AGENTTMP_insert_preset", 331, 2, []),
            ("AGENTTMP_insert_preset", 334, 2, []),
            ("AGENTTMP_insert_preset", 337, 24, []),
            ("AGENTTMP_parse_json", 362, 24, []),
        ]),
        ("stage_first", 400, 200, [("fill_presets", 410, 90, [])]),
        ("AGENTTMP_seed_again", 610, 60, [
            ("AGENTTMP_insert_preset", 611, 2, []),
            ("AGENTTMP_insert_preset", 614, 2, []),
            ("AGENTTMP_insert_preset", 617, 20, []),
            ("AGENTTMP_parse_json", 640, 3, []),
        ]),
        ("stage_again", 700, 200, [("fill_presets", 710, 95, [])]),
        ("stage_light", 920, 30, [("shared_helper", 922, 5, [])]),
        ("stage_heavy", 960, 90, [("shared_helper", 962, 80, [])]),
        ("AGENTTMP_seed_third", 1052, 45, [
            ("AGENTTMP_parse_json", 1054, 20, []),
        ]),
    ],
    # A block that outlives the recording: opened 60 ms before the window
    # closes and never ended, which is what ART's contention slice looks like
    # when the lock is still held when tracing stops. Read as a slice of no
    # length — which is what a raw `dur = -1` becomes under MAX(dur, 0) — the
    # longest block in the trace disappears from every detector at once. On a
    # real freeze this was twenty seconds of it.
    #
    # On its own thread rather than on main: the point is how the pipeline
    # reads an open slice, and a window-long block on the main thread would
    # rewrite half the other findings to prove it.
    TID_STUCK: [
        ("Lock contention on a monitor lock (owner tid: 4444)", 1045, None, []),
    ],
    # ART writes a contention as two nested slices, and the outer one carries
    # the number of threads queued behind the lock. So one wait comes back
    # under a different parent every time the queue is a different length —
    # one name, two callers, the same price both times, which is the shape
    # `repeated_work` is built for and is not two callers at all. It cost that
    # detector its first two rows on a live trace.
    #
    # The wait itself is real and belongs to `monitor_contention`, which is
    # the point: a thread stopped working is not work done twice, and one
    # signal must not arrive in the report under two headings.
    TID_LOCKED: [
        # Two anchors a later scenario could legitimately use, both inside
        # the 800..860 stretch the main thread spends asleep, and they must
        # be read differently — which is the whole point of them.
        #
        # At 840 the main thread's `Steady_heavy` message (833..845) is still
        # open: it is asleep INSIDE a message, which is a blocking call, and
        # 40 of those 60 ms happened before the window. That is what
        # `window.opened_inside` is for.
        #
        # At 847 nothing is open below `AppStart`: `Steady_heavy` ended at 845
        # and `binder reply` does not start until 850. The looper had reached
        # the queue, the app is behaving correctly, and a rule reading the
        # sleep alone would call this a stall. On a real command-driven
        # scenario the main thread sat in exactly this state for 1615 ms
        # waiting for a finger.
        #
        # That 845..850 gap is the only clear moment in this sleep, so a
        # main-thread slice moved over it turns this control into a duplicate
        # of the one above.
        #
        # On this thread because its slices are all lock names, so an extra
        # name matches no detector's mask, and because its 10 ms of CPU is far
        # below anything that reads coverage.
        ("LateAnchor", 840, 5, []),
        ("IdleAnchor", 847, 2, []),
        ("monitor contention with owner Thread-3 (4455) at void "
         "com.example.Store.put(java.lang.String)(Store.java:41) waiters=0 "
         "blocking from java.lang.Object com.example.Store.get()(:-1)", 300, 26, [
             ("Lock contention on a monitor lock (owner tid: 4455)", 301, 24, []),
         ]),
        ("monitor contention with owner Thread-3 (4455) at void "
         "com.example.Store.put(java.lang.String)(Store.java:41) waiters=1 "
         "blocking from java.lang.Object com.example.Store.get()(:-1)", 400, 27, [
             ("Lock contention on a monitor lock (owner tid: 4455)", 401, 25, []),
         ]),
    ],
    TID_MAIN: [
        # BEFORE the window — main_thread_block must not see it
        # Before the window, as a process opens its dex at its start: the
        # compile state `environment.compile` reads off the whole trace. The
        # first is another package's file, verified only, and must not be
        # taken for the app's: the app's own is told by the path its parent
        # names, not by coming first.
        ("Bootstrap_OUTSIDE", 0, 50, [
            ("OpenDexFilesFromOat(/data/app/~~d2Vi==/com.google.android.webview-dmlldw==/base.apk)",
             5, 4, [("location=/data/app/~~d2Vi==/com.google.android.webview-dmlldw==/oat/arm64/"
                     "base.odex status=up-to-date filter=verify reason=vdex", 6, 1, [])]),
            ("OpenDexFilesFromOat(/data/app/~~Zm9v==/com.example.app-YmFy==/base.apk)",
             20, 4, [("location=/data/app/~~Zm9v==/com.example.app-YmFy==/oat/arm64/"
                      "base.odex status=up-to-date filter=speed-profile reason=install-dm", 21, 1, [])]),
        ]),
        # The start anchor. Wraps the whole scenario, as on a real startup.
        ("AppStart", 100, 1006, [
            # app_init: the stretch a cold start spends between the
            # Application and the first Activity, shaped the way a real one
            # is. `makeApplication` is traced and ends at 108; what the
            # platform does not trace — ContentProviders, then
            # Application.onCreate — fills the 91 ms after it to 199. Inside:
            # androidx.startup's `Startup` with two Initializers, a library's
            # own section, classes ART initialized — one of them obfuscated,
            # one inside `Startup` beside the Initializer it belongs to — and
            # async binder transactions, whose name belongs to `binder_txn`
            # and stays there, even inside `Startup`. The 48 ms nobody named
            # is the row this detector exists for.
            ("bindApplication", 101, 98, [
                ("makeApplication", 102, 6, []),
                ("Startup", 110, 16, [
                    ("Landroidx/work/WorkManagerInitializer;", 110.2, 0.6, []),
                    ("WorkManagerInitializer", 111, 9, []),
                    ("binder transaction async", 120.2, 0.5, []),
                    ("ProfileInstallerInitializer", 121, 4, []),
                ]),
                ("Firebase", 128, 22, []),
                ("Lcom/example/app/Store;", 152, 1, []),
                ("Lq3;", 154, 1, []),
                ("binder transaction async", 156, 3, []),
            ]),
            # main_thread_block: 120 ms on main → fires (threshold 16)
            ("collection_mapping", 200, 120, []),
            # negative control: 5 ms < 16, must not fire
            ("quick_thing", 400, 5, []),
            # binder_txn: two synchronous transactions, 25 ms at 450 → fires
            # (threshold 10), and 3 ms at 480, a negative control alone. Not
            # here: they are the binder driver's events, not atrace's, so
            # that the trace ties each to the process that answered it
            # (BINDER_CALLS).
            # negative control: an async transaction. Long and on main, but the
            # sender does not block on it, so it has no place in binder_txn.
            ("binder transaction async", 600, 40, []),
            # monitor_contention: 30 ms → fires (threshold 8)
            ("Lock contention on a monitor lock (owner tid: 4201)", 500, 30, []),
            # --- the naming zoo ---------------------------------------
            # The names below were confirmed against live Android 14 and 13
            # traces. They are kept in the fixture not to make tests green but
            # so that mask behaviour stays visible in `names` and in the
            # checks, instead of living as a comment in the README.

            # The other side of GC: allocations on main stalled waiting for
            # the collector. Three of them, 180 ms together, because that is
            # what it takes to clear gc_pressure's max_total_ms of 120 — with
            # one 60 ms stall the second mask was planted and never exercised,
            # and the check that said so had never once held.
            ("waitWhileAllocatingLocked", 700, 60, []),
            ("waitWhileAllocatingLocked", 900, 60, []),
            ("waitWhileAllocatingLocked", 980, 60, []),
            # A runtime-internal lock. The narrowed mask must NOT pick it up:
            # there is no application code behind it.
            ("Lock contention on GC lock (owner tid: 4202)", 800, 20, []),
            # The server side of a synchronous transaction. Does not match
            # 'binder transaction*' — whether it should is still open.
            ("binder reply", 850, 15, []),
            # A second block on the same thread with a DIFFERENT owner.
            # Grouping by slice name would shatter one finding into two rows:
            # the owner's tid sits right inside the name. On a live trace 190
            # blocks scattered exactly that way and none cleared the threshold.
            ("Lock contention on a monitor lock (owner tid: 4202)", 880, 12, []),

            # The Activity's start and resume, as ActivityThread traces them,
            # kept short and in gaps. `android_startups` counts the launch
            # below (LAUNCH) as the app's only where its main thread ran
            # these, and calls it cold for bindApplication with them.
            ("activityStart", 396.5, 3, []),
            ("activityResume", 866, 3, []),

            # --- main_thread_outlier -----------------------------------
            # A group with a history and one occurrence far outside it. Five
            # inflates of 4 ms and one of 44, six in all: 11x the median, and
            # past the 40 ms floor. Nothing about the group's SUM is remarkable, which
            # is the point — main_thread_block sees 64 ms and shrugs.
            *[("inflate", 322 + i * 6, 4, []) for i in range(5)],
            ("inflate", 352, 44, []),

            # Negative control: a group with no outlier in it. Even work stays
            # even work however often it repeats.
            *[("measure", 530 + i * 8, 6, []) for i in range(6)],

            # --- composables ------------------------------------------
            # What `androidx.compose.runtime:runtime-tracing` writes: every
            # composable call a slice, `Name (File.kt:line)`, under the
            # `Compose:recompose` that composed it. Three passes, in gaps the
            # main thread spends running. First the screen's first
            # composition, in the traversal of the frame that attaches its
            # view: the app's `FeedScreen` with one `FeedItem`. Then in a
            # frame, `FeedScreen` again with two of its `FeedItem`s — one
            # under the library's `Column` — and a third party's `Chart` of
            # 9 ms; during measure, the library's `LazyColumn` composing two
            # more.
            #
            # `composables` ranks the app's own by their calls less the
            # app's own nested in them: `FeedScreen` 28 ms end to end over two
            # calls, 23 of them its own, and `FeedItem` 15 over five calls:
            # one in the first composition, two in a frame and two during
            # measure. `Chart` is above the bar and is no row: not androidx,
            # and not the app's either. No name here clears another
            # detector's bar — `main_thread_block` wants 16 ms of self time,
            # and the most any of them holds is `FeedItem`'s 15 — and
            # `Compose:recompose` has three callers and three costs.
            ("traversal", 484, 12, [
                ("Compose:recompose", 484.5, 11, [
                    ("com.example.app.ui.FeedScreen (FeedScreen.kt:24)", 485, 10, [
                        ("com.example.app.ui.FeedItem (FeedItem.kt:31)", 486, 1, []),
                    ]),
                ]),
            ]),
            ("Recomposer:recompose", 579, 20, [
                ("Compose:recompose", 579.5, 19, [
                    ("com.example.app.ui.FeedScreen (FeedScreen.kt:24)", 580, 18, [
                        ("androidx.compose.foundation.layout.Column (Column.kt:73)",
                         580.5, 4, [
                             ("com.example.app.ui.FeedItem (FeedItem.kt:31)", 581, 2, []),
                         ]),
                        ("com.example.app.ui.FeedItem (FeedItem.kt:31)", 585, 2, []),
                        ("com.vendor.chart.Chart (Chart.kt:12)", 588, 9, []),
                    ]),
                ]),
            ]),
            ("AndroidOwner:onMeasure", 962, 15, [
                ("Compose:recompose", 962.5, 14, [
                    ("androidx.compose.foundation.lazy.LazyColumn (LazyDsl.kt:378)",
                     963, 13, [
                         ("com.example.app.ui.FeedItem (FeedItem.kt:31)", 963.5, 5, []),
                         ("com.example.app.ui.FeedItem (FeedItem.kt:31)", 969, 5, []),
                     ]),
                ]),
            ]),

            # Negative control: three occurrences and a spike. A name seen
            # three times has no typical duration for anything to be an
            # outlier from, and min_occurrences is what says so.
            ("Rare_work", 641, 1, []),
            ("Rare_work", 643, 1, []),
            ("Rare_work", 645, 45, []),

            # --- main_thread_waits --------------------------------------
            # The main thread asleep in `loadConfig` from 692 to 698, until
            # Room's `arch_disk_io_1` woke it (WAKINGS below), and in
            # `readSession` from 1086 to 1098, until `arch_disk_io_0` did. At
            # 860 that thread ends a sleep that began inside the GC lock's
            # contention, which is a lock's wait and not counted. One row,
            # `arch_disk_io_#`: 2 waits, 18 ms, the longer one in
            # `readSession`. The two slices hold 9 and 14 ms of self time,
            # under `main_thread_block`'s bar. The looper's idle, no slice
            # open, is no wait (#926): `looper_waits` below has it.
            ("loadConfig", 690.5, 9, []),
            ("readSession", 1085, 14, []),

            # Negative control: 20x the median, and 20 ms. A ratio without an
            # absolute floor under it turns every short repeated slice into a
            # finding.
            *[("Tiny_tick", 762 + i * 2, 1, []) for i in range(5)],
            ("Tiny_tick", 775, 20, []),

            # Negative control, and the one the other three do not cover:
            # work that is genuinely slow and consistently so. Five at 12 ms
            # and one at 44 — past the absolute floor, and only 3.7x the
            # median. Without the ratio gate this fires; with it, slow-but-
            # even work stays main_thread_block's business.
            *[("Steady_heavy", 405 + i * 13, 12, []) for i in range(3)],
            ("Steady_heavy", 820, 12, []),
            ("Steady_heavy", 833, 12, []),
            ("Steady_heavy", 1040, 44, []),

            # The end anchor: ts + dur = 1105
            ("Screen.firstFrame", 1100, 5, []),
        ]),
        # AFTER the window — 200 ms on main the detector must not see
        ("After_OUTSIDE", 1200, 200, []),
    ],
    # gc_pressure: 20 collection cycles → fires on count (threshold 15).
    # What each freed is in the heap's counter, HEAP_KB.
    # The structure is real, taken from a live Android 14 trace: the cycle sits
    # at depth 0 with its phases (CopyingPhase and friends) nested inside.
    # Adding them to the parent counts the same time twice; on the live trace
    # CopyingPhase reported 295 ms against 282 ms for the whole cycle.
    TID_HEAP: [
        ("Background young concurrent copying GC", 700 + i * 5, 4, [
            ("CopyingPhase", 700 + i * 5, 3, []),
        ])
        for i in range(20)
    ],
    # uninstrumented_cpu negative control: 180 ms of slices over 200 ms of
    # Running = 90% coverage, so the thread must NOT land in the blind spots.
    TID_INSTR: [
        # Classes ART verified at run time, as `environment.compile` counts
        # them: Store and Feed, 5 ms. FeedBase is verified inside Feed and is
        # Feed's time already; a class loader's check is not a class.
        ("work_a", 200, 90, [
            ("VerifyClass com.example.app.Store", 210, 3, []),
            ("VerifyClassLoaderContextMatch", 250, 1, []),
        ]),
        ("work_b", 300, 90, [
            ("VerifyClass com.example.app.Feed", 310, 2, [
                ("VerifyClass com.example.app.FeedBase", 310.5, 1, []),
            ]),
        ]),
    ],
    # Two methods compiled inside the window, 10 ms, and one after it closes,
    # which the window's count leaves out.
    TID_JIT: [
        ("JIT compiling void com.example.app.Store.load() (kind=Baseline) from "
         "/data/app/~~Zm9v==/com.example.app-YmFy==/base.apk", 300, 4, [
             ("Compiling baseline", 300.5, 3, [])]),
        ("JIT compiling void com.example.app.Feed.bind() (kind=Optimized) from "
         "/data/app/~~Zm9v==/com.example.app-YmFy==/base.apk", 600, 6, [
             ("Compiling optimized", 600.5, 5, [])]),
        ("JIT compiling void com.example.app.Late.run() (kind=Baseline) from "
         "/data/app/~~Zm9v==/com.example.app-YmFy==/base.apk", 1150, 2, []),
    ],
    # The library load the main thread waited on in the kernel, from 360 to
    # 380 ms, by NativeLoader's wakeup at its end.
    TID_LOADER: [("dlopen: libimage.so", 350, 40, [])],
    # uninstrumented_cpu: a 300 ms slice by wall clock, but the thread sleeps
    # through most of it — only 60 ms on CPU. Plus 100 ms of Running with no
    # slices at all. Comparing slice duration against on-CPU time would give
    # "coverage" of 300 out of 160 ms = 188% and the blind spot would vanish.
    # The honest count is the intersection of Running with slices: 60 of 160.
    TID_BLOCKED: [("blocking_io_wait", 200, 300, [])],
    # TID_WORKER is deliberately empty: burns CPU, zero slices.
    TID_WORKER: [],
    # TID_OKHTTP is deliberately empty.
    TID_OKHTTP: [],
}

OTHER_SLICES = {
    # A huge slice on the foreign process's main thread. If it surfaces in the
    # report, _proc is not isolating the process.
    OTHER_PID: [("other_app_huge_OUTSIDE", 200, 500, [])],
}

# --- async sections ----------------------------------------------------------
# Shape: (name, start_ms, dur_ms, cookie). What `Trace.beginAsyncSection`
# writes: an S/F pair on the process rather than a B/E pair on a thread, so
# the section lands on a track of its own and belongs to no thread. Every
# hand-written marker on a real project turned out to be this kind, and none
# of them was visible: the end anchor matched nothing and the window became
# the whole trace.
#
# `Screen.loaded` is what a project's own end marker looks like — a span across
# the load, closing at 1000, well inside the sync anchor's window. A config
# that ends the scenario on it must get a window of [100, 1000]: 900 ms, and
# `end_anchor.matches` of 1. `Async.mark` is the zero-length shape, a point
# in time written as begin-and-end in one go.
#
# Neither may reach a detector. An async section has no thread to be counted
# under and no depth in anyone's tree; a detector that shows one has started
# reading the process's tracks as if they were a thread's, and its self-time
# and coverage sums are wrong by that section's length.
#
# The cookie tells apart concurrent sections of the same name and must be
# unique per name; here every name has one section, and the numbers only
# have to differ.
ASYNC_SLICES = [
    ("Screen.loaded", 300, 700, 1),
    ("Async.mark", 350, 0, 2),
]

# --- the scheduler ---------------------------------------------------------
# (cpu, tid, start_ms, end_ms, state_after_being_switched_out)
#   0 → R (ready but preempted), 1 → S (sleeping), 2 → D (uninterruptible)
#
# One CPU per thread — simpler, and realistic for a multicore device.

# D is 2 in the same bitmask: uninterruptible sleep, which is where a thread
# goes while it waits for a block device. The kernel says which of those
# sleeps was disk in a separate event — see BLOCKED_REASON below.
R, S, D = 0, 1, 2

SCHED = [
    # main: six stretches on CPU 0, the first and the last deliberately
    # crossing the window bounds [100, 1105]. The first starts BEFORE the
    # window opens, the last ends AFTER it closes. This checks whether
    # context.sql clips intervals to the window or merely filters them by
    # their start point.
    #
    # The first two are 60 ms of io_wait apart, at 200: the main thread waits
    # for a block device, which is the headline case of the `io_wait`
    # detector and the one that costs a user a visibly frozen start. It stays
    # a single busy stretch for `anr_risk`, which counts D as busy —
    # correctly, since a thread parked in the kernel is not serving the looper
    # either.
    (0, TID_MAIN, 50, 200, D),
    # Held in the kernel for something other than the disk, twice: 20 ms
    # inside `inflate`, ended by NativeLoader while it was in `dlopen`, and
    # 2 ms more that another process ended. Only the first is the app's.
    (0, TID_MAIN, 260, 360, D),
    (0, TID_MAIN, 380, 384, D),
    (0, TID_MAIN, 386, 600, S),
    (0, TID_MAIN, 610, 692, S),
    # Asleep 692..698 inside `loadConfig`, until Room's thread wakes it.
    (0, TID_MAIN, 698, 800, S),
    # An idle moment inside the scenario: the main thread sleeps 800..860,
    # and only 845..850 of it has nothing open below the anchor — the rest is
    # covered by AppStart's children (the GC lock contention, Steady_heavy,
    # the binder reply). anr_risk must break its stretch there — the looper
    # reached the queue, and a pending event would have been served. The
    # anchor `AppStart` spans right across it at depth 0, which is why that
    # depth is not evidence of anything.
    (0, TID_MAIN, 860, 1086, S),
    # Asleep 1086..1098 inside `readSession`, until Room's thread wakes it
    # again.
    (0, TID_MAIN, 1098, 1300, S),

    # StuckForever: 10 ms on a CPU and then blocked for good. Enough to give
    # the thread a place in the schedule and far too little to interest
    # uninstrumented_cpu.
    (5, TID_STUCK, 1040, 1050, S),

    # uninstrumented_cpu: 300 ms of Running, zero slices → fires
    (1, TID_WORKER, 200, 350, S),
    (1, TID_WORKER, 400, 550, S),

    # HeapTaskDaemon: 100 ms Running against 80 ms of slices = 80% coverage.
    # Must not land in the blind spots even though it clears the Running bar.
    (2, TID_HEAP, 700, 800, S),

    # runnable_starvation: Running, preempted for 50 ms (state R), Running again
    (3, TID_OKHTTP, 600, 620, R),
    (3, TID_OKHTTP, 670, 680, S),

    # WellInstrumented: 200 ms Running against 180 ms of slices
    (4, TID_INSTR, 200, 400, S),

    # BlockingIO-1: the blocking_io_wait slice spans 200..500, but the thread is
    # on CPU only from 200..260. The later 100 ms of Running is outside slices.
    (6, TID_BLOCKED, 200, 260, S),
    (6, TID_BLOCKED, 600, 700, S),

    # SeedWorker: 200 ms of Running sitting entirely inside `stage_first`,
    # which is a depth-0 slice — so its coverage is complete and
    # `uninstrumented_cpu` has nothing to say about it. The thread is here for
    # `repeated_work`, and a thread planted for one detector must not turn up
    # in another's answer.
    (7, TID_SEED, 400, 600, S),

    # LockWaiter: 10 ms on a CPU, enough to give the thread a place in the
    # schedule and far too little to interest uninstrumented_cpu. It spends
    # the scenario blocked, which is what its slices say.
    (8, TID_LOCKED, 200, 210, S),

    # io_wait: DiskWaiter runs briefly and then the kernel parks it three
    # times waiting for a block device — 150 + 90 + 60 = 300 ms of the window
    # in state D. Nothing else in the fixture can see this: there is no slice,
    # no CPU time, and `uninstrumented_cpu` is silent by construction because
    # a thread waiting on the disk burns nothing.
    #
    # On CPU 8, at the same 1 GHz as CPU 1: the worker holds CPU 1 over
    # 200..350 and 400..550, and one core runs one thread at a time.
    (8, TID_DISK, 150, 160, D),
    (8, TID_DISK, 310, 320, D),
    (8, TID_DISK, 410, 420, D),
    (8, TID_DISK, 480, 490, S),

    # Negative control: OtherBlocked spends 400 ms in the same D state, and
    # the kernel does NOT call it io_wait. Uninterruptible sleep is not the
    # signal — the disk is. A detector matching on the state alone would
    # report this thread as waiting for a disk it never touched.
    (2, TID_DISK_BG, 200, 210, D),
    (2, TID_DISK_BG, 610, 620, S),

    # Room's two disk threads, each on a CPU just long enough to wake the
    # main thread (WAKINGS).
    (8, TID_ROOM_1, 695, 698, S),
    (8, TID_ROOM_0, 857, 860, S),
    (8, TID_ROOM_0, 1094, 1098, S),

    # The JIT's thread, on a CPU only after the window: its slices need a
    # thread the trace knows, and its CPU time would move the window's clock.
    (7, TID_JIT, 1300, 1301, S),
    # NativeLoader the same way: on a CPU only after the window, so that its
    # slice and its wakeups need not move the window's clock.
    (7, TID_LOADER, 1302, 1303, S),

    # the foreign process
    (5, OTHER_PID, 200, 700, S),
]

# Who woke whom: (ms the wakee is back on its CPU, waker_tid, wakee_tid).
# `sched_waking`, emitted on the waker's CPU while it runs, a nanosecond before
# the wakee runs: trace_processor puts the waker on the state the woken
# thread enters, the one after its sleep, and a real wait for the CPU there
# would be `runnable_starvation`'s, which this fixture keeps for its own case.
WAKINGS = [
    (698, TID_ROOM_1, TID_MAIN),
    # The main thread out of the kernel: the disk (260) and the app's dlopen
    # (380) by NativeLoader, and the short one (386) by another process.
    (260, TID_LOADER, TID_MAIN),
    (380, TID_LOADER, TID_MAIN),
    (386, OTHER_PID, TID_MAIN),
    (860, TID_ROOM_0, TID_MAIN),
    (1098, TID_ROOM_0, TID_MAIN),
]

# Which sleeps the kernel blamed on a block device: (tid, at_ms, io_wait).
#
# Emitted as `sched/sched_blocked_reason` at the moment the thread leaves the
# CPU, which is where a real kernel writes it. The `caller` address is
# deliberately absent: on a production build /proc/kallsyms cannot be read, so
# `blocked_function` is NULL for every interval — measured on an SM-A515F,
# 6683 of 6683 — and the fixture reproduces the phone rather than the ideal.
BLOCKED_REASON = [
    (TID_MAIN, 200, 1),
    (TID_MAIN, 360, 0),
    (TID_MAIN, 384, 0),
    (TID_DISK, 160, 1),
    (TID_DISK, 320, 1),
    (TID_DISK, 420, 1),
    (TID_DISK_BG, 210, 0),
]

# --- the platform state ----------------------------------------------------
#
# Not a detector's problem: nothing here fires anything. These are the numbers
# every duration in the report is conditional on, and the fixture plants them
# so that the arithmetic which weights them has a known answer.
#
# (cpu, at_ms, khz). Three things are planted deliberately:
#
#   * the opening samples sit at ms 0, BEFORE the window opens at 100. A
#     reader that filters samples by the window first would find no frequency
#     for the start of the scenario and report the whole run unmeasured;
#   * CPU 0 doubles at ms 600, mid-window, and CPU 0 is where the main thread
#     spends 875 of its ms in the window. The weighted mean has to move with it;
#   * CPU 9 sits at 300 MHz and nothing of ours ever runs there. It is the
#     negative control for the weighting: a plain average across CPU tracks
#     would drag the answer down to 930 MHz and report a minimum of 300, and
#     neither number would be about this app.
CPU_FREQ = [
    *[(cpu, 0, 1_000_000) for cpu in range(9)],
    (0, 600, 2_000_000),
    (9, 0, 300_000),
]

# The cores as `linux.system_info` describes them at the head of a recording
# (#1022): (cpus, the frequencies each can run at in kHz, capacity). Three
# kinds, as on a phone with one fast core: trace_processor groups the cores
# by their frequencies and names the groups little, medium and big. The main
# thread's 875 ms in the window are on CPU 0, a little one; the app's
# threads on CPUs 4 to 7 are its medium share and those on 8 and 9 its big.
TOPOLOGY = [
    (range(0, 4), (300_000, 1_000_000, 1_800_000), 250),
    (range(4, 8), (710_400, 1_500_000, 2_400_000), 780),
    (range(8, 10), (844_800, 1_900_000, 2_840_000), 1024),
]

# (at_ms, zone, milli_celsius). The last one is outside the window [100, 1105]
# and must not reach the report: a device that got hot after the scenario says
# nothing about the scenario.
THERMAL = [
    (200, "cpu-therm", 45_000),
    (700, "cpu-therm", 61_500),
    (1200, "cpu-therm", 80_000),
]

# (at_ms, device, level). A cooling device that is present and idle is the
# point: `throttled` has to read false here. The kernel took nothing away
# during the window, and it took capacity away only afterwards.
COOLING = [
    (200, "thermal-cpufreq-0", 0),
    (900, "thermal-cpufreq-0", 0),
    (1200, "thermal-cpufreq-0", 3),
]

# (at_ms, MemAvailable_kb, pgmajfault_total). Polled once a second on a real
# device; here the samples are placed by hand so the window holds two of them
# and the third falls outside it. Major faults are a running total, so what
# the window costs is the difference across it: 250.
SYS_STATS = [
    (200, 2_000_000, 1_000),
    (900, 1_500_000, 1_250),
    (1200, 100_000, 9_999),
]

# --- callstack samples -----------------------------------------------------
#
# What `runner.sampling` records: Perfetto's linux.perf, the samples on a
# sequence of their own with their frames interned, and the recording's own
# config at the head of the trace, which is where the rate is read from.
#
# The report counts this process's samples inside the window and how many of
# them came with a stack: 46 and 44. `uninstrumented_cpu` reads them again, for
# what ran in its two blind spots. The rest is there to be left out:
#
#   * DefaultDispatcher-worker-1 is sampled at 100 Hz through both of its
#     stretches on a CPU, [200, 350] and [400, 550]: 30 samples. The first two
#     arrive without a stack, the way a new process's first samples do while
#     the sampler is still opening its memory. The other 28 are five kinds of
#     stack, WORKER_STACKS below;
#   * BlockingIO-1 is sampled through both of its stretches too: six in
#     [200, 260], inside `blocking_io_wait` and so no blind spot's, and ten in
#     [600, 700], after the slice closed;
#   * the main thread is sampled at 60 and 80 ms, before the window opens,
#     and at 1150 and 1200, after it closes;
#   * com.other.app is sampled inside the window, on the core nothing of ours
#     runs on, and without a stack: every app that is not profileable comes
#     back that way.
#
# (cpu, pid, tid, at_ms, stack) — the stack by its key in SAMPLE_STACKS, None
# for a sample that came without one.
SAMPLING_HZ = 100

# The files the frames come from. On a device the app's own code comes back
# by name, interpreted, JIT-compiled or ahead of time; the framework's,
# compiled into the boot image, comes back with no name at all, and the
# unwinder often stops in it. The app's path is the shape Android gives an
# install, and trace_processor reads the package out of it: that is how the
# build's mapping finds the frames it renames.
APP_CODE = ("/data/app/~~4P0Sh9WdPWBQZ7Lr3ihzDQ==/"
            "com.example.app-9QUkqHeqXmFKvBz0ZQ-Fhw==/oat/arm64/base.odex")
FRAMEWORK = "/system/framework/arm64/boot-framework.oat"
LIBC = "/apex/com.android.runtime/lib64/bionic/libc.so"
LIBART = "/apex/com.android.art/lib64/libart.so"
LIBZ = "/system/lib64/libz.so"

# A worker's stack from where its thread began, root first: bionic's thread
# start, Thread.run from the framework, then the pool's own loop, which the
# app ships in its own code.
_POOL = [("__start_thread", LIBC), (None, FRAMEWORK),
         ("kotlinx.coroutines.scheduling.CoroutineScheduler$Worker.run", APP_CODE),
         ("kotlinx.coroutines.DispatchedTask.run", APP_CODE)]

# Root first, as a callstack lists its frames: (function, file), and None for a
# function the unwinder could not name.
SAMPLE_STACKS = {
    # The project's own code saving through a gzip sink: zlib on top, the
    # sink's method the first one named, and Store.save the nearest of ours.
    "saved": [*_POOL, ("com.example.app.Store.save", APP_CODE),
              ("okio.GzipSink.write", APP_CODE), (None, FRAMEWORK), ("deflate", LIBZ)],
    # The same work with nothing of ours under it, down to the thread's start:
    # a task handed to the pool runs without its caller.
    "pooled": [*_POOL, ("okio.GzipSink.write", APP_CODE), (None, FRAMEWORK),
               ("deflate", LIBZ)],
    # The project's parser, interpreted: ART's helper on top, passed over for
    # the method it was running.
    "interpreted": [*_POOL, ("com.example.app.Store.load", APP_CODE),
                    ("com.example.app.Store.parse", APP_CODE), ("nterp_helper", LIBART)],
    # Cut short: the unwinder stopped in the framework's unnamed code, and
    # what is left is the collector's read barrier, mangled as C++ names come.
    "cut": [(None, FRAMEWORK), ("_ZN3art11ReadBarrier4MarkEPNS_6mirror6ObjectE", LIBART)],
    # Nothing named at all.
    "unnamed": [(None, FRAMEWORK)],
    # BlockingIO-1 inside its slice, and after it.
    "inside": [("__start_thread", LIBC), (None, FRAMEWORK),
               ("com.example.app.Disk.readSync", APP_CODE)],
    "after": [("__start_thread", LIBC), (None, FRAMEWORK),
              ("com.example.app.Disk.checksum", APP_CODE)],
    # The main thread, outside the window.
    "main": [(None, FRAMEWORK), ("com.example.app.Store.load", APP_CODE)],
    # Only where a check asks for them (`build`'s `worker` and `main`): a
    # task the pool runs for the first time, and the main thread inside the
    # window, loading the store and saving it under the activity's onCreate.
    "compacted": [*_POOL, ("com.example.app.Store.compact", APP_CODE)],
    "main_load": [(None, FRAMEWORK), ("com.example.app.MainActivity.onCreate", APP_CODE),
                  ("com.example.app.Store.load", APP_CODE)],
    "main_save": [(None, FRAMEWORK), ("com.example.app.MainActivity.onCreate", APP_CODE),
                  ("com.example.app.Store.save", APP_CODE)],
}

# What the worker's 28 stacks are. What ran: GzipSink.write 15,
# ReadBarrier::Mark 6, Store.parse 5, the unnamed framework 2. Nearest of ours:
# Store.save 10, cut short 8, Store.parse 5, none on a whole stack 5.
WORKER_STACKS = (["saved"] * 10 + ["cut"] * 6 + ["pooled"] * 5
                 + ["interpreted"] * 5 + ["unnamed"] * 2)

# --- a minified build --------------------------------------------------------
#
# The same samples from a build R8 minified: the app's methods and those of
# the libraries it ships come back with the names R8 gave them. `MAPPING` is
# the build's `mapping.txt`, which names them back. Two methods of Disk got one
# minified name, as overloads do, and come back as both. `OTHER_MAPPING` is
# another build's: it renames the one frame it happens to match, wrongly, and
# misses the rest.
MINIFIED = {
    "com.example.app.Store.save": "a.b.c",
    "com.example.app.Store.load": "a.b.d",
    "com.example.app.Store.parse": "a.b.e",
    "com.example.app.Disk.checksum": "a.f.c",
    "com.example.app.Disk.readSync": "a.f.d",
    "okio.GzipSink.write": "b.c.a",
    "kotlinx.coroutines.DispatchedTask.run": "c.a.run",
    "kotlinx.coroutines.scheduling.CoroutineScheduler$Worker.run": "c.b$a.run",
}

MAPPING = """\
# compiler: R8
# compiler_version: 8.5.35
# min_api: 24
# pg_map_id: 3f9a2c1
com.example.app.Store -> a.b:
# {"id":"sourceFile","fileName":"Store.kt"}
    1:6:void save(java.lang.String):22:27 -> c
    7:9:void save(java.lang.String):30:32 -> c
    1:4:java.util.List load():40:43 -> d
    1:8:com.example.app.Model parse(java.lang.String):60:67 -> e
    java.lang.String path -> f
com.example.app.Disk -> a.f:
# {"id":"sourceFile","fileName":"Disk.kt"}
    1:3:long checksum(java.io.File):12:14 -> c
    4:4:long checksumLegacy(java.io.File):30:30 -> c
    1:2:byte[] readSync(java.io.File):20:21 -> d
okio.GzipSink -> b.c:
    1:20:void write(okio.Buffer,long):70:89 -> a
kotlinx.coroutines.DispatchedTask -> c.a:
    1:30:void run():90:119 -> run
kotlinx.coroutines.scheduling.CoroutineScheduler$Worker -> c.b$a:
    1:40:void run():700:739 -> run
"""

OTHER_MAPPING = """\
# compiler: R8
# pg_map_id: 77d01e5
com.example.app.Cache -> a.b:
    1:5:void evict(int):12:16 -> c
com.example.app.Store -> a.g:
    1:6:void save(java.lang.String):22:27 -> a
"""

# A benchmark build is often installed under a suffix of its own while its
# code stays in the release's package, the one `project.package` names. The
# same minified samples, from files the device installed as `BENCHMARK`.
BENCHMARK = "com.example.app.benchmark"

SAMPLES = [
    *[(1, APP_PID, TID_WORKER, at, None) for at in (205, 215)],
    *[(1, APP_PID, TID_WORKER, at, stack) for at, stack in zip(
        [*range(225, 350, 10), *range(405, 550, 10)], WORKER_STACKS, strict=True)],
    *[(6, APP_PID, TID_BLOCKED, at, "inside") for at in range(205, 260, 10)],
    *[(6, APP_PID, TID_BLOCKED, at, "after") for at in range(605, 700, 10)],
    *[(0, APP_PID, TID_MAIN, at, "main") for at in (60, 80, 1150, 1200)],
    *[(9, OTHER_PID, OTHER_PID, at, None) for at in (300, 500, 700)],
]


# Where the main thread's samples inside the window begin, when a check asks
# for them (`build`'s `main`): one every 10 ms from here, inside the window
# and on the main thread's core.
MAIN_SAMPLED_FROM = 400


def _sampled(worker: tuple[str, ...] | None, main: tuple[str, ...]) -> list:
    """`SAMPLES`, the worker's 28 stacks in the order `worker` gives them,
    and the main thread's `main` inside the window after them."""
    out = list(SAMPLES)
    if worker is not None:
        if len(worker) != len(WORKER_STACKS):
            raise ValueError(f"the worker has {len(WORKER_STACKS)} stacks, not {len(worker)}")
        given = iter(worker)
        out = [(cpu, pid, tid, at, next(given) if tid == TID_WORKER and stack else stack)
               for cpu, pid, tid, at, stack in out]
    out += [(0, APP_PID, TID_MAIN, MAIN_SAMPLED_FROM + 10 * i, stack)
            for i, stack in enumerate(main)]
    return out


def _flatten(slices, out, seq):
    """Unrolls the slice tree into B/E events with correct nesting.

    A duration of None means the slice never ends: the begin event is written
    and no end event follows, which is what a trace looks like when the thing
    was still happening when recording stopped. trace_processor gives such a
    slice `dur = -1`, and reading that as zero is how the longest block in a
    trace becomes invisible.
    """
    for name, start, dur, children in slices:
        out.append((ms(start), next(seq), "B", name))
        _flatten(children, out, seq)
        if dur is not None:
            out.append((ms(start + dur), next(seq), "E", name))
    return out


def _without_composables(slices):
    """The slice tree with every composable's call left out, and what is under it.

    The shape `runtime-tracing` writes — `Name (File.kt:line)`, under a
    `Compose:recompose` — which is the `composables` detector's own mask.
    What a recording without composable names looks like: the passes that
    composed them stay, and nothing names what they composed.
    """
    return [(name, start, dur, _without_composables(children))
            for name, start, dur, children in slices
            if name != "Compose:recompose"
            and not fnmatch.fnmatchcase(name, COMPOSABLE_MASK)]


def _without_compose(slices):
    """The slice tree of a build with no Compose in it: no section of the
    Compose runtime's (`COMPOSE_SECTIONS`, needs.py's) and nothing under one,
    and no composable's call either."""
    from .needs import COMPOSE_SECTIONS
    return [(name, start, dur, _without_compose(children))
            for name, start, dur, children in slices
            if not any(fnmatch.fnmatchcase(name, g) for g in COMPOSE_SECTIONS)
            and not fnmatch.fnmatchcase(name, COMPOSABLE_MASK)]


# The mask `composables` reads a composable's call by.
COMPOSABLE_MASK = "* ([A-Za-z]*.kt:[0-9]*)"


def _split_composables(slices) -> tuple[list, list]:
    """The slice tree parted in two, as Compose 1.13 records it: the system
    trace's slices with no composable among them, and the composables' calls,
    each with the calls under it, on their own.

    What else was under a composable stays in the first, where its parent
    was; a composable under something else is one of the second's roots.
    """
    kept: list = []
    calls: list = []
    for name, start, dur, children in slices:
        rest, inner = _split_composables(children)
        if fnmatch.fnmatchcase(name, COMPOSABLE_MASK):
            kept.extend(rest)
            calls.append((name, start, dur, inner))
        else:
            kept.append((name, start, dur, rest))
            calls.extend(inner)
    return kept, calls


# What recomposition tracing writes on the app's own track (#1386, #1387).
#
# Its causes, in ms after the app's first composable: a state written or a
# scope invalidated, an instant each, with the stack that did it and the
# flows to the recompose groups it set off. A stack is listed as Compose
# hands it, `Exception().stackTrace`, innermost frame first; trace_processor
# stores it root first, so depth 0 is the innermost frame.
#
# A state's name carries its `toString()`, which can be what the app shows:
# a person's name and a PIN in the first, a shopping list in the second,
# shaped like a class (`Groceries(milk, eggs)`) without being one. Nothing
# may print either.
_NOTIFY = ("androidx.compose.runtime.snapshots.SnapshotKt.notifyWrite", "Snapshot.kt", 2140)
_SET = ("androidx.compose.runtime.SnapshotMutableStateImpl.setValue", "SnapshotState.kt", 141)
_EMIT = ("androidx.lifecycle.compose.FlowExtKt$collectAsStateWithLifecycle$1$1$1$1.emit",
         "FlowExt.kt", 179)
_COLLECT = ("kotlinx.coroutines.flow.StateFlowImpl.collect", "StateFlow.kt", 396)
RECOMPOSED = [
    # Written by the app's own code: its innermost frame of the app's names
    # the row, the screen's lambda further out does not.
    (0.1, "State write of MutableState(value=Profile(name=Jane Roe, pin=4242))@4f1a2b",
     [_NOTIFY, _SET,
      ("com.example.app.ui.ProfileViewModel.rename", "ProfileViewModel.kt", 41),
      ("com.example.app.ui.ProfileScreenKt.ProfileScreen$lambda$1", "ProfileScreen.kt", 77),
      ("android.view.Choreographer.doFrame", "Choreographer.java", 1012)],
     [1, 2, 3]),
    # Through a library's collector, twice from the same frame: one value
    # names no type, the other does, and they are two rows.
    (0.2, "State write of MutableState(value=Groceries(milk, eggs))@77aa01",
     [_NOTIFY, _SET, _EMIT, _COLLECT], [4]),
    (0.3, "State write of MutableState(value=ScreenState(loading=false))@77aa02",
     [_NOTIFY, _SET, _EMIT, _COLLECT], [6]),
    (0.4, "Direct invalidation",
     [("androidx.compose.runtime.RecomposeScopeImpl.invalidate", "RecomposeScopeImpl.kt", 230),
      ("com.example.app.ui.FeedScreenKt.FeedItem$lambda$0", "FeedScreen.kt", 57)],
     [5]),
]
# The groups they set off, in ms of the trace, after `Screen.firstFrame` has
# closed the window: a cold start's first recomposition comes after its first
# frame. Each holds the composable it ran again; the second is nested in the
# first, and the third was set off by three writes.
RECOMPOSE_GROUPS = [
    ("Recompose group", 1200, 6, [
        ("com.example.app.ui.ProfileCard (Profile.kt:20)", 1200.5, 2, []),
        ("Recompose group", 1203, 2, [
            ("com.example.app.ui.ProfileName (Profile.kt:31)", 1203.2, 1, [])]),
    ]),
    ("Recompose group", 1300, 3, [
        ("com.example.app.ui.ProfileCard (Profile.kt:20)", 1300.5, 1.5, [])]),
    ("Recompose group", 1400, 4, [
        ("com.example.app.ui.FeedItem (FeedScreen.kt:50)", 1400.5, 2.5, [])]),
]
# The flows each group ends, by the ms it starts at.
RECOMPOSE_FLOWS = {1200: [1], 1203: [2], 1300: [3, 4, 6], 1400: [5]}

# The app's own trace's sequence and its main thread's track.
IN_PROCESS_SEQUENCE = 4000
IN_PROCESS_TRACK = 4100_0001


def in_process_track(builder, pid: int, tid: int, slices,
                     category: str = "androidx.compose", instants=(),
                     flows_into: dict | None = None) -> None:
    """`slices` on a track of the app's own, as Tracing 2.0 writes it.

    `runtime-tracing` 1.13 and on names composables through
    `androidx.tracing:tracing-wire`: a trace the app keeps itself and flushes
    to a file, opened beside the system trace as one `.zip`. Its thread's
    track descriptor says `disallow_merging_with_system_tracks`, so
    trace_processor gives the thread a second track for these, beside the
    one its atrace slices are on: the same thread, the same clock, and no
    slice of one track the parent of a slice of the other (#1382). One
    sequence here, as in the app's file; the times are the slices' own.

    `instants` are events of no length on the same track, as recomposition
    tracing writes its state writes and invalidations (#1386): `(ms, name)`,
    or `(ms, name, stack, flows)` with the stack as `(function, file, line)`
    innermost first and the ids of the flows it starts (#1387).
    `flows_into` gives a slice starting at that ms the flows it ends.
    """
    flows_into = flows_into or {}
    head = builder.add_packet()
    head.trusted_packet_sequence_id = IN_PROCESS_SEQUENCE
    track = head.track_descriptor
    track.uuid = IN_PROCESS_TRACK
    track.thread.pid = pid
    track.thread.tid = tid
    track.disallow_merging_with_system_tracks = True
    order = iter(range(10**9))
    ending = {ms(at): ids for at, ids in flows_into.items()}
    events = [(ts, n, kind, name, (), ending.get(ts, []) if kind == "B" else [])
              for ts, n, kind, name in _flatten(slices, [], order)]
    for at, name, *more in instants:
        stack, flows = more if more else ((), ())
        events.append((ms(at), next(order), "I", name, stack, flows))
    events.sort(key=lambda e: (e[0], e[1]))
    for ts, _order, kind, name, stack, flows in events:
        packet = builder.add_packet()
        packet.trusted_packet_sequence_id = IN_PROCESS_SEQUENCE
        packet.timestamp = ts
        event = packet.track_event
        event.track_uuid = IN_PROCESS_TRACK
        if kind in ("B", "I"):
            event.type = (pb.TrackEvent.TYPE_SLICE_BEGIN if kind == "B"
                          else pb.TrackEvent.TYPE_INSTANT)
            event.name = name
            event.categories.append(category)
            for function, file, line in stack:
                frame = event.callstack.frames.add()
                frame.function_name, frame.source_file, frame.line_number = function, file, line
            if kind == "I":
                event.flow_ids.extend(flows)
            else:
                event.terminating_flow_ids.extend(flows)
        else:
            event.type = pb.TrackEvent.TYPE_SLICE_END


# The name Android's `record_recomposition_trace.py` gives the system trace
# in the `.zip` it writes, and the app's own trace's beside it.
SYSTEM_MEMBER = "system_trace.pftrace"
IN_PROCESS_MEMBER = "in_process_0_perfetto-2026-12-03-12-34-51-0.perfetto-trace"


def recomposition_zip(system: bytes) -> bytes:
    """`system` zipped with a trace of the app's own, as Android's
    `record_recomposition_trace.py` writes a recording of Compose 1.13 and on:
    one composable's call, on the app's own track (`in_process_track`), in a
    file with no clock snapshot of its own. trace_processor reads the two as
    one trace, and keeps none of the system trace's wall clock (#1383)."""
    import io
    import zipfile
    builder = TraceProtoBuilder()
    in_process_track(builder, APP_PID, APP_PID,
                     [(f"{APP_NAME}.ui.Screen (Screen.kt:12)", 100, 4, [])])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(IN_PROCESS_MEMBER, builder.serialize())
        z.writestr(SYSTEM_MEMBER, system)
    return out.getvalue()


def _span(builder, cookies, kind, start_ms, dur_ms, **fields) -> None:
    """One timeline entry: a start event, then FrameEnd on the same cookie.

    Duration is not a field. The parser derives it from the gap between the
    start packet and the FrameEnd carrying the same cookie, which is why every
    frame costs two packets per timeline and why cookies must be unique across
    the whole trace.
    """
    cookie = next(cookies)
    packet = builder.add_packet()
    packet.timestamp = ms(start_ms)
    event = getattr(_frame_timeline(packet), kind)
    event.cookie = cookie
    for key, value in fields.items():
        setattr(event, key, value)

    packet = builder.add_packet()
    packet.timestamp = ms(start_ms + dur_ms)
    _frame_timeline(packet).frame_end.cookie = cookie


def _frames(builder, app_frames=APP_FRAMES, surface_frames=()) -> None:
    """The frame timeline: expected and actual, for three processes, and the
    app's `SurfaceView` when it is given frames there (`SURFACE_FRAMES`)."""
    cookies = iter(range(10**5, 10**6))

    for frames, pid, layer in ((app_frames, APP_PID, LAYER),
                               (surface_frames, APP_PID, f"TX - {SURFACE_LAYER}"),
                               (OTHER_FRAMES, OTHER_PID, OTHER_LAYER)):
        # An optional sixth field: how late the actual frame started after
        # the expected one; and a seventh, `DROPPED`, for a frame never shown.
        for token, start, expected_ms, actual_ms, jank, *rest in frames:
            late, shown = (rest + [0, None])[:2]
            surface = dict(token=token, display_frame_token=token + 1000,
                           pid=pid, layer_name=layer)
            _span(builder, cookies, "expected_surface_frame_start",
                  start, expected_ms, **surface)
            _span(builder, cookies, "actual_surface_frame_start",
                  start + late, actual_ms, **surface, jank_type=jank,
                  present_type=(FT.PRESENT_DROPPED if shown == DROPPED
                                else FT.PRESENT_ON_TIME if jank == FT.JANK_NONE
                                else FT.PRESENT_LATE),
                  on_time_finish=(jank == FT.JANK_NONE),
                  gpu_composition=False, prediction_type=FT.PREDICTION_VALID)

    for token, start, expected_ms, actual_ms, jank in SF_FRAMES:
        _span(builder, cookies, "expected_display_frame_start",
              start, expected_ms, token=token, pid=SF_PID)
        _span(builder, cookies, "actual_display_frame_start",
              start, actual_ms, token=token, pid=SF_PID, jank_type=jank,
              present_type=FT.PRESENT_LATE, on_time_finish=False,
              gpu_composition=False, prediction_type=FT.PREDICTION_VALID)


def _samples(builder, arrived: bool = True, minified: bool = False,
             installed: str | None = None, worker: tuple[str, ...] | None = None,
             main: tuple[str, ...] = ()) -> None:
    """Callstack sampling: what the sampler wrote. The config that asked for it
    is `config`'s.

    `arrived=False` writes nothing — a recording that asked for samples on a
    device whose sampler never ran. `minified` writes the frames under the
    names R8 gave them, `MINIFIED`. `installed` is the package the app's code
    was installed under, when it is not `APP_NAME`. `worker` and `main` are
    `build`'s.
    """
    if not arrived:
        return
    app = APP_CODE.replace(f"/{APP_NAME}-", f"/{installed}-") if installed else APP_CODE
    stacks = {key: [(name, app if path == APP_CODE else path) for name, path in stack]
              for key, stack in SAMPLE_STACKS.items()}

    # The sequence opens the way traced_perf opens it: state cleared, the
    # defaults it samples with, and the files, names, frames and stacks every
    # sample below refers to.
    packet = builder.add_packet()
    packet.trusted_packet_sequence_id = 3000
    packet.sequence_flags = pb.TracePacket.SEQ_INCREMENTAL_STATE_CLEARED
    packet.trace_packet_defaults.perf_sample_defaults.timebase.frequency = SAMPLING_HZ
    interned = packet.interned_data

    files = {path: iid for iid, path in enumerate(dict.fromkeys(
        path for stack in stacks.values() for _, path in stack), start=1)}
    for path, iid in files.items():
        string = interned.mapping_paths.add()
        string.iid, string.str = iid, path.encode()
        mapping = interned.mappings.add()
        mapping.iid = iid
        mapping.start, mapping.end = iid * 0x100000, (iid + 1) * 0x100000
        mapping.path_string_ids.append(iid)

    # A frame with no name is written without one, which is how the sampler
    # writes a function it could not symbolize.
    frames: dict[tuple[str | None, str], int] = {}
    names: dict[str, int] = {}
    for stack in stacks.values():
        for name, path in stack:
            if (name, path) in frames:
                continue
            iid = frames[(name, path)] = len(frames) + 1
            frame = interned.frames.add()
            frame.iid, frame.mapping_id, frame.rel_pc = iid, files[path], 0x100 * iid
            if name is not None:
                if name not in names:
                    names[name] = len(names) + 1
                    function = interned.function_names.add()
                    written = MINIFIED.get(name, name) if minified else name
                    function.iid, function.str = names[name], written.encode()
                frame.function_name_id = names[name]

    callstacks: dict[str, int] = {}
    for iid, (key, stack) in enumerate(stacks.items(), start=1):
        callstack = interned.callstacks.add()
        callstack.iid = callstacks[key] = iid
        callstack.frame_ids.extend(frames[frame] for frame in stack)

    for cpu, pid, tid, at, stack in (SAMPLES if worker is None and not main
                                     else _sampled(worker, main)):
        packet = builder.add_packet()
        packet.trusted_packet_sequence_id = 3000
        packet.timestamp = ms(at)
        sample = packet.perf_sample
        sample.cpu, sample.pid, sample.tid = cpu, pid, tid
        sample.cpu_mode = pb.Profiling.MODE_USER
        if stack is not None:
            sample.callstack_iid = callstacks[stack]
        else:
            # What traced_perf writes for a sample it could not unwind: the
            # sample, without its stack, and why.
            sample.sample_skipped_reason = pb.PerfSample.PROFILER_SKIP_READ_STAGE



# --- the ANR the system recorded -------------------------------------------
#
# Not written by the app. When ActivityManager declares an ANR it writes two
# atrace counters from system_server under the ActivityManager tag — the `am`
# category, which `echolot collect` asks for — and the stdlib module reads the
# ANR out of those. So the fixture has to carry a system_server, and the shape
# of the two names is the whole contract:
#
#   ErrorId:<process> <pid>#<uuid>
#   Subject(for ErrorId <uuid>):<subject>
#
# Placed AFTER the window on purpose. That is where a real one lands: the
# system waits five seconds before declaring anything, and a cold start's
# window closes at the first frame. A detector clipped to the window would
# find nothing in almost every trace that contains an ANR, which is why this
# one is not, and this is the case that proves it.

SS_PID = 1200
SS_NAME = "system_server"
# A binder thread, which answers one of the main thread's calls (BINDER_CALLS).
SS_BINDER_TID = 1215
SS_THREADS = {SS_PID: "system_server", SS_BINDER_TID: "binder:1200_2"}

# --- who answered the app's calls, and what the collector freed ---------------
#
# The main thread's synchronous transactions, as the binder driver writes them
# under `binder_driver`: the caller's `binder_transaction` and, on the thread
# that answers, its `binder_transaction_received`; then the answer's own pair
# the other way. trace_processor makes them the caller's `binder transaction`
# and the server's `binder reply`, tied by a flow, which `android.binder` reads
# the server off (#514). The first is answered by system_server, which names
# the AIDL method inside its reply as a recording with the `aidl` category
# has it; the second by keystore2, a native daemon named by its path, which
# names none. The 25 ms one is the row; the 3 ms one is in its sum, and alone
# would not be.
#
#   (caller tid, start ms, ms, server pid, server tid, the method's slice)
BINDER_CALLS = [
    (TID_MAIN, 450, 25, SS_PID, SS_BINDER_TID,
     "AIDL::java::IPackageManager::getPackageInfo::server"),
    (TID_MAIN, 480, 3, KS_PID, KS_BINDER_TID, None),
]

# ART's `Heap size (KB)`, an atrace counter of the app's process under
# `dalvik`, around the twenty cycles on HeapTaskDaemon (700 + 5i, 4 ms each):
# 30 MB before a cycle and 18 MB after it, which `android.garbage_collection`
# reads as 12 MB freed. The first cycle comes after a burst, at 64 MB, the
# shape a cold start's first collection has: so a row's heap is the largest
# before any cycle and its freed memory a cycle's average, 13.7 MB.
#
#   (at ms, KB)
HEAP_KB = [(650, 20_000)] + [
    point for i in range(20) for point in (
        (700 + i * 5 - 0.5, 64_000 if i == 0 else 30_000),
        (700 + i * 5 + 4.5, 18_000))
]

# --- the launch, as system_server records it ----------------------------------
#
# What Perfetto's `android_startups` reads on Android 13, as a phone wrote it:
# an async section `launchingActivity#<id>` from the intent to the first frame,
# and an instant `launchingActivity#<id>:completed:<package>` when the frame is
# drawn. The startup's type is the module's own inference: cold, for a main
# thread that ran bindApplication, activityStart and activityResume inside it.
#
# It begins at 40, 60 ms before the scenario's window opens, and ends with the
# window at 1105. The startup is the platform's measure and the window is the
# config's, and the report has to say which is which.
LAUNCH_ID = 1
LAUNCH_AT_MS = 40
LAUNCH_DRAWN_MS = 1105

# `build(launching=...)` only: the same launch as Android 11 writes it, with
# no `launchingActivity#<id>`. system_server's `MetricsLogger` slices open and
# close it, and an async section `launching: <package>` spans it, from which
# `android_startups` takes the package. On a Xiaomi phone with Android 11 the
# section names the package with the launch's time after a colon,
# `LAUNCHING_TIMED`, and `android_startups.package` holds both. The app's
# process is forked inside the launch, 5 ms after it began, as on a cold
# start.
LAUNCHING_TIMED = f"{APP_NAME}:2026-12-05 18:43:52:626"
LAUNCHING_FORKED_MS = 45


def _launching(package: str) -> list[tuple[float, str]]:
    """system_server's atrace lines of a launch as Android 11 writes them,
    `launching: <package>` the section that spans it."""
    return [(LAUNCH_AT_MS, f"B|{SS_PID}|MetricsLogger:launchObserverNotifyIntentStarted"),
            (LAUNCH_AT_MS, f"E|{SS_PID}"),
            (LAUNCH_AT_MS, f"S|{SS_PID}|launching: {package}|0"),
            (LAUNCH_DRAWN_MS, f"F|{SS_PID}|launching: {package}|0"),
            (LAUNCH_DRAWN_MS, f"B|{SS_PID}|MetricsLogger:launchObserverNotifyActivityLaunchFinished"),
            (LAUNCH_DRAWN_MS, f"E|{SS_PID}")]

# --- `reportFullyDrawn()`, for a window that is the launch ----------------------
#
# `build(fully_drawn=...)` only: the default trace is a launch whose app never
# says when its content is there, and a launch window closes at the launch's
# end.
#
# What an Android 13 phone wrote for an app that calls it through androidx,
# after the first frame: two nested slices on the main thread, androidx's and
# the framework's inside it, and ActivityManager's own slice in system_server
# as it takes the call, a little later. `"app"` plants all three, as that
# phone did; `"system_server"` leaves out the app's two, for an Activity that
# writes none; `"early"` is the app's call made before the first frame, which
# must not close the window before the launch has ended. Both moments are
# ones where the main thread is on a CPU with nothing else open: 1099 inside
# `AppStart`, a millisecond before `Screen.firstFrame`, and 1160 between
# `AppStart` and `After_OUTSIDE`.
FULLY_DRAWN_AT_MS = 1160
FULLY_DRAWN_EARLY_MS = 1099
FULLY_DRAWN_MS = 0.4
FULLY_DRAWN_SEEN_AT_MS = 1162.5
FULLY_DRAWN_SEEN_MS = 0.3

# Sets of repeats, one `build(fully_drawn=...)` kind each (#1279). An app
# that calls `reportFullyDrawn()` once its content has loaded races its own
# first frame: on a real phone one repeat in five made the call 1.3 ms before
# that frame, and a build that delayed the frame by 300 ms made it before in
# four of five. `RACED` is such a set, every repeat calls it and one does
# before the first frame; `LATE` the same app with every call after it;
# `SOMETIMES` an app that skips the call in one repeat, a path through its
# start that never reaches it; `NEVER` an app that does not call it at all.
FULLY_DRAWN_RACED = ("app", "early", "app")
FULLY_DRAWN_LATE = ("app", "app", "app")
FULLY_DRAWN_SOMETIMES = ("app", None, "app")
FULLY_DRAWN_NEVER = (None, None, None)

# --- which activity the launch ended on, and a boot receiver ----------------------
#
# `build(activities=...)` and `build(boot=True)` only. An activity's creation
# as Android 12 and on trace it, `performCreate:<class>` on the main thread:
# the first inside `activityStart` at 396.5, the second inside
# `activityResume` at 866, both inside the launch (40–1105). A launch the app
# took on to another activity by itself creates both, the one started first,
# and ends on the second (#909). And `BOOT_COMPLETED`'s receiver, as
# ActivityThread names it, in a gap of the main thread inside `AppStart`
# after `quick_thing`: what Android 15 runs on the first start after a
# force-stop (#910). 4.5 ms, under every detector's threshold.
CREATED_AT_MS = (397.0, 866.5)
CREATED_MS = 1.0
BOOT_RECEIVER = "broadcastReceiveComp: android.intent.action.BOOT_COMPLETED"
BOOT_AT_MS = 410.0
BOOT_MS = 4.5


def _fully_drawn(kind: str) -> tuple[list, list]:
    """The slices of one `reportFullyDrawn()` call: the app's, and system_server's."""
    at = FULLY_DRAWN_EARLY_MS if kind == "early" else FULLY_DRAWN_AT_MS
    app = [] if kind == "system_server" else [
        ("reportFullyDrawn() for ComponentActivity", at, FULLY_DRAWN_MS, [
            (f"reportFullyDrawn() for {{{APP_NAME}/{APP_NAME}.MainActivity}}",
             at + 0.1, 0.2, []),
        ]),
    ]
    seen = [(f"ActivityManager:ReportingFullyDrawn {APP_NAME}",
             at + FULLY_DRAWN_SEEN_AT_MS - FULLY_DRAWN_AT_MS, FULLY_DRAWN_SEEN_MS, [])]
    return app, seen

ANR_UUID = "0123abcd-1111-2222-3333-444455556666"
ANR_SUBJECT = "Input dispatching timed out (fixture)"
ANR_AT_MS = 1300

# Negative control: another application froze too. It is not our process and
# has no business in our report.
OTHER_UUID = "9999ffff-8888-7777-6666-555544443333"

# The counter's name comes in two shapes and both are here, because the pid is
# in only one of them:
#
#   ErrorId:<process> <pid>#<uuid>     the stdlib reads the pid out of this
#   ErrorId:<process>#<uuid>           and has nothing to read in this
#
# Ours is written in the second, which is what an Android 13 phone actually
# produced. On it the stdlib returns no pid and no upid, so a detector joining
# on either matches nothing — a real ANR sat in a real trace, parsed correctly,
# and went unreported. The process name is what identifies it, and this is the
# fixture that says so.
ANR_COUNTERS = [
    (ANR_AT_MS, f"ErrorId:{APP_NAME}#{ANR_UUID}"),
    (ANR_AT_MS, f"Subject(for ErrorId {ANR_UUID}):{ANR_SUBJECT}"),
    # The negative control is written in the other shape, so the pid path is
    # exercised too — and has to exclude it just the same.
    (ANR_AT_MS + 40, f"ErrorId:{OTHER_NAME} {OTHER_PID}#{OTHER_UUID}"),
    (ANR_AT_MS + 40,
     f"Subject(for ErrorId {OTHER_UUID}):Input dispatching timed out (other app)"),
]


# --- a crowded variant: who held the main thread's core ------------------------
#
# `build(crowded=True)` only; the default trace keeps the main thread off the
# CPU queue, and its budget's `waiting_for_cpu` is pinned at zero.
#
# The main thread is preempted at 400 ms and back on CPU 0 at 430. Meanwhile
# CPU 0 runs a thread of the app for 18 ms and another process's for 8, and
# stands idle for the last 4: `runnable_starvation`'s main-thread row says
# the app held the core 60%, other processes 27%, nobody 13%. Twelve more
# threads of the app queue at once from 880 ms on CPU 9 — more threads ready
# than the trace has cores — for `window.crowding`.
TID_CROWD = 4214
OTHER_WORKER = 5001
CROWD_TIDS = [4220 + i for i in range(12)]


def _crowded(sched: list, threads: dict, other_threads: dict) -> tuple[list, dict, dict]:
    sched = [row for row in sched if row != (0, TID_MAIN, 386, 600, S)]
    sched += [
        (0, TID_MAIN, 386, 400, R),
        (0, TID_CROWD, 400, 418, S),
        (0, OTHER_WORKER, 418, 426, S),
        (0, TID_MAIN, 430, 600, S),
    ]
    # Each runs a millisecond and is preempted, then runs again a millisecond
    # once all twelve have queued.
    for i, tid in enumerate(CROWD_TIDS):
        sched.append((9, tid, 880 + i, 881 + i, R))
    for i, tid in enumerate(CROWD_TIDS):
        sched.append((9, tid, 950 + i, 951 + i, S))
    threads = {**threads, TID_CROWD: "CrowdWorker",
               **{tid: f"Crowd-{i}" for i, tid in enumerate(CROWD_TIDS)}}
    other_threads = {**other_threads, OTHER_WORKER: "OtherWorker"}
    return sched, threads, other_threads


# --- the processes that draw the app, busy -------------------------------------
#
# `build(drawing=True)` only. On a quiet phone a cold start keeps SurfaceFlinger
# and system_server busy: 17.6% and 12.2% of the CPUs' time of Wikipedia's on
# an SM-F711B (#914). Here every stretch of the window [100, 1105] that a CPU
# stands idle in goes to a thread of one of them, SurfaceFlinger's on the even
# CPUs and system_server's on the odd: other processes take most of the CPUs,
# and none of it is load anybody could close.
DRAWING_SF_TID = 610     # + the CPU's number
DRAWING_SS_TID = 1230


def idle_stretches(sched: list, cpu: int) -> list[tuple[float, float]]:
    """The stretches of the window [100, 1105] in which `cpu` runs nothing,
    half a millisecond in from what runs on either side."""
    out, at = [], 100
    busy = sorted((start, end) for c, _, start, end, _ in sched if c == cpu)
    for start, end in [*busy, (1105, 1105)]:
        start = min(start, 1105)
        if start > at + 1:
            out.append((at + 0.5, start - 0.5))
        at = max(at, end)
        if at >= 1105:
            break
    return out


def _drawing(sched: list) -> tuple[list, dict, dict]:
    sf, ss = dict(SF_THREADS), dict(SS_THREADS)
    out = list(sched)
    for cpu in sorted({cpu for cpu, *_ in sched}):
        if cpu % 2 == 0:
            tid, sf[DRAWING_SF_TID + cpu] = DRAWING_SF_TID + cpu, "RenderEngine"
        else:
            tid, ss[DRAWING_SS_TID + cpu] = DRAWING_SS_TID + cpu, "android.anim"
        out += [(cpu, tid, start, end, S) for start, end in idle_stretches(sched, cpu)]
    return out, sf, ss


# --- a blind stretch on a well-marked main thread ------------------------------
#
# `blind_main()` only, a scene of its own: the default trace's main thread sits
# whole inside `AppStart`, a top-level slice, and can have no blind spot.
#
# The shape a large app's cold start had on a real project. The start anchor is
# `bindApplication`, which closes early, and the main thread's work from there
# to the end anchor is marked up at the top level, with 5 ms nobody names
# between one slice and the next: 25 ms in all, below `uninstrumented_cpu`'s
# bar. Then the fault planted there: a busy loop of 300 ms on the main thread,
# right before the last frame, with no section of its own. The main thread is
# on a CPU for 1520 ms and 1195 of them are inside slices, 79% covered — over
# the 50% that keeps a thread out of the rows — and the 325 ms outside them
# are the main thread's row. `loop_ms` sets the loop; 0 is the start without
# it.
#
# Two other threads, for the bar that still holds for them. A pool with no
# slices at all, 350 ms on a CPU: it ranks above the main thread on the time
# nobody named, though the main thread spent four times its CPU. And Room's
# thread, 400 ms on a CPU, 300 of them inside its queries: 100 ms outside,
# above the bar, and 75% covered. A thread that names three quarters of its
# work is not where the next marker goes; only the main thread is held to the
# time alone.
BLIND_POOL, BLIND_ROOM = 4301, 4302
# The main thread named as the kernel names it: the package's last fifteen
# characters, all of `com.example.app`.
BLIND_THREADS = {TID_MAIN: APP_NAME[-15:], BLIND_POOL: "DefaultDispatch",
                 BLIND_ROOM: "arch_disk_io_0"}
BLIND_LOOP_MS = 300


def blind_main(loop_ms: float = BLIND_LOOP_MS, *, run: int | None = None,
               install: str | None = None, jit: tuple[str, ...] = (),
               window: str | None = None, marked: bool = False) -> bytes:
    """The scene above: `com.example.app`'s cold start from `bindApplication`
    to `Screen.firstFrame`, with `loop_ms` of busy loop on the main thread and
    no slice around it.

    `run`, `install` and `jit` draw the same start as one repeat of a build,
    for the names `compare` sets against each other (#610), and leave the
    scene above as it is when not given. `run` numbers what the runtime
    numbers anew every time: each frame's vsync, the HWC fence the render
    thread waits for, the number of a pool's thread. `jit` is the methods
    the JIT compiles on its thread, each `jit_name`d as from `install`,
    the build's install directory.

    `window` is the identity hash of the app's window in this process: each
    frame draws through it (`window_name("draw-VRI", window)`, `DRAW_MS`)
    and the render thread dequeues its buffers. `marked` draws the round
    of a hunt that put temporary markers in: `MARK_START` around all of
    `activityStart`'s own work but `START_LEFT_MS`, and `MARK_SMALL`, under
    every floor, in the second frame."""
    frame = "Choreographer#doFrame" if run is None else "Choreographer#doFrame {}"
    vsync = [] if run is None else [52_000 + 40 * run + i for i in range(3)]

    def drawn(at: float, *more: tuple) -> list:
        """A frame's children: its draw through the window, when there is one."""
        draw = [] if window is None else [(window_name("draw-VRI", window), at + 5, DRAW_MS, [])]
        return [*draw, *more]

    started = [] if not marked else [
        (MARK_START, 405 + START_LEFT_MS / 2, 200 - START_LEFT_MS, [])]
    small = () if not marked else ((MARK_SMALL, 945, MARK_SMALL_MS, []),)
    main = [
        ("bindApplication", 100, 300, []),
        ("activityStart", 405, 200, started),
        (frame.format(*vsync[0:1]), 610, 300, drawn(610)),
        (frame.format(*vsync[1:2]), 915, 300, drawn(915, *small)),
        # The loop runs from 1215 on, after the gap.
        (frame.format(*vsync[2:3]), 1220 + loop_ms, 90, drawn(1220 + loop_ms)),
        ("Screen.firstFrame", 1315 + loop_ms, 5, []),
    ]
    room = [("room_query", 200, 100, []), ("room_query", 350, 100, []),
            ("room_query", 500, 100, [])]
    sched = [(0, TID_MAIN, 100, 1320 + loop_ms, S),
             (1, BLIND_POOL, 300, 650, S),
             (2, BLIND_ROOM, 200, 600, S)]
    threads = dict(BLIND_THREADS)
    trees = [(0, TID_MAIN, main), (2, BLIND_ROOM, room)]
    render = [] if run is None else [
        (f"waiting for HWC release {300 + 7 * run + i}", 620 + 305 * i, 4, []) for i in range(3)]
    if window is not None:
        render += [(window_name("dequeueBuffer - VRI", window, "#0(BLAST Consumer)0"),
                    630 + 305 * i, 3, []) for i in range(3)]
    if render:
        threads[BLIND_RENDER] = "RenderThread"
        trees.append((3, BLIND_RENDER, render))
    if run is not None:
        threads[BLIND_WORKER] = f"Thread-{30 + run}"
        trees.append((4, BLIND_WORKER, [("prefetch", 450, 30, [])]))
    if jit:
        threads[BLIND_JIT] = "Jit thread pool"
        trees.append((5, BLIND_JIT, [(jit_name(method, install or INSTALL[0]),
                                      700 + 20 * i, BLIND_JIT_MS, [])
                                     for i, method in enumerate(jit)]))

    builder = TraceProtoBuilder()
    process_tree(builder, [(APP_PID, APP_NAME, threads)])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {}
    for cpu, tid, start, end, end_state in sched:
        idle = f"swapper/{cpu}"
        by_cpu.setdefault(cpu, []).extend([
            (ms(start), next(seq), "sched", idle, 0, R, threads[tid], tid),
            (ms(end), next(seq), "sched", threads[tid], tid, end_state, idle, 0),
        ])
    for cpu, tid, tree in trees:
        for ts, order, kind, name in _flatten(tree, [], seq):
            buf = f"B|{APP_PID}|{name}\n" if kind == "B" else f"E|{APP_PID}\n"
            by_cpu.setdefault(cpu, []).append((ts, order, "print", tid, buf))
    ftrace(builder, by_cpu)
    return builder.serialize()


def nested_block() -> bytes:
    """A main thread whose longest piece of work is spread over small pieces
    (#912): a `clientTransactionExecuted` that usually takes 1 ms, once
    70 ms, holding an activity's start of 64 ms, holding a WebView's start of
    61 ms, made of ten pieces of under 6 ms with names of their own. Each
    piece is under main_thread_block's bar, and the WebView's own time is 2
    ms. What a 105 ms `performStart` of Wikipedia's article screen was, with
    Chromium's start of 59 ms in it.
    """
    pieces = [(f"WebViewChromium.step{i}", 203.5 + 6 * i, 5.9, []) for i in range(10)]
    main = [
        *[("clientTransactionExecuted", 100 + 10 * i, 1, []) for i in range(5)],
        ("clientTransactionExecuted", 200, 70, [
            ("performStart:com.example.app.PageActivity", 202, 64, [
                ("WebViewChromiumAwInit.startChromiumLockedSync", 203, 61, pieces)])]),
        ("Screen.firstFrame", 300, 5, []),
    ]
    builder = TraceProtoBuilder()
    process_tree(builder, [(APP_PID, APP_NAME, {TID_MAIN: APP_NAME[-15:]})])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {0: [
        (ms(100), next(seq), "sched", "swapper/0", 0, R, APP_NAME[-15:], TID_MAIN),
        (ms(305), next(seq), "sched", APP_NAME[-15:], TID_MAIN, S, "swapper/0", 0)]}
    for ts, order, kind, name in _flatten(main, [], seq):
        buf = f"B|{APP_PID}|{name}\n" if kind == "B" else f"E|{APP_PID}\n"
        by_cpu[0].append((ts, order, "print", TID_MAIN, buf))
    ftrace(builder, by_cpu)
    return builder.serialize()


def many_rows(n: int = 520) -> bytes:
    """A main thread of `n` pieces of work, each a name of its own and 17 ms
    long, one after another inside `AppStart`, and `Screen.firstFrame` after
    it (#1384). Each piece is over main_thread_block's bar, so it measures `n`
    rows and shows them all: past 500, the limit SQLite puts on a compound
    SELECT, which `_rows` was built with. The names are letters only, so no
    fold of the runtime's numbers makes two of them one.
    """
    letters = "abcdefghijklmnopqrstuvwxyz"
    assert n <= len(letters) ** 2, n
    pieces = [(f"Work.{letters[i // 26]}{letters[i % 26]}", 101 + 17 * i, 17, [])
              for i in range(n)]
    end = 102 + 17 * n
    main = [("AppStart", 100, end - 100, pieces), ("Screen.firstFrame", end, 5, [])]
    builder = TraceProtoBuilder()
    process_tree(builder, [(APP_PID, APP_NAME, {TID_MAIN: APP_NAME[-15:]})])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {0: [
        (ms(100), next(seq), "sched", "swapper/0", 0, R, APP_NAME[-15:], TID_MAIN),
        (ms(end + 5), next(seq), "sched", APP_NAME[-15:], TID_MAIN, S, "swapper/0", 0)]}
    for ts, order, kind, name in _flatten(main, [], seq):
        buf = f"B|{APP_PID}|{name}\n" if kind == "B" else f"E|{APP_PID}\n"
        by_cpu[0].append((ts, order, "print", TID_MAIN, buf))
    ftrace(builder, by_cpu)
    return builder.serialize()


# A background thread of `launch_binder`'s, with a call of its own.
LAUNCH_BINDER_BG = 4106


def launch_binder(made: bool = True) -> bytes:
    """A cold start whose main thread waits on binder in every part of it
    (#911), 80 ms in all: 20 ms inside `ActivityThreadMain`, its
    `attachApplication`; 4 ms in `bindApplication` before `makeApplication`
    and 24 ms after it, in an Initializer; 16 ms in an activity's start
    inside a `clientTransactionExecuted`; 12 ms in the first frame's
    traversal; and 4 ms in no section. So before the app's code is 30%, the
    Application 30%, the activity 20%, frames 15% and other 5%. A pool thread
    calls too, for 12 ms, and where in the launch that was is not asked. Without `made`, `bindApplication` has no
    `makeApplication`, as before the platform traced it.

    The calls are atrace's slices, with no binder driver's events behind
    them: where a call was made is read off the main thread's sections, and
    who answered it is another question.
    """
    txn = "binder transaction"
    bind = [("binder transaction", 142, 4, []),
            *([("makeApplication", 150, 6, [])] if made else []),
            ("Startup", 160, 30, [("WorkManagerInitializer", 162, 28, [(txn, 165, 24, [])])])]
    main = [
        ("ActivityThreadMain", 100, 30, [(txn, 105, 20, [])]),
        ("bindApplication", 140, 80, bind),
        ("clientTransactionExecuted", 230, 40, [
            ("activityStart", 231, 30, [
                ("performCreate:com.example.app.MainActivity", 233, 26, [(txn, 235, 16, [])])])]),
        ("Choreographer#doFrame 1", 280, 20, [("traversal", 281, 18, [(txn, 285, 12, [])])]),
        (txn, 310, 4, []),
        ("Screen.firstFrame", 320, 5, []),
    ]
    builder = TraceProtoBuilder()
    config(builder, frames=False)
    process_tree(builder, [(APP_PID, APP_NAME, {TID_MAIN: APP_NAME[-15:],
                                                LAUNCH_BINDER_BG: "OkHttp Dispatch"})])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {0: [
        (ms(100), next(seq), "sched", "swapper/0", 0, R, APP_NAME[-15:], TID_MAIN),
        (ms(325), next(seq), "sched", APP_NAME[-15:], TID_MAIN, S, "swapper/0", 0)]}
    for tid, slices in ((TID_MAIN, main), (LAUNCH_BINDER_BG, [(txn, 200, 12, [])])):
        for ts, order, kind, name in _flatten(slices, [], seq):
            buf = f"B|{APP_PID}|{name}\n" if kind == "B" else f"E|{APP_PID}\n"
            by_cpu[0].append((ts, order, "print", tid, buf))
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- what the thread that answered a call did with the time -----------------
#
# `binder_answer()` only, a scene of its own (#1023). The main thread makes one
# call, 200..250, and system_server's binder thread answers it, 200.5..249.5,
# inside an AIDL method: it runs 20 ms; sleeps 15 ms on a monitor another
# thread of its own holds, where ART writes both of its slices, one inside the
# other; runs 1 ms and calls keystore2 itself, asleep 8 ms until keystore2
# answers; runs 1 ms, waits 3.5 ms for a CPU, and runs the last 0.5 ms. So of
# the row's 50 ms it ran 45%, waited for a CPU 7%, on its own lock 30%, in
# another call 16%, and the 1 ms left is the call on its way there and back.
# A pool thread's call, 150..162, goes to another binder thread of
# system_server's, which the trace has no state for until 156: of the row's
# 12 ms it ran 49%, and 49% is unknown.
#
# SyncWorker asks system_server for three methods and once for none, 20 ms,
# and keystore2 for 5 ms, on threads the trace has no state for: of its 25 ms
# system_server answered 80%, `IWindowSession.relayout` 48%,
# `IActivityManager.attachApplication` 16% and `IPackageManager.getPackageInfo`
# 8%. With `aidl=False` the servers write no `AIDL::` slice, as on a
# recording without the category.
ANSWER_SS_TID = 1216
ANSWER_SS_OWNER = 1217
ANSWER_SS_ASKED = 1218
ANSWER_BG = 4107
ANSWER_SYNC = 4108
ANSWER_LOCK = (f"monitor contention with owner Binder:1200_4 ({ANSWER_SS_OWNER}) "
               "at void com.android.server.am.ProcessList.update()(ProcessList.java:812) "
               "waiters=0 blocking from android.content.pm.ProviderInfo "
               "com.android.server.am.ContentProviderHelper.get()(ContentProviderHelper.java:301)")
ANSWER_METHOD = "AIDL::java::IActivityManager::getContentProvider::server"


def binder_answer(aidl: bool = True) -> bytes:
    """A call whose answering thread runs, waits on its own lock, calls
    another process and waits for a CPU; see ANSWER_SS_TID."""
    builder = TraceProtoBuilder()
    config(builder, frames=False)
    process_tree(builder, [
        (APP_PID, APP_NAME, {TID_MAIN: APP_NAME[-15:], ANSWER_BG: "OkHttp Dispatch",
                             ANSWER_SYNC: "SyncWorker"}),
        (SS_PID, SS_NAME, {SS_PID: "system_server", SS_BINDER_TID: "binder:1200_2",
                           ANSWER_SS_TID: "binder:1200_3", ANSWER_SS_OWNER: "Binder:1200_4",
                           ANSWER_SS_ASKED: "binder:1200_5"}),
        (KS_PID, KS_NAME, KS_THREADS)])
    seq = iter(range(10**6))
    main = [("activityStart", 100, 200, []), ("Screen.firstFrame", 320, 5, [])]
    locked = [(ANSWER_LOCK, 220.4, 15.2, [
        (f"Lock contention on a monitor lock (owner tid: {ANSWER_SS_OWNER})", 220.45, 15.1, [])])]
    server = [(ANSWER_METHOD, 200.6, 48.8, locked)] if aidl else locked
    asked = [(f"AIDL::java::{method}::server", at, dur, []) for method, at, dur in (
        ("IWindowSession::relayout", 240.2, 11.6),
        ("IActivityManager::attachApplication", 253.2, 3.6),
        ("IPackageManager::getPackageInfo", 258.2, 1.6))] if aidl else []
    # (cpu, tid, on, off, the state it leaves in)
    sched = [(0, TID_MAIN, 100, 200.05, S), (0, TID_MAIN, 250, 330, S),
             (1, ANSWER_SS_TID, 200.5, 220.5, S), (1, ANSWER_SS_TID, 235.5, 236.5, S),
             (1, ANSWER_SS_TID, 244.5, 245.5, R), (1, ANSWER_SS_TID, 249, 249.6, S),
             (2, KS_BINDER_TID, 236.1, 243.9, S),
             (3, ANSWER_BG, 149, 150.05, S), (3, ANSWER_BG, 162, 163, S),
             (4, SS_BINDER_TID, 156, 162, S),
             (5, ANSWER_SYNC, 239, 270, S)]
    names = {TID_MAIN: APP_NAME[-15:], ANSWER_SS_TID: "binder:1200_3",
             KS_BINDER_TID: "binder:700_1", ANSWER_BG: "OkHttp Dispatch",
             SS_BINDER_TID: "binder:1200_2", ANSWER_SYNC: "SyncWorker"}
    by_cpu: dict[int, list] = {}
    for cpu, tid, on, off, state in sched:
        idle = f"swapper/{cpu}"
        by_cpu.setdefault(cpu, []).extend([
            (ms(on), next(seq), "sched", idle, 0, R, names[tid], tid),
            (ms(off), next(seq), "sched", names[tid], tid, state, idle, 0)])
    for cpu, pid, tid, slices in ((0, APP_PID, TID_MAIN, main),
                                  (1, SS_PID, ANSWER_SS_TID, server),
                                  (6, SS_PID, ANSWER_SS_ASKED, asked)):
        for ts, order, kind, name in _flatten(slices, [], seq):
            buf = f"B|{pid}|{name}\n" if kind == "B" else f"E|{pid}\n"
            by_cpu.setdefault(cpu, []).append((ts, order, "print", tid, buf))
    # The driver's events: each call, its arrival, its answer and the answer's
    # arrival back, on the CPU of the thread they happen on.
    #   (debug id, caller's cpu, pid, tid, called at, answer back at,
    #    server's cpu, pid, tid, the call arrives at, answered at)
    calls = [
        (1, 0, APP_PID, TID_MAIN, 200, 250, 1, SS_PID, ANSWER_SS_TID, 200.5, 249.5),
        (3, 1, SS_PID, ANSWER_SS_TID, 236, 244.5, 2, KS_PID, KS_BINDER_TID, 236.1, 243.8),
        (5, 3, APP_PID, ANSWER_BG, 150, 162, 4, SS_PID, SS_BINDER_TID, 150.1, 161.9),
        (7, 5, APP_PID, ANSWER_SYNC, 240, 252, 6, SS_PID, ANSWER_SS_ASKED, 240.1, 251.9),
        (9, 5, APP_PID, ANSWER_SYNC, 253, 257, 6, SS_PID, ANSWER_SS_ASKED, 253.1, 256.9),
        (11, 5, APP_PID, ANSWER_SYNC, 258, 260, 6, SS_PID, ANSWER_SS_ASKED, 258.1, 259.9),
        (13, 5, APP_PID, ANSWER_SYNC, 261, 263, 6, SS_PID, ANSWER_SS_ASKED, 261.1, 262.9),
        (15, 5, APP_PID, ANSWER_SYNC, 264, 269, 7, KS_PID, KS_BINDER_TID, 264.1, 268.9),
    ]
    for debug, cpu, pid, tid, at, back, server_cpu, server_pid, server, arrives, answers in calls:
        by_cpu.setdefault(cpu, []).extend([
            (ms(at), next(seq), "binder", tid, debug, server_pid, server, False),
            (ms(back), next(seq), "received", tid, debug + 1)])
        by_cpu.setdefault(server_cpu, []).extend([
            (ms(arrives), next(seq), "received", server, debug),
            (ms(answers), next(seq), "binder", server, debug + 1, pid, tid, True)])
    ftrace(builder, by_cpu)
    return builder.serialize()


# The threads the repeats of `blind_main` add, and how long a compilation takes.
BLIND_RENDER, BLIND_WORKER, BLIND_JIT = 4303, 4304, 4305
BLIND_JIT_MS = 6
# Two builds' install directories: Android picks both random parts anew at
# every install.
INSTALL = ("/data/app/~~kQ3v8Yw1Z0aB2c4d5e6f7g==/com.example.app-Hx2Lq9Rt4Vb7Nm1Pz3Kw5A==/",
           "/data/app/~~Tz8Wq1Ld3Ns5Ma7Kc9Je0Q==/com.example.app-Ub6Yo4Ip2Fr8Ge0Hd1Sv3B==/")
# A method both builds compile, and the one the build with the loop does: the
# loop made it hot.
JIT_BOTH = "void com.example.app.MainActivity.onCreate(android.os.Bundle)"
JIT_NEW = "void com.example.app.feature.ListViewModel.prepare()"


def jit_name(method: str, install: str) -> str:
    """What ART calls the slice of a method's JIT compilation."""
    return f"JIT compiling {method} (kind=Baseline) from {install}base.apk"


# The identity hashes ViewRootImpl gives the app's window, a new one in every
# process: four processes', the third all letters.
WINDOW_HASHES = ("5c1f3e2", "a91b07c", "fadebac", "2a938bd")
# How long each frame's draw through the window takes: three are a row of
# `main_thread_block`.
DRAW_MS = 20


def window_name(kind: str, ident: str, tail: str = "") -> str:
    """A slice ViewRootImpl names after the app's window and its identity
    hash: `draw-VRI[MainActivity]@5c1f3e2`."""
    return f"{kind}[MainActivity]@{ident}{tail}"


# The temporary markers of a hunt's round: one around all of `activityStart`'s
# own work but 0.4 ms, which leaves it under every floor, and one of 3 ms, under
# every floor itself.
MARK_START, MARK_SMALL = "AGENTTMP_activity_start", "AGENTTMP_set_content"
START_LEFT_MS, MARK_SMALL_MS = 0.4, 3


# --- the looper's idle is no wait -----------------------------------------------
#
# `looper_waits()` only, a scene of its own (#926): a start of an app that shows
# a WebView, in the shape such an app's recordings have. Between its messages
# the main thread's looper sleeps with no slice open, and Chromium's IO thread
# is what posts the next message, 210 ms of it here; the compositor's thread
# posts some too. Now and then the main thread waits for the IO thread inside a
# frame's `animation`, where WebView draws, 26 ms in three frames, and once for
# SharedPreferences inside `activityStart`, 20 ms. Only those are waits. Read
# as one, the IO thread's row was 236 ms, 89% of it idle, and ranked first.
LOOPER_IO, LOOPER_VIZ, LOOPER_PREFS = 4311, 4312, 4313
LOOPER_THREADS = {TID_MAIN: APP_NAME[-15:], LOOPER_IO: "Chrome_IOThread",
                  LOOPER_VIZ: "VizWebView", LOOPER_PREFS: "SharedPreferenc"}
LOOPER_MAIN = [
    ("bindApplication", 100, 30, []),
    ("activityStart", 140, 60, []),
    *[("Choreographer#doFrame", at, 30, [("animation", at + 2, 18, [])])
      for at in (300, 400, 500)],
    ("Screen.firstFrame", 600, 5, []),
]
# The main thread's sleeps: (from, to, the thread that woke it).
LOOPER_SLEEPS = [
    (150, 170, LOOPER_PREFS),   # inside activityStart: a wait
    (205, 295, LOOPER_IO),      # no slice open: the idle looper
    (305, 315, LOOPER_IO),      # inside animation: a wait
    (335, 395, LOOPER_VIZ),     # idle
    (405, 413, LOOPER_IO),      # a wait
    (435, 495, LOOPER_IO),      # idle
    (505, 513, LOOPER_IO),      # a wait
    (535, 595, LOOPER_IO),      # idle
]


def looper_waits() -> bytes:
    """The scene above: `com.example.app` from `bindApplication` to the end of
    `Screen.firstFrame`, 505 ms, the main thread on CPU 0 between its sleeps
    and each thread that wakes it on a CPU of its own for the millisecond
    before."""
    builder = TraceProtoBuilder()
    process_tree(builder, [(APP_PID, APP_NAME, LOOPER_THREADS)])
    seq = iter(range(10**6))
    main = LOOPER_THREADS[TID_MAIN]
    by_cpu: dict[int, list] = {0: []}
    on = 100
    for start, end, waker in LOOPER_SLEEPS:
        by_cpu[0] += [(ms(on), next(seq), "sched", "swapper/0", 0, R, main, TID_MAIN),
                      (ms(start), next(seq), "sched", main, TID_MAIN, S, "swapper/0", 0)]
        cpu, name = 1 + [*LOOPER_THREADS].index(waker), LOOPER_THREADS[waker]
        by_cpu.setdefault(cpu, []).extend([
            (ms(end - 1), next(seq), "sched", f"swapper/{cpu}", 0, R, name, waker),
            (ms(end) - 1, next(seq), "waking", waker, TID_MAIN, main, 0),
            (ms(end), next(seq), "sched", name, waker, S, f"swapper/{cpu}", 0),
        ])
        on = end
    by_cpu[0] += [(ms(on), next(seq), "sched", "swapper/0", 0, R, main, TID_MAIN),
                  (ms(610), next(seq), "sched", main, TID_MAIN, S, "swapper/0", 0)]
    for ts, order, kind, name in _flatten(LOOPER_MAIN, [], seq):
        buf = f"B|{APP_PID}|{name}\n" if kind == "B" else f"E|{APP_PID}\n"
        by_cpu[0].append((ts, order, "print", TID_MAIN, buf))
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- the looper idle until a timer ---------------------------------------------
#
# `idle_looper()` only, a scene of its own (#1030): a splash screen that draws
# its frame and posts the app's init with a delay, in the shape a real one's
# cold starts have. After the frame the main thread's looper sleeps with no
# slice open, is woken once by a binder thread of the app to run a short
# `clientTransactionExecuted`, and sleeps again until its own timeout comes
# due: no thread wakes it, the delayed message does, and `loadSettings` runs.
# Inside it the main thread waits 20 ms for `Loader`, a thread of the app:
# a wait inside a message, not idle. After it the looper sleeps until
# `Loader` posts the message that draws `Screen.firstFrame`.
#
# The budget's `sleeping` is all 128 ms; 108 of it is idle, in two stretches:
# 68 ms over 70 after the splash's frame, until `loadSettings`, woken by the
# timer (the 2 ms of `clientTransactionExecuted` does not cut it), and 40 ms
# after `loadSettings`, until `Screen.firstFrame`, woken by `Loader`.
IDLE_BINDER, IDLE_LOADER = 4321, 4322
IDLE_THREADS = {TID_MAIN: APP_NAME[-15:], IDLE_BINDER: f"binder:{APP_PID}_2",
                IDLE_LOADER: "Loader"}
IDLE_MAIN = [
    ("bindApplication", 100, 30, []),
    ("Choreographer#doFrame 101", 130, 30, [("traversal", 131, 28, [])]),
    ("clientTransactionExecuted", 180, 2, []),
    ("loadSettings", 230, 70, []),
    ("Screen.firstFrame", 340, 10, []),
]
# The main thread's sleeps: (from, to, the thread that woke it, None for a
# timer).
IDLE_SLEEPS = [
    (160, 180, IDLE_BINDER),   # idle: a message posted by a binder thread
    (182, 230, None),          # idle: its own delayed message came due
    (250, 270, IDLE_LOADER),   # inside loadSettings: a wait
    (300, 340, IDLE_LOADER),   # idle: Loader posts the frame
]
# How the kernel marks an event raised in a hard interrupt (`common_flags`):
# a timer's expiry wakes the thread from there. trace_processor reads it as
# `irq_context` off a wakeup in ftrace's compact form (`_compact_waking`) and
# not off a full `sched_waking`, where it leaves `irq_context` NULL.
HARDIRQ = 0x08


def idle_looper() -> bytes:
    """The scene above: `com.example.app` from `bindApplication` to the end of
    `Screen.firstFrame`, 250 ms, the main thread on CPU 0 between its sleeps,
    each thread that wakes it on a CPU of its own for the millisecond before,
    and the timer's wakeup raised in an interrupt on CPU 0 while it idled,
    which trace_processor reads with `irq_context` 1."""
    builder = TraceProtoBuilder()
    process_tree(builder, [(APP_PID, APP_NAME, IDLE_THREADS)])
    seq = iter(range(10**6))
    main = IDLE_THREADS[TID_MAIN]
    by_cpu: dict[int, list] = {0: []}
    timers = []
    on = 100
    for start, end, waker in IDLE_SLEEPS:
        by_cpu[0] += [(ms(on), next(seq), "sched", "swapper/0", 0, R, main, TID_MAIN),
                      (ms(start), next(seq), "sched", main, TID_MAIN, S, "swapper/0", 0)]
        if waker is None:
            timers.append(ms(end) - 1)
        else:
            cpu, name = 1 + [*IDLE_THREADS].index(waker), IDLE_THREADS[waker]
            by_cpu.setdefault(cpu, []).extend([
                (ms(end - 1), next(seq), "sched", f"swapper/{cpu}", 0, R, name, waker),
                (ms(end) - 1, next(seq), "waking", waker, TID_MAIN, main, 0),
                (ms(end), next(seq), "sched", name, waker, S, f"swapper/{cpu}", 0),
            ])
        on = end
    by_cpu[0] += [(ms(on), next(seq), "sched", "swapper/0", 0, R, main, TID_MAIN),
                  (ms(360), next(seq), "sched", main, TID_MAIN, S, "swapper/0", 0)]
    for ts, order, kind, name in _flatten(IDLE_MAIN, [], seq):
        buf = f"B|{APP_PID}|{name}\n" if kind == "B" else f"E|{APP_PID}\n"
        by_cpu[0].append((ts, order, "print", TID_MAIN, buf))
    ftrace(builder, by_cpu)
    for ts in timers:
        _compact_waking(builder, 0, ts, TID_MAIN, main, HARDIRQ)
    return builder.serialize()


# --- a main thread asleep from before the recording ------------------------------
#
# `asleep_before()` only, a scene of its own (#1310), read over the whole
# trace. `com.example.app` sits idle at its message queue as the recording
# begins, and the kernel writes no state for a sleeping thread until it is
# woken: the main thread's first state is the wake at 600 ms, by a binder
# thread of the app, and it runs to 640 and to 860 after a second wake at
# 820. Another app runs from the recording's first moment to its last, so the
# trace is a second long and the main thread has no state for its first 600
# ms. The process was there all along: the trace saw no creation of it.
#
# `started=True` is the other reading of the same gap: zygote forks the app
# at 590 ms and the same wakes follow. Its process started inside the window,
# and the 600 ms are the ones it did not exist for.
#
# `wakings=False` leaves the wakes out, as some phones write none for a
# main thread even when the recording asks for them: the main thread's first
# state is then its first switch in, `Running` at 600 ms.
ASLEEP_WOKEN_MS = 600
ASLEEP_FORKED_MS = 590
ASLEEP_BINDER = 4341
ASLEEP_THREADS = {TID_MAIN: APP_NAME[-15:], ASLEEP_BINDER: f"binder:{APP_PID}_1"}
# The main thread's runs, each after a wake by the binder thread: (from, to).
ASLEEP_RUNS = [(ASLEEP_WOKEN_MS, 640), (820, 860)]
ASLEEP_TRACE_MS = 1000


def asleep_before(started: bool = False, wakings: bool = True) -> bytes:
    """The scene above: the main thread's first state its first wake, 600 ms
    into a trace of 1000, with its process there from before the recording
    or, with `started`, forked 10 ms before that wake. With `wakings` off,
    its first state is its first switch in, at the same moment."""
    builder = TraceProtoBuilder()
    app = (APP_PID, ZYGOTE_PID, [APP_NAME], ASLEEP_THREADS)
    _listed(builder, 0, [(ZYGOTE_PID, 1, ["zygote64"], {ZYGOTE_PID: "main"}),
                         (OTHER_PID, ZYGOTE_PID, [OTHER_NAME], OTHER_THREADS),
                         *([] if started else [app])])
    seq = iter(range(10**6))
    main, binder = ASLEEP_THREADS[TID_MAIN], ASLEEP_THREADS[ASLEEP_BINDER]
    by_cpu: dict[int, list] = {0: [], 1: [], 2: []}
    if started:
        # Listed as the process list reads it once the fork is done.
        _listed(builder, ASLEEP_FORKED_MS + 1, [app])
        by_cpu[1].append((ms(ASLEEP_FORKED_MS), next(seq), "newtask", ZYGOTE_PID, APP_PID, "main"))
    for start, end in ASLEEP_RUNS:
        by_cpu[1] += [
            (ms(start - 2), next(seq), "sched", "swapper/1", 0, R, binder, ASLEEP_BINDER),
            *([(ms(start) - 1, next(seq), "waking", ASLEEP_BINDER, TID_MAIN, main, 0)]
              if wakings else []),
            (ms(start), next(seq), "sched", binder, ASLEEP_BINDER, S, "swapper/1", 0)]
        by_cpu[0] += [
            (ms(start), next(seq), "sched", "swapper/0", 0, R, main, TID_MAIN),
            (ms(end), next(seq), "sched", main, TID_MAIN, S, "swapper/0", 0)]
        by_cpu[0] += [(ms(start + 1), next(seq), "print", TID_MAIN,
                       f"B|{APP_PID}|Choreographer#doFrame {start}\n"),
                      (ms(end - 1), next(seq), "print", TID_MAIN, f"E|{APP_PID}\n")]
    for cpu in by_cpu:
        by_cpu[cpu].sort(key=lambda e: (e[0], e[1]))
    other = OTHER_THREADS[OTHER_PID]
    by_cpu[2] += [(ms(0), next(seq), "sched", "swapper/2", 0, R, other, OTHER_PID),
                  (ms(ASLEEP_TRACE_MS), next(seq), "sched", other, OTHER_PID, S, "swapper/2", 0)]
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- what the window's end waited for ------------------------------------------
#
# `critical_chain()` only, a scene of its own (#1031): a start whose end waits
# on other threads in a chain, in the shapes a real cold start has. The main
# thread runs `bindApplication` and calls system_server inside it; a binder
# thread there answers. In `loadConfig` it hands the reading to a pool thread
# and sleeps, and the pool thread waits 15 ms for a CPU before it reads. In
# `openDatabase` it blocks on a monitor `DbWriter` holds, and `DbWriter` is
# waiting on `IoWorker` itself, which it woke as the main thread blocked:
# the lock's owner lets it go 10 ms after `IoWorker` is done. Then the main
# thread sits idle until its own timer comes due, and draws
# `Screen.firstFrame`.
#
# Walked back from the end of `Screen.firstFrame`, the window's 150 ms are the
# main thread's 89 (61 on a CPU, 28 asleep with no thread to follow: the
# timer), the pool thread's 30 (15 waiting for a CPU), `IoWorker`'s 13,
# `DbWriter`'s 10 and system_server's 8. The main thread's budget says it was
# asleep 76 ms of them, and nothing said for whom.
CRIT_SYS_PID, CRIT_SYS_BINDER = 1500, 1531
CRIT_POOL, CRIT_WRITER, CRIT_IO = 4331, 4332, 4333
CRIT_THREADS = {TID_MAIN: APP_NAME[-15:], CRIT_POOL: "pool-2-thread-1",
                CRIT_WRITER: "DbWriter", CRIT_IO: "IoWorker"}
CRIT_SYS_THREADS = {CRIT_SYS_PID: "system_server", CRIT_SYS_BINDER: f"binder:{CRIT_SYS_PID}_3"}
CRIT_LOCK = (f"monitor contention with owner DbWriter ({CRIT_WRITER}) at void "
             "com.example.Db.write()(Db.java:42) waiters=0 blocking from void "
             "com.example.Db.open()(Db.java:17)")
CRIT_SLICES = {
    TID_MAIN: [
        ("bindApplication", 100, 30, [("binder transaction", 110, 8, [])]),
        ("loadConfig", 130, 40, []),
        ("openDatabase", 170, 30, [(CRIT_LOCK, 172, 23, [])]),
        ("Screen.firstFrame", 230, 20, []),
    ],
    CRIT_SYS_BINDER: [
        ("binder reply", 111, 7, [
            ("AIDL::java::IPackageManager::getPackageInfo::server", 111.5, 6, [])]),
    ],
    CRIT_POOL: [("readConfig", 150, 15, [])],
    CRIT_WRITER: [("writeCache", 160, 35, [])],
    CRIT_IO: [("fetchRows", 173, 12, [])],
}
# Each thread on a CPU of its own: when it runs, (from, to).
CRIT_RUNS = {
    TID_MAIN: [(100, 110), (118, 135), (165, 172), (195, 200), (228, 252)],
    CRIT_SYS_BINDER: [(98, 99.5), (111, 118)],
    CRIT_POOL: [(150, 165)],
    CRIT_WRITER: [(160, 172), (185, 195)],
    CRIT_IO: [(173, 185)],
}
# Who woke whom: (ms, the waker's tid, the wakee's), the waker on a CPU then.
# None as the waker is the main thread's own timer, raised in an interrupt.
CRIT_WAKINGS = [
    (99, CRIT_SYS_BINDER, TID_MAIN),
    (110, TID_MAIN, CRIT_SYS_BINDER),
    (118, CRIT_SYS_BINDER, TID_MAIN),
    (135, TID_MAIN, CRIT_POOL),
    (158, CRIT_POOL, CRIT_WRITER),
    (165, CRIT_POOL, TID_MAIN),
    (172, CRIT_WRITER, CRIT_IO),
    (185, CRIT_IO, CRIT_WRITER),
    (195, CRIT_WRITER, TID_MAIN),
    (228, None, TID_MAIN),
]


def critical_chain(wakings: bool = True) -> bytes:
    """The scene above: `com.example.app` from `bindApplication` to the end of
    `Screen.firstFrame`, and system_server beside it. The main thread's timer
    is raised in an interrupt, which trace_processor reads with `irq_context`
    1. `wakings=False` leaves the `sched_waking` events out, as a recording
    that did not ask for them has none."""
    builder = TraceProtoBuilder()
    process_tree(builder, [(APP_PID, APP_NAME, CRIT_THREADS),
                           (CRIT_SYS_PID, "system_server", CRIT_SYS_THREADS)])
    seq = iter(range(10**6))
    names = {**CRIT_THREADS, **CRIT_SYS_THREADS}
    cpu = {tid: i for i, tid in enumerate(CRIT_RUNS)}
    by_cpu: dict[int, list] = {c: [] for c in cpu.values()}
    timers = []
    for tid, runs in CRIT_RUNS.items():
        c = cpu[tid]
        for on, off in runs:
            by_cpu[c] += [
                (ms(on), next(seq), "sched", f"swapper/{c}", 0, R, names[tid], tid),
                (ms(off), next(seq), "sched", names[tid], tid, S, f"swapper/{c}", 0)]
    if wakings:
        for at, waker, wakee in CRIT_WAKINGS:
            if waker is None:
                timers.append((cpu[wakee], ms(at) - 1, wakee))
            else:
                by_cpu[cpu[waker]].append((ms(at) - 1, next(seq), "waking", waker, wakee,
                                           names[wakee], cpu[wakee]))
    for tid, slices in CRIT_SLICES.items():
        pid = CRIT_SYS_PID if tid in CRIT_SYS_THREADS else APP_PID
        for ts, order, kind, name in _flatten(slices, [], seq):
            buf = f"B|{pid}|{name}\n" if kind == "B" else f"E|{pid}\n"
            by_cpu[cpu[tid]].append((ts, order, "print", tid, buf))
    ftrace(builder, by_cpu)
    for c, ts, wakee in timers:
        _compact_waking(builder, c, ts, wakee, names[wakee], HARDIRQ)
    return builder.serialize()


# --- a timer that came due while another process ran ---------------------------
#
# `critical_timer()` only, a scene of its own (#1280): a sleep a timer ended,
# recorded as a wakeup by the thread the timer's interrupt found on the CPU.
# The main thread runs `bindApplication` on CPU 0 and calls system_server
# inside it; the binder thread that answers runs on CPU 0 as well, the CPU
# the main thread has just left. Back on it, the main thread goes to sleep
# in `Application.onCreate`, a `Thread.sleep(300)`, and a launcher's
# `launcher-loader`, woken by system_server's `android.bg` on CPU 1, takes
# CPU 0 for the whole of it. The kernel armed the sleep's timer on CPU 0,
# and its interrupt comes while `launcher-loader` runs there: an Android 13
# phone records the wakeup as that thread's, with no `irq_context` to say
# it came from an interrupt. Then `Screen.firstFrame`.
#
# Walked back from the end of `Screen.firstFrame`, the window's 340 ms are the
# main thread's 332.2 — 299 of them asleep, woken by no thread — and
# system_server's 7.8, its binder thread's answer: the launcher has no part
# in it, though the recorded wakeup names its thread. Followed as recorded,
# the launcher's 295 ms on CPU 0 would be what the start waited on.
#
# `flags` is the wakeup's `common_flags`: None leaves them out, as Android 13
# recorded it; 0 is a wakeup the kernel says it raised outside any
# interrupt, which is followed as recorded; `HARDIRQ` one it says it raised
# in one. trace_processor reads them as `irq_context` off the compact form
# a newer phone records the wakeup in, and not off the full event, so a
# wakeup with flags is written that way. A recording that keeps the flags
# has interrupt wakeups all over it, and so has this one then: system_server's
# `android.bg` is woken again at 200, on CPU 1, by a timer raised in an
# interrupt, and runs for a millisecond.
# `compact=True` with no flags writes the wakeup in the compact form without
# them, as a tracing service older than the flags does when `collect` asks
# for the form (#1336): trace_processor reads `irq_context` 0 off it, and
# the trace has no interrupt anywhere. `binder=False` leaves out the binder
# driver's events, as a recording without `binder_driver` has none.
TIMER_LAUNCHER_PID, TIMER_LOADER = 1600, 1611
TIMER_SYS_BG = 1533
TIMER_THREADS = {TID_MAIN: APP_NAME[-15:]}
TIMER_SYS_THREADS = {CRIT_SYS_PID: "system_server", CRIT_SYS_BINDER: f"binder:{CRIT_SYS_PID}_3",
                     TIMER_SYS_BG: "android.bg"}
TIMER_LAUNCHER_THREADS = {TIMER_LAUNCHER_PID: "example.launcher", TIMER_LOADER: "launcher-loader"}
TIMER_SLICES = {
    TID_MAIN: [
        ("bindApplication", 100, 320, [("Application.onCreate", 119, 300, [])]),
        ("Screen.firstFrame", 420, 20, []),
    ],
    CRIT_SYS_BINDER: [("AIDL::java::IActivityManager::getRunningAppProcesses::server",
                       111, 6, [])],
    TIMER_LOADER: [("Bitmap.compress", 130, 280, [])],
}
TIMER_SLEEP_MS = (120, 419)


def critical_timer(flags: int | None = None, *, binder: bool = True,
                   compact: bool = False) -> bytes:
    """The scene above: `com.example.app` from `bindApplication` to the end of
    `Screen.firstFrame`, with system_server and a launcher beside it."""
    builder = TraceProtoBuilder()
    process_tree(builder, [(APP_PID, APP_NAME, TIMER_THREADS),
                           (CRIT_SYS_PID, "system_server", TIMER_SYS_THREADS),
                           (TIMER_LAUNCHER_PID, "com.example.launcher", TIMER_LAUNCHER_THREADS)])
    seq = iter(range(10**6))
    main, answer = TIMER_THREADS[TID_MAIN], TIMER_SYS_THREADS[CRIT_SYS_BINDER]
    bg, loader = TIMER_SYS_THREADS[TIMER_SYS_BG], TIMER_LAUNCHER_THREADS[TIMER_LOADER]
    asleep, due = TIMER_SLEEP_MS
    woken = (ms(due) - 1, next(seq), "waking", TIMER_LOADER, TID_MAIN, main, 0)
    by_cpu: dict[int, list] = {0: [
        (ms(100), next(seq), "sched", "swapper/0", 0, R, main, TID_MAIN),
        (ms(110) + 1, next(seq), "waking", TID_MAIN, CRIT_SYS_BINDER, answer, 0),
        (ms(110.2), next(seq), "sched", main, TID_MAIN, S, "swapper/0", 0),
        (ms(110.5), next(seq), "sched", "swapper/0", 0, R, answer, CRIT_SYS_BINDER),
        (ms(118) - 1, next(seq), "waking", CRIT_SYS_BINDER, TID_MAIN, main, 0),
        (ms(118), next(seq), "sched", answer, CRIT_SYS_BINDER, S, main, TID_MAIN),
        (ms(asleep), next(seq), "sched", main, TID_MAIN, S, "swapper/0", 0),
        (ms(125), next(seq), "sched", "swapper/0", 0, R, loader, TIMER_LOADER),
        *([woken] if flags is None and not compact else []),
        (ms(due + 1), next(seq), "sched", loader, TIMER_LOADER, S, main, TID_MAIN),
        (ms(441), next(seq), "sched", main, TID_MAIN, S, "swapper/0", 0),
    ], 1: [
        (ms(121), next(seq), "sched", "swapper/1", 0, R, bg, TIMER_SYS_BG),
        (ms(124) - 1, next(seq), "waking", TIMER_SYS_BG, TIMER_LOADER, loader, 0),
        (ms(124.5), next(seq), "sched", bg, TIMER_SYS_BG, S, "swapper/1", 0),
    ]}
    if flags is not None:
        by_cpu[1] += [(ms(200), next(seq), "sched", "swapper/1", 0, R, bg, TIMER_SYS_BG),
                      (ms(201), next(seq), "sched", bg, TIMER_SYS_BG, S, "swapper/1", 0)]
    if binder:
        by_cpu[0] += [
            (ms(110), next(seq), "binder", TID_MAIN, 1, CRIT_SYS_PID, CRIT_SYS_BINDER, False),
            (ms(110.6), next(seq), "received", CRIT_SYS_BINDER, 1),
            (ms(117.9), next(seq), "binder", CRIT_SYS_BINDER, 2, APP_PID, TID_MAIN, True),
            (ms(118.05), next(seq), "received", TID_MAIN, 2)]
    for tid, slices in TIMER_SLICES.items():
        pid = (CRIT_SYS_PID if tid in TIMER_SYS_THREADS
               else TIMER_LAUNCHER_PID if tid in TIMER_LAUNCHER_THREADS else APP_PID)
        for ts, order, kind, name in _flatten(slices, [], seq):
            buf = f"B|{pid}|{name}\n" if kind == "B" else f"E|{pid}\n"
            by_cpu[0].append((ts, order, "print", tid, buf))
    ftrace(builder, by_cpu)
    if flags is not None or compact:
        _compact_waking(builder, 0, woken[0], TID_MAIN, main, flags)
    if flags is not None:
        _compact_waking(builder, 1, ms(200) - 1, TIMER_SYS_BG, bg, HARDIRQ)
    return builder.serialize()


def _compact_waking(builder, cpu: int, ts: int, wakee: int, comm: str,
                    flags: int | None) -> None:
    """One wakeup in ftrace's compact form, with the kernel's `common_flags`,
    or none when `flags` is None. It names no waker: trace_processor takes
    the thread on the CPU then."""
    packet = builder.add_packet()
    packet.trusted_packet_sequence_id = 1000 + cpu
    bundle = packet.ftrace_events
    bundle.cpu = cpu
    compact = bundle.compact_sched
    compact.intern_table.append(comm)
    compact.waking_timestamp.append(ts)
    compact.waking_pid.append(wakee)
    compact.waking_target_cpu.append(cpu)
    compact.waking_prio.append(120)
    compact.waking_comm_index.append(0)
    if flags is not None:
        compact.waking_common_flags.append(flags)


# --- ends the trace lost ---------------------------------------------------------
#
# `lost_ends()` only, a scene of its own (#1040, #1043): what trace_processor
# leaves open though the thread went on. The main thread draws twenty frames,
# one every 16 ms from 100, each 4 ms on a CPU with a 3 ms `traversal`
# inside. The end of the sixth, at 180, is lost — what the Perfetto SDK's
# slices interleaved with atrace's did to one frame in every recording of a
# scroll of Kiwix — so every later frame nests in it, to the end of the
# recording. A pool thread is woken at 150, and the switch that put it on a
# CPU is lost: the next the trace has of it is its going to sleep at 152, and
# trace_processor leaves its wait for a CPU open. It runs a millisecond at
# 300 and sleeps again.
#
# Read as running to the end of the window, 408, the sixth frame is one of
# 228 ms with fourteen frames inside it, and the pool thread waited 256 ms
# for a CPU. Read where each thread's record shows it ended, the frame ends
# where the next one begins, at 196, and the wait at 152: 2 ms.
LOST_POOL = 4801
LOST_THREADS = {TID_MAIN: APP_NAME[-15:], LOST_POOL: "Prefetcher"}
LOST_FRAMES = 20
LOST_FRAME = 5            # the one whose end is lost: the sixth
LOST_EVERY_MS = 16
LOST_WOKEN_MS = 150
LOST_ASLEEP_MS = 152


def lost_ends() -> bytes:
    """The scene above: `com.example.app` with no anchors, its window from
    the first frame at 100 to the end of the last at 408."""
    builder = TraceProtoBuilder()
    process_tree(builder, [(APP_PID, APP_NAME, LOST_THREADS)])
    seq = iter(range(10**6))
    main, pool = LOST_THREADS[TID_MAIN], LOST_THREADS[LOST_POOL]
    by_cpu: dict[int, list] = {0: [], 1: []}
    for i in range(LOST_FRAMES):
        at = 100 + LOST_EVERY_MS * i
        by_cpu[0] += [(ms(at), next(seq), "sched", "swapper/0", 0, R, main, TID_MAIN),
                      (ms(at + 4), next(seq), "sched", main, TID_MAIN, S, "swapper/0", 0)]
        lines = [(at, f"B|{APP_PID}|Choreographer#doFrame {1000 + i}\n"),
                 (at + 0.5, f"B|{APP_PID}|traversal\n"), (at + 3.5, f"E|{APP_PID}\n")]
        if i != LOST_FRAME:
            lines.append((at + 4, f"E|{APP_PID}\n"))
        by_cpu[0] += [(ms(t), next(seq), "print", TID_MAIN, buf) for t, buf in lines]
    by_cpu[1] += [
        (ms(LOST_WOKEN_MS), next(seq), "waking", 0, LOST_POOL, pool, 1),
        (ms(LOST_ASLEEP_MS), next(seq), "sched", pool, LOST_POOL, S, "swapper/1", 0),
        (ms(300), next(seq), "sched", "swapper/1", 0, R, pool, LOST_POOL),
        (ms(301), next(seq), "sched", pool, LOST_POOL, S, "swapper/1", 0),
    ]
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- a process killed inside a frame ---------------------------------------------
#
# `killed()` only, a scene of its own (#1071): what a process killed in the
# middle of a frame leaves open — `Process.killProcess` behind a restart
# button, or DuckDuckGo's Fire button, which clears the data and restarts the
# app that way. The main thread draws twelve frames, one every 16 ms from
# 15800, each 4 ms on a CPU with `animation` and `traversal` inside. The
# thirteenth begins at 15990, and at 16000, inside its `animation`, the
# process is killed: the main thread's last switch off a CPU leaves it a
# zombie (`Z`), RenderThread's, a millisecond later inside its `DrawFrames`,
# dead (`X`). The kernel frees RenderThread at 16010 and the main thread at
# 16020, which trace_processor reads as the process's end. Another app runs
# on to 30000, where the recording stops.
#
# Read as running to the end of the trace, the last frame is one of 14 s and
# the window 14.2 s, for a process that lived 201 ms of it. Read where each
# thread died, the frame is 10 ms, and the window ends with RenderThread at
# 16001: 201 ms.
#
# `whole=False` kills nothing: RenderThread alone exits inside its slice, and
# the main thread draws on to 16106. `scheduler=False` drops the app's
# switches, so that the thread's death is known only from the kernel freeing
# it.
KILLED_RENDER = 4802
KILLED_THREADS = {TID_MAIN: APP_NAME[-15:], KILLED_RENDER: "RenderThread"}
KILLED_FRAMES = 12
KILLED_FIRST_MS = 15800
KILLED_FRAME_MS = 15990   # the frame the process is killed inside
KILLED_AT_MS = 16000      # the main thread's last switch
KILLED_RENDER_MS = 16001  # RenderThread's
KILLED_TRACE_MS = 30000
# EXIT_DEAD and EXIT_ZOMBIE in the kernel's `prev_state` bitmask, after R, S
# and D above: what a thread that died is switched off its CPU as.
DEAD, ZOMBIE = 16, 32


def killed(*, whole: bool = True, scheduler: bool = True) -> bytes:
    """The scene above: `com.example.app` with no anchors, its window from
    the first frame at 15800 to RenderThread's death at 16001."""
    builder = TraceProtoBuilder()
    process_tree(builder, [(APP_PID, APP_NAME, KILLED_THREADS),
                           (OTHER_PID, OTHER_NAME, OTHER_THREADS)])
    seq = iter(range(10**6))
    main, render = KILLED_THREADS[TID_MAIN], KILLED_THREADS[KILLED_RENDER]
    by_cpu: dict[int, list] = {0: [], 1: [], 2: []}
    frames = [KILLED_FIRST_MS + LOST_EVERY_MS * i for i in range(KILLED_FRAMES)]
    frames.append(KILLED_FRAME_MS)
    if not whole:
        frames += [KILLED_FRAME_MS + LOST_EVERY_MS * i for i in range(1, 8)]
    for n, at in enumerate(frames):
        cut = whole and at == KILLED_FRAME_MS
        lines = [(at, f"B|{APP_PID}|Choreographer#doFrame {1000 + n}\n"),
                 (at + 0.5, f"B|{APP_PID}|animation\n")]
        if not cut:
            lines += [(at + 1.5, f"E|{APP_PID}\n"), (at + 1.5, f"B|{APP_PID}|traversal\n"),
                      (at + 3.5, f"E|{APP_PID}\n"), (at + 4, f"E|{APP_PID}\n")]
        by_cpu[0] += [(ms(t), next(seq), "print", TID_MAIN, buf) for t, buf in lines]
        if scheduler:
            by_cpu[0] += [
                (ms(at), next(seq), "sched", "swapper/0", 0, R, main, TID_MAIN),
                (ms(KILLED_AT_MS if cut else at + 4), next(seq), "sched", main, TID_MAIN,
                 ZOMBIE if cut else S, "swapper/0", 0)]
    by_cpu[1] += [(ms(KILLED_FRAME_MS + 5.5), next(seq), "print", KILLED_RENDER,
                   f"B|{APP_PID}|DrawFrames 2000\n")]
    if scheduler:
        by_cpu[1] += [
            (ms(KILLED_FRAME_MS + 5), next(seq), "sched", "swapper/1", 0, R, render, KILLED_RENDER),
            (ms(KILLED_RENDER_MS), next(seq), "sched", render, KILLED_RENDER, DEAD, "swapper/1", 0)]
    by_cpu[1].append((ms(KILLED_RENDER_MS + 9), next(seq), "free", KILLED_RENDER, render))
    if whole:
        by_cpu[1].append((ms(KILLED_AT_MS + 20), next(seq), "free", TID_MAIN, main))
    other = OTHER_THREADS[OTHER_PID]
    by_cpu[2] += [(ms(16100), next(seq), "sched", "swapper/2", 0, R, other, OTHER_PID),
                  (ms(KILLED_TRACE_MS), next(seq), "sched", other, OTHER_PID, S, "swapper/2", 0)]
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- a pool under one name -------------------------------------------------------
#
# `pool()` only, a scene of its own (#511). The kernel keeps fifteen characters
# of a thread's name, so three coroutine workers arrive as `DefaultDispatch`,
# and every detector that groups by thread name adds them up. Each waits 20 ms
# for a monitor, is preempted for 30 ms and runs 150 ms with no slice around
# it: one row per detector, of three threads, 60, 90 and 450 ms — the last
# longer than the 395 ms window it was measured in.
#
# The main thread waits 30 ms for the monitor and is preempted for 25, its
# work all inside `AppStart`. Beside it a native worker that never named
# itself, and so carries the process's name as the main thread does: it waits
# 25 ms for a monitor and runs 60 ms with no slice. By name the two were one
# row, and the worker's blind CPU was held to the main thread's bar and read
# as the main thread's.
POOL_TIDS = (4501, 4502, 4503)
POOL_NATIVE = 4510
POOL_THREADS = {TID_MAIN: APP_NAME[-15:], POOL_NATIVE: APP_NAME[-15:],
                **{tid: "DefaultDispatch" for tid in POOL_TIDS}}
POOL_WAIT = ("monitor contention with owner Thread-9 (4600) at void "
             "com.example.Cache.load()(Cache.java:20) waiters=2 blocking from "
             "void com.example.Cache.get()(Cache.java:9)")


def pool() -> bytes:
    """The scene above: `com.example.app`'s start from `AppStart` to the end
    of `Screen.firstFrame`, 395 ms, with three workers of one name, the main
    thread, and a worker that carries the main thread's name."""
    slices = {
        TID_MAIN: [("AppStart", 0, 400, [(POOL_WAIT, 100, 30, []),
                                         ("Screen.firstFrame", 390, 5, [])])],
        POOL_NATIVE: [("Lock contention on a monitor lock (owner tid: 4100)", 60, 25, [])],
        **{tid: [(POOL_WAIT, 50, 20, [])] for tid in POOL_TIDS},
    }
    sched = [(0, TID_MAIN, 0, 100, S), (0, TID_MAIN, 130, 200, R),
             (0, TID_MAIN, 225, 400, S),
             (4, POOL_NATIVE, 20, 60, S), (4, POOL_NATIVE, 85, 105, S)]
    for cpu, tid in enumerate(POOL_TIDS, start=1):
        sched += [(cpu, tid, 10, 50, S), (cpu, tid, 70, 150, R), (cpu, tid, 180, 210, S)]

    builder = TraceProtoBuilder()
    config(builder, frames=False)
    process_tree(builder, [(APP_PID, APP_NAME, POOL_THREADS)])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {}
    for cpu, tid, start, end, end_state in sched:
        idle = f"swapper/{cpu}"
        by_cpu.setdefault(cpu, []).extend([
            (ms(start), next(seq), "sched", idle, 0, R, POOL_THREADS[tid], tid),
            (ms(end), next(seq), "sched", POOL_THREADS[tid], tid, end_state, idle, 0),
        ])
    cpu_of = {tid: cpu for cpu, tid, *_ in sched}
    for tid, tree in slices.items():
        for ts, order, kind, name in _flatten(tree, [], seq):
            buf = f"B|{APP_PID}|{name}\n" if kind == "B" else f"E|{APP_PID}\n"
            by_cpu[cpu_of[tid]].append((ts, order, "print", tid, buf))
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- the runtime compiling on-stack ---------------------------------------------
#
# `runtime_compiles()` only, a scene of its own (#1126). ART's JIT compiles two
# of the app's methods on-stack inside `com.example.app`'s start, and writes
# each as `JIT compiling … (kind=Osr)` with `Compiling OSR` inside: one name
# under two callers, 22 and 23 ms, on `Jit thread pool`. That is the shape
# `repeated_work` is built for, and it is the runtime compiling two methods,
# each once. Beside it the app's own duplicates, which must still be rows:
# `load_feed` under `open_home` and `open_search` on the main thread, 40 and
# 42 ms, and `decode_page` under `fetch_first` and `fetch_again` on a worker,
# 35 and 36 ms.
RUNTIME_WORKER = 4601
RUNTIME_JIT = 4602
RUNTIME_THREADS = {TID_MAIN: APP_NAME[-15:], RUNTIME_WORKER: "FeedLoader",
                   RUNTIME_JIT: "Jit thread pool"}
OSR_APK = "/data/app/~~Zm9v==/com.example.app-YmFy==/base.apk"


def runtime_compiles() -> bytes:
    """The scene above: `AppStart` to the end of `Screen.firstFrame`, 395 ms."""
    slices = {
        TID_MAIN: [("AppStart", 0, 400, [
            ("open_home", 100, 60, [("load_feed", 105, 40, [])]),
            ("open_search", 200, 60, [("load_feed", 205, 42, [])]),
            ("Screen.firstFrame", 390, 5, [])])],
        RUNTIME_WORKER: [
            ("fetch_first", 50, 40, [("decode_page", 52, 35, [])]),
            ("fetch_again", 150, 40, [("decode_page", 152, 36, [])])],
        RUNTIME_JIT: [
            (f"JIT compiling void com.example.app.HomeScreen.render() (kind=Osr) from {OSR_APK}",
             120, 24, [("Compiling OSR", 120.5, 22, [])]),
            (f"JIT compiling void com.example.app.FeedList.bind() (kind=Osr) from {OSR_APK}",
             250, 25, [("Compiling OSR", 250.5, 23, [])])],
    }
    sched = [(0, TID_MAIN, 0, 400, S), (1, RUNTIME_WORKER, 40, 200, S),
             (2, RUNTIME_JIT, 110, 280, S)]
    builder = TraceProtoBuilder()
    config(builder, frames=False)
    process_tree(builder, [(APP_PID, APP_NAME, RUNTIME_THREADS)])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {}
    for cpu, tid, start, end, end_state in sched:
        idle = f"swapper/{cpu}"
        by_cpu.setdefault(cpu, []).extend([
            (ms(start), next(seq), "sched", idle, 0, R, RUNTIME_THREADS[tid], tid),
            (ms(end), next(seq), "sched", RUNTIME_THREADS[tid], tid, end_state, idle, 0),
        ])
    cpu_of = {tid: cpu for cpu, tid, *_ in sched}
    for tid, tree in slices.items():
        for ts, order, kind, name in _flatten(tree, [], seq):
            buf = f"B|{APP_PID}|{name}\n" if kind == "B" else f"E|{APP_PID}\n"
            by_cpu[cpu_of[tid]].append((ts, order, "print", tid, buf))
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- names the kernel cut --------------------------------------------------------
#
# `cut_names()` only, a scene of its own (#1077). The kernel keeps fifteen
# bytes of a thread's name, and a number in it is as wide as the runtime made
# it. One start of `com.example.app` from `AppStart` to the end of
# `Screen.firstFrame`, and two workers that each wait 30 ms for a CPU and run
# 150 ms with no slice: the process's HIDL binder thread, `HwBinder:<pid>_1`,
# and the first worker of an `Executors` pool, `pool-<n>-thread-1`. Under a
# four-digit pid and the ninth pool both names fit; under a five-digit pid and
# the twelfth pool the kernel keeps `HwBinder:10234_` and `pool-12-thread-`.
# The same build on the same phone gets either, by the day it was started on.
CUT_PIDS = (9871, 10234)
CUT_POOLS = (9, 12)


def cut_threads(pid: int, pool: int) -> dict[int, str]:
    """`cut_names`' threads under `pid`, each named as the kernel keeps it."""
    return {pid: APP_NAME[-15:],
            pid + 1: f"HwBinder:{pid}_1"[:15],
            pid + 2: f"pool-{pool}-thread-1"[:15]}


def cut_names(pid: int = CUT_PIDS[0], pool: int = CUT_POOLS[0]) -> bytes:
    """The scene above, under `pid` and with the `pool`-th pool's worker."""
    threads = cut_threads(pid, pool)
    sched = [(0, pid, 0, 100, S), (0, pid, 130, 200, R), (0, pid, 225, 400, S)]
    for cpu, tid in enumerate(sorted(threads)[1:], start=1):
        sched += [(cpu, tid, 10, 50, S), (cpu, tid, 70, 150, R), (cpu, tid, 180, 210, S)]

    builder = TraceProtoBuilder()
    config(builder, frames=False)
    process_tree(builder, [(pid, APP_NAME, threads)])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {}
    for cpu, tid, start, end, end_state in sched:
        idle = f"swapper/{cpu}"
        by_cpu.setdefault(cpu, []).extend([
            (ms(start), next(seq), "sched", idle, 0, R, threads[tid], tid),
            (ms(end), next(seq), "sched", threads[tid], tid, end_state, idle, 0),
        ])
    tree = [("AppStart", 0, 400, [("Screen.firstFrame", 390, 5, [])])]
    for ts, order, kind, name in _flatten(tree, [], seq):
        buf = f"B|{pid}|{name}\n" if kind == "B" else f"E|{pid}\n"
        by_cpu[0].append((ts, order, "print", pid, buf))
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- a process under the name the kernel cut ---------------------------------------
#
# `tail_named()` only, a scene of its own. An app whose package, `TAIL_APP`,
# is longer than the kernel's fifteen characters, and whose process came into
# the process list under those fifteen alone, `TAIL_NAME`. One start from
# `AppStart` to the end of `Screen.firstFrame` on the app's main thread, as in
# `cut_names`; each name of `others` is one more process of its own, alive
# through the recording, whose main thread runs 100 ms and draws no slice.
TAIL_APP = "com.example.app.beta"
TAIL_NAME = TAIL_APP[-15:]
TAIL_PID = 9871


def tail_named(name: str = TAIL_NAME, others: tuple[str, ...] = ()) -> bytes:
    """The scene above, the app's process named `name`: `TAIL_APP` gives the
    whole name, which the mask matches as it is."""
    pids = [TAIL_PID + 100 * i for i in range(1 + len(others))]
    names = dict(zip(pids, (name[-15:], *(o[-15:] for o in others)), strict=True))
    builder = TraceProtoBuilder()
    config(builder, frames=False, package=TAIL_APP)
    process_tree(builder, [(pid, cmd, {pid: names[pid]})
                           for pid, cmd in zip(pids, (name, *others), strict=True)])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {}
    for cpu, pid in enumerate(pids):
        idle = f"swapper/{cpu}"
        runs = [(0, 100, S), (130, 200, R), (225, 400, S)] if pid == TAIL_PID else [(0, 100, S)]
        for start, end, end_state in runs:
            by_cpu.setdefault(cpu, []).extend([
                (ms(start), next(seq), "sched", idle, 0, R, names[pid], pid),
                (ms(end), next(seq), "sched", names[pid], pid, end_state, idle, 0),
            ])
    tree = [("AppStart", 0, 400, [("Screen.firstFrame", 390, 5, [])])]
    for ts, order, kind, slice_name in _flatten(tree, [], seq):
        buf = f"B|{TAIL_PID}|{slice_name}\n" if kind == "B" else f"E|{TAIL_PID}\n"
        by_cpu[0].append((ts, order, "print", TAIL_PID, buf))
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- names with brackets ---------------------------------------------------------
#
# `bracketed()` only, a scene of its own (#1012). A renderer that names its
# sections by subsystem, as native code often does: a thread of its own draws
# three frames, each `[render] DrawFrame` with the frame's own number inside
# it, and ends with `[render] Present`. Read as a GLOB, `[render]` is one
# letter of r, e, n, d: an anchor or a `domains` entry written as the trace
# has the name matched nothing.
BRACKET_RENDER = 4701
BRACKET_THREADS = {TID_MAIN: APP_NAME[-15:], BRACKET_RENDER: "RenderLoop"}
BRACKET_DRAW = "[render] DrawFrame"
BRACKET_END = "[render] Present"
BRACKET_END_MS = 370           # where `[render] Present` ends: AppStart opens at 0


def bracketed() -> bytes:
    """The scene above: `AppStart` from 0 to 400 ms on the main thread, and on
    the render thread three `[render] DrawFrame` of 30 ms at 50, 150 and 250,
    each holding `[render] Frame-10`, `-11`, `-12`, then `[render] Present`
    from 360 to 370."""
    slices = {
        TID_MAIN: [("AppStart", 0, 400, [("Screen.firstFrame", 390, 5, [])])],
        BRACKET_RENDER: [
            *[(BRACKET_DRAW, 50 + 100 * i, 30, [(f"[render] Frame-{10 + i}", 55 + 100 * i, 10, [])])
              for i in range(3)],
            (BRACKET_END, 360, 10, []),
        ],
    }
    sched = [(0, TID_MAIN, 0, 400, S), (1, BRACKET_RENDER, 40, 375, S)]
    builder = TraceProtoBuilder()
    config(builder, frames=False)
    process_tree(builder, [(APP_PID, APP_NAME, BRACKET_THREADS)])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {}
    for cpu, tid, start, end, end_state in sched:
        idle = f"swapper/{cpu}"
        by_cpu.setdefault(cpu, []).extend([
            (ms(start), next(seq), "sched", idle, 0, R, BRACKET_THREADS[tid], tid),
            (ms(end), next(seq), "sched", BRACKET_THREADS[tid], tid, end_state, idle, 0),
        ])
    cpu_of = {tid: cpu for cpu, tid, *_ in sched}
    for tid, tree in slices.items():
        for ts, order, kind, name in _flatten(tree, [], seq):
            buf = f"B|{APP_PID}|{name}\n" if kind == "B" else f"E|{APP_PID}\n"
            by_cpu[cpu_of[tid]].append((ts, order, "print", tid, buf))
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- a journey a command drives --------------------------------------------------
#
# `journey()` only, a scene of its own (#615). `com.example.app` is running
# when the recording starts, and a command taps an item that opens a screen.
# What the journey begins with is short: two input events, a few milliseconds
# each, then the platform's pause, start and resume of the activities. A
# worker's 1400 ms sync and the frames before the tap are the longest slices,
# and the start was in none of them.
#
# Android writes each input event twice: as an async span from the moment the
# window queued it, and as the main thread's section that delivers it. Both
# are named `deliverInputEvent …`, with the event's own numbers, and the span
# begins first.
#
# Beside the app, a macrobenchmark's runner, `com.example.app.benchmark`,
# which the mask `com.example.app*` matches as well: it binds an application
# and starts an activity of its own, before the app's first slice. Neither is
# the app's, and `analyze` never sees them (#727).
JOURNEY_RUNNER_PID, JOURNEY_RUNNER_TID = 5100, 5101
JOURNEY_RUNNER = "com.example.app.benchmark"
JOURNEY_WORKER = 4201
JOURNEY_THREADS = {TID_MAIN: APP_NAME[-15:], JOURNEY_WORKER: "DefaultDispatch"}
JOURNEY_FIRST_MS = 40          # the app's first slice: a window with no start opens here
JOURNEY_TAP_MS = 650           # the tap's input span is queued
JOURNEY_END = "Detail.shown"


def _input(at: float, event_id: int) -> str:
    """An input event's name as ViewRootImpl writes it: the touchscreen's
    source, the time the event was made, and its id."""
    return (f"deliverInputEvent src=0x1002 eventTimeNano={ms(at)} "
            f"id=0x{event_id:x}")


def journey() -> bytes:
    """The scene above: the tap at 650 ms opens a screen, shown at 905 ms."""
    down, up = _input(JOURNEY_TAP_MS, 0x5E1A2B), _input(720, 0x2C3D4E)
    main = [
        ("Choreographer#doFrame 7001", JOURNEY_FIRST_MS, 12, [("traversal", 42, 8, [])]),
        ("Choreographer#doFrame 7002", 200, 10, [("traversal", 201, 7, [])]),
        (down, JOURNEY_TAP_MS + 0.5, 3, []),
        (up, 720.5, 4, []),
        ("activityPause", 730, 6, []),
        ("activityStart", 745, 80, [("inflate", 750, 50, [])]),
        ("activityResume", 830, 5, []),
        ("Choreographer#doFrame 7003", 840, 40, [("traversal", 842, 35, [])]),
        (JOURNEY_END, 900, 5, []),
    ]
    worker = [("sync_settings", 60, 1400, [])]
    runner = [("bindApplication", 0, 25, []), ("activityStart", 30, 5, [])]

    builder = TraceProtoBuilder()
    config(builder, frames=False)
    process_tree(builder, [
        (APP_PID, APP_NAME, JOURNEY_THREADS),
        (JOURNEY_RUNNER_PID, JOURNEY_RUNNER,
         {JOURNEY_RUNNER_PID: JOURNEY_RUNNER[-15:], JOURNEY_RUNNER_TID: "roidJUnitRunner"}),
    ])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {}
    for cpu, pid, tid, tree in ((0, APP_PID, TID_MAIN, main), (1, APP_PID, JOURNEY_WORKER, worker),
                                (2, JOURNEY_RUNNER_PID, JOURNEY_RUNNER_TID, runner)):
        for ts, order, kind, name in _flatten(tree, [], seq):
            buf = f"B|{pid}|{name}\n" if kind == "B" else f"E|{pid}\n"
            by_cpu.setdefault(cpu, []).append((ts, order, "print", tid, buf))
    for cookie, (name, start, dur) in enumerate(((down, JOURNEY_TAP_MS, 4),
                                                 (up, 720, 5)), start=1):
        by_cpu[0] += [(ms(start), next(seq), "print", TID_MAIN, f"S|{APP_PID}|{name}|{cookie}\n"),
                      (ms(start + dur), next(seq), "print", TID_MAIN,
                       f"F|{APP_PID}|{name}|{cookie}\n")]
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- a splash that hands the start over after its first frame ----------------------
#
# `handover()` only, a scene of its own (#1008). A cold start whose first
# activity is a splash: it draws one frame, and the launch the platform
# records ends there, at 300. The splash then waits for a message it posted,
# and from 380 to 560 the app's own start runs on the main thread with no
# section around it, 180 ms: a native library's start, the shape a test
# drive on an open-source app found. Then the app starts its main activity
# itself. The platform records that as a second launch, 555 to 900,
# `completed-same-process` as Android 15 names it, and the main thread
# destroys the splash at 950, once the main activity is up. The first launch
# is `completed-cold`, in the same version's words.
#
# The main thread works only inside sections up to the splash's frame, so a
# window that closes there sees nothing nobody named; one that runs on to
# the main activity's frame holds the 180 ms.
HANDOVER_SPLASH = "com.example.app.SplashActivity"
HANDOVER_MAIN = "com.example.app.MainActivity"
# The launcher the manifest declares as an `<activity-alias>` of the splash
# (#1007): the trace's `performCreate:` names it, and `am start -W` the splash.
HANDOVER_ALIAS = "com.example.app.Launcher"
HANDOVER_LAUNCH_MS = (40, 300)
HANDOVER_NEXT_MS = (555, 900)
HANDOVER_INIT_MS = (380, 560)
HANDOVER_DESTROYED_MS = 950
HANDOVER_TAP_MS = 340
# The splash's frame under `empty`: a trampoline's, which draws nothing.
HANDOVER_EMPTY_MS = 0.3


def handover(*, touched: bool = False, kept: bool = False,
             splash: str = HANDOVER_SPLASH, empty: bool = False,
             classes: bool = True) -> bytes:
    """The scene above. `touched` puts a tap on the app at 340, between the
    two launches: the second is a person's doing. `kept` leaves the first
    activity alive, as a screen the app opens over its main one does.
    `splash` is the class the trace names the first activity by:
    `HANDOVER_ALIAS` for a launcher that is an alias of it. `empty` makes
    the splash's frame a trampoline's, 0.3 ms with no `traversal` in it
    (#1441), and `classes` False leaves out the `performCreate:` and
    `performDestroy:` that name the activities, as before Android 12."""
    def named(cls: str, at: float, dur: float, kind: str = "Create") -> list:
        return [(f"perform{kind}:{cls}", at, dur, [])] if classes else []

    frame = (("Choreographer#doFrame 1", 255, HANDOVER_EMPTY_MS, []) if empty else
             ("Choreographer#doFrame 1", 255, 40, [("traversal", 256, 38, [])]))
    main = [
        ("bindApplication", 100, 100, []),
        ("activityStart", 200, 40, named(splash, 202, 36)),
        ("activityResume", 240, 10, []),
        frame,
        *([(_input(HANDOVER_TAP_MS, 0x1A2B), HANDOVER_TAP_MS + 0.5, 2, [])] if touched else []),
        ("activityStart", 560, 100, named(HANDOVER_MAIN, 565, 90)),
        ("activityResume", 660, 10, []),
        ("Choreographer#doFrame 2", 840, 50, [("traversal", 841, 48, [])]),
        *([] if kept else [("activityDestroy", HANDOVER_DESTROYED_MS, 10,
                            named(splash, HANDOVER_DESTROYED_MS + 1, 8, "Destroy"))]),
    ]
    on_cpu = [(100, 250), (255, 255 + (HANDOVER_EMPTY_MS if empty else 40)),
              (HANDOVER_INIT_MS[0], 670), (840, 890),
              (HANDOVER_DESTROYED_MS, HANDOVER_DESTROYED_MS + 10)]
    if touched:
        on_cpu.append((HANDOVER_TAP_MS, HANDOVER_TAP_MS + 3))

    builder = TraceProtoBuilder()
    config(builder, frames=False)
    process_tree(builder, [(APP_PID, APP_NAME, {TID_MAIN: APP_NAME[-15:]}),
                           (SS_PID, SS_NAME, {SS_PID: SS_NAME})])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {0: []}
    for start, end in sorted(on_cpu):
        by_cpu[0] += [(ms(start), next(seq), "sched", "swapper/0", 0, R, APP_NAME[-15:], TID_MAIN),
                      (ms(end), next(seq), "sched", APP_NAME[-15:], TID_MAIN, S, "swapper/0", 0)]
    for ts, order, kind, name in _flatten(main, [], seq):
        buf = f"B|{APP_PID}|{name}\n" if kind == "B" else f"E|{APP_PID}\n"
        by_cpu[0].append((ts, order, "print", TID_MAIN, buf))
    # system_server's two launches, on a CPU of its own.
    for n, ((began, drew), kind) in enumerate(((HANDOVER_LAUNCH_MS, "cold"),
                                               (HANDOVER_NEXT_MS, "same-process")), start=1):
        name = f"launchingActivity#{n}"
        by_cpu.setdefault(1, []).extend(
            (ms(at), next(seq), "print", SS_PID, buf + "\n") for at, buf in (
                (began, f"S|{SS_PID}|{name}|{n}"), (drew, f"F|{SS_PID}|{name}|{n}"),
                (drew, f"B|{SS_PID}|{name}:completed-{kind}:{APP_NAME}"),
                (drew, f"E|{SS_PID}")))
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- a first frame with the content still to come ----------------------------------
#
# `content_after()` only, a scene of its own. A cold start whose first frame
# is a placeholder: the launch the platform records ends on it, at 300. The
# main thread then starts a WebView's engine for 110 ms, drawing nothing, and
# from 430 the app draws 20 frames 16 ms apart, 6 ms of the main thread's
# each, the RenderThread drawing the WebView's content from the third on.
# Then the main thread sleeps, and a frame at 1300, long after, is no part of
# the start. The app calls no `reportFullyDrawn()`.
CONTENT_ACTIVITY = "com.example.app.MainActivity"
CONTENT_LAUNCH_MS = (40, 300)
CONTENT_ENGINE_MS = (310, 420)
CONTENT_FRAMES_MS = [430 + i * 16 for i in range(20)]
CONTENT_FRAME_MS = 6
# Of those frames, the first whose draw holds the WebView's.
CONTENT_WEBVIEW_FROM = 2
CONTENT_LATE_MS = 1300
# Where `touched` taps the app, and where `cut` stops the recording.
CONTENT_TAP_MS = 600
# With `surface`: a SurfaceView a native thread presents to, from 520.
CONTENT_SURFACE_MS = [520 + i * 16 for i in range(10)]


def content_after(*, settled: bool = False, touched: bool = False, cut: bool = False,
                  surface: bool = False) -> bytes:
    """The scene above. `settled` is an app whose first frame is its content:
    two frames after it, and nothing more. `touched` puts a tap on the app
    at 600, `cut` stops the recording there, in the middle of the frames,
    and `surface` adds a SurfaceView presented to by a thread of its own."""
    main = [
        ("bindApplication", 100, 100, []),
        ("activityStart", 200, 40, [(f"performCreate:{CONTENT_ACTIVITY}", 202, 36, [])]),
        ("activityResume", 240, 10, []),
        ("Choreographer#doFrame 1", 255, 40, [("traversal", 256, 38, [])]),
    ]
    on_cpu = [(100, 250), (255, 295)]
    drawn = [("DrawFrames 1", 290, 8, [])]
    frames = [310, 326] if settled else CONTENT_FRAMES_MS
    if not settled:
        main.append(("WebViewChromiumAwInit.startChromiumLockedSync",
                     CONTENT_ENGINE_MS[0], CONTENT_ENGINE_MS[1] - CONTENT_ENGINE_MS[0], []))
        on_cpu.append(CONTENT_ENGINE_MS)
    for i, at in enumerate([*frames, CONTENT_LATE_MS]):
        main.append((f"Choreographer#doFrame {i + 2}", at, CONTENT_FRAME_MS,
                     [("traversal", at + 1, CONTENT_FRAME_MS - 2, [])]))
        on_cpu.append((at, at + CONTENT_FRAME_MS))
        web = (not settled and CONTENT_WEBVIEW_FROM <= i < len(frames))
        drawn.append((f"DrawFrames {i + 2}", at + CONTENT_FRAME_MS, 4,
                      [("WebViewFunctor::drawGl", at + CONTENT_FRAME_MS + 1, 2, [])]
                      if web else []))
    if touched:
        main.append((_input(CONTENT_TAP_MS, 0x3C4D), CONTENT_TAP_MS + 0.5, 2, []))
        on_cpu.append((CONTENT_TAP_MS + 0.5, CONTENT_TAP_MS + 3))
    presents = ([_present("QueuePresentKHR", f"{SURFACE}#2", at)
                 for at in CONTENT_SURFACE_MS] if surface else [])

    builder = TraceProtoBuilder()
    config(builder, frames=False)
    process_tree(builder, [(APP_PID, APP_NAME, {TID_MAIN: APP_NAME[-15:],
                                                TID_RENDER: "RenderThread",
                                                TID_RENDERER: "Thread-7"}),
                           (SS_PID, SS_NAME, {SS_PID: SS_NAME})])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {0: [], 1: [], 2: []}
    for start, end in sorted(on_cpu):
        by_cpu[0] += [(ms(start), next(seq), "sched", "swapper/0", 0, R, APP_NAME[-15:], TID_MAIN),
                      (ms(end), next(seq), "sched", APP_NAME[-15:], TID_MAIN, S, "swapper/0", 0)]
    for tid, cpu, slices in ((TID_MAIN, 0, main), (TID_RENDER, 2, drawn),
                             (TID_RENDERER, 2, presents)):
        for ts, order, kind, name in _flatten(slices, [], seq):
            buf = f"B|{APP_PID}|{name}\n" if kind == "B" else f"E|{APP_PID}\n"
            by_cpu[cpu].append((ts, order, "print", tid, buf))
    name = "launchingActivity#1"
    began, drew = CONTENT_LAUNCH_MS
    by_cpu[1] += [(ms(at), next(seq), "print", SS_PID, buf + "\n") for at, buf in (
        (began, f"S|{SS_PID}|{name}|1"), (drew, f"F|{SS_PID}|{name}|1"),
        (drew, f"B|{SS_PID}|{name}:completed-cold:{APP_NAME}"), (drew, f"E|{SS_PID}"))]
    if cut:
        by_cpu = {cpu: [e for e in events if e[0] <= ms(CONTENT_TAP_MS)]
                  for cpu, events in by_cpu.items()}
    ftrace(builder, by_cpu)
    return builder.serialize()


# --- processes that start and end inside the recording ------------------------------
#
# Two scenes of their own, with zygote and the app's uid, and processes the
# recording sees begin and end: a process list read again as each one starts,
# `task_newtask` as its parent forks it and `sched_process_free` as it goes,
# the way a phone records them.
#
# `restarted()` (#1072): the app's process lived before the recording, took a
# tap at 300 ms, drew ten frames and died at 500: what an app that clears its
# data and starts itself again does, a browser's "clear everything" among
# them. Its `:clear` process lived from 450 to 700, across the restart.
# Zygote started the app's process again at 560 under the same name and uid,
# and the platform recorded its launch, 540 to 900. The first life has 21
# slices, the second 11.
#
# `native_child()` (#1073): the app, alive through the recording, starts a
# native helper by fork and exec at 300, as Crashpad does. The fork lives 60
# ms under the app's own name, forks again and goes; its child runs the
# helper, named by the helper's path under the app's install directory.
#
# `crashed()` (#1123): the app crashes while it starts. The intent at 40,
# zygote starts the app's process at 100, and its main thread opens
# `bindApplication` at 110 and never closes it: at 540 it reports the
# exception to the system, and the process ends at 600. The platform cancels
# the launch at 580, and the system's dialog that says the app stopped is
# the trace's one launch, CRASH_DIALOG's, 620 to 800.
ZYGOTE_PID = 300
APP_UID = 10123
RESTART_NEW_PID = 4300
RESTART_CLEAR_PID = 4250
RESTART_CLEAR_NAME = f"{APP_NAME}:clear"
RESTART_TAP_MS = 300
RESTART_DIED_MS = 500
RESTART_BORN_MS = 560
RESTART_CLEAR_MS = (450, 700)
RESTART_LAUNCH_MS = (540, 900)
CHILD_FORK_PID = 4400
CHILD_HELPER_PID = 4401
CHILD_FORK_MS = (300, 360)
CHILD_HELPER = f"{INSTALL[0]}lib/arm64/libcrashpad_handler.so"
CRASH_LAUNCH_MS = (40, 580)
CRASH_BORN_MS = 100
CRASH_DIED_MS = 600
CRASH_DIALOG = "com.example.errors"
CRASH_DIALOG_MS = (620, 800)
_NEWTASK = 0x01200011   # SIGCHLD, CLONE_CHILD_SETTID, CLONE_CHILD_CLEARTID: a process


def _listed(builder, at: float, processes) -> None:
    """The process list read at `at` ms: (pid, ppid, cmdline, {tid: name})."""
    packet = builder.add_packet()
    packet.timestamp = ms(at)
    for pid, ppid, cmdline, threads in processes:
        proc = packet.process_tree.processes.add()
        proc.pid, proc.ppid, proc.uid = pid, ppid, APP_UID if pid >= APP_PID else 1000
        proc.cmdline.extend(cmdline)
        for tid, name in threads.items():
            packet.process_tree.threads.add(tid=tid, tgid=pid, name=name)


def _frames_at(pid: int, starts) -> list[tuple[float, str]]:
    """A main thread's 8 ms frames with a 6 ms `traversal`, as atrace lines."""
    out = []
    for i, at in enumerate(starts):
        out += [(at, f"B|{pid}|Choreographer#doFrame {900 + i}\n"),
                (at + 1, f"B|{pid}|traversal\n"), (at + 7, f"E|{pid}\n"), (at + 8, f"E|{pid}\n")]
    return out


def restarted() -> bytes:
    """The scene above: pid 4100 to 500 ms, pid 4300 from 560 ms."""
    builder = TraceProtoBuilder()
    config(builder, frames=False)
    zygote = (ZYGOTE_PID, 1, ["zygote64"], {ZYGOTE_PID: "main"})
    _listed(builder, 0, [zygote, (APP_PID, ZYGOTE_PID, [APP_NAME], {APP_PID: APP_NAME[-15:]}),
                         (SS_PID, 1, [SS_NAME], SS_THREADS)])
    clear_threads = {RESTART_CLEAR_PID: RESTART_CLEAR_NAME[-15:]}
    new_threads = {RESTART_NEW_PID: APP_NAME[-15:]}
    born, gone = RESTART_CLEAR_MS
    _listed(builder, born + 1, [(RESTART_CLEAR_PID, ZYGOTE_PID, [RESTART_CLEAR_NAME],
                                 clear_threads)])
    _listed(builder, RESTART_BORN_MS + 1, [(RESTART_NEW_PID, ZYGOTE_PID, [APP_NAME], new_threads)])
    seq = iter(range(10**6))
    old = _frames_at(APP_PID, [20 + 45 * i for i in range(10)]) + [
        (RESTART_TAP_MS, f"B|{APP_PID}|deliverInputEvent src=0x1002 eventTimeNano=1 id=0x1\n"),
        (RESTART_TAP_MS + 4, f"E|{APP_PID}\n")]
    new = [(565, f"B|{RESTART_NEW_PID}|bindApplication\n"), (640, f"E|{RESTART_NEW_PID}\n"),
           (645, f"B|{RESTART_NEW_PID}|activityStart\n"), (700, f"E|{RESTART_NEW_PID}\n"),
           (702, f"B|{RESTART_NEW_PID}|activityResume\n"), (706, f"E|{RESTART_NEW_PID}\n"),
           *_frames_at(RESTART_NEW_PID, [720 + 40 * i for i in range(4)])]
    by_cpu: dict[int, list] = {
        0: [(ms(t), next(seq), "print", APP_PID, buf) for t, buf in sorted(old)],
        1: [(ms(t), next(seq), "print", RESTART_NEW_PID, buf) for t, buf in new],
        2: [(ms(born), next(seq), "newtask", ZYGOTE_PID, RESTART_CLEAR_PID, "main"),
            (ms(RESTART_DIED_MS), next(seq), "free", APP_PID, APP_NAME[-15:]),
            (ms(RESTART_BORN_MS), next(seq), "newtask", ZYGOTE_PID, RESTART_NEW_PID, "main"),
            (ms(gone), next(seq), "free", RESTART_CLEAR_PID, RESTART_CLEAR_NAME[-15:])],
    }
    name = f"launchingActivity#{LAUNCH_ID}"
    began, drew = RESTART_LAUNCH_MS
    by_cpu[3] = [(ms(at), next(seq), "print", SS_PID, buf + "\n") for at, buf in (
        (began, f"S|{SS_PID}|{name}|{LAUNCH_ID}"), (drew, f"F|{SS_PID}|{name}|{LAUNCH_ID}"),
        (drew, f"B|{SS_PID}|{name}:completed-cold:{APP_NAME}"), (drew, f"E|{SS_PID}"))]
    # The recording runs on past the last frame: the second life is alive at its end.
    by_cpu[3].append((ms(1000), next(seq), "print", SS_PID, f"B|{SS_PID}|idle\n"))
    by_cpu[3].append((ms(1001), next(seq), "print", SS_PID, f"E|{SS_PID}\n"))
    ftrace(builder, by_cpu)
    return builder.serialize()


def native_child() -> bytes:
    """The scene above: the app, its 60 ms fork under its own name, and the
    helper that fork's child runs."""
    builder = TraceProtoBuilder()
    config(builder, frames=False)
    main = {APP_PID: APP_NAME[-15:]}
    _listed(builder, 0, [(ZYGOTE_PID, 1, ["zygote64"], {ZYGOTE_PID: "main"}),
                         (APP_PID, ZYGOTE_PID, [APP_NAME], main)])
    born, gone = CHILD_FORK_MS
    # Read while the fork still had the app's command line, before the exec.
    _listed(builder, born + 5, [
        (CHILD_FORK_PID, APP_PID, [APP_NAME], {CHILD_FORK_PID: APP_NAME[-15:]}),
        (CHILD_HELPER_PID, CHILD_FORK_PID, [CHILD_HELPER, "--database=/data/data/x"],
         {CHILD_HELPER_PID: "libcrashpad_han"})])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {
        0: [(ms(t), next(seq), "print", APP_PID, buf)
            for t, buf in _frames_at(APP_PID, [20 + 45 * i for i in range(20)])],
        1: [(ms(born), next(seq), "newtask", APP_PID, CHILD_FORK_PID, APP_NAME[-15:]),
            (ms(born + 2), next(seq), "newtask", CHILD_FORK_PID, CHILD_HELPER_PID, APP_NAME[-15:]),
            (ms(gone), next(seq), "free", CHILD_FORK_PID, APP_NAME[-15:])],
    }
    ftrace(builder, by_cpu)
    return builder.serialize()


# `debug_beside()` (#1113): the app's release build and its debug build,
# installed beside it as `com.example.app.debug`, both alive through the
# recording. The release draws ten frames, the debug build twenty — a sync
# job, a widget update — so it has more slices: `com.example.app*` took it.
DEBUG_PID = 4500
DEBUG_NAME = f"{APP_NAME}.debug"


def debug_beside() -> bytes:
    """The scene above: the release build with 20 slices, its debug build with 40."""
    builder = TraceProtoBuilder()
    config(builder, frames=False)
    _listed(builder, 0, [(ZYGOTE_PID, 1, ["zygote64"], {ZYGOTE_PID: "main"}),
                         (APP_PID, ZYGOTE_PID, [APP_NAME], {APP_PID: APP_NAME[-15:]}),
                         (DEBUG_PID, ZYGOTE_PID, [DEBUG_NAME], {DEBUG_PID: DEBUG_NAME[-15:]})])
    seq = iter(range(10**6))
    by_cpu: dict[int, list] = {
        0: [(ms(t), next(seq), "print", APP_PID, buf)
            for t, buf in _frames_at(APP_PID, [20 + 45 * i for i in range(10)])],
        1: [(ms(t), next(seq), "print", DEBUG_PID, buf)
            for t, buf in _frames_at(DEBUG_PID, [25 + 22 * i for i in range(20)])],
    }
    ftrace(builder, by_cpu)
    return builder.serialize()


def crashed(died: bool = True, launched: bool = True) -> bytes:
    """The scene above. `died=False` keeps the app's process alive to the
    end of the recording, and `launched=False` leaves out the app's launch:
    a process the system started for something else. Neither is a crash
    while the app started."""
    builder = TraceProtoBuilder()
    config(builder, frames=False)
    _listed(builder, 0, [(ZYGOTE_PID, 1, ["zygote64"], {ZYGOTE_PID: "main"}),
                         (SS_PID, 1, [SS_NAME], SS_THREADS)])
    _listed(builder, CRASH_BORN_MS + 1,
            [(APP_PID, ZYGOTE_PID, [APP_NAME], {APP_PID: APP_NAME[-15:]})])
    seq = iter(range(10**6))
    main = [(110, "B|{pid}|bindApplication\n"), (112, "B|{pid}|makeApplication\n"),
            (118, "E|{pid}\n"), (540, "B|{pid}|binder transaction\n")]
    by_cpu: dict[int, list] = {
        0: [(ms(t), next(seq), "print", APP_PID, buf.format(pid=APP_PID)) for t, buf in main],
        1: [(ms(CRASH_BORN_MS), next(seq), "newtask", ZYGOTE_PID, APP_PID, "main")],
    }
    if died:
        by_cpu[1].append((ms(CRASH_DIED_MS), next(seq), "free", APP_PID, APP_NAME[-15:]))
    began, canceled = CRASH_LAUNCH_MS
    marks = []
    if launched:
        app = f"launchingActivity#{LAUNCH_ID}"
        marks += [(began, f"S|{SS_PID}|{app}|{LAUNCH_ID}"),
                  (began + 20, f"S|{SS_PID}|launching: {APP_NAME}|0"),
                  (canceled, f"F|{SS_PID}|launching: {APP_NAME}|0"),
                  (canceled, f"F|{SS_PID}|{app}|{LAUNCH_ID}"),
                  (canceled, f"B|{SS_PID}|{app}:canceled:{APP_NAME}"), (canceled, f"E|{SS_PID}")]
    dialog, drawn = CRASH_DIALOG_MS
    other = f"launchingActivity#{LAUNCH_ID + 1}"
    marks += [(dialog, f"S|{SS_PID}|{other}|{LAUNCH_ID + 1}"),
              (drawn, f"F|{SS_PID}|{other}|{LAUNCH_ID + 1}"),
              (drawn, f"B|{SS_PID}|{other}:completed:{CRASH_DIALOG}"), (drawn, f"E|{SS_PID}"),
              # The recording runs on past the dialog's first frame.
              (1000, f"B|{SS_PID}|idle"), (1001, f"E|{SS_PID}")]
    by_cpu[2] = [(ms(at), next(seq), "print", SS_PID, buf + "\n") for at, buf in marks]
    ftrace(builder, by_cpu)
    return builder.serialize()


# `failed_start()` (#1157): `am start -W` inside the recording, and the
# platform's start of the activity fails before any process of the app
# exists. system_server opens `launchingActivity#1` at the intent, 40 ms,
# and closes it 3 ms later with the instant `launchingActivity#1:failed`,
# which names no package. Zygote starts nothing.
FAILED_LAUNCH_MS = (40, 43)


def failed_start(beside: str | None = None) -> bytes:
    """The scene above: zygote and system_server, and no process of the app.
    `beside` adds a process of that name, alive through the recording: an
    app's process under a name cut to comm's fifteen characters."""
    builder = TraceProtoBuilder()
    config(builder, frames=False)
    others = [(APP_PID, ZYGOTE_PID, [beside], {APP_PID: beside})] if beside else []
    _listed(builder, 0, [(ZYGOTE_PID, 1, ["zygote64"], {ZYGOTE_PID: "main"}),
                         (SS_PID, 1, [SS_NAME], SS_THREADS), *others])
    seq = iter(range(10**6))
    began, failed = FAILED_LAUNCH_MS
    name = f"launchingActivity#{LAUNCH_ID}"
    marks = [(began, f"S|{SS_PID}|{name}|{LAUNCH_ID}"),
             (failed, f"F|{SS_PID}|{name}|{LAUNCH_ID}"),
             (failed, f"B|{SS_PID}|{name}:failed"), (failed, f"E|{SS_PID}"),
             # The recording runs on: `am start -W` returned, nothing started.
             (1000, f"B|{SS_PID}|idle"), (1001, f"E|{SS_PID}")]
    ftrace(builder, {0: [(ms(at), next(seq), "print", SS_PID, buf + "\n")
                         for at, buf in marks]})
    return builder.serialize()


# --- the recording's own account of itself ---------------------------------------
#
# The tracing service writes the config a recording ran with at the head of
# its trace, and trace_processor prints it back as `trace_config_pbtxt`. It is
# the one place a trace says what it asked for: whether the atrace categories
# a detector reads were among them, whether composable names were, whether a
# sampler was. A trace with no such packet says nothing, and `needs` then
# takes nothing it cannot see for granted.

# What `collect` records by default, `DEFAULT_CATEGORIES` in runner.py.
RECORDED_CATEGORIES = ("am", "wm", "gfx", "view", "dalvik", "binder_driver",
                       "res", "database", "aidl")
SCHED_EVENTS = ("sched/sched_switch", "sched/sched_waking",
                "sched/sched_process_exit", "sched/sched_process_free",
                "task/task_newtask", "task/task_rename")
# `ENVIRONMENT_EVENTS` in runner.py.
STATE_EVENTS = ("power/cpu_frequency", "sched/sched_blocked_reason",
                "thermal/thermal_temperature", "thermal/cdev_update")


def config(builder, *, categories=RECORDED_CATEGORIES, environment: bool = True,
           frames: bool = True, names: bool = False, sampling: bool = False,
           package: str = APP_NAME, topology: bool = True,
           app_sections: bool = True) -> None:
    """The config a recording like this one ran with, as one packet.

    One, because trace_processor keeps the last it meets: a second packet
    for the sampler, or for the track_event source, replaced the first and
    left the recording saying less than it asked for.

    `app_sections=False` leaves the package out of `atrace_apps`: a
    recording that did not ask for the app's own sections, `Trace.beginSection`
    and what androidx writes through it.
    """
    asked = builder.add_packet().trace_config
    ftrace_source = asked.data_sources.add().config
    ftrace_source.name = "linux.ftrace"
    ftrace_source.ftrace_config.ftrace_events.extend(
        [*SCHED_EVENTS, *(STATE_EVENTS if environment else ())])
    ftrace_source.ftrace_config.atrace_categories.extend(categories)
    if app_sections:
        ftrace_source.ftrace_config.atrace_apps.append(package)
    stats = asked.data_sources.add().config
    stats.name = "linux.process_stats"
    stats.process_stats_config.scan_all_processes_on_start = True
    if frames:
        asked.data_sources.add().config.name = "android.surfaceflinger.frametimeline"
    if topology:
        asked.data_sources.add().config.name = "linux.system_info"
    if names:
        source = asked.data_sources.add().config
        source.name = "track_event"
        source.track_event_config.disabled_categories.append("*")
        source.track_event_config.enabled_categories.append("rendering")
    if sampling:
        perf = asked.data_sources.add().config
        perf.name = "linux.perf"
        perf.target_buffer = 1
        perf.perf_event_config.timebase.frequency = SAMPLING_HZ
        perf.perf_event_config.callstack_sampling.kernel_frames = False


def build(frames: bool = True, environment: bool = True,
          sampling: str | None = None, names: bool = False,
          crowded: bool = False, categories=None, composables: bool = True,
          compose: bool = True, app_sections: bool = True,
          fully_drawn: str | None = None, stuffed: bool = False,
          smooth: bool = False, dropped: bool = False,
          answered: bool = True, heap: bool = True,
          activities: tuple[str, ...] = (), boot: bool = False,
          drawing: bool = False, realtime_ns: int | None = None,
          unfinished: bool = False, surface: str | None = None,
          window: str | None = None, cut: bool = False, topology: bool = True,
          worker: tuple[str, ...] | None = None, main: tuple[str, ...] = (),
          own_frames: bool = True, in_process: bool = False,
          recompose: bool = False, launching: str | None = None) -> bytes:
    """The fixture trace. `frames=False` leaves out the frame timeline.

    Android 11 and below, and any trace recorded without the
    android.surfaceflinger.frametimeline data source, have no frame timeline
    at all. That is the common case for a while yet, and frame_jank has to
    meet it with silence rather than an error.

    `environment=False` leaves out the platform state the same way: every
    trace recorded before echolot asked for those sources, and every one
    recorded with `runner.environment: false`, arrives without them. The
    report has to say "not recorded" for those and never "the device held
    steady", which is a different sentence and the one a comparison would act
    on.

    `sampling` is what became of callstack sampling: `"arrived"`, `"asked"`
    for a config that asked and a sampler that never ran, `"minified"` for
    samples that arrived from a build R8 minified, `"benchmark"` for the same
    build installed as `BENCHMARK`, or `None` for a recording that never
    asked. `None` by default, because that is the default
    recording. (The sample report in docs/analysing.md comes from echolot/demo.py.)

    `names=True` writes the config `runner.compose_names` records with, a
    `track_event` source for Compose's category. The composables themselves
    are in the trace either way: they are slices like any other. Unless
    `composables=False`, a recording of an app that writes none, or whose
    names nobody switched on.

    `compose=False` is an app with no Compose at all, one that draws with
    Views: the composables go and so does every section the Compose runtime
    writes whatever runtime-tracing does — `Compose:recompose`,
    `Recomposer:recompose`, `AndroidOwner:onMeasure` — with what is under
    them (#1309). `app_sections=False` writes the config of a recording that
    did not ask for the app's own sections (see `config`); the slices stay.

    `categories` is the atrace categories the recording's config asks for,
    `RECORDED_CATEGORIES` — what `collect` records — by default. Only the
    config changes: the slices a category writes stay, and what a detector
    needs of the trace is the config's word on it (see needs.py).

    `crowded=True` puts the main thread in the CPU queue behind the app's own
    thread and another process's, and more of the app's threads in the
    queue at once than there are cores (see `_crowded`).

    `fully_drawn` plants a `reportFullyDrawn()` call: `"app"`, `"system_server"`
    or `"early"` (see `_fully_drawn`). `None` by default: the app never calls
    it.

    `stuffed=True` draws the app's frames from `STUFFED_FRAMES`, a list that
    runs a frame behind, in place of `APP_FRAMES`; `smooth=True` from
    `SMOOTH_FRAMES`, a build that keeps up; `dropped=True` from
    `DROPPED_FRAMES`, a scroll whose RenderThread skips draws.

    `answered=False` writes the main thread's binder transactions as plain
    atrace slices, the same names and times with no server behind them, and
    `heap=False` leaves out the runtime's heap counter: what a trace from an
    older device, or from a tool that recorded less, gives the standard
    library to read (#514).

    `activities` plants a `performCreate:<class>` slice on the main thread for
    each class named, in order, the way Android 12 and on trace an activity's
    creation: a launch that ended on the last of them (#909). None by
    default, as on an older phone. `boot=True` plants the app's
    `BOOT_COMPLETED` receiver on the main thread inside the launch, as
    Android 15 runs it on the first start after a force-stop (#910).

    `drawing=True` gives every idle stretch of the window to SurfaceFlinger
    and system_server, the processes that draw a launch (see `_drawing`).

    `realtime_ns` is the wall clock at the trace's clock's zero, written as
    the clock snapshot a phone's tracing service writes at the head of every
    trace: what says when a recording was made (#848). None by default: no
    snapshot, as in a trace written by a tool that keeps none.

    `unfinished=True` stops the recording before the launch's first frame:
    its `launchingActivity` section opens and never closes, as on a debug
    build whose cold start outlasted `runner.duration_ms` (#921).

    `surface` gives the app a `SurfaceView` its own thread presents 60 frames
    on in the window, by Vulkan, beside its RenderThread's frames of the
    window (#1011): `"unjudged"` with none of them in the frame timeline, as
    a map or a game has it, `"judged"` with 40 of them there. None by
    default.

    `own_frames=False` keeps the frame timeline, with the other process's
    frames and SurfaceFlinger's, and leaves the app's out of it: a window in
    which the app drew nothing the timeline holds, a background worker's or
    one that closed before the first frame (#1212).

    `window` names the queue of the app's window its RenderThread presents
    those frames of the window to, `WINDOW_QUEUE` by default:
    `WINDOW_QUEUE_HASH_FIRST` as a Samsung phone names it (#1107). Given
    alone, the RenderThread's frames of the window are there and no
    `SurfaceView`.

    `cut=True` writes the app's process into the process list under a name
    cut from the front, `CUT_NAME`, and names the other app's process
    `BENCHMARK_PROCESS`, as one trace in fifteen of a startup
    macrobenchmark's round carried them (#466): the platform's launch is
    still the app's, by its package, and `com.example.app*` matches the
    benchmark's process alone.

    `topology=False` leaves out the `linux.system_info` packet and the source
    in the config, as every trace `collect` recorded before it asked for them
    (#1022): trace_processor then knows no kind of core, and the report has
    no `environment.cores`.

    With `sampling`, `worker` gives the worker's 28 sampled stacks by their
    keys in `SAMPLE_STACKS`, in place of `WORKER_STACKS`, and `main` samples
    the main thread inside the window, one stack every 10 ms from
    `MAIN_SAMPLED_FROM`: what a set whose repeats ran a little differently
    looks like, for `compare` to set function against function (#1065).

    `in_process=True` writes the composables the way `runtime-tracing` 1.13
    and on writes them: not under the `Compose:recompose` that composed them,
    but on a track of the app's own trace (`in_process_track`), which the
    system trace's slices are never merged with (#1382). Same names, same
    times; only the nesting is gone. `recompose=True` adds to that track what
    recomposition tracing writes beside them: its causes in the window
    (`RECOMPOSED`) and the groups they set off after it (`RECOMPOSE_GROUPS`),
    #1386 and #1387.

    `launching` writes the launch as Android 11 does (`_launching`), its
    section named `launching: <launching>`, and forks the app's process
    inside it: `APP_NAME` for the launch as the platform names it, or
    `LAUNCHING_TIMED` for a Xiaomi phone's, with the time after the package.
    """
    sched, threads, other_threads = list(SCHED), dict(THREADS), dict(OTHER_THREADS)
    if crowded:
        sched, threads, other_threads = _crowded(sched, threads, other_threads)
    sf_threads, ss_threads = SF_THREADS, SS_THREADS
    if drawing:
        sched, sf_threads, ss_threads = _drawing(sched)
    builder = TraceProtoBuilder()
    config(builder, categories=RECORDED_CATEGORIES if categories is None else categories,
           environment=environment, frames=frames, names=names, sampling=bool(sampling),
           topology=topology, app_sections=app_sections)
    if topology:
        cpu_info(builder, TOPOLOGY)
    if realtime_ns is not None:
        snapshot = builder.add_packet().clock_snapshot
        snapshot.clocks.add(clock_id=6, timestamp=0)  # BOOTTIME, the trace's clock
        snapshot.clocks.add(clock_id=1, timestamp=realtime_ns)  # REALTIME
    if surface:
        threads = {**threads, TID_RENDERER: "Thread-7", TID_RENDER: "RenderThread"}
    elif window:
        threads = {**threads, TID_RENDER: "RenderThread"}
    process_tree(builder, [*([] if launching else
                             [(APP_PID, CUT_NAME if cut else APP_NAME, threads)]),
                           (OTHER_PID, BENCHMARK_PROCESS if cut else OTHER_NAME, other_threads),
                           (SF_PID, SF_NAME, sf_threads),
                           (SS_PID, SS_NAME, ss_threads),
                           (KS_PID, KS_NAME, KS_THREADS)])

    if frames:
        _frames(builder, () if not own_frames else STUFFED_FRAMES if stuffed
                else SMOOTH_FRAMES if smooth else DROPPED_FRAMES if dropped else APP_FRAMES,
                SURFACE_FRAMES if surface == "judged" else ())
    if sampling:
        _samples(builder, arrived=sampling in ("arrived", "minified", "benchmark"),
                 minified=sampling in ("minified", "benchmark"),
                 installed=BENCHMARK if sampling == "benchmark" else None,
                 worker=worker, main=main)

    # Collect ftrace events per CPU.
    by_cpu: dict[int, list] = {}
    tid_to_cpu = {tid: cpu for cpu, tid, *_ in sched}
    tid_to_tgid = {tid: APP_PID for tid in threads}
    tid_to_tgid.update({tid: OTHER_PID for tid in other_threads})
    names = dict(threads)
    names.update(other_threads)
    names.update(sf_threads)
    names.update(ss_threads)

    seq = iter(range(10**6))

    # sched_switch: entering and leaving Running.
    for cpu, tid, start, end, end_state in sched:
        idle = f"swapper/{cpu}"
        by_cpu.setdefault(cpu, []).append(
            (ms(start), next(seq), "sched", idle, 0, R, names[tid], tid)
        )
        by_cpu[cpu].append(
            (ms(end), next(seq), "sched", names[tid], tid, end_state, idle, 0)
        )

    # sched_waking: who ended a sleep.
    for at, waker, wakee in WAKINGS:
        by_cpu[tid_to_cpu[waker]].append(
            (ms(at) - 1, next(seq), "waking", waker, wakee, names[wakee], tid_to_cpu[wakee]))

    # atrace print: the slices.
    all_slices = dict(SLICES)
    if not composables:
        all_slices = {tid: _without_composables(tree) for tid, tree in all_slices.items()}
    if not compose:
        all_slices = {tid: _without_compose(tree) for tid, tree in all_slices.items()}
    calls: list = []
    if in_process and composables:
        all_slices[TID_MAIN], calls = _split_composables(all_slices[TID_MAIN])
    all_slices.update(OTHER_SLICES)
    drawn_app, drawn_seen = _fully_drawn(fully_drawn) if fully_drawn else ([], [])
    created = [(f"performCreate:{cls}", at, CREATED_MS, [])
               for cls, at in zip(activities, CREATED_AT_MS, strict=False)]
    received = [(BOOT_RECEIVER, BOOT_AT_MS, BOOT_MS, [])] if boot else []
    for tid, tree_slices in all_slices.items():
        if tid == TID_MAIN:
            # After the thread's own: atrace nests by time, so an early call
            # lands inside `AppStart` wherever it is written here.
            tree_slices = [*tree_slices, *drawn_app, *created, *received]
        events = _flatten(tree_slices, [], seq)
        cpu = tid_to_cpu[tid]
        tgid = tid_to_tgid[tid]
        for ts, order, kind, name in events:
            buf = f"B|{tgid}|{name}\n" if kind == "B" else f"E|{tgid}\n"
            by_cpu.setdefault(cpu, []).append(
                (ts, order, "print", tid, buf)
            )

    # The presents of `surface` and `window`, on CPU 0: their threads have no
    # time on a CPU of their own here, and a print needs a CPU to sit on.
    planted = _surface_slices(bool(surface), window or WINDOW_QUEUE) if surface or window else {}
    for tid, tree_slices in planted.items():
        for ts, order, kind, name in _flatten(tree_slices, [], seq):
            buf = f"B|{APP_PID}|{name}\n" if kind == "B" else f"E|{APP_PID}\n"
            by_cpu.setdefault(0, []).append((ts, order, "print", tid, buf))

    # atrace async sections: S and F carry the name and a cookie, and the
    # process rather than the thread. Emitted from the main thread's CPU
    # because an ftrace event needs a CPU to sit on; the parser ties the
    # section to the pid in the buffer, not to the thread that wrote it.
    for name, start, dur, cookie in ASYNC_SLICES:
        cpu = tid_to_cpu[TID_MAIN]
        by_cpu.setdefault(cpu, []).append(
            (ms(start), next(seq), "print", TID_MAIN, f"S|{APP_PID}|{name}|{cookie}\n"))
        by_cpu[cpu].append(
            (ms(start + dur), next(seq), "print", TID_MAIN, f"F|{APP_PID}|{name}|{cookie}\n"))

    # The binder driver's events: a call, its arrival, the answer, and the
    # answer's arrival back at the caller. The server's side on CPU 0, as any
    # other process's here; the method it names is an atrace slice inside its
    # reply, as an AIDL server writes it.
    if answered:
        for n, (tid, start, dur, server_pid, server_tid, method) in enumerate(BINDER_CALLS):
            call, answer = 2 * n + 1, 2 * n + 2
            cpu = tid_to_cpu[tid]
            by_cpu.setdefault(cpu, []).append(
                (ms(start), next(seq), "binder", tid, call, server_pid, server_tid, False))
            by_cpu.setdefault(0, []).append(
                (ms(start + 0.1), next(seq), "received", server_tid, call))
            if method:
                by_cpu[0].append((ms(start + 0.2), next(seq), "print", server_tid,
                                  f"B|{server_pid}|{method}\n"))
                by_cpu[0].append((ms(start + dur - 0.2), next(seq), "print", server_tid,
                                  f"E|{server_pid}\n"))
            by_cpu[0].append(
                (ms(start + dur - 0.1), next(seq), "binder", server_tid, answer,
                 tid_to_tgid[tid], tid, True))
            by_cpu[cpu].append((ms(start + dur), next(seq), "received", tid, answer))
    else:
        # A recording whose binder slices came without the driver's events:
        # the same two names and times, as atrace writes any slice, and
        # nothing to say who answered.
        for tid, start, dur, *_ in BINDER_CALLS:
            for at, buf in ((start, f"B|{tid_to_tgid[tid]}|binder transaction\n"),
                            (start + dur, f"E|{tid_to_tgid[tid]}\n")):
                by_cpu.setdefault(tid_to_cpu[tid], []).append(
                    (ms(at), next(seq), "print", tid, buf))

    # The runtime's heap size, from the collector's thread.
    if heap:
        for at, kb in HEAP_KB:
            by_cpu.setdefault(tid_to_cpu[TID_HEAP], []).append(
                (ms(at), next(seq), "print", TID_HEAP, f"C|{APP_PID}|Heap size (KB)|{kb}\n"))

    # atrace counters: the ANR record, from system_server rather than from us.
    for at, name in ANR_COUNTERS:
        by_cpu.setdefault(0, []).append(
            (ms(at), next(seq), "print", SS_PID, f"C|{SS_PID}|{name}|1\n")
        )

    # system_server's record of `reportFullyDrawn()`, on its own thread.
    for at, order, kind, name in _flatten(drawn_seen, [], seq):
        buf = f"B|{SS_PID}|{name}\n" if kind == "B" else f"E|{SS_PID}\n"
        by_cpu.setdefault(0, []).append((at, order, "print", SS_PID, buf))

    # The launch, from system_server too. The completion is an instant: a
    # begin and an end at one timestamp, which is a slice of no length.
    launch = f"launchingActivity#{LAUNCH_ID}"
    marks = [(LAUNCH_AT_MS, f"S|{SS_PID}|{launch}|{LAUNCH_ID}")]
    if launching:
        marks = _launching(launching)
    elif not unfinished:
        marks += [(LAUNCH_DRAWN_MS, f"F|{SS_PID}|{launch}|{LAUNCH_ID}"),
                  (LAUNCH_DRAWN_MS, f"B|{SS_PID}|{launch}:completed:{APP_NAME}"),
                  (LAUNCH_DRAWN_MS, f"E|{SS_PID}")]
    if launching:
        _listed(builder, LAUNCHING_FORKED_MS + 1,
                [(APP_PID, ZYGOTE_PID, [CUT_NAME if cut else APP_NAME], threads)])
        by_cpu.setdefault(0, []).append(
            (ms(LAUNCHING_FORKED_MS), next(seq), "newtask", ZYGOTE_PID, APP_PID, "main"))
    for at, buf in marks:
        by_cpu.setdefault(0, []).append((ms(at), next(seq), "print", SS_PID, buf + "\n"))

    # The platform state. Frequency belongs to its own CPU's bundle — that is
    # where a real kernel writes it. Thermal is a property of the device rather
    # than of a core, so it goes on CPU 0 like any other global event. Why a
    # task blocked is one of the same events (`ENVIRONMENT_EVENTS` in
    # runner.py), so a recording with `runner.environment: false` has none of
    # it, and `io_wait` has no disk flag to read.
    if environment:
        for tid, at, io in BLOCKED_REASON:
            by_cpu.setdefault(tid_to_cpu[tid], []).append(
                (ms(at), next(seq), "blocked", tid, io))
        for cpu, at, khz in CPU_FREQ:
            by_cpu.setdefault(cpu, []).append((ms(at), next(seq), "freq", cpu, khz))
        for at, zone, milli_c in THERMAL:
            by_cpu.setdefault(0, []).append((ms(at), next(seq), "temp", zone, milli_c))
        for at, device, level in COOLING:
            by_cpu.setdefault(0, []).append((ms(at), next(seq), "cdev", device, level))

    ftrace(builder, by_cpu)
    sys_stats(builder, SYS_STATS if environment else [])
    if calls:
        first = min(c[1] for c in calls)
        in_process_track(builder, APP_PID, TID_MAIN,
                         calls + (RECOMPOSE_GROUPS if recompose else []),
                         instants=[(first + at, *rest) for at, *rest in RECOMPOSED]
                         if recompose else (),
                         flows_into=RECOMPOSE_FLOWS if recompose else None)

    return builder.serialize()


# --- the packets, for any scene ------------------------------------------------
#
# The trace's packets are written the same way whatever the scene: the demo
# (demo.py) builds an app of its own with these.

def cpu_info(builder, topology) -> None:
    """The `linux.system_info` packet: each core with the frequencies it can
    run at and its capacity, (cpus, kHz, capacity) per group of cores."""
    packet = builder.add_packet()
    packet.timestamp = BASE_NS
    for cpus, khz, capacity in topology:
        for _ in cpus:
            core = packet.cpu_info.cpus.add()
            core.processor = "AArch64 Processor rev 0 (aarch64)"
            core.frequencies.extend(khz)
            core.capacity = capacity


def process_tree(builder, processes) -> None:
    """ProcessTree, the only source of process and thread names: (pid, name, {tid: name})."""
    packet = builder.add_packet()
    packet.timestamp = BASE_NS
    tree = packet.process_tree
    for pid, name, threads in processes:
        proc = tree.processes.add()
        proc.pid = pid
        proc.ppid = 1
        proc.cmdline.append(name)
        for tid, tname in threads.items():
            thread = tree.threads.add()
            thread.tid = tid
            thread.tgid = pid
            thread.name = tname


def ftrace(builder, by_cpu: dict[int, list]) -> None:
    """One ftrace bundle per CPU, its events in time order.

    An event is a tuple: its timestamp, a sequence number that orders events
    of one timestamp, its kind, and the fields the kind needs — `sched`
    (prev_comm, prev_pid, prev_state, next_comm, next_pid), `waking` (waker
    tid, wakee tid, wakee's name, wakee's CPU; one with the kernel's
    `common_flags` is `_compact_waking`'s), `blocked` (tid, io_wait),
    `freq` (cpu, khz), `temp` (zone, millidegrees), `cdev` (device, level),
    `binder` (tid, debug id, the process and thread it goes to, whether it is
    an answer), `received` (tid, debug id), `newtask` (the parent's tid, the
    new process's pid, the parent's name: a process forked), `free` (tid, its
    name: the kernel freeing a thread that died, which trace_processor reads
    as the thread's end, and as its process's end when it is the main thread)
    and `print` (tid, atrace line).
    """
    for cpu in sorted(by_cpu):
        packet = builder.add_packet()
        packet.trusted_packet_sequence_id = 1000 + cpu
        bundle = packet.ftrace_events
        bundle.cpu = cpu
        for item in sorted(by_cpu[cpu], key=lambda e: (e[0], e[1])):
            ts, _order, kind = item[0], item[1], item[2]
            event = bundle.event.add()
            event.timestamp = ts
            if kind == "sched":
                _, _, _, prev_comm, prev_pid, prev_state, next_comm, next_pid = item
                event.pid = prev_pid
                sw = event.sched_switch
                sw.prev_comm = prev_comm
                sw.prev_pid = prev_pid
                sw.prev_prio = 120
                sw.prev_state = prev_state
                sw.next_comm = next_comm
                sw.next_pid = next_pid
                sw.next_prio = 120
            elif kind == "waking":
                _, _, _, waker, wakee, wakee_comm, wakee_cpu = item
                event.pid = waker
                wk = event.sched_waking
                wk.comm = wakee_comm
                wk.pid = wakee
                wk.prio = 120
                wk.success = 1
                wk.target_cpu = wakee_cpu
            elif kind == "blocked":
                _, _, _, tid, io = item
                event.pid = tid
                event.sched_blocked_reason.pid = tid
                event.sched_blocked_reason.io_wait = io
            elif kind == "freq":
                _, _, _, freq_cpu, khz = item
                event.pid = 0
                event.cpu_frequency.cpu_id = freq_cpu
                event.cpu_frequency.state = khz
            elif kind == "temp":
                _, _, _, zone, milli_c = item
                event.pid = 0
                event.thermal_temperature.thermal_zone = zone
                event.thermal_temperature.temp = milli_c
            elif kind == "cdev":
                _, _, _, device, level = item
                event.pid = 0
                event.cdev_update.type = device
                event.cdev_update.target = level
            elif kind == "binder":
                _, _, _, tid, debug_id, to_proc, to_thread, reply = item
                event.pid = tid
                txn = event.binder_transaction
                txn.debug_id = debug_id
                txn.to_proc = to_proc
                txn.to_thread = to_thread
                txn.reply = int(reply)
            elif kind == "received":
                _, _, _, tid, debug_id = item
                event.pid = tid
                event.binder_transaction_received.debug_id = debug_id
            elif kind == "newtask":
                _, _, _, parent, child, comm = item
                event.pid = parent
                event.task_newtask.pid = child
                event.task_newtask.comm = comm
                event.task_newtask.clone_flags = _NEWTASK
            elif kind == "free":
                _, _, _, tid, comm = item
                event.pid = 0
                event.sched_process_free.pid = tid
                event.sched_process_free.comm = comm
            else:
                _, _, _, tid, buf = item
                event.pid = tid
                event.print.buf = buf


def sys_stats(builder, rows) -> None:
    """Memory, as its own packets rather than ftrace events: on a device this
    is linux.sys_stats polling /proc, and it arrives the same way here.
    (at_ms, MemAvailable in kB, major faults so far)."""
    for at, avail_kb, faults in rows:
        packet = builder.add_packet()
        packet.timestamp = ms(at)
        packet.trusted_packet_sequence_id = 2000
        meminfo = packet.sys_stats.meminfo.add()
        meminfo.key = pb.MEMINFO_MEM_AVAILABLE
        meminfo.value = avail_kb
        vmstat = packet.sys_stats.vmstat.add()
        vmstat.key = pb.VMSTAT_PGMAJFAULT
        vmstat.value = faults


# --- a gradle round whose benchmark test failed ---------------------------------
#
# What the connected test task leaves when one test of a benchmark class fails
# inside Macrobenchmark and the others pass: a console that names the task
# and none of its tests, its first line a skipped task with `Errors` in its
# name; the result file, which names the test and what it threw; and the
# traces every test wrote, the failed one's included. Shaped on a round run
# with the Android Gradle plugin 9, the names made neutral.
GRADLE_TEST_FAILED_OUT = """\
> Task :buildSrc:checkKotlinCompilerVersion
> Task :buildSrc:checkKotlinGradlePluginConfigurationErrors SKIPPED
> Task :buildSrc:compileKotlin UP-TO-DATE
> Task :buildSrc:jar UP-TO-DATE
> Task :app:reportReleaseComposeMappingErrors
> Task :app:minifyReleaseWithR8
> Task :app:packageRelease
> Task :benchmark:packageBenchmark
> Task :benchmark:connectedBenchmarkAndroidTest FAILED
"""

GRADLE_TEST_FAILED_ERR = """\

FAILURE: Build failed with an exception.

* What went wrong:
Execution failed for task ':benchmark:connectedBenchmarkAndroidTest' (registered by plugin 'com.android.internal.test').

* Try:
> Run with --stacktrace option to get the stack trace.
> Run with --info or --debug option to get more log output.
> Get more help at https://help.gradle.org.

BUILD FAILED in 26m 6s
"""

CONNECTED_DEVICE = "SM-A515F - 13"
CONNECTED_CLASS = "com.example.benchmark.StartupBenchmark"
CONNECTED_THROWN = ("java.lang.IllegalStateException: Observed no renderthread slices in "
                    "trace - verify that your benchmark is redrawing and is hardware "
                    "accelerated (which is the default).")
# Each test, and what it threw; None for one that passed.
CONNECTED_TESTS = {"startupHot": None, "startupCold": None, "startupWarm": CONNECTED_THROWN}
CONNECTED_RESULTS = "benchmark/build/outputs/androidTest-results/connected/benchmark"
CONNECTED_TRACES = ("benchmark/build/outputs/connected_android_test_additional_output/"
                    "benchmark/connected")


def connected_results() -> str:
    """The result file the task wrote for that round, as JUnit XML."""
    cases = []
    for test, thrown in CONNECTED_TESTS.items():
        head = f'    <testcase name="{test}" classname="{CONNECTED_CLASS}" time="350.0"'
        if thrown is None:
            cases.append(head + " />")
            continue
        cases.append(
            head + ">\n      <failure>" + thrown + "\n"
            "\tat androidx.benchmark.macro.perfetto.FrameTimingQuery.getFrameData"
            "(FrameTimingQuery.kt:186)\n"
            "\tat androidx.benchmark.macro.junit4.MacrobenchmarkRule.measureRepeated"
            "(MacrobenchmarkRule.kt:87)\n"
            f"\tat {CONNECTED_CLASS}.{test}(StartupBenchmark.kt:49)\n"
            "</failure>\n    </testcase>")
    failed = sum(1 for t in CONNECTED_TESTS.values() if t)
    return ("<?xml version='1.0' encoding='UTF-8' ?>\n"
            f'<testsuites tests="{len(CONNECTED_TESTS)}" failures="{failed}" errors="0" '
            'skipped="0" time="0.000">\n'
            f'  <testsuite name="{CONNECTED_CLASS}" tests="{len(CONNECTED_TESTS)}" '
            f'failures="{failed}" errors="0" skipped="0" time="1050.0">\n'
            '    <properties>\n'
            '      <property name="device" value="emulator-5554" />\n'
            '    </properties>\n'
            + "\n".join(cases) + "\n  </testsuite>\n</testsuites>\n")


def connected_round(root: Path, iterations: int = 2) -> list[Path]:
    """Writes under `root`, a project, what the task left of that round: the
    result file and each test's traces, named as Macrobenchmark names them.
    Returns the traces."""
    results = root / CONNECTED_RESULTS
    results.mkdir(parents=True, exist_ok=True)
    (results / f"TEST-{CONNECTED_DEVICE}.xml").write_text(connected_results(),
                                                          encoding="utf-8")
    traces = root / CONNECTED_TRACES / CONNECTED_DEVICE
    traces.mkdir(parents=True, exist_ok=True)
    simple = CONNECTED_CLASS.rsplit(".", 1)[-1]
    written = []
    for k, test in enumerate(CONNECTED_TESTS):
        for i in range(iterations):
            path = traces / f"{simple}_{test}_iter{i:03d}_2026-11-26-18-{k:02d}-{i:02d}.perfetto-trace"
            path.write_bytes(f"a trace of {test}, iteration {i}".encode())
            written.append(path)
    return written


# `stale_wait()`: the trace a macrobenchmark's iteration kept when its test
# waited for a view the app no longer had. The app's process is born,
# `bindApplication` runs from 100 ms, and the scenario's end section,
# `menu_loaded`, comes 8.6 s after it began; then the app sits idle until the
# test's 20 s wait runs out and the recording stops, at 26 s. `reached=False`
# leaves the end section out: the app never got there.
STALE_END = "menu_loaded"
STALE_BOUND_MS = 100
STALE_END_MS = 8_700
STALE_STOPPED_MS = 26_000


def stale_wait(reached: bool = True) -> bytes:
    """The scene above."""
    builder = TraceProtoBuilder()
    config(builder, frames=False)
    _listed(builder, 0, [(ZYGOTE_PID, 1, ["zygote64"], {ZYGOTE_PID: "main"}),
                         (SS_PID, 1, [SS_NAME], SS_THREADS)])
    _listed(builder, STALE_BOUND_MS - 10,
            [(APP_PID, ZYGOTE_PID, [APP_NAME], {APP_PID: APP_NAME[-15:]})])
    seq = iter(range(10**6))
    main = [(STALE_BOUND_MS, "bindApplication"), (STALE_BOUND_MS + 300, None),
            (STALE_BOUND_MS + 310, "activityStart"), (STALE_BOUND_MS + 400, None),
            *_frames_at(APP_PID, [600 + 50 * i for i in range(4)])]
    if reached:
        main += [(STALE_END_MS, STALE_END), (STALE_END_MS + 5, None)]
    lines = [(at, buf if isinstance(buf, str) and buf.endswith("\n") else
              f"B|{APP_PID}|{buf}\n" if buf else f"E|{APP_PID}\n") for at, buf in main]
    ftrace(builder, {
        0: [(ms(at), next(seq), "print", APP_PID, buf) for at, buf in sorted(lines)],
        1: [(ms(STALE_BOUND_MS - 20), next(seq), "newtask", ZYGOTE_PID, APP_PID, "main")],
        # The recording runs on until the test gave up.
        2: [(ms(at), next(seq), "print", SS_PID, buf) for at, buf in (
            (STALE_STOPPED_MS, f"B|{SS_PID}|idle\n"), (STALE_STOPPED_MS + 1, f"E|{SS_PID}\n"))],
    })
    return builder.serialize()


# --- what Claude Code hands `echolot hook` (#1064) ---------------------------
#
# A hunt's project, and the events of one hunter in it, in the shape Claude
# Code's hooks reference gives them: the common fields, then the event's. A
# tool event inside a subagent carries `agent_id` and `agent_type`; a plugin's
# agent is `<plugin>:<name>`. The checks of `hook` read these, so a field the
# hook leans on and Claude Code does not send shows here first.

HOOK_ALLOWED = "app/src/main"
HOOK_HUNTER = "perf-hunter"
HOOK_SESSION = "0d5a6c1e-7f3b-4a2e-9c1d-2b8e4f6a0c93"
HOOK_AGENT = "a41f2c9e8b7d6051"


def hook_project(root: Path) -> Path:
    """A project a hunt runs in: its config, an allowed source tree, a module
    outside it, and what the build generated."""
    (root / HOOK_ALLOWED / "java/com/example/app").mkdir(parents=True, exist_ok=True)
    (root / HOOK_ALLOWED / "java/com/example/app/StoreRepository.kt").write_text(
        "class StoreRepository {\n    fun fill() {}\n}\n", encoding="utf-8")
    (root / "lib/src/main/java").mkdir(parents=True, exist_ok=True)
    (root / "lib/src/main/java/Cache.kt").write_text("class Cache\n", encoding="utf-8")
    (root / HOOK_ALLOWED / "build/generated").mkdir(parents=True, exist_ok=True)
    (root / "echolot.yml").write_text(
        f"project:\n  package: {APP_NAME}\n  process: {APP_NAME}\n"
        "scenario:\n  name: cold\n  start: {name: AppStart}\n"
        "  end: {name: Screen.firstFrame}\n"
        f"instrumentation:\n  allowed: [{HOOK_ALLOWED}]\n", encoding="utf-8")
    return root


def hook_event(root: Path, event: str, agent_type: str | None = HOOK_HUNTER,
               **fields) -> dict:
    """One hook input. `agent_type=None` is the main conversation, which
    carries no agent fields at all."""
    out = {"session_id": HOOK_SESSION,
           "transcript_path": f"/home/user/.claude/projects/app/{HOOK_SESSION}.jsonl",
           "cwd": str(root), "permission_mode": "default", "hook_event_name": event}
    if agent_type is not None:
        out.update(agent_id=HOOK_AGENT, agent_type=agent_type)
    if event == "SubagentStop":
        out.update(stop_hook_active=False, last_assistant_message="Place: StoreRepository.fill",
                   agent_transcript_path=f"/home/user/.claude/projects/app/{HOOK_SESSION}"
                                         f"/subagents/agent-{HOOK_AGENT}.jsonl")
    out.update(fields)
    return out


def hook_call(root: Path, tool: str, agent_type: str | None = HOOK_HUNTER,
              n: int = 1, **tool_input) -> dict:
    """A PreToolUse event for one call of `tool`."""
    return hook_event(root, "PreToolUse", agent_type, tool_name=tool,
                      tool_input=tool_input, tool_use_id=f"toolu_01HOOK{n:04d}")


def main(argv=None) -> int:
    argv = argv or sys.argv[1:]
    out = Path(argv[0]) if argv else Path("fixture.perfetto-trace")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(build())
    print(f"→ {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
