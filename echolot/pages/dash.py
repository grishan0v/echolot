"""The start page as a dashboard: which state the project is in, and what the
page shows for it, from the same readings the start page is drawn from.

`layout` is the one place that says it. It judges nothing the readings do
not: a red phone line is `ready.phone`'s, a step to set the project up is
`state.next_kind`'s, a run under way is `check.view`'s and an agent at work
`dig.view`'s. It reads plain dicts and returns plain values, the same for the
same input, so a state can be tested without a server.

What it returns is words by their keys (`dash.*`, said by the page that
draws them), figures, and card ids. A card comes out only where there is
something for it; one that is about a number of things (devices, scenarios,
investigations, rounds) comes out, or goes wide, when there are several of
them (`many`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

# The states, in no order of precedence: `layout` holds that.
SETUP, PC_FAILED, NO_PHONE, NO_APP, READY = "setup", "pc_failed", "no_phone", "no_app", "ready"
RECORDING, REC_FAILED = "recording", "rec_failed"
REPORT_OK, REGRESS = "report_ok", "regress"
HUNTING, ANSWER = "hunting", "answer"
STATES = (SETUP, PC_FAILED, NO_PHONE, NO_APP, READY, RECORDING, REC_FAILED, REPORT_OK, REGRESS, HUNTING, ANSWER)

# The steps of `state.next_kind` that set the project up: no config to read
# yet, or one that does not load, or echolot's own files to install.
_SETTING_UP = ("upgrade", "init", "setup", "fix-config")
# The headline of a step that sets up a project which has been set up before:
# an echolot older than the project's files, a config that does not load.
# `init` over files an older echolot wrote is `dash.head.update`.
_STEP_HEADS = {"upgrade": "dash.head.upgrade", "fix-config": "dash.head.fix_config"}
# What `project_setup` says of its own press: there to make, or made.
_SET_UP_HERE = ("offer", "running", "ended")
# How a run of the button ended short of its end (`job`).
_CUT = ("failed", "stopped", "interrupted")
# The level of a report's verdict that holds a launch over its limit (`plain`).
_OVER = "needs_attention"
# The movement of a comparison's verdict that holds a change for the worse
# (`moves.WORSE`).
_WORSE = "worse"
# The level of a report's verdict with no limit to hold its time against.
_NO_LIMIT = "no_limit"
# The verdict's levels the catalogs have a word for (`plain.verdict.word.*`).
_LEVELS = ("needs_attention", "worth_a_look", "fine", "no_limit", "not_checked")
# What a report's window is, as the plain reading names it: the figure the
# verdict judges is the launch's, the run's or the whole recording's.
NOUNS = ("launch", "run", "recording")

# The amounts a card is about, each "many" from two on.
DEVICES, SCENARIOS, INVESTIGATIONS, ROUNDS = "devices", "scenarios", "investigations", "rounds"


@dataclass(frozen=True)
class Headline:
    """The page's one-line conclusion: its message, and the numbers it names."""
    key: str
    numbers: dict[str, Any]


@dataclass(frozen=True)
class Primary:
    """The page's one primary action: its label, the route a press goes to
    (None where nothing on the page does it yet), and whether it can be
    pressed now."""
    key: str
    target: str | None
    enabled: bool = True


@dataclass(frozen=True)
class Kpi:
    """A figure in the row under the headline: its label, value and unit.
    The units "took" and "limit" are milliseconds the page says as the
    verdict says a time against its limit. `against` is the verdict's level
    of a time against its limit, said beside it as the report's card says
    it."""
    key: str
    value: int | float
    unit: str | None = None
    against: str | None = None


@dataclass(frozen=True)
class Cards:
    """The card ids, in order: the left column, the right one, and the ones
    as wide as both, under them."""
    left: tuple[str, ...] = ()
    right: tuple[str, ...] = ()
    wide: tuple[str, ...] = ()


@dataclass(frozen=True)
class Layout:
    state: str
    headline: Headline
    primary: Primary
    kpis: tuple[Kpi, ...]
    cards: Cards
    many: frozenset[str]


def layout(view: dict[str, Any], check: dict[str, Any] | None, setup: dict[str, Any] | None,
           dig: dict[str, Any] | None, reports: Sequence[dict[str, Any]],
           compared: dict[str, Any] | None = None) -> Layout:
    """The dashboard for one reading of the project.

    `view` is `ready.read`'s reading (the ready lines, the next step, the
    investigations), `check` is `check.view`'s button and last run, `setup`
    is `project_setup.view`'s, `dig` is `dig.view`'s last agent, and
    `reports` the last report of each scenario (`ready.latest`). Each of the
    last four is None, or empty, where the server has none. `compared` is
    the comparison beside the report the page is about (`check.comparison`),
    None where there is none.

    Work under way comes first, the page's own presses before the rest: a
    recording, an agent, setting up. Then what keeps a check from being
    trusted or made, then an open investigation, which no check can start
    under, so a run's end is older than it, unless the agent has answered;
    then how the last run ended, the agent's answer, the report, and last a
    phone to connect and an app a recording can show. A project with none of
    these is ready to check."""
    run = (check or {}).get("run") or {}
    offer = (check or {}).get("offer") or {}
    step_kind = (view.get("next") or {}).get("kind")
    many = _many(view, offer, dig, reports)
    status = run.get("status")
    focus = report_of(offer, reports)

    if status == "running":
        return _recording(run, many)
    if (dig or {}).get("status") == "running":
        return _hunting(dig, many, going=True)
    setting_up = (setup or {}).get("state")
    if step_kind in _SETTING_UP or setting_up:
        return Layout(SETUP, Headline(_setup_head(view.get("next") or {}, setting_up), {}),
                      _setup_press(setting_up), (), Cards(("setup",), ("ready",)), many)
    if step_kind == "doctor":
        # Check computer runs `doctor`'s checks from the page (`ui._doctor`).
        return Layout(PC_FAILED, Headline("dash.head.pc_failed", {}), Primary("dash.primary.doctor", "doctor"), (),
                      Cards(("doctor",), ("ready",)), many)
    if not (dig or {}).get("verdict") and _open(view):
        # An investigation open, from the page or a terminal (`echolot
        # hunt`): no check starts while it is (`check._stops_all`), so how
        # the page's last one ended is from before it, and the hunt is the
        # news (#1698). The agent's answer still comes first. Its rounds are
        # the reports it filed where no agent of the page's counts them.
        inv = _open_one(view)
        if not dig or dig.get("hunt") != inv.get("n"):
            # Opened from a terminal: an agent of its own works in it, and the
            # head's press opens it, not a second agent on its question.
            return _hunting({"rounds": len(inv.get("reports") or ())}, many, going=False, terminal=True)
        return _hunting(dig, many, going=False)
    if status in _CUT:
        return _failed(run, offer, many)
    far = (check or {}).get("far")
    if status == "done" and run.get("do") == "elsewhere" and run.get("report") and far is not None:
        # A reading of a folder that ended: its report, the way a check's
        # is shown, marked as the folder's (#1677).
        return _far(far, run, offer, many)
    if status == "done" and run.get("report") and focus is not None:
        return _report(focus, run, offer, many, compared)
    if (dig or {}).get("verdict"):
        return _answer(dig, offer, many)
    if focus is not None:
        return _report(focus, run, offer, many, compared)
    # Recordings that wait to be read need no phone: the press reads them.
    # Devices connected and none of them in force ask for a pick, not a phone.
    phone = next((line for line in view.get("ready") or () if line.get("kind") == "phone"), {})
    if phone.get("tone") == "red" and _chosen(offer).get("do") != "read":
        head = "dash.head.pick_phone" if (phone.get("choice") or {}).get("devices") else "dash.head.no_phone"
        return Layout(NO_PHONE, Headline(head, {}), _check_press(offer, "check", force_off=True),
                      (), Cards(("check",), ("ready",)), many)
    # A red app is one no check can measure yet: its build, its manifest or
    # the config is in the way, and the App row says which (#1668).
    app = next((line for line in view.get("ready") or () if line.get("kind") == "app"), {})
    if app.get("tone") == "red" and _chosen(offer).get("do") != "read":
        return Layout(NO_APP, Headline("dash.head.no_app", {}), _check_press(offer, "check", force_off=True),
                      (), Cards(("check",), ("ready",)), many)
    left = ("check", "scenarios") if SCENARIOS in many else ("check",)
    return Layout(READY, Headline("dash.head.ready", _to_press(offer)), _check_press(offer, "check"), (),
                  Cards(left, ("ready",)), many)


def _open(view: dict[str, Any]) -> bool:
    """Whether the project's current investigation is open."""
    return bool(_open_one(view))


def _open_one(view: dict[str, Any]) -> dict[str, Any]:
    """The project's current investigation where it is open, as
    `ready.investigations` reads it (its number, the reports it filed that
    read); else empty."""
    return next((i for i in view.get("investigations") or () if i.get("current") and i.get("status") == "open"), {})


def _setup_head(step: dict[str, Any], setting_up: str | None) -> str:
    """The headline of a project to set up: the step that is due. Where
    `project_setup` has a press of its own, or there is no config or none of
    echolot's files yet, it is the project to set up."""
    if setting_up in _SET_UP_HERE:
        return "dash.head.setup"
    kind = step.get("kind")
    if kind == "init" and step.get("older"):
        return "dash.head.update"
    return _STEP_HEADS.get(kind, "dash.head.setup")


def _setup_press(setting_up: str | None) -> Primary:
    """Set it up where `project_setup` offers it, off while it runs. Else
    the step is made elsewhere, a command or a file to fix, and the press
    reads the project anew after it."""
    if setting_up in ("offer", "running"):
        offered = setting_up == "offer"
        return Primary("dash.primary.setup", "setup" if offered else None, enabled=offered)
    return Primary("start.refresh", "refresh")


def _many(view: dict[str, Any], offer: dict[str, Any], dig: dict[str, Any] | None,
          reports: Sequence[dict[str, Any]]) -> frozenset[str]:
    """Which of the amounts a card is about there are several of."""
    phone = next((line for line in view.get("ready") or () if line.get("kind") == "phone"), {})
    choice = phone.get("choice") or {}
    counts = {
        DEVICES: len(choice.get("devices") or ()) + len(choice.get("others") or ()),
        SCENARIOS: max(len(offer.get("choices") or ()), len(reports)),
        INVESTIGATIONS: len(view.get("investigations") or ()),
        ROUNDS: int((dig or {}).get("rounds") or 0),
    }
    return frozenset(name for name, n in counts.items() if n > 1)


def report_of(offer: dict[str, Any], reports: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """The report the page is about: the chosen scenario's, else the first
    that reads. None where no report reads."""
    readable = [rep for rep in reports if rep.get("path") is not None and isinstance(rep.get("verdict"), dict)]
    chosen = next((c["name"] for c in offer.get("choices") or () if c.get("chosen")), None)
    return next((rep for rep in readable if rep.get("key") == chosen), readable[0] if readable else None)


def _chosen(offer: dict[str, Any]) -> dict[str, Any]:
    """The choice a press makes: the chosen one, else the first."""
    choices = offer.get("choices") or ()
    return next((c for c in choices if c.get("chosen")), choices[0] if choices else {})


def _check_press(offer: dict[str, Any], key: str, force_off: bool = False) -> Primary:
    """The button that checks the app: Read where the chosen scenario's
    recordings wait to be read, after a run as before one, and off where
    something keeps a press from running (`check.offer`'s `why`)."""
    choices = offer.get("choices") or ()
    chosen = _chosen(offer)
    if chosen.get("do") == "read":
        key = "read"
    off = force_off or bool(offer.get("why") or chosen.get("why")) or not choices
    return Primary(f"dash.primary.{key}", "check", enabled=not off)


def _to_press(offer: dict[str, Any]) -> dict[str, Any]:
    """What a press of the chosen scenario makes: the launches it records
    (`record`), or the recordings it reads (`read`); none where it records
    what echolot does not count."""
    chosen = _chosen(offer)
    if chosen.get("do") == "read" and chosen.get("there"):
        return {"read": chosen["there"]}
    if chosen.get("counted") and chosen.get("launches"):
        return {"record": chosen["launches"]}
    return {}


# The states of a row that ended before it was done (`check.rows`).
_ENDED_SHORT = ("failed", "stopped", "cut")


def _launches(run: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    rows = run.get("rows") or ()
    return [r for r in rows if r.get("launch")], next((r for r in rows if r.get("round")), None)


def recording_numbers(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The numbers the headline of a check under way names, from its rows
    (`check.rows`): the launch under way and how many (`launch`, `n`), or a
    round's launches recorded and how many it makes (`done`, `n`); none
    where nothing is counted."""
    launches, round_ = _launches({"rows": rows})
    if round_ is not None:
        cells = round_.get("cells") or {}
        return {"done": cells.get("done") or 0, "n": cells["of"]} if cells.get("of") else {}
    if launches:
        under = next((r for r in launches if r.get("state") == "now"), None)
        at = under["launch"] if under else sum(1 for r in launches if r.get("state") == "done")
        return {"launch": at, "n": len(launches)}
    return {}


def _recording(run: dict[str, Any], many: frozenset[str]) -> Layout:
    """A check under way: which launch of how many. No figures: the line
    under the headline says the launch, and the run's card each one."""
    numbers = recording_numbers(run.get("rows") or ())
    left = ["run"]
    if any(r.get("cool") and r.get("state") == "now" for r in run.get("rows") or ()):
        left.append("cooling")
    return Layout(RECORDING, Headline("dash.head.recording" if numbers else "dash.head.running", numbers),
                  Primary("dash.primary.stop", "check-stop", enabled=not run.get("stopping")), (),
                  Cards(tuple(left), ("ready",) if DEVICES in many else (),
                        ("scenarios",) if SCENARIOS in many else ()), many)


def _failed(run: dict[str, Any], offer: dict[str, Any], many: frozenset[str]) -> Layout:
    """A check that ended short: the launch it ended at, and how many were
    recorded before that; or, where no launch did and the reading of the
    recordings ended short, that the reading did not finish (#1603); or,
    where the recording failed before its first launch began, that the check
    did not start, and why (#1670)."""
    launches, _ = _launches(run)
    ended = next((r for r in launches if r.get("state") in _ENDED_SHORT), None)
    numbers = ({"launch": ended["launch"], "recorded": sum(1 for r in launches if r.get("state") == "done")}
               if ended else {})
    read = any(r.get("step") == "analyze" and r.get("state") in _ENDED_SHORT for r in run.get("rows") or ())
    key = "dash.head.rec_failed_at" if ended else "dash.head.read_failed" if read else "dash.head.rec_failed"
    if not ended and any(r.get("unstarted") for r in launches):
        # It failed before its first launch began: the head says the check
        # did not start, and the line under it why (#1670).
        key, numbers = "dash.head.not_started", {"cause": run.get("cause")}
    return Layout(REC_FAILED, Headline(key, numbers),
                  _check_press(offer, "check_again"), (),
                  Cards(("run",), ("ready",) if DEVICES in many else ()), many)


def _report(rep: dict[str, Any], run: dict[str, Any], offer: dict[str, Any], many: frozenset[str],
            compared: dict[str, Any] | None = None) -> Layout:
    """A report on disk: within its limit, or over it, or worse than the
    report before it, where the comparison beside it holds a change for the
    worse (`compared`, #1690). The headline is the
    time the verdict judges, the median over the repeats, with the launches
    it is the median of (`spread`), whose digits the page says it in; the
    line under it says how it stands to the limit (`ratio`, the verdict's),
    and the figures say the numbers, named by what it measured: the launch
    (or the run, or the recording) with where it stands against the limit,
    the limit, how many checks need attention (after a run of the page's
    own, as it counted them) and how many launches the report read. Over
    the limit, the head says the time and how many times the limit it is,
    and the figures say only what it does not: the limit, the checks and
    the launches; under a head on the change, which says no time of its
    own, they keep the time. Beside the checks, the Launches card: the
    fastest, the median and the slowest launch, and how the main thread
    spent the window."""
    verdict = rep["verdict"]
    budget, ratio = verdict.get("budget_ms"), verdict.get("ratio")
    took = rep.get("took_ms")
    if not isinstance(took, (int, float)) and isinstance(budget, (int, float)) and isinstance(ratio, (int, float)):
        took = budget * ratio
    over = verdict.get("level") == _OVER
    noun = rep.get("noun") if rep.get("noun") in NOUNS else "run"
    kpis = []
    timed = isinstance(took, (int, float)) and isinstance(budget, (int, float))
    if timed:
        kpis += [Kpi(f"dash.kpi.took.{noun}", took, "took", verdict.get("level")),
                 Kpi("dash.kpi.limit", budget, "limit")]
    attention = next((n for kind, n, *_ in run.get("counts") or () if kind == "red"), rep.get("attention"))
    if attention is not None:
        kpis.append(Kpi("dash.kpi.attention", attention))
    if rep.get("runs"):
        kpis.append(Kpi(f"dash.kpi.runs.{noun}", rep["runs"]))
    numbers = {"scenario": rep.get("scenario"), "noun": noun}
    if timed:
        # A time the verdict did not judge, as where the scenario's end was not
        # found, stands to no limit: no ratio (#1540).
        judged = verdict.get("level") != "not_checked"
        ratio = ratio if isinstance(ratio, (int, float)) else (took / budget if budget and judged else None)
        numbers.update(took=took, limit=budget, ratio=ratio)
        if not judged:
            numbers["judged"] = False
    # No time to say: the headline is the verdict's word, the one its pill
    # and the report's card say ("Over the limit").
    level = verdict.get("level") if verdict.get("level") in _LEVELS else "not_checked"
    head = "dash.head.took" if timed else f"plain.verdict.word.{level}"
    if not timed and level == _NO_LIMIT and isinstance(took, (int, float)) and took > 0:
        # No limit, as every report has right after Set it up: the head is
        # the time the reader came for, as the report page heads it, and
        # that no limit is set its line (#1686). No figure says it again.
        head = "dash.head.took"
        numbers.update(took=took, limit=None, ratio=None, unlimited=True)
    worse = worse_than_before(compared)
    if worse is not None and not over:
        # A slowdown the comparison holds is the page's news with no limit
        # crossed, as every project has none right after it is set up: the
        # head says the change, and its line the two times (`start_page`).
        head = "dash.head.worse"
        numbers.update(worse)
    if "took" in numbers and rep.get("spread"):
        # The launches beside the time set the digits it is said in.
        numbers["spread"] = tuple(ms for _, ms in rep["spread"])
    if over or worse is not None:
        if head == "dash.head.took":
            # Over the limit, the head says the time and how many times the
            # limit it is: no figure says them again.
            kpis = [k for k in kpis if k.unit != "took"]
        # Dig deeper is the head's one press; Check again is the Check card's,
        # under the columns, as the prototype has it.
        return Layout(REGRESS, Headline(head, numbers), Primary("dash.primary.dig", "dig-ask"),
                      tuple(kpis), Cards(("board",), ("for_agent", "launches", "compare"), ("check",)), many)
    several = SCENARIOS in many
    right = ("launches", "investigations") if INVESTIGATIONS in many else ("launches",)
    # Check again is the Check card's form, with the number of launches to
    # record: it stays on the page, under the columns.
    return Layout(REPORT_OK, Headline(head, numbers), _check_press(offer, "check_again"),
                  tuple(kpis), Cards(("scenarios",) if several else ("board",), right,
                                     ("board", "check") if several else ("check",)), many)


def worse_than_before(compared: dict[str, Any] | None) -> dict[str, Any] | None:
    """The two times of a comparison whose verdict holds a change for the
    worse (`moves.WORSE`), `before` and `after` in ms where it names them;
    None where it holds none: no change, one short of a change, one for the
    better, or no comparison."""
    reading = (compared or {}).get("plain")
    verdict = reading.get("verdict") if isinstance(reading, dict) else None
    if not isinstance(verdict, dict) or verdict.get("movement") != _WORSE:
        return None
    times = {side: verdict.get(f"{side}_ms") for side in ("before", "after")}
    return {k: v for k, v in times.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def _far(rep: dict[str, Any], run: dict[str, Any], offer: dict[str, Any], many: frozenset[str]) -> Layout:
    """The report of recordings from elsewhere, once their reading ended: the
    head and the figures of a report, whose `far` marks it as the folder's,
    its checks, the run's card, which says where they came from, and the
    Check card. A check of the app stays the press: the folder's report has
    no limit of the scenario's to dig into."""
    lay = _report(rep, run, offer, many)
    return Layout(REPORT_OK, Headline(lay.headline.key, {**lay.headline.numbers, "far": True}),
                  _check_press(offer, "check"), lay.kpis, Cards(("board",), ("run", "launches"), ("check",)), many)


def _hunting(dig: dict[str, Any], many: frozenset[str], going: bool, terminal: bool = False) -> Layout:
    """An investigation open: an agent the page started at work, with Stop;
    one the page started left open, which an agent carries on; or one opened
    from a terminal, whose own agent works in it, which the press opens
    (#1698)."""
    rounds = int(dig.get("rounds") or 0)
    primary = (Primary("dash.primary.stop", "dig-stop", enabled=not dig.get("stopping")) if going
               else Primary("dash.primary.open_hunt", "hunt-open") if terminal
               else Primary("dash.primary.dig", "dig-ask"))
    return Layout(HUNTING, Headline("dash.head.hunting", {"round": rounds}), primary, (),
                  Cards(("investigation",), ("for_agent", "compare")), many)


def _answer(dig: dict[str, Any], offer: dict[str, Any], many: frozenset[str]) -> Layout:
    """The agent's answer: the causes, the investigation beside them, and
    before and after under both once there are several rounds to set apart."""
    rounds = int(dig.get("rounds") or 0)
    press = _check_press(offer, "check_again")
    if not press.enabled:
        # The answer is the page's news: no Check again that cannot be pressed.
        press = Primary(press.key, None, enabled=False)
    return Layout(ANSWER, Headline("dash.head.answer", {"rounds": rounds}), press, (),
                  Cards(("causes",), ("investigation",), ("compare",) if ROUNDS in many else ()), many)


# ---------------------------------------------------------------------------
# the end of a run, said by a sound, the tab's title and a screen reader (#1470)

# What a page says when a run the reader started from it, and watched, ended
# into it: the work is ready, the run broke, or the page waits for the reader.
DONE, FAIL, WAITING, NONE = "done", "fail", "waiting", "none"
CHIMES = (DONE, FAIL, WAITING)
# The states of a run the reader starts from a page and watches: a recording
# on the start page, an agent on its investigation's page.
RUNS = (RECORDING, HUNTING)
_READY = (REPORT_OK, REGRESS, ANSWER)
# A recording that broke, a phone that went away, a computer that cannot record.
_BROKE = (REC_FAILED, NO_PHONE, PC_FAILED)


def chime(was: str | None, now: str, broke: bool = False, stopped: bool = False) -> str:
    """What the page in state `now` says of the run that ended into it.

    `was` is the state of the page that watched the run, None where the page
    opened with no run watched: a page opened straight into its report says
    nothing. `broke` is a run that ended in an error the state does not name
    (an agent's, whose page stays on the open investigation). A run the
    reader stopped (`stopped`) is no news to them. A run still
    under way (`now` is `was`, and nothing broke) says nothing either; one
    that ended into another state waits for the reader: a step to set the
    project up, an investigation left open, a check to press again."""
    if was not in RUNS or stopped:
        return NONE
    if broke or now in _BROKE:
        return FAIL
    if now in _READY:
        return DONE
    return NONE if now == was and was == RECORDING else WAITING


def chime_said(event: str, now: str) -> str:
    """The message that names `event` in the tab's title and to a screen
    reader: what is ready, that the run failed, or that the page waits."""
    if event == DONE:
        return "chime.answer" if now == ANSWER else "chime.report"
    return {FAIL: "chime.fail", WAITING: "chime.waiting"}.get(event, "")
