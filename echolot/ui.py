"""`echolot ui`: a local page that shows whether the setup is ready, checks
the app at the press of a button and opens the reports.

A server from the standard library on 127.0.0.1. It keeps one thing between
two pages: what `scan` read of the repository, while nothing it read has
changed (`echolot/scan_cache.py`, #931). Everything else is drawn when it is
asked for, from the files under `.echolot/` and from the functions that stand
behind `status`, `doctor`, `scan` and `hunt --list` (`echolot/ready.py`).
Refresh forgets the kept reading too. It is a face for a person over the same
commands and files; the agent's path stays the CLI.

A page that is only read writes nothing. Two requests do more, and both are
a form a page of this server sends: one starts a check (`echolot/check.py`:
`collect`, then `analyze --html`, then `compare`, run as a process of their
own so that pages go on being drawn), the other asks the check that is
running to stop. What is running and how far is read from the files that
process and `collect` write, so a reloaded page, a second tab and a server
started again all show the same. A third sets a project up
(`echolot/project_setup.py`): it creates `echolot.yml` from the draft `scan`
proposes, never over a file that is there, and where echolot was never set up
it runs `echolot init` the same way, as a process of its own. A fourth sets
or changes the time limit afterwards (`echolot/time_limit.py`): it rewrites
the one line of `echolot.yml` that holds the limit, or adds that one line,
whoever wrote the file, and nothing else in it. A fifth switches a config
whose macrobenchmark cannot run on this computer to echolot's own launches
(`echolot/own_launch.py`), after a screen that shows the change: it keeps the
file as it was under `.echolot/`, then rewrites the scenario and the runner of
`echolot.yml` and nothing else. A sixth runs
`doctor`'s checks for a computer that did not pass them
(`main.doctor_from_page`), as `doctor -q` runs them and into the same run log,
and answers with the rows of those that failed. The
next ones read recordings made elsewhere (`echolot/elsewhere.py`): one
looks in a folder a person names and says what it holds, the other runs
`analyze` over the recordings chosen into a report of their own. The
last ones dig deeper from a report (`echolot/dig.py`): they open an
investigation with the report's question and start the person's own Claude
Code or Codex in it, as a process of its own, with a command line and a grant
the server builds; they stop it, take out the markers it left, and close an
investigation it left open.

What it will and will not answer:

- It listens on 127.0.0.1 and nowhere else, and a request whose `Host` is not
  the server's own address is refused: a page of another site that got its
  name pointed at this machine reaches nothing.
- A token is made at every start. It is the first part of every address, the
  one the browser is opened with included, and a request without it is
  refused. It travels in the path and not in a cookie: a cookie is sent by
  the browser to whoever asks for the address, from any page, and is shared by
  every port of 127.0.0.1, so two servers at once would hand each other's
  over; an address has to be known to be asked for. The price is that the
  token is in the address bar and the history, where it stops meaning anything
  when the server stops.
- Anything other than GET also has to come from the server's own origin,
  and its body is a form of at most `BODY_CAP` bytes. One field of one form
  is a path: the folder Trace files from elsewhere looks in (`echolot/elsewhere.py`).
  It is listed one level deep, by the names, sizes and times of the
  recordings in it and the wall clock at the head of each, nothing in it is
  served, and the recordings
  chosen go to `analyze` by their paths, which writes its report under
  `.echolot/`, never in that folder. Nothing else in a form is
  used as a path or as a command: a scenario is one the config names, a
  number of launches is a small whole number, an investigation is one the
  project has, what to set up is one of the names the page offered, a time
  limit is a number of seconds in a stated range, the fingerprints of the
  config a page saw are compared with the file's, never opened, and a ticked
  check is one the report on disk has, a client named in an address is one
  the page starts; an agent's command line is built from the config and the
  report alone.
- It serves the pages it draws and nothing else, but for two kinds of
  file. One is a recording a report of the project names, for the page that
  opens a moment of that report in Perfetto UI (#132). It is asked for by
  the report and the moment's place among the report's, never by a path,
  and a file that does not begin as a Perfetto trace begins is not sent.
  The other is the app's icon setup wrote beside the reports
  (`app_icon.written`), at one address of its own, for the pages to show
  beside the app's id; as an image it draws and runs nothing. There is one
  table of routes, no route reads a file by a path taken from the address,
  and no page fetches anything from elsewhere: a served page may send a
  form to this server, ask it how far a run is and show the icon it serves
  (`kit.SERVED`), and the server sends that policy as a header too. A page
  written to disk keeps the strict one.
- The page that opens a moment holds Perfetto UI (ui.perfetto.dev) in a
  frame, and its policy lets it frame that and nothing else
  (`timeline_page.POLICY`). The trace's bytes go from this server to that
  page, and from it into the frame, in the browser: Perfetto UI reads a
  trace handed to it so in the page, and sends it nowhere. The frame is
  told nothing of this server's addresses: an origin is all a message
  carries, and the token is in the path.
- An address a form is sent to is no page. Read, by a reload of what a press
  drew or from the history, it starts nothing and sends the browser to the
  page that press is made on: the report for Dig deeper, the investigation's
  page for what is done to an agent, the start page for the rest.
"""

from __future__ import annotations

import contextlib
import errno
import os
import re
import secrets
import shlex
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import webbrowser
import zipfile
import zlib
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import parse_qs, quote, unquote

from . import app_icon, check, elsewhere, job, ready, recorder, state
from . import timeline as timeline_mod
from . import project_setup
from . import own_launch
from . import time_limit
from . import local_device
from . import hunt as hunt_mod
from . import verdict as verdict_mod
from . import main as cli
from .config import Config, ConfigError
from .config import MAX_ROUNDS
from .pages import answer_page, compare_page, dash, kit, report_page, start_page
from .pages import setup_page
from .pages import doctor_page
from .pages import switch_page
from .pages import limit_page
from . import dig
from .pages import dig_page
from .pages import elsewhere_page
from .pages import timeline_page
from .pages import i18n
from .pages.i18n import t
from .words import joined

HOST = "127.0.0.1"
READS = ("GET", "HEAD")
# The most a request may carry in its body, in bytes, and the most fields a
# form may have: a press sends a scenario's name and a number.
BODY_CAP = 4096
FIELDS = 16
FORM = "application/x-www-form-urlencoded"

# What the browser is told with every answer, beside the policy each page
# carries in itself: nothing is fetched from elsewhere, framed, sniffed or
# kept, and no address of the server (the token is in it) is passed on as a
# referrer to any other origin. `same-origin` and not `no-referrer`: under
# `no-referrer` a browser sends `Origin: null` with a form, and the form of
# the server's own page would be refused with every other.
HEADERS = (
    ("Content-Security-Policy", kit.SERVED + "; frame-ancestors 'none'"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "same-origin"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Cache-Control", "no-store"),
)


# ---------------------------------------------------------------------------
# the site: one project, one token, and the addresses of its pages


@dataclass
class Site:
    """What one running server shows: a project, and how its pages are
    reached. Nothing is remembered between two requests."""
    project: Path
    config: str
    src: ready.Sources
    token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    port: int = 0
    tp_binary: str | None = None
    # How a check's process is started. A test hands in a double.
    spawn: Callable[[Path, str, dict[str, Any]], Any] = job._spawn
    # Pages are drawn one at a time: reading `status` catches what it prints.
    # A press is answered under the same lock, so two of them cannot both
    # find nothing running.
    drawing: threading.Lock = field(default_factory=threading.Lock)
    # The agent a press of Dig deeper starts (`echolot/dig.py`): how the
    # clients of its table are found (one client or a list of them), how a
    # command of echolot's is run and waited for, and how the processes under
    # a running agent are listed. A test hands in doubles for all three.
    agent: Callable[[], Any] = dig.find_all
    run: Callable[..., Any] = subprocess.run
    procs: Callable[[], list[dict[str, Any]]] = job.processes
    # How Check computer runs `doctor`'s checks for the project, the config
    # and the trace_processor named, and gets each check's name and why it
    # failed. A test hands in a double.
    doctor: Callable[[Path, str, str | None], list[tuple[str, str | None]]] = cli.doctor_from_page

    @property
    def host(self) -> str:
        return f"{HOST}:{self.port}"

    @property
    def origin(self) -> str:
        return f"http://{self.host}"

    @property
    def address(self) -> str:
        """Where the browser is sent: the start page, token included."""
        return f"{self.origin}/{self.token}/"

    def url(self, name: str, **params: Any) -> str | None:
        """The address of a page by its route's name, or None when there is
        no such page: whoever asked draws no link then. The same for an
        address a form is sent to: no route, no button."""
        route = next((r for r in ROUTES if r.name == name), None)
        if route is None:
            return None
        try:
            path = route.path.format(**{k: quote(str(v), safe="") for k, v in params.items()})
        except KeyError:
            return None
        return f"/{self.token}/{path}"


_UNREAD = object()


@dataclass
class Visit:
    """One request: the site, and what is read of the project once for it."""
    site: Site
    form: dict[str, str] = field(default_factory=dict)   # what a request that is no read sent
    referrer: str = ""                                    # the page a form was sent from, as the browser says
    _st: dict | None = None
    _last: Any = _UNREAD

    @property
    def st(self) -> dict:
        if self._st is None:
            self._st = state.project_state(self.site.project, self.site.config)
        return self._st

    @property
    def last_hunt(self) -> dict | None:
        """The newest investigation, open or not: the one `hunt --show` shows."""
        if self._last is _UNREAD:
            self._last = hunt_mod.last(self.site.project)
        return self._last

    def phone(self) -> dict[str, Any]:
        """The phone for the top bar's chip (`ready.chip`), asked once a page
        draws its bar."""
        return ready.chip(self.site.project, self.site.config, self.site.src, self.st)

    def steps(self, here: str | None, scenario: str | None = None) -> list[kit.Step]:
        """The rail of the pages (`kit.rail`): every page that is a step,
        from the first visit on. One that has something to show leads to its
        page; one that has nothing yet keeps its place, off and with no
        address, so the way ahead can be seen before it is taken.

        Where the config names several scenarios and the page is on one of
        them (`scenario`), Report and Comparison are that one's
        (`_scenario_steps`)."""
        own = _scenario_steps(self, scenario)
        return [(r.name, t(r.step),
                 own[r.name] if r.name in own else (self.site.url(r.name) or "") if r.there(self) else None,
                 r.name == here)
                for r in ROUTES if r.step and r.method == "GET"]


@dataclass
class Page:
    html: str
    status: int = 200
    location: str | None = None     # where the browser is sent instead, after a form
    policy: str | None = None       # a content policy other than `kit.SERVED`, sent as the header
    file: Path | None = None        # a recording or the app's icon, sent as it is, in place of a page (#132)
    kind: str | None = None         # the file's media type; None is a recording's, raw bytes
    headers: tuple[tuple[str, str], ...] = ()   # beside the location: the language's cookie


# ---------------------------------------------------------------------------
# the pages


def _start(visit: Visit, params: dict[str, str]) -> Page:
    site = visit.site
    view = ready.read(site.project, site.config, site.src, site.tp_binary, st=visit.st)
    found = check.view(site.project, visit.st, view["ready"]) if site.url("check") else None
    # A check that ended done is news about its own scenario: the page, its
    # report and the chosen card are that scenario's while it is on show.
    found = check.on_run(found, visit.st) if found else None
    if found and found["run"] and found["run"].get("switch"):
        # The way that builds nothing, after a macrobenchmark's round that
        # wrote no trace, where the file lets the page make the change.
        found["run"]["switch"] = bool(site.url("switch-press")) and own_launch.offered(
            site.project, site.config, view["facts"])
    # Setting the project up, where the server takes that press: the question
    # in place of a button that has nothing to press yet.
    set_up = (project_setup.view(site.project, site.config, visit.st, view["facts"], view["next"], view["ready"])
              if site.url("setup") else None)
    icon = _icon(site)
    setup = setup_page.parts(set_up, site.url, icon)
    if setup and setup.get("instead"):
        found = None
    # The time limit under All settings, where the server takes that press,
    # and not while the setup stands in place of the button: no press but its
    # own meanwhile.
    limit = (None if setup and setup.get("instead") else
             limit_page.setting(time_limit.view(site.project, site.config, visit.st), site.url))
    agent = dig.view(site.project, visit.st, procs=site.procs, count=False) if site.url("dig") else None
    digging = dig_page.on_start(agent, site.url) if agent is not None else ""
    # Recordings made elsewhere (#479): the folder to look in, under the
    # button and while it is there, and the report they made.
    look = site.url("look")
    kept = ((found or {}).get("run") or {}).get("kept") or {}
    far = (elsewhere_page.on_start(look, folder=kept.get("folder") or "")
           if look and found is not None and found["offer"]["choices"] else "")
    ran = (found or {}).get("run") or {}
    if ran.get("do") == check.ELSEWHERE and ran.get("status") == "done":
        # A reading of a folder that ended: the page shows its report (#1677).
        found = {**found, "far": elsewhere.entry(site.project, visit.st)}
    # The state the page is in and its cards, from the same readings.
    compared = _comparison(visit, dash.report_of((found or {}).get("offer") or {}, view["latest"]))
    layout = dash.layout(view, found, set_up, agent, view["latest"], compared)
    # The rail leads to the report and comparison of the scenario picked
    # under Check, where the config names several.
    picked = (check.chosen(found.get("offer") or {}) or {}).get("name") if found else None
    return Page(start_page.render(view, site.url, visit.steps("start", picked), check=found, setup=setup, limit=limit,
                                  dig_html=digging, far_html=far,
                                  far_card=elsewhere_page.card(elsewhere.latest(site.project), site.url),
                                  doctor=doctor_page.pc_failed(visit.st, view["next"], site.url),
                                  layout=layout, icon=icon, watched=_watched(site.project),
                                  compared=compared,
                                  dug=_dug(site.project, layout, agent, view)))


def _anew(visit: Visit, params: dict[str, str]) -> Page:
    """Refresh: forget what `scan` read of the repository, and send the
    browser to the start page, which reads it anew with everything else. A
    read that changes nothing on disk: the next page would take the same
    reading the moment a file it read changed."""
    kept = visit.site.src.kept
    if kept is not None:
        kept.forget()
    return Page("", 303, visit.site.url("start"))


def _nothing(visit: Visit, title: str, text: str, status: int = 404) -> Page:
    """A page that has one thing to say, in the page's language where the
    engine named its message (`words.Said`), as a refusal of a press may."""
    return Page(start_page.notice(i18n.said(title), i18n.said(text), visit.site.url("start"), visit.steps(None)),
                status)


# The policy of the icon itself: an SVG may hold its bitmap as a `data:`
# image (`app_icon`). It draws, and runs and fetches nothing.
ICON_POLICY = "default-src 'none'; img-src data:; style-src 'unsafe-inline'"


def _app_icon(visit: Visit, params: dict[str, str]) -> Page:
    """The app's icon setup wrote beside the reports, as it is on disk;
    no page where there is none."""
    found = app_icon.written(visit.site.project)
    if found is None:
        return _nothing(visit, t("ui.no_page.title"), t("ui.no_page.text"))
    return Page("", file=found[0], kind=found[1], policy=ICON_POLICY)


def _icon(site: Site) -> str | None:
    """The address of the app's icon, for a page to show beside the app's
    id (`kit.app_mark`); None where setup wrote none."""
    return site.url("app-icon") if app_icon.written(site.project) else None


# How long the language chosen with the switch is remembered, in seconds: a year.
LANG_KEPT_S = 365 * 24 * 3600


def _language(visit: Visit, params: dict[str, str]) -> Page:
    """The switch between the languages (#1368): remember the one chosen,
    in a cookie, and send the browser back to the page it was chosen on. The
    cookie holds the name of a catalog there is and nothing else. The page
    is the one the browser names as the form's referrer, which the policy
    `same-origin` has it send to this server and to no other; one that is
    not an address of this server under its token is the start page."""
    site = visit.site
    code = i18n.known(visit.form.get("lang"))
    back = visit.referrer
    mine = f"{site.origin}/{site.token}/"
    if (not back.startswith(mine) or len(back) > 2048 or any(c in back for c in "\r\n\\")
            or "//" in back[len(mine) - 1:]):
        back = site.url("start") or f"/{site.token}/"
    else:
        back = back[len(site.origin):].split("#", 1)[0]
    if code is None:
        return Page("", 303, back)
    cookie = f"{i18n.COOKIE}={code}; Path=/; Max-Age={LANG_KEPT_S}; SameSite=Strict; HttpOnly"
    return Page("", 303, back, headers=(("Set-Cookie", cookie),))


def _latest(visit: Visit, params: Mapping[str, str]) -> tuple[dict[str, Any] | None, bool] | None:
    """The last report an address is about, as `state` finds it (None where
    there is none), and whether its scenario is the one the config is about:
    of the scenario the address names, else of that one. None where it names
    a scenario the config does not.

    Where the config names several scenarios, each one's is the report the
    start page lists on its row (`state.report_of`): its own, or the one the
    config left at `.echolot/out/` while it named that scenario alone. Every
    page that reads a scenario's last report, its comparison beside it
    included, finds it here, so a link of the start page opens the report it
    is shown beside."""
    st = visit.st
    several = st.get("scenarios") or []
    if "scenario" in params:
        name = unquote(params["scenario"])
        found = next((sc for sc in several if sc["name"] == name), None)
        return None if found is None else (state.report_of(st, found), bool(found.get("focus")))
    return _focus_report(visit), True


def _focus_report(visit: Visit) -> dict[str, Any] | None:
    """The last report of the scenario the config is about, as `_latest`
    finds it."""
    st = visit.st
    focus = next((sc for sc in st.get("scenarios") or [] if sc.get("focus")), None)
    return state.report_of(st, focus) if focus else st.get("report")


def _has_report(visit: Visit) -> bool:
    rep = _focus_report(visit)
    return bool(rep) and not rep.get("error")


def _report(visit: Visit, params: dict[str, str]) -> Page:
    """The last report: of the scenario this page is about, or of the one
    named (`_latest`), drawn from its report.json now and not read from a
    page on disk."""
    st = visit.st
    name = unquote(params["scenario"]) if "scenario" in params else None
    latest = _latest(visit, params)
    if latest is None:
        return _nothing(visit, t("ui.no_scenario.title"), t("ui.no_scenario.text"))
    rep, mine = latest
    if not rep:
        return _nothing(visit, t("ui.no_report.title"), t("ui.no_report.text"))
    try:
        data = cli._load_report(rep["path"])
    except ConfigError as e:
        return _nothing(visit, t("ui.unread.title"), t("ui.unread.analyze", error=e))
    where = cli._shown_path(rep["path"], visit.site.project)
    # The time limit beside the verdict: this is a scenario's last report,
    # read with the limit the config had then.
    limit = limit_page.beside(time_limit.view(visit.site.project, visit.site.config, st, report=data, scenario=name),
                              visit.site.url)
    timeline = (_timeline_href(visit, data, Path(rep["path"]), "timeline-of", scenario=name) if name is not None
                else _timeline_href(visit, data, Path(rep["path"]), "timeline"))
    # What the last comparison found worse goes into the dialog's request as
    # it goes into the one the page hands its own agent (#1124).
    # So does after which change, where an investigation of it is set
    # against the report before it.
    compared = dig.worse(visit.site.project, data, where, _temp_prefix(visit))
    ref = dig.reference(visit.site.project, data, where)
    here = "report" if mine or name is not None else None
    return Page(report_page.render(data, where=where, last=True, steps=visit.steps(here, name),
                                   policy=kit.SERVED, limit=limit, dig=_dig_parts(visit, data, params),
                                   timeline=timeline, worse=_worse(visit, Path(rep["path"]), name),
                                   compared=compared, since=dig.since(ref) if ref is not None else None,
                                   again=_check_again_apart(visit, name)))


def _temp_prefix(visit: Visit) -> str | None:
    """The config's prefix of planted markers, as the screen before the
    start reads it; None where the config does not load."""
    known = visit.st.get("config") or {}
    try:
        return Config.load(known["path"], scenario=known.get("scenario")).temp_prefix
    except (ConfigError, KeyError, OSError):
        return None


def _worse(visit: Visit, report: Path, name: str | None) -> dict[str, Any] | None:
    """The mark of the checks the scenario's last comparison found worse,
    where it is of this report: their ids, what they are worse than, and
    the comparison's page."""
    found = check.comparison(report.parent)
    ids = {c["id"] for c in compare_page.worse(found)} if found else set()
    if not ids:
        return None
    href = visit.site.url("after-of", scenario=name) if name is not None else visit.site.url("after")
    return {"ids": ids, "said": check.worse_since(found), "href": href}


def _hunt_report(visit: Visit, params: dict[str, str]) -> Page:
    """A report an investigation filed, as a report page."""
    n, k = int(params["n"]), int(params["k"])
    found = ready.archived(visit.site.project, n, k)
    if found is None:
        return _nothing(visit, t("ui.no_such_report.title"), t("ui.no_such_report.filed", n=n, k=k))
    data, path = found
    return Page(report_page.render(data, where=cli._shown_path(path, visit.site.project), last=False,
                                   steps=visit.steps(None), crumb=t("ui.crumb.hunt", n=n, k=k),
                                   policy=kit.SERVED,
                                   timeline=_timeline_href(visit, data, path, "hunt-timeline", n=n, k=k)))


def _has_hunt(visit: Visit) -> bool:
    return visit.last_hunt is not None


def _answer(visit: Visit, params: dict[str, str]) -> Page:
    """An investigation as a page: the last one, or the one numbered. Drawn
    from its record and the reports it filed as they are now, the way `hunt
    --show --html` writes it, and not read from an `answer.html` on disk.

    The page has a state for whatever the investigation is, so every one
    that exists has something to show: the agent's answer with its causes,
    the text one was closed with, the rounds so far of one still open, the
    rounds of one that was left.
    """
    site, last = visit.site, visit.last_hunt
    if "n" in params:
        found = state.investigation(site.project, params["n"])
        if found is None:
            return _nothing(visit, t("ui.no_investigation.title"), t("ui.no_investigation.text", n=int(params["n"])))
    else:
        if last is None:
            return _nothing(visit, t("ui.no_hunt.title"), t("ui.no_hunt.text"))
        found = state.investigation_of(site.project, last)
    hunt, reports = found["hunt"], found["reports"]
    again = cli._check_again_line(site.project, site.config, hunt, reports)
    mine = last is not None and hunt.get("n") == last.get("n")
    action, note = _again_button(visit, hunt)
    return Page(answer_page.render(hunt, reports, again=again, action_html=action, action_note=note,
                                   steps=visit.steps("answer" if mine else None), policy=kit.SERVED,
                                   agent=_agent_parts(visit, hunt), local_time=True))


def _dug(project: Path, layout: dash.Layout, agent: dict[str, Any] | None,
         view: dict[str, Any]) -> dict[str, Any] | None:
    """The investigation an open or answered start page is about, for its
    Investigation card (#1462): the one the agent the page started works in
    or answered, else the open one. Its record and the reports it filed,
    the agent, and the time now. None in any other state."""
    if layout.state not in (dash.HUNTING, dash.ANSWER):
        return None
    n = (agent or {}).get("hunt")
    if not isinstance(n, int):
        n = next((inv.get("n") for inv in view.get("investigations") or ()
                  if inv.get("current") and inv.get("status") == "open"), None)
    found = state.investigation(project, n) if isinstance(n, int) else None
    return {"found": found, "agent": agent, "now": time.time()} if found else None


def _comparison(visit: Visit, rep: dict | None = None) -> dict[str, Any] | None:
    """The comparison beside a scenario's last report (the one this page is
    about, unless another's is handed in), when it is of that report and
    carries its plain reading: what `compare --html` wrote, as a check that
    had a report before it does."""
    rep = rep or _focus_report(visit)
    return check.comparison(Path(rep["path"]).parent) if rep and not rep.get("error") else None


def _has_after(visit: Visit) -> bool:
    return _comparison(visit) is not None


def _scenario_steps(visit: Visit, name: str | None) -> dict[str, str | None]:
    """The rail's Report and Comparison of one of several scenarios: each
    leads to that scenario's page (`report-of`, `after-of`) where it has
    something to show, its last report as `_latest` finds it and the
    comparison beside that report, and is off where it has not. Nothing
    for a config of one scenario or a name it does not have: the rail's
    steps are then the scenario the config is about, at `/report` and
    `/after`."""
    found = next((sc for sc in visit.st.get("scenarios") or [] if sc["name"] == name), None)
    if found is None:
        return {}
    rep = state.report_of(visit.st, found)
    readable = bool(rep) and not rep.get("error")
    site = visit.site
    return {"report": site.url("report-of", scenario=name) if readable else None,
            "after": site.url("after-of", scenario=name) if readable and _comparison(visit, rep) else None}


def _after(visit: Visit, params: dict[str, str]) -> Page:
    """What changed between a scenario's last report and the one before it:
    the page `compare --html` writes, drawn from comparison.json now and not
    read from a `comparison.html` on disk. Of the scenario this page is
    about, or of the one named, beside that report (`_latest`). Where the
    last report is the comparison's newer side read again, by an
    investigation's agent or anyone, the page says so (`check.Compared`)."""
    latest = _latest(visit, params)
    if latest is None:
        return _nothing(visit, t("ui.no_scenario.title"), t("ui.no_scenario.text"))
    rep, mine = latest
    both = check.compared(Path(rep["path"]).parent) if rep and not rep.get("error") else None
    found = both.comparison if both else None
    fault = check.comparison_fault(Path(rep["path"]).parent) if found is None and rep and not rep.get("error") else None
    if fault:
        return _nothing(visit, t("ui.cmp_unread.title"), t("ui.cmp_unread.text", fault=fault))
    if found is None:
        return _nothing(visit, t("ui.no_cmp.title"), t("ui.no_cmp.text"))
    # The investigation whose agent read them again: the last one, where
    # it filed that report.
    again = ({"at": both.again.get("generated_at"),
              "hunt": state.filed_by(visit.site.project, visit.last_hunt, both.again), "limit": both.new_limit}
             if both and both.again is not None else None)
    named = unquote(params["scenario"]) if "scenario" in params else None
    here = "after" if mine or named is not None else None
    return Page(compare_page.render(found, steps=visit.steps(here, named), policy=kit.SERVED,
                                    again=again, ahead=_ahead(visit, found, rep, named)))


def _ahead(visit: Visit, cmp: dict[str, Any], rep: dict[str, Any], named: str | None) -> dict[str, Any]:
    """What the comparison's page offers once it is read: the report its
    "After" is, Dig deeper with the checks that got worse ticked, where the
    report on disk can take them, and Check again. Each where the server
    takes that press; `named` is the scenario the address names."""
    site = visit.site
    out: dict[str, Any] = {"report": site.url("report-of", scenario=named) if named else site.url("report")}
    action = _dig_url(site, "dig-ask", None, named)
    ids = {c["id"] for c in compare_page.worse(cmp)}
    data = None
    if action and ids:
        with contextlib.suppress(ConfigError):
            data = cli._load_report(rep["path"])
    ticked = [c for c in report_page.checks(data) if c["hot"] and c["id"] in ids] if data else []
    if ticked:
        out["dig"] = {"action": action, "fields": dig_page.hidden([c["key"] for c in ticked], dig.CHANGE),
                      "titles": [c["title"] for c in ticked]}
    # Dig deeper is the next step where it is there: Check again is not a
    # second primary button beside it.
    out["check"] = _check_again(visit, named, primary=not ticked)
    return out


def _check_again(visit: Visit, named: str | None, primary: bool = True) -> str:
    """Check again on the comparison's page: the start page's press for the
    scenario, which records the app once more and compares the new report
    with the last one, its line beside it. Nothing where the server takes no
    press, or for a scenario the config does not name."""
    return start_page.together(*_check_again_apart(visit, named, primary))


def _check_again_apart(visit: Visit, named: str | None, primary: bool = True) -> tuple[str, str]:
    """`_check_again`, the button and its line apart (`start_page.again_apart`):
    for the report, whose head holds the button and a card the line."""
    site = visit.site
    if not site.url("check"):
        return "", ""
    lines = ready.lines(site.project, site.config, site.src, visit.st)
    found = check.view(site.project, visit.st, lines)
    choice = check.chosen(found["offer"], named)
    if choice is None:
        return "", ""
    run = found["job"]
    running = check.running_words(run, visit.st.get("collect")) if run and run["status"] == job.RUNNING else None
    why = found["offer"].get("why") or choice.get("no_record")
    said = check.hint(check.RECORD, choice["mode"], choice.get("launches"), choice.get("section") or {},
                      each_s=check.read_s(site.project, choice.get("name")))
    return start_page.again_apart(choice, why, said, site.url, None, running, primary)


def _again_button(visit: Visit, hunt: dict[str, Any]) -> tuple[str, str]:
    """The button in the answer's own place for it: the line that page gives
    to copy, started from the page, with as many launches as the start
    page's field starts at for the scenario (`check.offer`). Nothing where
    the server takes no press, for an investigation with no number, or for a
    scenario the config no longer names. The button and its line come
    apart (`start_page.again_apart`): the page's head holds the button, the
    card of the command the line."""
    site = visit.site
    if not site.url("check") or not hunt.get("n"):
        return "", ""
    lines = ready.lines(site.project, site.config, site.src, visit.st)
    found = check.view(site.project, visit.st, lines)
    choice = check.chosen(found["offer"], hunt.get("scenario"))
    if choice is None:
        return "", ""
    run = found["job"]
    running = check.running_words(run, visit.st.get("collect")) if run and run["status"] == job.RUNNING else None
    why = found["offer"].get("why") or choice.get("why")
    said = check.hint(check.RECORD, choice["mode"], choice.get("launches"), choice.get("section") or {},
                      each_s=check.read_s(site.project, choice.get("name")))
    return start_page.again_apart(choice, why, said, site.url, hunt["n"], running)


# ---------------------------------------------------------------------------
# what is no read: a press of the button, and Stop


def _press(visit: Visit, params: dict[str, str]) -> Page:
    """Start a check: the commands of `check.steps`, as a process of their
    own. The press is held against the project as it is now. Refused, it
    answers with a page that says why; started, it sends the browser to the
    start page, where the run is."""
    site = visit.site
    if project_setup.busy(site.project):
        return _nothing(visit, t("ui.busy.title"), t("ui.busy.check"), 409)
    try:
        press = check.asked(visit.form)
        lines = ready.lines(site.project, site.config, site.src, visit.st)
        found = check.view(site.project, visit.st, lines)
        check.start(site.project, site.config, found["offer"], found["job"], press, spawn=site.spawn)
    except check.Refusal as e:
        return _nothing(visit, e.title, e.text, e.status)
    return Page("", 303, site.url("start"))


def _stop(visit: Visit, params: dict[str, str]) -> Page:
    """Ask the running check to stop. With none running there is nothing to
    ask; either way the start page says where things stand."""
    check.stop(visit.site.project)
    return Page("", 303, visit.site.url("start"))


def _left_delete(visit: Visit, params: dict[str, str]) -> Page:
    """Delete what recordings that failed or were stopped left
    (`leftovers`, #1392): exactly the list the page showed, which the press
    carries as its fingerprint. Refused while a recording runs, and when the
    list is not the one shown any more; either way nothing is deleted."""
    from . import leftovers
    site = visit.site
    run = job.read(site.project, check.JOB)
    going = state.collect_state(site.project)
    if (run is not None and run["status"] == job.RUNNING) or (going and going.get("status") == "running"):
        return _nothing(visit, t("ui.left.busy.title"), t("ui.left.busy.text"), 409)
    found = leftovers.find(site.project)
    if not found.offered or found.fingerprint() != (visit.form.get("list") or "").strip():
        return _nothing(visit, t("ui.left.changed.title"), t("ui.left.changed.text"), 409)
    failed = leftovers.remove(site.project, found.offered, absent=found.absent)
    if failed:
        return _nothing(visit, t("ui.left.failed.title"),
                        t("ui.left.failed.text", n=len(failed), why=failed[0][1]), 500)
    return Page("", 303, site.url("start"))


def _progress(visit: Visit, params: dict[str, str]) -> Page:
    """How far the run is: the rows of its list, for a page that shows a run
    and redraws them in place, and what the start page watches now
    (`_watched`), for one that waits. Read from those files alone."""
    project = visit.site.project
    return Page(start_page.progress(check.progress(project), _watched(project)))


def _watched(project: Path) -> str:
    """What moves the start page from one state to another without a press
    of its own, as one word: the check's job and the agent's, and the hunt's
    file, each by its time and size on disk, "-" where there is none. The
    page carries the word it was drawn with; `start.js` asks for it while
    the page waits and draws the page anew in place once it differs."""
    out = []
    for path in (job.state_path(project, check.JOB), job.state_path(project, dig.JOB), project / hunt_mod.HUNT_FILE):
        try:
            got = path.stat()
        except OSError:
            out.append("-")
            continue
        out.append(f"{got.st_mtime_ns:x}.{got.st_size:x}")
    return "_".join(out)


def _doctor(visit: Visit, params: dict[str, str]) -> Page:
    """Check computer: run `doctor`'s checks, the way `doctor -q` runs them
    and into the same run log, and answer with their rows
    (`doctor_page.rows`), which the card of a computer that did not pass
    redraws in place. Its script asks for them with `rows` in the form; a
    form sent with script off is sent on to the start page, which reads the
    new verdict off the log."""
    site = visit.site
    results = site.doctor(site.project, site.config, site.tp_binary)
    if not visit.form.get("rows"):
        return Page("", 303, site.url("start"))
    return Page(doctor_page.rows(results, site.url("anew") or site.url("start")))


def _set_up(visit: Visit, params: dict[str, str]) -> Page:
    """Set the project up (`echolot/project_setup.py`): write the config
    `scan` drafts and, where echolot was never here, run `echolot init`. The
    press is held against the project as it is now: the repository is read
    anew. Refused, it answers with a page that says why and that nothing was
    written; taken, it sends the browser to the start page."""
    site = visit.site
    try:
        press = project_setup.asked(visit.form)
        view = ready.read(site.project, site.config, site.src, site.tp_binary, st=visit.st)
        project_setup.start(site.project, site.config, visit.st, view["facts"], view["next"], press, spawn=site.spawn)
    except check.Refusal as e:
        return _nothing(visit, e.title, e.text, e.status)
    return Page("", 303, site.url("start"))


def _set_device(visit: Visit, params: dict[str, str]) -> Page:
    """Record on the device picked under the phone line (#1390): write it as
    `runner.device` in `local.yml` (`echolot/local_device.py`), the file of
    this computer that `collect` reads, and the page too before the setup.
    The pick is held against the devices adb lists now, not against the
    page that offered them. Refused, it answers with a page that says why
    and that nothing was written; taken, it sends the browser back to the
    start page, where the line is green with nothing to refresh."""
    site = visit.site
    serial = (visit.form.get("serial") or "").strip()
    title = t("ui.device.title")
    if ready.recording(visit.st):
        return _nothing(visit, title, t("ui.device.busy"), 409)
    view = ready.read(site.project, site.config, site.src, site.tp_binary, st=visit.st)
    offered = [d["serial"] for d in (view["ready"][1].get("choice") or {}).get("devices") or []]
    if not serial or serial not in offered:
        return _nothing(visit, title, t("ui.device.gone", serial=serial or "—"), 409)
    path, shown = ready.local_file(site.project, site.config)
    try:
        local_device.write(path, serial)
    except local_device.Unwritten as e:
        how = (t("ui.device.line", file=shown, line=e.line) if e.line else t("ui.device.file", file=shown))
        return _nothing(visit, title, t(f"ui.device.unwritten.{e.reason}", file=shown) + " " + how, 409)
    except OSError as e:
        return _nothing(visit, title, t("ui.device.os", file=shown, error=e.strerror or e), 500)
    return Page("", 303, site.url("start"))


def _switch_screen(visit: Visit, params: dict[str, str]) -> Page:
    """The screen before `echolot.yml` is switched to echolot's own launches
    (`echolot/own_launch.py`): what a press changes in the file, or why the
    page does not change it. A read: it writes nothing."""
    site = visit.site
    view = ready.read(site.project, site.config, site.src, site.tp_binary, st=visit.st)
    found = own_launch.view(site.project, site.config, visit.st, view["facts"])
    return Page(switch_page.render(found, site.url, visit.steps(None)))


def _switch(visit: Visit, params: dict[str, str]) -> Page:
    """Switch `echolot.yml` to echolot's own launches as the screen showed it:
    the file as it was kept, the scenario and the runner given way to the
    ones Set it up writes for them. Refused, it answers with a page that says
    why and that nothing was changed; taken, or the same press again, it
    sends the browser to the start page."""
    site = visit.site
    try:
        press = own_launch.asked(visit.form)
        view = ready.read(site.project, site.config, site.src, site.tp_binary, st=visit.st)
        own_launch.write(site.project, site.config, visit.st, view["facts"], press)
    except check.Refusal as e:
        return _nothing(visit, e.title, e.text, e.status)
    return Page("", 303, site.url("start"))


def _switch_home(visit: Visit, params: dict[str, str]) -> str | None:
    return visit.site.url("switch")


def _setup_progress(visit: Visit, params: dict[str, str]) -> Page:
    """How far a setup is, for the page that shows one and redraws its rows
    in place. Read from the job's file alone."""
    return Page(setup_page.progress(project_setup.progress(visit.site.project)))


def _look(visit: Visit, params: dict[str, str]) -> Page:
    """What a folder named on the start page holds (`echolot/elsewhere.py`):
    its recordings by what their names say, how many, how large and when
    made, and the press that reads them; or why there is nothing to read.
    The folder is listed, and of a recording no more than its head is read."""
    site = visit.site
    try:
        path = elsewhere.asked(site.project, visit.form)
    except check.Refusal as e:
        return _nothing(visit, e.title, e.text, e.status)
    typed = (visit.form.get("folder") or "").strip()
    scenarios, focus = elsewhere.scenarios_of(visit.st)
    view: dict[str, Any] = {"typed": typed, "look": site.url("look"), "scenarios": scenarios, "groups": []}
    if path is None:
        view["summary"] = t("ui.look.name")
        return Page(elsewhere_page.look(view, site.url, visit.steps(None)), 400)
    found = elsewhere.look(site.project, path)
    view.update(summary=elsewhere.summary(found), path=str(found.path), typed=typed or found.shown,
                inside=[(name, str(sub), t("elsewhere.recordings", n=n)) for name, sub, n in found.inside])
    if found.state != "found":
        return Page(elsewhere_page.look(view, site.url, visit.steps(None)))
    group = elsewhere.chosen_group(found, scenarios)
    scenario = elsewhere.chosen_scenario(scenarios, focus, group)
    run = job.read(site.project, check.JOB)
    why = (joined([check.running_words(run, visit.st.get("collect")), t("ui.look.one_at_a_time")])
           if run is not None and run["status"] == job.RUNNING else check._stops_all(visit.st, run))
    if not scenarios:
        why = why or t("ui.look.unknown")
    step = (elsewhere.command(site.project, _config_path(visit), found, group, scenario, len(scenarios) > 1)
            if group else None)
    each_s = check.read_s(site.project, scenario)
    view.update(
        action=site.url("far"), group=group.key if group else "", scenario=scenario, why=why,
        groups=[{"key": g.key, "title": elsewhere.group_title(g),
                 "text": elsewhere.group_text(g, scenarios, each_s, elsewhere.sitting(found, g))}
                for g in found.groups],
        hint=t("ui.look.hint"),
        whose=t("ui.look.whose", out=elsewhere.OUT.as_posix()),
        command=step["shown"] if step else "")
    return Page(elsewhere_page.look(view, site.url, visit.steps(None)))


def _read_far(visit: Visit, params: dict[str, str]) -> Page:
    """Read the recordings a look offered (`elsewhere.start`): `analyze` over
    them, as a run of the button's job. Refused, it answers with a page that
    says why; started, it sends the browser to the start page, where the run
    is."""
    site = visit.site
    try:
        elsewhere.start(site.project, site.config, visit.st, visit.form, spawn=site.spawn)
    except check.Refusal as e:
        return _nothing(visit, e.title, e.text, e.status)
    return Page("", 303, site.url("start"))


def _far_report(visit: Visit, params: dict[str, str]) -> Page:
    """The report of recordings from elsewhere, drawn from its report.json now."""
    path = elsewhere.report_path(visit.site.project)
    if not path.is_file():
        return _nothing(visit, t("ui.no_far.title"), t("ui.no_far.text", far=t("elsewhere.title")))
    try:
        data = cli._load_report(path)
    except ConfigError as e:
        return _nothing(visit, t("ui.unread.title"), t("ui.unread.far", error=e))
    return Page(report_page.render(data, where=cli._shown_path(path, visit.site.project), last=False,
                                   steps=visit.steps(None), crumb=t("ui.crumb.far"), policy=kit.SERVED,
                                   timeline=_timeline_href(visit, data, path, "far-timeline")))


# What a Perfetto trace begins with: a packet of the trace (field 1, bytes),
# or gzip's magic for one compressed. A ZIP is a recording when a file in it
# begins so: a macrobenchmark writes each of its recordings as a ZIP with
# `Trace_output.pb` inside, and trace_processor and Perfetto UI read it as it
# is. A file that is none of these is no recording, and is not sent whatever
# a report says.
_TRACE_HEADS = (b"\x0a", b"\x1f\x8b")
_ZIP_HEAD = b"PK\x03\x04"
# How many files of a ZIP are looked into for a trace: a macrobenchmark's
# holds one.
_ZIP_LOOKS = 8


def _is_trace(path: Path) -> bool:
    """Whether a file is a Perfetto trace: as it is, gzip'd, or in a ZIP
    whose first files hold one. A file that cannot be opened raises."""
    with path.open("rb") as f:
        head = f.read(len(_ZIP_HEAD))
    if head.startswith(_TRACE_HEADS):
        return True
    if head != _ZIP_HEAD:
        return False
    try:
        with zipfile.ZipFile(path) as z:
            for item in [i for i in z.infolist() if not i.is_dir()][:_ZIP_LOOKS]:
                with z.open(item) as inside:
                    if inside.read(2).startswith(_TRACE_HEADS):
                        return True
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, ValueError, zlib.error):
        # No ZIP after all, or a file in it that is encrypted or packed in a
        # way Python does not read: what is not read is not sent.
        return False
    return False


def _report_at(visit: Visit, params: dict[str, str], far: bool = False) -> tuple[dict[str, Any], Path] | None:
    """The report a timeline's address is about, and its file: an
    investigation's, the one of recordings from elsewhere, a scenario's
    named, or the last one. None when there is no such report to read."""
    site = visit.site
    if far:
        path = elsewhere.report_path(site.project)
        if not path.is_file():
            return None
    elif "n" in params:
        return ready.archived(site.project, int(params["n"]), int(params["k"]))
    else:
        rep = (_latest(visit, params) or (None, False))[0]
        if not rep or rep.get("error"):
            return None
        path = Path(rep["path"])
    try:
        return cli._load_report(path), path
    except ConfigError:
        return None


def _trace_file(visit: Visit, report: dict[str, Any], path: Path, run: int) -> Path | None:
    """The recording a report names for one repeat, where it is on disk: as
    named when that is a whole path; else from the project's root, where
    `analyze` is run, or else beside the report. None when it is not there,
    or is no Perfetto trace."""
    traces = timeline_mod.traces_of(report)
    if not 0 <= run < len(traces):
        return None
    named = Path(traces[run])
    for where in ([named] if named.is_absolute() else [visit.site.project / named, path.parent / named]):
        try:
            if where.is_file() and _is_trace(where):
                return where
        except OSError:
            continue
    return None


def _timeline_href(visit: Visit, report: dict[str, Any], path: Path, route: str,
                   **names: Any) -> Callable[[int], str | None]:
    """The address of the timeline page of each moment of a report, for its
    page's links, or None for a moment whose recording is not on disk: its
    link then opens Perfetto UI on the moment alone."""
    found = timeline_mod.moments(report)

    def href(i: int) -> str | None:
        if not 0 <= i < len(found) or _trace_file(visit, report, path, found[i].run) is None:
            return None
        return visit.site.url(route, m=i, **names)
    return href


def _moment(visit: Visit, params: dict[str, str], far: bool) -> tuple["timeline_mod.Moment", Path] | Page:
    """The moment an address names and its recording, or the page that says
    there is none."""
    found = _report_at(visit, params, far)
    if found is None:
        return _nothing(visit, t("ui.no_such_report.title"), t("ui.no_such_report.here"))
    report, path = found
    moments = timeline_mod.moments(report)
    i = int(params["m"])
    if i >= len(moments):
        return _nothing(visit, t("ui.no_moment.title"), t("ui.no_moment.text"))
    trace = _trace_file(visit, report, path, moments[i].run)
    if trace is None:
        return _nothing(visit, t("ui.no_trace.title"), t("ui.no_trace.text", trace=moments[i].trace))
    return moments[i], trace


def _timeline(visit: Visit, params: dict[str, str], far: bool = False) -> Page:
    """A moment of a report in Perfetto UI, with its trace (`timeline_page`)."""
    found = _moment(visit, params, far)
    if isinstance(found, Page):
        return found
    m, _ = found
    route = ("far-timeline-trace" if far else "hunt-timeline-trace" if "n" in params
             else "timeline-of-trace" if "scenario" in params else "timeline-trace")
    names = {k: v for k, v in params.items() if k != "scenario"}
    if "scenario" in params:
        names["scenario"] = unquote(params["scenario"])
    trace_href = visit.site.url(route, **names) or ""
    return Page(timeline_page.render(m, trace_href), policy=timeline_page.POLICY)


def _timeline_trace(visit: Visit, params: dict[str, str], far: bool = False) -> Page:
    """The recording of a moment, as it is on disk, for the timeline page."""
    found = _moment(visit, params, far)
    if isinstance(found, Page):
        return found
    return Page("", file=found[1])


def _far_timeline(visit: Visit, params: dict[str, str]) -> Page:
    return _timeline(visit, params, far=True)


def _far_timeline_trace(visit: Visit, params: dict[str, str]) -> Page:
    return _timeline_trace(visit, params, far=True)


def _set_limit(visit: Visit, params: dict[str, str]) -> Page:
    """Set or change the time limit (`echolot/time_limit.py`): rewrite the one
    line of `echolot.yml` that holds it, or add it, as the file is now.
    Refused, it answers with a page that says why and that nothing was
    written; taken, or the same press again, it sends the browser back to the
    limit, on the report of the scenario the press was about."""
    site = visit.site
    try:
        press = time_limit.asked(visit.form)
        time_limit.write(site.project, site.config, press)
    except check.Refusal as e:
        return _nothing(visit, e.title, e.text, e.status)
    named, focus = press.get("scenario"), (visit.st.get("config") or {}).get("scenario")
    back = (site.url("report-of", scenario=named) if press["back"] == "report" and named and named != focus
            else site.url(press["back"]))
    return Page("", 303, f"{back}#{limit_page.ID}")


# ---------------------------------------------------------------------------
# Dig deeper: the person's own agent, started from a report (`echolot/dig.py`)


def _config_path(visit: Visit) -> str:
    known = visit.st.get("config") or {}
    return str(known.get("path") or visit.st["config_typed"])


def _dig_report(visit: Visit, params: dict[str, str]) -> tuple[dict[str, Any], str, str | None]:
    """The report a press of Dig deeper is about: the last one of the
    scenario the page is about, or of the one its address names, as it is
    on disk now. Its name as the request gives it, and the scenario's name
    when the address named one (`_latest`)."""
    named = unquote(params["scenario"]) if "scenario" in params else None
    latest = _latest(visit, params)
    if latest is None:
        raise check.Refusal(t("ui.no_scenario.title"), t("ui.no_scenario.text"), 404)
    rep = latest[0]
    if not rep or rep.get("error"):
        raise check.Refusal(t("ui.no_dig_report.title"), t("ui.no_dig_report.text"), 409)
    try:
        data = cli._load_report(rep["path"])
    except ConfigError as e:
        raise check.Refusal(t("ui.unread.title"), t("ui.unread.analyze", error=e), 409) from None
    return data, cli._shown_path(rep["path"], visit.site.project), named


def _clients(site: Site) -> list[dig.Client]:
    """The clients the site finds: one, or a list of them, as it was handed."""
    found = site.agent()
    return [found] if isinstance(found, dig.Client) else list(found)


def _dig_parts(visit: Visit, data: dict[str, Any], params: dict[str, str]) -> dict[str, Any] | None:
    """What a served report adds to start an agent from it, where the server
    takes that press: the way to the screen before it starts, or why there
    is none. The phone is not asked here: that screen asks it."""
    site = visit.site
    action = site.url("dig-ask-of", scenario=unquote(params["scenario"])) if "scenario" in params else site.url("dig-ask")
    if not action:
        return None
    offered = dig.offer(site.project, _clients(site), visit.st, [])
    can = [dig.adapter(c.key).name for c, why in offered if why is None]
    return dig_page.report_parts(report_page.checks(data), action, bool(can), None if can else dig.reasons(offered),
                                 who=can, aside=dig.aside(offered))


def _phone(lines: list[dict[str, Any]]) -> str | None:
    """The phone's name as the ready line says it, when it is connected."""
    line = next((line for line in lines if line.get("lead") == "The phone"), None)
    if not line or line.get("tone") != ready.GREEN:
        return None
    text = str(line.get("text") or "")
    if "is connected:" not in text:
        return None
    return text.split("is connected:", 1)[1].strip().rstrip(".") or None


def _dig_url(site: Site, name: str, client: str | None, scenario: str | None) -> str | None:
    """The address of a press about the agent: with the client named in it
    where one is, and the scenario where the report's address named one."""
    params = {"client": client} if client else {}
    if scenario:
        params["scenario"] = scenario
    return site.url(name + ("-with" if client else "") + ("-of" if scenario else ""), **params)


def _dig_ask(visit: Visit, params: dict[str, str]) -> Page:
    """The screen before an agent starts: what a press of Start would do,
    for the checks ticked on the report, with the client the address names
    or, where it names none, the first the page offers (`dig.offer`), a way
    to each other one that can start, and why each other one on this
    computer cannot (`dig.aside`). Nothing is started here. A press from
    the comparison's page asks what got worse, while the comparison is of
    this report and finds it worse (`dig.changed`); from either page, the
    investigation is then set against the report before it (`dig.reference`)."""
    site = visit.site
    try:
        data, where, named = _dig_report(visit, params)
        picks = dig.picked(data, dig.asked(visit.form))
        change = dig.about(visit.form) == dig.CHANGE and dig.changed(site.project, data, where)
        ref = dig.reference(site.project, data, where)
    except check.Refusal as e:
        return _nothing(visit, e.title, e.text, e.status)
    lines = ready.lines(site.project, site.config, site.src, visit.st)
    # The shell of each, asked which `echolot` it runs: here and at the press,
    # and not in the report's dialog, which asks no phone either (#704).
    offered = dig.offer(site.project, _clients(site), visit.st, lines, shell=True)
    chosen = dig.pick(offered, params.get("client"))
    if chosen is None:
        return _nothing(visit, t("ui.no_agent.title"), t("ui.no_agent.text"))
    client, why = chosen
    if why and not any(w is None for _, w in offered):
        # None can start: every reason, once each. A folder none of them may
        # edit is one reason, said once, and no screen leads to another
        # client the press would refuse the same (#863).
        why = dig.reasons(offered, client.key)
    agent = dig.adapter(client.key)
    paths = prefix = build = None
    known = visit.st.get("config") or {}
    try:
        cfg = Config.load(known["path"], scenario=known.get("scenario"))
        prefix = cfg.temp_prefix
        build = dig.build_of(cfg, data)
        paths = dig.allowed(cfg)
        rounds = cfg.value(MAX_ROUNDS) or MAX_ROUNDS.default
        several = len(cfg.scenarios) > 1
    except check.Refusal as e:
        why, rounds, several = why or e.text, 3, False
    except (ConfigError, KeyError, OSError):
        rounds, several = 3, False
    scenario = data.get("scenario")
    opening = shlex.join(["echolot", "hunt", dig.hunt_question(data, change, ref),
                          "--since", dig.since(ref) if ref is not None else verdict_mod.UNKNOWN,
                          *(["--scenario", str(scenario)] if several and scenario else [])])
    back = site.url("report-of", scenario=named) if named else site.url("report")
    # Start names its client in the address, unless it is Claude Code: a
    # press of Start without one starts Claude Code, as it did before Codex.
    action = _dig_url(site, "dig", None if client.key == dig.PROGRAM else client.key, named)
    others = [(dig.adapter(c.key).name, _dig_url(site, "dig-ask", c.key, named))
              for c, w in offered if w is None and c.key != client.key]
    return Page(dig_page.consent({
        # The question the investigation opens with and the agent gets:
        # set against the report before it, the change (#1717), said in the
        # page's language; the request the agent gets keeps it in English.
        "question": dig.change_said(data) if change or ref is not None else report_page.question(data),
        "picks": picks, "client": client, "why": why,
        "paths": paths, "phone": _phone(lines), "rounds": rounds, "changed": dig.changed_files(site.project),
        **agent.terms(site.project), "commands": dig.COMMANDS,
        "verdict": dig.VERDICT, "opening": opening,
        "running": agent.shown(paths, site.project) if paths is not None else "",
        "copy": dig.request_text(site.project, data, picks, where, prefix, change, ref), "action": action,
        "reference": ref.shown if ref is not None else None,
        "back": back or "", "keys": [c["key"] for c in picks], "about": dig.CHANGE if change else None,
        "many": len(picks) > report_page.FOCUS,
        "others": [(name, url) for name, url in others if url], "aside": dig.aside(offered, client.key),
        "build": build,
    }, site.url, visit.steps(None)))


def _dig_start(visit: Visit, params: dict[str, str]) -> Page:
    """Start the agent: open the investigation, then Claude Code in it as a
    process of its own. Held against the project as it is now. Refused, it
    answers with a page that says why; started, it sends the browser to the
    investigation's page, where the agent's work shows. A press about the
    change asks what got worse, as the screen before it did."""
    site = visit.site
    if project_setup.busy(site.project):
        return _nothing(visit, t("ui.busy.title"), t("ui.busy.dig", dig=t("kit.dig")), 409)
    try:
        data, where, _ = _dig_report(visit, params)
        picks = dig.picked(data, dig.asked(visit.form))
        change = dig.about(visit.form) == dig.CHANGE and dig.changed(site.project, data, where)
        lines = ready.lines(site.project, site.config, site.src, visit.st)
        # The client the address names, Claude Code where it names none: the
        # screen before the start drew its Start that way.
        key = params.get("client") or dig.PROGRAM
        client = next((c for c in _clients(site) if c.key == key), None)
        if client is None:
            raise check.Refusal(t("ui.no_agent.title"), t("ui.no_agent.text"), 404)
        started = dig.start(site.project, visit.st, lines, data, picks, where, client, change=change,
                            run=site.run, spawn=site.spawn)
    except check.Refusal as e:
        return _nothing(visit, e.title, e.text, e.status)
    return Page("", 303, site.url("answer-of", n=started["what"]["hunt"]))


def _dig_back(visit: Visit) -> str | None:
    """Where a press about the agent sends the browser: its investigation's page."""
    run = job.read(visit.site.project, dig.JOB)
    n = ((run or {}).get("what") or {}).get("hunt")
    return visit.site.url("answer-of", n=n) if isinstance(n, int) else visit.site.url("start")


def _dig_from(visit: Visit, params: dict[str, str]) -> str | None:
    """Where Dig deeper is pressed: the report the address is about. The
    screen before an agent starts is drawn from the checks a press ticked on
    it, and a read of that screen's address carries none (#811)."""
    if "scenario" in params:
        return visit.site.url("report-of", scenario=unquote(params["scenario"]))
    return visit.site.url("report")


def _dig_stop(visit: Visit, params: dict[str, str]) -> Page:
    """Ask the agent to stop. With none running there is nothing to ask;
    either way its investigation's page says where things stand."""
    dig.stop(visit.site.project)
    return Page("", 303, _dig_back(visit))


def _dig_unmark(visit: Visit, params: dict[str, str]) -> Page:
    """Take out the temporary markers an agent left: `echolot mark --remove`."""
    try:
        dig.unmark(visit.site.project, _config_path(visit), run=visit.site.run)
    except check.Refusal as e:
        return _nothing(visit, e.title, e.text, e.status)
    return Page("", 303, _dig_back(visit))


def _dig_close(visit: Visit, params: dict[str, str]) -> Page:
    """Close the investigation an agent left open, with what came of it."""
    try:
        dig.close(visit.site.project, _config_path(visit), visit.st, run=visit.site.run)
    except check.Refusal as e:
        return _nothing(visit, e.title, e.text, e.status)
    return Page("", 303, _dig_back(visit))


def _dig_progress(visit: Visit, params: dict[str, str]) -> Page:
    """What the agent is doing, for its investigation's page, which says it in
    place and draws itself anew when a round comes in or the agent ends."""
    return Page(dig_page.progress(dig.progress(visit.site.project, procs=visit.site.procs)))


def _agent_parts(visit: Visit, hunt: dict[str, Any]) -> dict[str, Any] | None:
    """The agent the server started in this investigation, for its page."""
    site = visit.site
    if not site.url("dig") or not hunt.get("n"):
        return None
    run = job.read(site.project, dig.JOB)
    if run is None or (run.get("what") or {}).get("hunt") != hunt.get("n"):
        return None
    seen = dig.view(site.project, visit.st, run, procs=site.procs)
    return dig_page.answer_parts(seen, site.url) if seen else None


# ---------------------------------------------------------------------------
# the routes: one table. A page is one entry here; a request that changes
# something is one entry with another `method`.


def _always(visit: Visit) -> bool:
    return True


@dataclass(frozen=True)
class Route:
    name: str                                   # what a page calls it when it links to it
    path: str                                   # under the token: "hunt/{n}/report/{k}"
    draw: Callable[[Visit, dict[str, str]], Page]
    method: str = "GET"
    step: str | None = None                     # its name in the top bar's path, when it is a step
    there: Callable[[Visit], bool] = _always    # whether it has something to show now
    # Where a read of a press's address sends the browser: the page the press
    # is made on. None is the start page.
    home: Callable[[Visit, dict[str, str]], str | None] | None = None


def _agent_home(visit: Visit, params: dict[str, str]) -> str | None:
    return _dig_back(visit)


ROUTES: list[Route] = [
    Route("start", "", _start, step="nav.start"),
    Route("anew", "anew", _anew),
    Route("report", "report", _report, step="nav.report", there=_has_report),
    Route("report-of", "report/{scenario}", _report),
    Route("hunt-report", "hunt/{n}/report/{k}", _hunt_report),
    Route("answer", "answer", _answer, step="nav.answer", there=_has_hunt),
    Route("answer-of", "hunt/{n}/answer", _answer),
    Route("after", "after", _after, step="nav.after", there=_has_after),
    Route("after-of", "after/{scenario}", _after),
    Route("check", "check", _press, method="POST"),
    Route("check-stop", "check/stop", _stop, method="POST"),
    Route("left-delete", "left/delete", _left_delete, method="POST"),
    Route("check-state", "check/state", _progress),
    Route("setup", "setup", _set_up, method="POST"),
    # Check computer: `doctor`'s checks, run from the page (#1469).
    Route("doctor", "doctor", _doctor, method="POST"),
    Route("setup-state", "setup/state", _setup_progress),
    # Measure the build on the phone in place of a macrobenchmark (#1173):
    # the screen that shows the change, and the press that makes it.
    Route("switch", "switch", _switch_screen),
    Route("switch-press", "switch/press", _switch, method="POST", home=_switch_home),
    Route("limit", "limit", _set_limit, method="POST"),
    # The device to record on, when there is one to pick (#1390).
    Route("device", "device", _set_device, method="POST"),
    Route("look", "elsewhere/look", _look, method="POST"),
    Route("far", "elsewhere/read", _read_far, method="POST"),
    Route("elsewhere-report", "elsewhere", _far_report),
    # A moment of a report in Perfetto UI, and its recording for that page
    # (#132): of the last report, a scenario's, an investigation's, the
    # recordings' from elsewhere.
    Route("timeline", "timeline/{m}", _timeline),
    Route("timeline-trace", "timeline/{m}/trace", _timeline_trace),
    Route("timeline-of", "timeline/{scenario}/{m}", _timeline),
    Route("timeline-of-trace", "timeline/{scenario}/{m}/trace", _timeline_trace),
    Route("hunt-timeline", "hunt/{n}/report/{k}/timeline/{m}", _timeline),
    Route("hunt-timeline-trace", "hunt/{n}/report/{k}/timeline/{m}/trace", _timeline_trace),
    Route("far-timeline", "elsewhere/timeline/{m}", _far_timeline),
    Route("far-timeline-trace", "elsewhere/timeline/{m}/trace", _far_timeline_trace),
    Route("dig-ask", "dig/ask", _dig_ask, method="POST", home=_dig_from),
    Route("dig-ask-of", "dig/ask/{scenario}", _dig_ask, method="POST", home=_dig_from),
    Route("dig", "dig/start", _dig_start, method="POST", home=_dig_from),
    Route("dig-of", "dig/start/{scenario}", _dig_start, method="POST", home=_dig_from),
    Route("dig-stop", "dig/stop", _dig_stop, method="POST", home=_agent_home),
    Route("dig-unmark", "dig/unmark", _dig_unmark, method="POST", home=_agent_home),
    Route("dig-close", "dig/close", _dig_close, method="POST", home=_agent_home),
    Route("dig-state", "dig/state", _dig_progress),
    Route("dig-ask-with", "dig/with/{client}/ask", _dig_ask, method="POST", home=_dig_from),
    Route("dig-ask-with-of", "dig/with/{client}/ask/{scenario}", _dig_ask, method="POST", home=_dig_from),
    Route("dig-with", "dig/with/{client}/start", _dig_start, method="POST", home=_dig_from),
    Route("dig-with-of", "dig/with/{client}/start/{scenario}", _dig_start, method="POST", home=_dig_from),
    # The switch between the languages (#1368).
    Route("lang", "lang", _language, method="POST"),
    Route("app-icon", "app-icon", _app_icon),
]

# A part of an address that names something. Numbers are digits; a name is
# anything but a slash, and is only ever compared with the names the project
# has: nothing is opened by it.
_PART = {"n": "[0-9]{1,9}", "k": "[0-9]{1,9}", "m": "[0-9]{1,4}"}


def _pattern(path: str) -> re.Pattern[str]:
    pieces = re.split(r"\{(\w+)\}", path)
    return re.compile("".join(
        f"(?P<{p}>{_PART.get(p, '[^/]+')})" if i % 2 else re.escape(p) for i, p in enumerate(pieces)))


def find(method: str, path: str) -> tuple[Route | None, dict[str, str], bool]:
    """The route for a request, the names its address carries, and whether
    the address is one the server knows under another method."""
    known = False
    for route in ROUTES:
        m = _pattern(route.path).fullmatch(path)
        if m is None:
            continue
        if route.method == method:
            return route, m.groupdict(), True
        known = True
    return None, {}, known


def _home(visit: Visit, path: str) -> str | None:
    """Where a read of a press's address sends the browser: the page that
    press is made on, as its route names it, else the start page."""
    for route in ROUTES:
        m = _pattern(route.path).fullmatch(path)
        if m is not None and route.method not in READS and route.home is not None:
            return route.home(visit, m.groupdict()) or visit.site.url("start")
    return visit.site.url("start")


# ---------------------------------------------------------------------------
# a request, and the answer to it


@dataclass
class Reply:
    status: int
    body: str
    kind: str = "text/html; charset=utf-8"
    headers: tuple[tuple[str, str], ...] = ()   # beside `HEADERS`, or in place of one of the same name
    file: Path | None = None                     # sent as it is, in place of `body` (#132)


def _refused(why: str) -> Reply:
    """A refusal says nothing a stranger could use: no address, no token."""
    return Reply(403, t("ui.refused", why=why) + "\n", "text/plain; charset=utf-8")


def _form(headers: Mapping[str, str], body: bytes) -> dict[str, str] | None:
    """The fields of a form, each once. None for one with too many fields or
    one that is not text; a body that is no form has no fields."""
    if (headers.get("Content-Type") or "").split(";", 1)[0].strip().lower() != FORM:
        return {}
    try:
        fields = parse_qs(body.decode("utf-8"), keep_blank_values=True, max_num_fields=FIELDS)
    except ValueError:
        return None
    return {name: values[0] for name, values in fields.items()}


def answer(site: Site, method: str, target: str, headers: Mapping[str, str], body: bytes | None = b"") -> Reply:
    """What the server says to one request. Every check that guards the pages
    is here, in the order a request has to pass them. `body` is what the
    request carried, or None when that was more than `BODY_CAP` bytes or of
    no stated length: it was not read then. All of it, a refusal too, is in
    the language of the request (#1368), and every page carries the switch's
    form."""
    lang = i18n.chosen(headers.get("Cookie"), headers.get("Accept-Language"))
    with i18n.use(lang, {"action": site.url("lang") or ""} if site.url("lang") else None):
        return _answer(site, method, target, headers, body)


def _answer(site: Site, method: str, target: str, headers: Mapping[str, str], body: bytes | None) -> Reply:
    # 1. The request names this server and no other: a name that resolves
    #    here by somebody else's doing is not the server's own address.
    if headers.get("Host") != site.host:
        return _refused(t("ui.refused.host"))
    # 2. The token, the first part of the path.
    path = target.split("?", 1)[0].split("#", 1)[0]
    token, _, rest = path[1:].partition("/") if path.startswith("/") else ("", "", "")
    if not secrets.compare_digest(token.encode("utf-8", "backslashreplace"), site.token.encode()):
        return _refused(t("ui.refused.token"))
    # 3. Whatever is not a read comes from the server's own pages.
    if method not in READS:
        if headers.get("Origin") != site.origin or headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
            return _refused(t("ui.refused.origin"))
        # 4. And carries a small form, or nothing.
        if body is None:
            return Reply(413, t("ui.refused", why=t("ui.refused.size", cap=BODY_CAP)) + "\n",
                         "text/plain; charset=utf-8")
    route, params, known = find("GET" if method in READS else method, rest)
    fields = {} if method in READS else _form(headers, body or b"")
    if fields is None:
        return Reply(400, t("ui.refused", why=t("ui.refused.form")) + "\n", "text/plain; charset=utf-8")
    visit = Visit(site, fields, headers.get("Referer") or "")
    return _drawn(site, method, rest, route, params, known, visit)


def _drawn(site: Site, method: str, rest: str, route: Route | None, params: dict[str, str], known: bool,
           visit: Visit) -> Reply:
    """The answer to a request that passed every check, drawn in the
    language of the request."""
    if route is None:
        if known and method in READS:
            # The address of a press, read: a reload of the page a press drew
            # (the screen before an agent starts, a refusal), or a step back
            # to it in the history. It starts nothing, and a bare 405 left the
            # person with no way on (#811): the browser goes where the press
            # is made.
            return Reply(303, "", "text/plain; charset=utf-8", (("Location", _home(visit, rest) or "/"),))
        if known:
            allowed = sorted({r.method for r in ROUTES if _pattern(r.path).fullmatch(rest)})
            return Reply(405, t("ui.no_request") + "\n", "text/plain; charset=utf-8",
                         (("Allow", ", ".join(allowed)),))
        if method not in READS:
            return Reply(404, t("ui.no_address") + "\n", "text/plain; charset=utf-8")
    name = route.name if route else "no such page"
    try:
        with site.drawing, kit.phone_from(visit.phone):
            page = (route.draw(visit, params) if route else
                    _nothing(visit, t("ui.no_page.title"), t("ui.no_page.text")))
    except Exception as e:  # a page that fails says so, and the server goes on
        if method in READS:
            print(f"echolot ui: could not draw the page `{name}`: {type(e).__name__}: {e}", file=sys.stderr)
            html = start_page.notice(t("ui.error.page.title"), t("ui.error.page.text", error=f"{type(e).__name__}: {e}"),
                                     site.url("start"))
        else:
            # A press that fell over may or may not have started something:
            # the start page reads it from the files, and says.
            print(f"echolot ui: could not answer `{name}`: {type(e).__name__}: {e}", file=sys.stderr)
            html = start_page.notice(t("ui.error.press.title"), t("ui.error.press.text", error=f"{type(e).__name__}: {e}"),
                                     site.url("start"))
        return Reply(500, html)
    if page.location:
        return Reply(page.status, "", "text/plain; charset=utf-8", (("Location", page.location),) + page.headers)
    if page.file is not None:
        own = (("Content-Security-Policy", page.policy + "; frame-ancestors 'none'"),) if page.policy else ()
        return Reply(page.status, "", page.kind or "application/octet-stream", own, file=page.file)
    if page.policy:
        return Reply(page.status, page.html, headers=(("Content-Security-Policy", page.policy + "; frame-ancestors 'none'"),))
    return Reply(page.status, page.html)


class _Handler(BaseHTTPRequestHandler):
    server_version = "echolot"
    sys_version = ""
    # One request, one answer, then the connection is closed: nothing to keep.
    protocol_version = "HTTP/1.0"
    # A connection that is opened and says nothing is let go.
    timeout = 30

    def log_message(self, format: str, *args: Any) -> None:
        """Quiet: a request line carries the token, and the terminal is not
        the place to repeat it at every click."""

    def _body(self, method: str) -> bytes | None:
        """What the request carries: nothing for a read, at most `BODY_CAP`
        bytes otherwise. More than that, or a length that is no number, is
        not read at all; and a body that ends before the length it stated is
        no body: half a form could be a whole one that says something else."""
        if method in READS:
            return b""
        if self.headers.get("Transfer-Encoding"):
            return None
        if self.headers.get("Content-Length") is None:
            return b""
        try:
            length = int(self.headers["Content-Length"])
        except ValueError:
            return None
        if not 0 <= length <= BODY_CAP:
            return None
        body = self.rfile.read(length)
        return body if len(body) == length else None

    def _handle(self, method: str) -> None:
        reply = answer(self.server.site, method, self.path, self.headers, self._body(method))  # type: ignore[attr-defined]
        body = reply.body.encode("utf-8")
        source = None
        if reply.file is not None:
            # A recording, read as it is sent: it can be a hundred megabytes.
            try:
                source = reply.file.open("rb")
            except OSError:
                with i18n.use(i18n.chosen(self.headers.get("Cookie"), self.headers.get("Accept-Language"))):
                    said = t("ui.unreadable_trace")
                reply = Reply(404, said + "\n", "text/plain; charset=utf-8")
                body = reply.body.encode("utf-8")
        try:
            size = os.fstat(source.fileno()).st_size if source else len(body)
            self.send_response(reply.status)
            self.send_header("Content-Type", reply.kind)
            self.send_header("Content-Length", str(size))
            own = {name.lower() for name, _ in reply.headers}
            for name, value in (*(h for h in HEADERS if h[0].lower() not in own), *reply.headers):
                self.send_header(name, value)
            self.end_headers()
            if method == "HEAD":
                return
            if source:
                shutil.copyfileobj(source, self.wfile, 1 << 20)
            else:
                self.wfile.write(body)
        finally:
            if source:
                source.close()

    def do_GET(self) -> None:
        self._handle("GET")

    def do_HEAD(self) -> None:
        self._handle("HEAD")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_PATCH(self) -> None:
        self._handle("PATCH")

    def do_DELETE(self) -> None:
        self._handle("DELETE")

    def do_OPTIONS(self) -> None:
        self._handle("OPTIONS")


# What a socket says once its connection has been let go under the thread that
# holds it: a closed descriptor on POSIX, "not a socket" on Windows.
_LET_GO = (errno.EBADF, errno.ENOTSOCK)


def _hung_up(e: BaseException | None) -> bool:
    """Whether a request fell over because its connection went away: the other
    end left, said nothing for too long, or the server closed it as it stopped."""
    return isinstance(e, (ConnectionError, TimeoutError)) or (isinstance(e, OSError) and e.errno in _LET_GO)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # A port just let go may be taken again at once; one that is held may
    # not. On POSIX that is what this option means. On Windows it would let a
    # second program listen on a port the first still holds, so it is off there.
    allow_reuse_address = os.name == "posix"

    def __init__(self, site: Site, port: int = 0):
        super().__init__((HOST, port), _Handler)
        self.site = site
        site.port = self.server_address[1]

    def server_bind(self) -> None:
        """Bind as `HTTPServer` does, without asking the resolver for a name.

        `HTTPServer.server_bind` sets `server_name` from `socket.getfqdn(host)`:
        a reverse lookup of 127.0.0.1 that can take half a minute on a Mac with
        mDNS or a VPN, before the address is printed (#489). Nothing here reads
        `server_name`; the `Host` header is checked against the site's own host.
        """
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request: Any, client_address: Any) -> None:
        """What a request that fell over leaves in the terminal.

        The standard library prints a traceback here, headed by the address
        of whoever asked. A connection that went away is not news: a browser
        drops its spare connection, a page is left while it loads, and Ctrl-C
        can land while a connection accepted a moment before is handed to its
        thread, which then finds the socket closed under it (#472). Of those
        the server says nothing. Anything else is one line, as for a page
        that cannot be drawn.
        """
        e = sys.exc_info()[1]
        if _hung_up(e):
            return
        print(f"echolot ui: a request could not be answered: {type(e).__name__}: {e}", file=sys.stderr)


def make_server(project: Path, config: str, *, port: int = 0, src: ready.Sources | None = None,
                tp_binary: str | None = None) -> Server:
    """A server for the project, bound and not yet serving. Port 0 is a free one."""
    return Server(Site(project=project, config=config, src=src or ready.real_sources(), tp_binary=tp_binary), port)


def serve(project: Path, config: str, *, port: int | None = None, open_browser: bool = True,
          tp_binary: str | None = None, src: ready.Sources | None = None,
          opener: Callable[[str], bool] = webbrowser.open) -> int:
    """Run until Ctrl-C. The address goes to stdout, everything else to stderr."""
    try:
        server = make_server(project, config, port=port or 0, src=src, tp_binary=tp_binary)
    except OSError as e:
        if e.errno == errno.EADDRINUSE:
            print(f"error: port {port} on {HOST} is taken: another program listens there, perhaps another "
                  f"`echolot ui`. Leave --port out and echolot picks a free one.", file=sys.stderr)
        else:
            print(f"error: cannot listen on {HOST}" + (f":{port}" if port else "")
                  + f": {e.strerror or e}", file=sys.stderr)
        recorder.failed(f"ui: cannot listen: {e.strerror or e}")
        return 2
    site = server.site
    print(site.address)
    sys.stdout.flush()
    opened = False
    if open_browser:
        try:
            opened = bool(opener(site.address))
        except (webbrowser.Error, OSError):
            opened = False
        if not opened:
            print("No browser could be opened from here: open the address above yourself.", file=sys.stderr)
    print(f"echolot ui shows {site.project}. Ctrl-C stops it.", file=sys.stderr)
    recorder.note(port=site.port, opened=opened)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\necholot ui stopped.", file=sys.stderr)
    finally:
        server.server_close()
    return 0
