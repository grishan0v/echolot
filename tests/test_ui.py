#!/usr/bin/env python3
"""`echolot ui`: a local page that shows whether the setup is ready and opens the reports.

What is pinned here:

  - what the server refuses: a request under another name, one without the
    token, anything that is not a read from anywhere but its own pages, and a
    file asked for by its path;
  - that it writes nothing and fetches nothing;
  - that a page says what the CLI says: the next step and the words behind
    every line are `echolot`'s and `echolot scan`'s own;
  - each state a project can be in: no config, no phone, several phones, a
    phone that has not allowed debugging, an app that cannot be measured, no
    report, a report from before the plain keys, a macrobenchmark, several
    scenarios;
  - an investigation's page in each state it can be in: an answer with its
    causes, a text, still open, left unfinished;
  - the edges of the command: a port that is taken, a browser that does not
    open, Ctrl-C, two servers at once.

The server is started on a free port in a thread and asked for pages. adb is a
double at the one place echolot runs it, so the sentences are the runner's own;
the self-check is a line in the run log. Nothing needs a phone or the network.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import http.client
import io
import json
from html.parser import HTMLParser
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import types
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import echolot  # noqa: E402
from echolot import main as main_mod  # noqa: E402
from echolot import plain, ready, recorder, runner, selftest, ui  # noqa: E402
from echolot import scan as scan_mod  # noqa: E402
from echolot import when as when_mod  # noqa: E402
from echolot.pages import answer_page, dash, i18n, kit, start_page  # noqa: E402
from tests import answer_fixture as fx  # noqa: E402
from tests import browser  # noqa: E402
from tests import support  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_report_page import SCHEME, _blocks, entry, known, level_of, make, outside, own_face, read, row, rows_of  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PAGES = Path(echolot.__file__).resolve().parent / "pages"
APP = "com.example.app"
# A limit the fixture's launch of 1.9 s is within: the report is fine, and the start page has its Check card.
WITHIN = 2500.0

MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application android:name=".App">
        {profileable}
        <activity android:name=".MainActivity" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
"""
GRADLE = """plugins { id("com.android.application") }
android {
    namespace = "com.example.app"
    defaultConfig {
        applicationId = "com.example.app"
        signingConfig = signingConfigs.getByName("debug")
    }
    buildTypes {
        debug { isDebuggable = true }
        release { isMinifyEnabled = false }
        create("benchmark") { initWith(getByName("release")) }
    }
}
"""
# A release type is always there; one that is debuggable too leaves nothing to measure on.
DEBUG_ONLY = GRADLE.replace("release { isMinifyEnabled = false }", "release { isDebuggable = true }").replace(
    '        create("benchmark") { initWith(getByName("release")) }\n', "")
HEAD = f"project:\n  package: {APP}\n  process: {APP}\n\n"
LAUNCH = HEAD + "scenario:\n  name: coldStart\n  window: launch\n  budget_ms: 500\n"
ANCHORS = HEAD + """scenario:
  name: coldStart
  start: {name: bindApplication}
  end: {name: "reportFullyDrawn() for MainActivity", _source: confirmed_by_user}

detectors:
  main_thread_block:
    min_slice_ms: 40
  frame_jank: false

runner:
  mode: command
  command: "adb shell am start -W -n com.example.app/.MainActivity"
  iterations: 3
  duration_ms: 9000
"""
BENCHMARK = HEAD + """scenario:
  name: startup
  start: {name: bindApplication}
  end: {name: first_screen}

runner:
  mode: gradle
  gradle_task: ":benchmark:connectedBenchmarkAndroidTest"
"""
SEVERAL = HEAD + """scenarios:
  coldStart:
    window: launch
    budget_ms: 500
  feedScroll:
    start: {name: feed_scroll_start}
    end: {name: feed_scroll_end}
    detectors:
      frame_jank:
        min_frames: 2
"""

ONE = "EXAMPLE0001          device product:shiba model:Pixel_8 device:shiba transport_id:1\n"
EMULATOR = "emulator-5554        device product:sdk model:sdk_gphone64 device:emu64a transport_id:2\n"
LOCKED = "EXAMPLE0001          unauthorized transport_id:1\n"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("ECHOLOT_NO_RECORD", "1")


class Adb:
    """adb, at the one place echolot runs it. It answers `adb devices`;
    `pm path` of a package, which the line beside a macrobenchmark's button
    asks, from `apps`; and the build of a package on the phone, which the app
    line asks (#1281), from `builds`, a package's binary manifest
    (`selftest._binary_manifest`); the size and SHA-256 of a package's APK,
    which the setup page asks where it would otherwise guess the build, from
    `apks`, the APK's bytes; the Android version, which the top bar's chip
    asks, as 14; nothing else: a page that asked the phone for
    more fails its test."""

    def __init__(self, monkeypatch):
        self.listing: str | None = ONE
        self.apps: set[str] = set()
        self.builds: dict[str, bytes] = {}
        self.apks: dict[str, bytes] = {}
        self.asked: list[list[str]] = []
        monkeypatch.setattr(runner, "_run", self.run)

    def run(self, args, stdin=None, timeout=120):
        self.asked.append(list(args))
        if self.listing is None:
            raise runner.AdbNotFound("adb not found. It ships in the Android SDK platform-tools; "
                                     "make sure that directory is on PATH.")
        if args[:2] == ["adb", "-s"] and args[3:4] == ["shell"] and args[4].startswith("pm path "):
            package = args[4].split()[2]
            return f"package:/data/app/~~x==/{package}-y==/base.apk\n" if package in self.apps else ""
        if args[:2] == ["adb", "-s"] and args[3:4] == ["shell"] and "echolot-apk" in args[4]:
            package = re.search(r"pm path (\S+)", args[4]).group(1)
            return selftest._installed_answer(package, self.builds.get(package))
        if args[:2] == ["adb", "-s"] and args[3:4] == ["shell"] and "echolot-sum" in args[4]:
            package = re.search(r"pm path (\S+)", args[4]).group(1)
            apk = self.apks.get(package)
            if apk is None:
                return "echolot-none\n"
            return (f"echolot-sum {len(apk)} {hashlib.sha256(apk).hexdigest()}  "
                    f"/data/app/~~a==/{package}-b==/base.apk\n")
        if args[:2] == ["adb", "-s"] and args[3:] == ["shell", "getprop", "ro.build.version.release"]:
            return "14\n"
        assert args[:2] == ["adb", "devices"], f"the page asked adb for {args}"
        return "List of devices attached\n" + self.listing


@pytest.fixture
def adb(monkeypatch):
    return Adb(monkeypatch)


class Project:
    """A project on disk, put together a piece at a time."""

    def __init__(self, root: Path):
        self.root = root

    def app(self, profileable: bool = True, gradle: str = GRADLE) -> "Project":
        main = self.root / "app" / "src" / "main"
        main.mkdir(parents=True, exist_ok=True)
        (main / "AndroidManifest.xml").write_text(
            MANIFEST.format(profileable='<profileable android:shell="true" />' if profileable else ""),
            encoding="utf-8")
        (self.root / "app" / "build.gradle.kts").write_text(gradle, encoding="utf-8")
        (self.root / "settings.gradle.kts").write_text('include(":app")\n', encoding="utf-8")
        return self

    def config(self, text: str = LAUNCH) -> "Project":
        (self.root / "echolot.yml").write_text(text, encoding="utf-8")
        return self

    def agents(self, *hosts: str) -> "Project":
        """The choice of agents as `init` remembers it. None chosen is a
        project that declined the layer: nothing to install, nothing stale."""
        path = self.root / ".echolot" / "hosts.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"hosts": list(hosts)}), encoding="utf-8")
        return self

    def doctor(self, failed: tuple[str, ...] = ()) -> "Project":
        log = self.root / recorder.LOG_FILE
        log.parent.mkdir(parents=True, exist_ok=True)
        ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")
        log.write_text(json.dumps({"ts": ts, "cmd": "doctor", "exit": 1 if failed else 0,
                                   "facts": {"checks": 178, "failed": list(failed)}}) + "\n", encoding="utf-8")
        return self

    def traces(self, scenario: str = "coldStart", n: int = 3) -> "Project":
        folder = self.root / ".echolot" / "traces"
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(n):
            (folder / f"{scenario}_iter{i:03d}.perfetto-trace").write_bytes(b"x")
        return self

    def report(self, where: str = ".echolot/out", data: dict | None = None, within: bool = False) -> "Project":
        """A report: of 1.9 s over its limit of 0.5 s, or `within` one of
        2.5 s, where the start page has the Check card (#1504)."""
        folder = self.root / where
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "report.json").write_text(json.dumps(data or known(budget=WITHIN if within else 500.0)), encoding="utf-8")
        return self

    def hunt(self, n: int, question: str, status: str = "concluded", reports: int = 1, current: bool = False,
             **more) -> "Project":
        home = self.root / ".echolot" / "hunts" / str(n)
        (home / "reports").mkdir(parents=True, exist_ok=True)
        for k in range(1, reports + 1):
            (home / "reports" / f"{k:03d}.json").write_text(json.dumps(known()), encoding="utf-8")
        record = {"n": n, "question": question, "status": status, "scenario": "coldStart",
                  "opened_at": f"2026-11-1{n}T09:00:00+00:00", "collects": reports, "analyzes": reports,
                  "reports": reports, **more}
        where = self.root / ".echolot" / "hunt.json" if current else home / "hunt.json"
        where.write_text(json.dumps(record), encoding="utf-8")
        return self

    def investigation(self, record: dict, reports: dict, current: bool = True) -> "Project":
        """An investigation as its record and the reports it filed (`tests/answer_fixture.py`):
        the last one, in `hunt.json`, or one archived under its number."""
        home = self.root / ".echolot" / "hunts" / str(record["n"])
        (home / "reports").mkdir(parents=True, exist_ok=True)
        for k, report in reports.items():
            (home / "reports" / f"{k:03d}.json").write_text(json.dumps(report), encoding="utf-8")
        where = self.root / ".echolot" / "hunt.json" if current else home / "hunt.json"
        where.write_text(json.dumps(record), encoding="utf-8")
        return self

    def ready(self) -> "Project":
        """Everything in place: the app, a config, a passed self-check."""
        return self.app().config().agents().doctor()


@pytest.fixture
def project(tmp_path, monkeypatch, adb) -> Project:
    # Where there is no config, `echolot` reads the working directory.
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


def site_of(project: Project, src: ready.Sources | None = None) -> ui.Site:
    config = project.root / "echolot.yml"
    return ui.Site(project=project.root, config=str(config) if config.is_file() else "echolot.yml",
                   src=src or ready.real_sources(), token="the-token-of-a-test", port=4321)


def get(site: ui.Site, path: str = "", method: str = "GET", **headers: str) -> ui.Reply:
    return ui.answer(site, method, f"/{site.token}/{path}", {"Host": site.host, **headers})


def start(project: Project, src: ready.Sources | None = None):
    reply = get(site_of(project, src))
    check("the start page is drawn", reply.status == 200, reply.body[:300])
    return read(reply.body)


def ways(page) -> list:
    """The pages the rail leads to: its icons with an address."""
    return [a for a in page.one("nav", "rail").all("a", "rl") if "href" in a.attrs]


def off(page) -> list:
    """The pages of the rail with nothing to show yet: off, and no address."""
    return page.one("nav", "rail").all("a", "rl", aria_disabled="true")


def lines(page) -> dict[str, tuple[str, str]]:
    """The rows of the Readiness card by what each is about: its tone, and
    its sentence, the line's state before it, whether behind More or for a
    screen reader beside its check (#1458)."""
    names = {"computer": "This computer", "phone": "The phone", "app": "The app"}
    out = {}
    for item in page.one("ul", "ready").all("li"):
        said = item.all("p", "rd-says")
        out[names[item.attrs["data-row"]]] = (item.attrs["data-tone"], said[0].text if said else "")
    return out


def setting(page, label: str):
    rows = [kid for kid in page.one("dl", "props").kids if not isinstance(kid, str)]
    for block in rows:
        if block.kids[0].text == label:
            return block.kids[1]
    raise AssertionError(f"no setting {label!r}: " + ", ".join(b.kids[0].text for b in rows))


def said_by(command: list[str]) -> str:
    out = io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        main_mod.main(command)
    return out.getvalue()


# --- the server, asked as a browser asks ----------------------------------------------------

@contextlib.contextmanager
def running(project: Project, **kw):
    config = project.root / "echolot.yml"
    server = ui.make_server(project.root, str(config) if config.is_file() else "echolot.yml", **kw)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def ask(server, path: str, method: str = "GET", host: str | None = "", **headers: str):
    """One request, with the `Host` a browser would send unless another is named."""
    conn = http.client.HTTPConnection(ui.HOST, server.site.port, timeout=10)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        if host is not None:
            conn.putheader("Host", host or server.site.host)
        for name, value in headers.items():
            conn.putheader(name.replace("_", "-"), value)
        conn.endheaders()
        reply = conn.getresponse()
        return reply.status, dict(reply.getheaders()), reply.read().decode("utf-8")
    finally:
        conn.close()


# --- what the server refuses ----------------------------------------------------------------

def test_it_listens_on_this_machine_only(project):
    project.ready()
    with running(project) as server:
        check("bound to 127.0.0.1", server.server_address[0] == "127.0.0.1", server.server_address)
        check("on a port of its own", server.site.port > 0 and server.site.address.startswith("http://127.0.0.1:"))
        status, _, body = ask(server, f"/{server.site.token}/")
        check("and the start page answers there", status == 200 and 'class="dash-head"' in body, status)


def test_it_starts_without_asking_the_resolver_for_its_name(project, monkeypatch):
    """A reverse lookup of 127.0.0.1 can take half a minute; the server must not wait on one (#489)."""
    asked = []

    def getfqdn(*args, **kwargs):
        asked.append(args)
        raise AssertionError("the server asked the resolver for its name")

    monkeypatch.setattr(socket, "getfqdn", getfqdn)
    project.ready()
    with running(project) as server:
        check("no name was looked up", asked == [], asked)
        check("its name is the address it is bound to",
              (server.server_name, server.server_port) == server.server_address[:2],
              (server.server_name, server.server_port, server.server_address))
        status, _, body = ask(server, f"/{server.site.token}/")
        check("and the start page answers", status == 200 and 'class="dash-head"' in body, status)


@pytest.mark.parametrize("host", ["evil.example", "evil.example:{port}", "localhost:{port}", "127.0.0.1",
                                  "127.0.0.1:1", "[::1]:{port}", None])
def test_a_request_under_another_name_is_refused(project, host):
    project.ready()
    with running(project) as server:
        named = host.format(port=server.site.port) if host else host
        status, _, body = ask(server, f"/{server.site.token}/", host=named)
        check("refused", status == 403, (status, body[:200]))
        check("with nothing to go on: no page, no token", "<" not in body and server.site.token not in body, body)


@pytest.mark.parametrize("path", ["/", "/report", "/wrong-token/", "/{token}x/", "/x{token}/", "/x/{token}/",
                                  "/%74oken/", "", "/{short}/", "/?{token}", "/?token={token}", "/#{token}"])
def test_a_request_without_the_token_is_refused(project, path):
    project.ready().report()
    with running(project) as server:
        token = server.site.token
        status, _, body = ask(server, path.format(token=token, short=token[:-1]) or "/")
        check("refused", status == 403, (status, body[:200]))
        check("and told nothing of the project", "example" not in body and token not in body, body)


def test_the_token_is_new_at_every_start_and_long(project):
    project.ready()
    tokens = {ui.make_server(project.root, "echolot.yml").site.token for _ in range(3)}
    check("three starts, three tokens", len(tokens) == 3, tokens)
    check("each too long to guess", all(len(t) >= 32 and re.fullmatch(r"[A-Za-z0-9_-]+", t) for t in tokens), tokens)


def test_the_token_travels_in_the_address_and_in_no_cookie(project):
    project.ready().report()
    with running(project) as server:
        status, headers, body = ask(server, f"/{server.site.token}/")
        check("no cookie is set", "Set-Cookie" not in headers, headers)
        # every one that leads somewhere: a page of the rail with nothing to show has no address,
        # and a link within the page (the skip link's) leaves no address to carry it
        links = [a.attrs["href"] for a in read(body).all("a") if not a.attrs.get("href", "#").startswith("#")]
        check("every link of the page carries it", links and all(h.startswith(f"/{server.site.token}/") for h in links), links)
        status, _, _ = ask(server, f"/{server.site.token}/report", Cookie=f"token={server.site.token}")
        check("and a page opens by its address", status == 200)
        status, _, _ = ask(server, "/report", Cookie=f"token={server.site.token}")
        check("never by a cookie", status == 403)


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def test_what_is_not_a_read_needs_the_servers_own_origin_and_the_token(project, method):
    project.ready()
    with running(project) as server:
        site = server.site
        for name, path, headers, expected in (
                ("no origin", f"/{site.token}/", {}, 403),
                ("another origin", f"/{site.token}/", {"Origin": "https://evil.example"}, 403),
                ("the same host under another scheme", f"/{site.token}/", {"Origin": f"https://{site.host}"}, 403),
                ("the origin `null` of a sandboxed page", f"/{site.token}/", {"Origin": "null"}, 403),
                ("its own origin, sent from another site", f"/{site.token}/",
                 {"Origin": site.origin, "Sec_Fetch_Site": "cross-site"}, 403),
                ("its own origin and no token", "/", {"Origin": site.origin}, 403),
                ("its own origin and a wrong token", "/nope/", {"Origin": site.origin}, 403),
                # Nothing takes such a request yet: past the checks there is no route for it.
                ("its own origin and the token", f"/{site.token}/", {"Origin": site.origin}, 405),
                ("the same, to no page at all", f"/{site.token}/nowhere", {"Origin": site.origin}, 404)):
            status, got, body = ask(server, path, method=method, **headers)
            check(f"{method}, {name}: {expected}", status == expected, (status, body[:120]))
            if expected == 405:
                check("and it says what the address does take", got.get("Allow") == "GET", got)


def test_a_read_of_a_press_s_address_sends_the_browser_where_the_press_is_made(project):
    """A page a press drew, a refusal or the screen before an agent starts,
    stays in the address bar under the press's address. A reload of it, or a
    step back to it, reads that address. It used to answer a bare 405 with
    no way back (#811); every such address now sends the browser on to a
    page the server draws, and starts nothing."""
    project.ready()
    site = site_of(project)
    names = {"scenario": "coldStart", "client": "codex", "n": "1", "k": "1"}
    def files(root):
        return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}
    before = files(project.root)
    presses = [r for r in ui.ROUTES if r.method != "GET"]
    check("there are presses to read", len(presses) > 5, [r.name for r in presses])
    for route in presses:
        path = route.path.format(**names)
        for method in ("GET", "HEAD"):
            reply = get(site, path, method=method)
            where = dict(reply.headers).get("Location", "")
            check(f"{method} {path}: sent on, not refused", reply.status == 303
                  and where.startswith(f"/{site.token}/") and not reply.body, (reply.status, reply.headers))
        landed = get(site, where[len(f"/{site.token}/"):].split("#")[0])
        check(f"{path}: to a page that is drawn, with a way on", landed.status in (200, 404)
              and "<h1" in landed.body, (where, landed.status, landed.body[:200]))
    check("nothing was written or started", files(project.root) == before)


def test_a_request_that_changes_something_is_one_entry_and_is_guarded(project, monkeypatch):
    """What the next step adds: a route with another method. It is reached
    through the same checks and no other way."""
    project.ready()
    done = []

    def record(visit, params):
        done.append(params)
        return ui.Page("<p>done</p>")
    monkeypatch.setattr(ui, "ROUTES", [*ui.ROUTES, ui.Route("record", "record", record, method="POST")])
    with running(project) as server:
        site = server.site
        for headers in ({}, {"Origin": "https://evil.example"}, {"Origin": site.origin, "Sec_Fetch_Site": "same-site"}):
            status, _, _ = ask(server, f"/{site.token}/record", method="POST", **headers)
            check("refused before it runs", status == 403 and not done, (status, done))
        status, _, _ = ask(server, "/record", method="POST", Origin=site.origin)
        check("refused without the token", status == 403 and not done)
        status, _, _ = ask(server, f"/{site.token}/record", method="POST", Origin=site.origin,
                           Sec_Fetch_Site="same-origin")
        check("and runs for the server's own page", status == 200 and done == [{}], (status, done))
        status, got, _ = ask(server, f"/{site.token}/record")
        check("a read of it is no request for it: it sends the browser to the start page", status == 303
              and got.get("Location") == f"/{site.token}/" and len(done) == 1, (status, got))
        check("and a form of a page is sent to it by that name", site.url("record") == f"/{site.token}/record")


SECRET = "what-a-file-of-the-project-holds"


@pytest.mark.parametrize("path", [".echolot/out/report.json", "echolot.yml", "local.yml", "../echolot.yml",
                                  "report/../echolot.yml", "report/../../etc/passwd", "/etc/passwd",
                                  "%2e%2e/echolot.yml", "..%2fecholot.yml", "hunt/1/report/../../../echolot.yml",
                                  "hunt/1/report/001.json", "hunt/1/reports/001.json", "report.json",
                                  "app/build.gradle.kts", ".echolot/log/runs.jsonl", "report/", "hunt/x/report/1",
                                  "hunt/1/report/-1", "hunt/1/report/1/", "report/coldStart/extra",
                                  "hunt/1/answer.html", "answer.html", "hunt/1/answer/", "hunt/x/answer", "answer/1"])
def test_no_file_is_served_by_its_path(project, path):
    project.ready().report().hunt(1, "why is it slow")
    (project.root / ".echolot" / "hunts" / "1" / "answer.html").write_text(SECRET, encoding="utf-8")
    (project.root / "local.yml").write_text(f"runner:\n  device: {SECRET}\n", encoding="utf-8")
    (project.root / "echolot.yml").write_text(LAUNCH + f"# {SECRET}\n", encoding="utf-8")
    with running(project) as server:
        status, headers, body = ask(server, f"/{server.site.token}/{path}")
        check("no such page", status == 404, (status, body[:200]))
        check("and it is a page of the server's, not a file", headers["Content-Type"].startswith("text/html")
              and "No such" in body and SECRET not in body and "package:" not in body, body[:300])


# What the start page's script does beyond the page: it asks this server how
# far a run is, and loads this same page again when the run ended.
ASKS_ITS_SERVER = {"script: fetch(", "script: location.replace"}


def test_the_pages_reach_this_server_and_nothing_else_and_the_browser_is_told_so(project):
    project.ready().traces().report().hunt(1, "why is it slow", reports=2)
    with_icon(project)
    with running(project) as server:
        site = server.site
        for name, path in (("start", ""), ("report", "report"), ("an archived report", "hunt/1/report/2"),
                           ("the last investigation", "answer"), ("an investigation", "hunt/1/answer"),
                           ("no page", "nowhere")):
            _, headers, body = ask(server, f"/{site.token}/{path}")
            own = re.escape(f"/{site.token}/")
            # A link and a form of the page lead to this server, by an address
            # that begins with its token; a form is no more than that.
            # The one image is the app's icon, from this server (#1475).
            strangers = [found for found in outside(body)
                         if not re.fullmatch(rf"<(a href|form action)='{own}[^']*'>", found)
                         and found not in ("<form>", "<img>", f"<img src='/{site.token}/app-icon'>")]
            asks = ASKS_ITS_SERVER if name in ("start", "no page") else set()
            check(f"{name}: nothing loads and nothing reaches out", set(strangers) <= asks, strangers)
            check(f"{name}: no address of another place anywhere in it", not SCHEME.search(own_face(body)),
                  SCHEME.findall(own_face(body))[:5])
            policy = headers["Content-Security-Policy"]
            check(f"{name}: the policy is sent, the page's own and no frame",
                  "default-src 'none'" in policy and "frame-ancestors 'none'" in policy and "http" not in policy, policy)
            check(f"{name}: a form, a question and an image go to this server alone",
                  "form-action 'self'" in policy and "connect-src 'self'" in policy and "img-src 'self'" in policy
                  and "*" not in policy, policy)
            check(f"{name}: and is in the page as well",
                  read(body).one("meta", http_equiv="Content-Security-Policy").attrs["content"] in policy)
            check(f"{name}: nothing is kept, sniffed or passed on to another place",
                  headers["Cache-Control"] == "no-store" and headers["X-Content-Type-Options"] == "nosniff"
                  and headers["Referrer-Policy"] == "same-origin" and headers["X-Frame-Options"] == "DENY", headers)
            check(f"{name}: the server does not say what it runs on",
                  "Python" not in headers.get("Server", "") and "BaseHTTP" not in headers.get("Server", ""), headers)
        status, headers, body = ask(server, f"/{site.token}/app-icon")
        check("the icon is sent as it is, as an image", status == 200 and body == ICON_SVG
              and headers["Content-Type"] == "image/svg+xml" and headers["X-Content-Type-Options"] == "nosniff", headers)
        check("under its own policy alone", headers["Content-Security-Policy"] == ui.ICON_POLICY + "; frame-ancestors 'none'",
              headers["Content-Security-Policy"])


def snapshot(root: Path) -> dict[str, tuple[int, int]]:
    return {str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file()}


def test_the_server_writes_nothing(project, monkeypatch):
    project.ready().traces().report().hunt(1, "why is it slow", reports=2).hunt(2, "and now", "open", current=True)
    monkeypatch.delenv("ECHOLOT_NO_RECORD")
    before = snapshot(project.root)
    with running(project) as server:
        for path in ("", "report", "hunt/1/report/1", "hunt/9/report/1", "answer", "hunt/1/answer", "nowhere"):
            ask(server, f"/{server.site.token}/{path}")
            ask(server, f"/{server.site.token}/{path}", method="POST", Origin=server.site.origin)
    check("every file is as it was, and none is new", snapshot(project.root) == before,
          sorted(set(snapshot(project.root)) ^ set(before)))


def test_the_phone_is_asked_for_the_list_of_devices_and_the_build_of_the_app_and_nothing_else(project, adb):
    """The build of the config's package, which decides the app's line
    (#1281), in one read, and the phone's Android version for the top bar;
    nothing more."""
    project.ready().traces().report()
    site = site_of(project)
    for path in ("", "report"):
        get(site, path)
    check("adb was asked", adb.asked)
    release = [args for args in adb.asked if args[3:] == ["shell", "getprop", "ro.build.version.release"]]
    check("for the Android version, once for both pages", release == [["adb", "-s", "EXAMPLE0001", "shell", "getprop",
                                                                         "ro.build.version.release"]], adb.asked)
    builds = [args for args in adb.asked if args[:2] != ["adb", "devices"] and args not in release]
    check("for its list, and the app's build alone", all(args[:2] == ["adb", "devices"] and len(args) <= 3
          for args in adb.asked if args not in builds + release) and builds and all(
          args[:4] == ["adb", "-s", "EXAMPLE0001", "shell"] and f"pm path {APP}" in args[4]
          and "echolot-apk" in args[4] for args in builds), adb.asked)


def test_a_head_request_gets_the_headers_alone(project):
    project.ready()
    with running(project) as server:
        status, headers, body = ask(server, f"/{server.site.token}/", method="HEAD")
        check("answered, with no page", status == 200 and body == "" and int(headers["Content-Length"]) > 1000, headers)
        status, _, _ = ask(server, "/", method="HEAD")
        check("and refused like any other without the token", status == 403)


def test_a_page_that_cannot_be_drawn_says_so_and_the_server_goes_on(project, monkeypatch, capsys):
    project.ready()

    def broken(root):
        raise RuntimeError("the reading fell over <b>")
    with running(project, src=ready.Sources(scan=broken, pick_device=runner.pick_device)) as server:
        status, _, body = ask(server, f"/{server.site.token}/")
        check("the page says what went wrong", status == 500 and "could not be drawn" in body, (status, body[:200]))
        check("as text", "fell over &lt;b&gt;" in body and not read(body).one("p", "lead").all("b"))
        status, _, _ = ask(server, f"/{server.site.token}/nowhere")
        check("and the next request is answered", status == 404)
    err = capsys.readouterr().err
    check("the terminal hears of it once, without the address", "could not draw the page `start`" in err
          and server.site.token not in err, err)


@contextlib.contextmanager
def bound(project: Project):
    """A server that listens and does not serve: the test takes each step of a
    request itself, so nothing depends on which thread gets there first."""
    config = project.root / "echolot.yml"
    server = ui.make_server(project.root, str(config) if config.is_file() else "echolot.yml")
    try:
        yield server
    finally:
        server.server_close()


def one_request(server, answer=None, monkeypatch=None) -> None:
    """A request for the start page, taken through the server's own steps in
    this thread: accepted, then handled as the thread it is given to handles it."""
    if answer is not None:
        monkeypatch.setattr(ui, "answer", answer)
    with socket.create_connection((ui.HOST, server.site.port)) as browser:
        browser.sendall(f"GET /{server.site.token}/ HTTP/1.0\r\nHost: {server.site.host}\r\n\r\n".encode())
        request, client = server.get_request()
        server.process_request_thread(request, client)


def test_a_connection_closed_under_its_thread_is_not_news(project, capsys):
    """Ctrl-C can land while the server hands a connection it has just accepted
    to its thread. The standard library then closes the request in the main
    thread, and the thread finds a closed socket a moment later (#472). The
    same steps here, one after another, with no timing in them."""
    project.ready()
    with bound(project) as server, socket.create_connection((ui.HOST, server.site.port)):  # a spare connection
        request, client = server.get_request()
        server.shutdown_request(request)                    # what the interrupt does to it
        server.process_request_thread(request, client)      # the thread's own work, on what is left
    err = capsys.readouterr().err
    check("the terminal hears nothing of it", err == "", err)


@pytest.mark.parametrize("gone", [
    BrokenPipeError(errno.EPIPE, "Broken pipe"),
    ConnectionResetError(errno.ECONNRESET, "Connection reset by peer"),
    ConnectionAbortedError(errno.ECONNABORTED, "Software caused connection abort"),
    TimeoutError("timed out"),
    OSError(errno.EBADF, "Bad file descriptor"),
    OSError(errno.ENOTSOCK, "Socket operation on non-socket"),
], ids=lambda e: type(e).__name__ + (f" {errno.errorcode[e.errno]}" if e.errno else ""))
def test_a_connection_that_went_away_is_not_news(project, monkeypatch, capsys, gone):
    project.ready()

    def leaves(*args, **kwargs):
        raise gone
    with bound(project) as server:
        one_request(server, leaves, monkeypatch)
    err = capsys.readouterr().err
    check("the terminal hears nothing of it", err == "", err)


@pytest.mark.parametrize("failure", [
    RuntimeError("the answer fell over"),
    PermissionError(errno.EACCES, "Permission denied"),
], ids=lambda e: type(e).__name__)
def test_a_request_that_fails_otherwise_is_one_line_in_the_terminal(project, monkeypatch, capsys, failure):
    """Not every `OSError` is a connection: a file that cannot be read is still said."""
    project.ready()

    def falls(*args, **kwargs):
        raise failure
    with bound(project) as server:
        one_request(server, falls, monkeypatch)
        token = server.site.token
    err = capsys.readouterr().err
    check("one line, saying what it was", err.count("\n") == 1 and err.startswith(
        f"echolot ui: a request could not be answered: {type(failure).__name__}: "), err)
    check("no traceback, no token, nobody's address", "Traceback" not in err and token not in err
          and ui.HOST not in err, err)


def test_requests_are_not_logged_with_their_token(project, capfd):
    project.ready()
    with running(project) as server:
        ask(server, f"/{server.site.token}/")
        ask(server, "/nope/")
    out, err = capfd.readouterr()
    check("nothing is printed per request", server.site.token not in out + err and "GET" not in out + err, out + err)


# --- the routes -------------------------------------------------------------------------------

def test_a_page_is_one_entry_and_its_link_appears_with_it(project, monkeypatch):
    """A page of the server is one entry in its table of routes: with the
    entry come its step in the top bar and the links to it, and without it
    there is neither. No link leads nowhere."""
    project.ready().report().hunt(1, "why is it slow", "open", current=True, verdict={"causes": []})
    site = site_of(project)
    page = read(get(site).body)
    check("the answer is a step", [a.text for a in ways(page)] == ["Overview", "Report", "Agent's answer"])
    links = [a.text for a in page.one("section", id="investigation").all("a")]
    # Opened from a terminal, the head's press opens its page, and the card's
    # foot does not say it again (#1698).
    check("and the Investigation card links to its round (#1462), the head to its page", links == ["Round 1"]
          and page.one("a", id="dash-go").text.strip() == "Open the investigation", links)
    monkeypatch.setattr(ui, "ROUTES", [r for r in ui.ROUTES if not r.name.startswith("answer")])
    page = read(get(site).body)
    check("without its routes: no step", [a.text for a in ways(page)] == ["Overview", "Report"])
    check("no link", [a.text for a in page.one("section", id="investigation").all("a")] == ["Round 1"]
          and not [a for a in page.all("a") if "answer" in a.attrs.get("href", "")])
    check("and no page", get(site, "answer").status == 404 and get(site, "hunt/1/answer").status == 404)
    # This is all the server needs for a page to come.
    monkeypatch.setattr(ui, "ROUTES", [*ui.ROUTES, ui.Route(
        "next", "next", lambda visit, params: ui.Page("<p>the next page</p>"), step="nav.next")])
    # and its name in the catalog (#1368)
    monkeypatch.setitem(i18n.catalog("en"), "nav.next", "The next page")
    page = read(get(site).body)
    check("a page to come is one entry: its step", [a.text for a in ways(page)]
          == ["Overview", "Report", "The next page"])
    check("and the page", get(site, "next").body == "<p>the next page</p>")


def test_every_link_of_every_page_leads_to_a_page(project):
    project.app().config(SEVERAL).agents().doctor().traces()
    project.report(".echolot/out/coldStart").report(".echolot/out/feedScroll")
    project.hunt(1, "why is it slow", reports=2).hunt(2, "and now", "open", reports=1, current=True)
    site = site_of(project)
    seen, queue = set(), [f"/{site.token}/"]
    while queue:
        href = queue.pop()
        if href in seen:
            continue
        seen.add(href)
        reply = ui.answer(site, "GET", href, {"Host": site.host})
        if reply.status == 303:
            # Refresh forgets what `scan` read and sends the browser on to
            # the start page (#931): a link that ends at a page all the same.
            queue.append(dict(reply.headers)["Location"])
            continue
        check(f"{href.replace(site.token, 'T')} opens", reply.status == 200, reply.status)
        # A page of the rail with nothing to show has no address; a place on a page is that page.
        queue += [a.attrs["href"].split("#")[0] for a in read(reply.body).all("a")
                  if not a.attrs.get("href", "#").startswith("#")]
    opened = {href.replace(f"/{site.token}/", "") for href in seen}
    # An investigation is open: the start page is its, with no Scenarios, and its Readiness, with Refresh, in All
    # settings (#1504).
    # The head's press opens the investigation, and no page leads to the
    # scenario's report to dig into (#1698). The start page's rail leads to
    # the report of the investigation's scenario, by its name.
    check("the start, the report, and every investigation's page and reports",
          opened == {"", "anew", "report", "report/coldStart", "answer", "hunt/1/answer",
                     "hunt/2/answer", "hunt/1/report/1", "hunt/1/report/2", "hunt/2/report/1"}, sorted(opened))


def test_the_rail_leads_to_the_pages_with_something_to_show(project):
    project.ready()
    first = start(project)
    check("one page that leads somewhere, and the pages ahead off, with no address",
          [a.text for a in ways(first)] == ["Overview"] and len(off(first)) == 3
          and not [a for a in off(first) if "href" in a.attrs])
    project.report()
    site = site_of(project)
    steps = ways(read(get(site).body))
    check("Overview, Report", [a.text for a in steps] == ["Overview", "Report"], [a.text for a in steps])
    check("this page is marked", [a.attrs.get("aria-current") for a in steps] == ["page", None])
    report = read(get(site, "report").body)
    steps = ways(report)
    check("on the report, the report", [a.attrs.get("aria-current") for a in steps] == [None, "page"])
    check("and the way back is the start page", steps[0].attrs["href"] == f"/{site.token}/")


# --- the rail: each page of it, with something to show and without (#1455) --------------------

def item(page, label: str):
    """The icon of the rail named `label`."""
    found = [a for a in page.one("nav", "rail").all("a", "rl") if a.text == label]
    check(f"the rail has {label}", len(found) == 1, [a.text for a in page.one("nav", "rail").all("a", "rl")])
    return found[0]


def leads(a, href: str) -> bool:
    """On: it has its page's address, and nothing says it is off."""
    return a.attrs.get("href") == href and "aria-disabled" not in a.attrs


def is_off(a) -> bool:
    """Off the way the rail says it, by `aria-disabled` and no address,
    still a stop of Tab, and never by a look of its own (`base.css`)."""
    return a.attrs.get("aria-disabled") == "true" and "href" not in a.attrs and a.attrs.get("tabindex") == "0"


def compared_here(project: Project) -> Project:
    """The last report set against the one before it, as `compare --html`
    leaves it beside the report."""
    from tests.test_compare_page import every_movement
    before, after = every_movement()
    project.report(data=after)
    folder = project.root / ".echolot/out"
    (folder / "before.json").write_text(json.dumps(before), encoding="utf-8")
    said_by(["compare", str(folder / "before.json"), str(folder / "report.json"), "-o", str(folder), "--html"])
    return project


def test_the_rail_overview_is_always_there(project):
    site = site_of(project)
    bare = read(get(site).body)
    check("before anything is set up, the start page is the overview, and the page on show",
          leads(item(bare, "Overview"), f"/{site.token}/") and item(bare, "Overview").attrs.get("aria-current") == "page")
    site = site_of(project.ready().report())
    report = read(get(site, "report").body)
    check("from another page it leads back, and is not the page on show",
          leads(item(report, "Overview"), f"/{site.token}/") and "aria-current" not in item(report, "Overview").attrs)


def test_the_rail_report_is_on_with_a_report(project):
    site = site_of(project.ready())
    check("off with no report", is_off(item(read(get(site).body), "Report")))
    project.report()
    check("on once there is one", leads(item(read(get(site).body), "Report"), f"/{site.token}/report"))
    check("and the page on show on the report",
          item(read(get(site, "report").body), "Report").attrs.get("aria-current") == "page")


def test_the_rail_agents_answer_is_on_with_an_investigation(project):
    site = site_of(project.ready().report())
    check("off with no investigation", is_off(item(read(get(site).body), "Agent's answer")))
    project.hunt(1, "why is it slow", verdict={"causes": []})
    check("on once there is one", leads(item(read(get(site).body), "Agent's answer"), f"/{site.token}/answer"))
    check("and the page on show on the answer",
          item(read(get(site, "answer").body), "Agent's answer").attrs.get("aria-current") == "page")


def test_the_rail_comparison_is_on_with_an_after_run(project):
    site = site_of(project.ready().report())
    check("off with a report and nothing set against it", is_off(item(read(get(site).body), "Comparison")))
    compared_here(project)
    check("on once the last report is compared", leads(item(read(get(site).body), "Comparison"), f"/{site.token}/after"))
    check("and the page on show on the comparison",
          item(read(get(site, "after").body), "Comparison").attrs.get("aria-current") == "page")


def test_an_off_page_of_the_rail_is_said_and_never_faded():
    """Off is `--ink2` and no surface: no rule of the rail lowers its opacity."""
    rail = [body for selector, body in re.findall(r"([^{}]*\.r(?:l|ail)\b[^{}]*)\{([^{}]*)\}", kit.asset("base.css"))]
    check("the rail has its rules", rail)
    check("and none of them fades anything", not [b for b in rail if "opacity" in b], rail)
    bar = read(kit.rail([("report", "Report", None, False)]))
    check("off is said, and leads nowhere", is_off(bar.one("a", "rl")) and bar.one("a", "rl").one("span", "lb").text == "Report")


@pytest.mark.parametrize("code, short", [("en", ["Overview", "Report", "Answer", "Compare"]),
                                         ("ru", ["Обзор", "Отчёт", "Ответ", "Сравнение"])])
def test_the_bar_at_the_bottom_writes_the_short_names_on_one_line(code, short):
    """The narrow bar has a quarter of a phone's width for each name: it writes
    the short one, on one line, and the full one stays the icon's name."""
    with i18n.use(code):
        steps = [(key, i18n.t(f"nav.{key}"), "/t/", False) for key in ("start", "report", "answer", "after")]
        labels = read(kit.rail(steps)).all("span", "lb")
    check("the short names", [s.attrs["data-short"] for s in labels] == short, [s.attrs["data-short"] for s in labels])
    check("the full ones are the names", [s.text for s in labels] == [label for _, label, _, _ in steps])
    narrow = kit.asset("base.css").split("@media (max-width: 699px) {")[1]
    check("one line, no ellipsis, and the short name is drawn but not read twice",
          "white-space: nowrap" in narrow and "ellipsis" not in narrow and 'content: attr(data-short) / "";' in narrow)
    check("a page with no short name keeps its own", read(kit.rail([("next", "The next page", "/n", False)]))
          .one("span", "lb").attrs["data-short"] == "The next page")


def test_the_bar_at_the_bottom_leaves_room_for_itself_and_the_safe_area():
    narrow = kit.asset("base.css").split("@media (max-width: 699px) {")[1]
    check("the frame keeps the bar's height, a gap and the safe area under its last card",
          "padding-bottom: calc(var(--bar) + var(--s4) + env(safe-area-inset-bottom, 0px)); }" in narrow)
    check("and the bar is that high: its icon, its padding and the rule above it, on no group of its own",
          "--bar: calc(52px + 2 * var(--s2) + 1px);" in narrow and "height: 52px;" in narrow
          and ".rail .grp { flex-direction: row; flex: 0 1 440px; padding: 0; border: 0; background: none; }" in narrow)


def test_while_a_check_records_the_top_bar_still_says_the_android_version(project, adb):
    """The phone is asked nothing it need not be while it records, and the
    top bar said only its model then: the version it gave before stays (the
    design's pass of #1564)."""
    from tests.test_ui_check import a_run

    site = site_of(project.ready())
    get(site)
    a_run(project, "collect", done=1)
    chip = read(get(site).body).one("header", "top").one("span", "phone")
    asked = [args for args in adb.asked if args[3:] == ["shell", "getprop", "ro.build.version.release"]]
    check("while it records, the model and the version it gave before", chip.one("b").text == "Pixel_8"
          and chip.one("small").text == "Android 14", chip.text)
    check("asked of the phone once, before the recording", len(asked) == 1, adb.asked)
    fresh = read(get(site_of(project)).body).one("header", "top").one("span", "phone")
    check("a server that never asked does not ask while it records", not fresh.all("small")
          and len([a for a in adb.asked if a[3:] == ["shell", "getprop", "ro.build.version.release"]]) == 1, fresh.text)


def test_the_top_bar_names_the_app_the_scenario_and_the_phone(project, adb):
    site = site_of(project.ready().report())
    page = read(get(site).body)
    top = page.one("header", "top")
    check("the app first, then the scenario", top.one("span", "cr-t").text == f"{APP} coldStart"
          and top.one("span", "crumb").one("b").text == APP, top.one("span", "crumb").text)
    chip = top.one("span", "phone")
    check("the phone by its model and its Android version, ready", chip.one("b").text == "Pixel_8"
          and chip.one("small").text == "Android 14" and "ok" in chip.attrs["class"] and "EXAMPLE0001" not in top.text,
          chip.text)
    settings = top.one("a", "ib")
    check("All settings opens its drawer on the start page", settings.attrs["href"] == f"/{site.token}/#settings"
          and settings.attrs["aria-label"] == "All settings" and "drawer" in page.one("div", id="settings").attrs["class"])
    check("beside the theme", top.one("button", "theme"))
    report = read(get(site, "report").body).one("header", "top")
    check("from the report as well", report.one("a", "ib").attrs["href"] == f"/{site.token}/#settings"
          and report.one("span", "crumb").one("b").text == APP)
    check("and the phone with it", report.one("span", "phone").one("b").text == "Pixel_8"
          and report.one("span", "phone").one("small").text == "Android 14", report.text)
    adb.listing = ""
    for path in ("", "report"):
        chip = read(get(site_of(project), path).body).one("header", "top").one("span", "phone")
        check(f"/{path}: no phone, said in red, and how to connect one", "off" in chip.attrs["class"]
              and chip.one("b").text == "No phone" and chip.one("small").text == "Connect it by USB", chip.text)
    adb.listing = LOCKED
    chip = read(get(site_of(project), "report").body).one("header", "top").one("span", "phone")
    check("a phone adb lists and cannot use is not ready", chip.one("b").text == "Phone not ready"
          and not chip.all("small"), chip.text)


# A made-up icon for the made-up app: a square and a letter's stroke.
ICON_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 72 72"><rect width="72" height="72" rx="6" '
            'fill="#3d5afe"/><path d="M24 50 36 20l12 30" stroke="#ffffff" stroke-width="6" fill="none"/></svg>')


def with_icon(project: Project, suffix: str = ".svg", data: bytes = ICON_SVG.encode()) -> Path:
    """The icon setup writes beside the reports (`echolot/app_icon.py`)."""
    path = project.root / ".echolot" / "out" / f"app-icon{suffix}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def marks(page) -> dict:
    """The app's mark in each place it stands: the top bar's crumb, the app's
    row of Readiness and who the app is in the setup's question, where the
    page has it. Each is the `<img>`'s address, or the letter in its place."""
    places = {"crumb": page.one("header", "top").all("span", "crumb"),
              "readiness": [li for li in page.all("li", "rd") if li.attrs.get("data-row") == "app"],
              "what we check": page.all("div", id="setup-app")}
    out = {}
    for name, found in places.items():
        if not found:
            continue
        img = found[0].all("img", "appi")
        letter = found[0].all("span", "appi")
        out[name] = ("img", img[0].attrs["src"], img[0].attrs["alt"]) if img else \
            ("letter", letter[0].text, letter[0].attrs.get("aria-hidden")) if letter else None
    return out


def test_the_apps_icon_stands_beside_its_id_from_this_server(project):
    """The icon setup wrote (#1475) is an `<img>` of this server's, in the top
    bar and in the app's row of Readiness, and the server sends the file as
    it is, an image that runs and fetches nothing."""
    site = site_of(project.ready())
    path = with_icon(project)
    said = marks(read(get(site).body))
    icon = ("img", f"/{site.token}/app-icon", "")
    check("in the crumb and the app's row, with no words of its own", said == {"crumb": icon, "readiness": icon}, said)
    reply = get(site, "app-icon")
    check("the file as it is, an SVG", reply.status == 200 and reply.file == path and reply.kind == "image/svg+xml",
          (reply.status, reply.kind))
    policy = dict(reply.headers)["Content-Security-Policy"]
    check("under a policy of its own: it draws, and runs and fetches nothing",
          policy == ui.ICON_POLICY + "; frame-ancestors 'none'" and "script-src" not in policy, policy)
    path.unlink()
    png = with_icon(project, ".png", b"\x89PNG\r\n\x1a\n")
    reply = get(site, "app-icon")
    check("a PNG as a PNG", reply.file == png and reply.kind == "image/png", reply.kind)


def test_with_no_icon_the_apps_letter_stands_in_its_place(project):
    """No icon was written: the first letter of the id's last part, on a
    surface and hidden from a screen reader, and no address to ask for."""
    site = site_of(project.ready())
    said = marks(read(get(site).body))
    letter = ("letter", "A", "true")
    check("in the crumb and the app's row", said == {"crumb": letter, "readiness": letter}, said)
    check("no image anywhere on the page", not read(get(site).body).all("img"))
    check("and the icon's address has no page", get(site, "app-icon").status == 404)


def test_what_we_check_names_the_app_with_its_icon_or_its_letter(project):
    """The setup's question says who the app is with its mark: the icon an
    earlier setup wrote, else the letter."""
    site = site_of(project.app())
    said = marks(read(get(site).body))
    check("the letter, before a setup wrote any icon",
          said.get("what we check") == ("letter", "A", "true") and said["crumb"] == said["what we check"], said)
    with_icon(project)
    said = marks(read(get(site).body))
    check("the icon, once one is there", said.get("what we check") == ("img", f"/{site.token}/app-icon", "")
          and said["crumb"] == said["what we check"], said)


@pytest.fixture(scope="module")
def chrome():
    found = browser.find()
    if found is None:
        pytest.skip("no Chrome here to run the page")
    one = browser.Chrome(found)
    try:
        yield one
    finally:
        one.close()


# Every box a reader sees whose right edge passes the screen's, `vw` wide: what they would have to scroll sideways
# to read. The screen's width is the one asked for: on a phone's, Chrome widens `innerWidth` to a page that is wider.
PAST_SCREEN = """(vw => {
  return [...document.querySelectorAll('body *')].filter(el => !el.closest('.vh, details:not([open]), [hidden], pre'))
    .map(el => { const r = el.getBoundingClientRect();
      return r.width && r.right > vw + 0.5 ? `${el.tagName.toLowerCase()}.${[...el.classList].join('.')} ${Math.round(r.right)}` : null; })
    .filter(Boolean); })"""


@pytest.mark.parametrize("icon", [True, False], ids=["icon", "letter"])
@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_at_a_phones_width_the_setup_question_keeps_to_the_screen(chrome, project, icon, dark):
    """The setup's question at 390 px, with the app's mark before "Is this
    your app?" and the long names in code beside it: the page is as wide as
    the screen and no wider, nothing a reader sees runs past it, and the top
    bar keeps its theme and All settings."""
    project.app()
    if icon:
        with_icon(project)
    with running(project) as server:
        tab = chrome.page(390, 844, reduce=True, dark=dark)
        try:
            tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/")
            check("the question is on the page", tab.eval("!!document.querySelector('#setup-app.found .appi')"))
            sizes = tab.eval("[document.documentElement.scrollWidth, innerWidth]")
            check("no wider than the screen", sizes[0] <= 390 and sizes[1] == 390, sizes)
            past = tab.eval(f"{PAST_SCREEN}(390)")
            check("nothing a reader sees runs past it", past == [], past)
            ends = tab.eval("['#theme', '.top .ib', '#setup-go'].map(q => document.querySelector(q)"
                            ".getBoundingClientRect().right)")
            check("the theme, All settings and Set it up stand inside it", all(0 < r <= 390 for r in ends), ends)
        finally:
            tab.close()


@pytest.mark.parametrize("state", sorted(dash.STATES))
def test_the_start_page_draws_the_cards_of_its_layout_and_nothing_else(project, adb, monkeypatch, state):
    """#1504: a part that no card of `dash.layout` names followed the grid,
    as wide as both columns, so `setup` showed a check that failed long ago,
    the reports, the investigations and All settings under its two cards.
    Now the grid holds the layout's cards, in its order, and nothing else;
    a card drawn twice holds two of its parts (the run's card, the Check card
    under it)."""
    from tests import test_ui_start_here as start_here
    seen = {}
    grid = start_page._grid

    def kept(cards, parts, kpis):
        seen.update(cards=cards, drawn=start_page.drawn_parts(cards, parts))
        return grid(cards, parts, kpis)
    monkeypatch.setattr(start_page, "_grid", kept)
    body = get(start_here._site(project, adb, state)).body
    page = read(body)
    check("the page is in the state", page.one("div", "dash").attrs["data-state"] == state)
    cards = seen["cards"]
    ids = [*cards.left, *cards.right, *cards.wide]
    drawn = [n.attrs.get("data-card") for n in page.one("div", "dash-grid").walk()
             if "dash-card" in (n.attrs.get("class") or "").split()]
    check("every card on the page is one of the layout's", drawn and set(drawn) <= set(ids), (drawn, ids))
    left, right, wide = seen["drawn"]
    check("in the layout's order, each with what it has to draw", drawn == [card for card, _ in (*left, *right, *wide)],
          (drawn, seen["drawn"]))
    check("and no part follows them", "data-part=" not in body)
    check("All settings is not on the page but a drawer the gear opens",
          'class="drawer" id="settings"' in body and 'id="settings"' not in body.split("<main>")[1].split("</main>")[0])
    check("and the gear is in the top bar of every state", page.one("a", id="settings-at").attrs["href"].endswith("#settings"))
    ready = page.all("h2", id="ready-h")
    check("the Readiness card is on the page, or the first thing All settings holds", len(ready) == 1
          and (cards.left + cards.right + cards.wide).count("ready") + body.split('id="settings"')[1].count('id="ready-h"')
          == 1, len(ready))


@pytest.mark.parametrize("state", [dash.REPORT_OK, dash.REGRESS, dash.ANSWER])
def test_every_state_with_a_report_can_check_again(project, adb, state):
    """#1504's review: `regress` dropped its Check card for the prototype's,
    and with it the press that checks a fixed app again. Every state with a
    report has one: the head's primary, or, over the limit, where the head's
    one press is Dig deeper, the Check card's (#1506's design review). The
    agent's answer is the exception while its investigation is still open:
    there the answer is the page's news, and a Check again that cannot be
    pressed is left out, not drawn off."""
    from tests import test_ui_start_here as start_here
    page = read(get(start_here._site(project, adb, state)).body)
    head = page.one("div", "dash-head")
    presses = [b for b in page.one("div", "dash").all("button") if b.text == "Check again"]
    if state == dash.ANSWER:
        check("no press that cannot be made, at the head", presses == [] and not [
            b for b in head.all("button") if "disabled" in b.attrs], head.text)
        return
    check("one press that checks again", len(presses) == 1, [b.text for b in page.all("button")])
    check("in the head, or in the Check card where the head's press digs", (presses[0] in head.walk()) == (
        state != dash.REGRESS), state)
    button = presses[0]
    form = (next((f for f in page.all("form") if button in f.walk()), None)
            or page.one("form", id=button.attrs.get("form")))
    check("it posts a check", form.attrs["action"].endswith("/check") and form.attrs["method"] == "post", form.attrs)
    check("on", "disabled" not in button.attrs, button.attrs)


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
@pytest.mark.parametrize("state", ["ready", "setup"])
def test_ready_and_setup_fit_one_screen(chrome, project, state, dark):
    """#1504: `setup` was 2457 px tall at 1440. Each state of the start page
    fits one 1440 × 900 screen: the cards of its layout, and every
    explanation longer than a line behind More."""
    project.ready() if state == "ready" else project.app()
    with running(project) as server:
        tab = chrome.page(1440, 900, reduce=True, dark=dark)
        try:
            tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/")
            check("the page is in the state", tab.eval("document.querySelector('.dash').dataset.state") == state)
            tall = tab.eval("document.documentElement.scrollHeight")
            check("no taller than the screen", tall <= 900, tall)
            # The frame ends at the stage's margin, not halfway down the screen.
            end = tab.eval("document.querySelector('.page').getBoundingClientRect().bottom")
            check("and the frame fills it, less the stage's margin", 900 - 32 - 1 <= end <= 900, end)
        finally:
            tab.close()


def test_the_gear_opens_all_settings_over_the_page(chrome, project):
    """All settings is a drawer of the start page: the gear opens it over
    the page, Escape closes it, and the focus goes back to the gear."""
    project.ready()
    with running(project) as server:
        tab = chrome.page(1440, 900, reduce=True)
        try:
            tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/")
            check("closed at first", not tab.eval("document.getElementById('settings').classList.contains('on')"))
            tab.eval("document.getElementById('settings-at').click()")
            opened = tab.eval("new Promise(r => setTimeout(() => r([document.getElementById('settings').classList"
                              ".contains('on'), document.activeElement.classList.contains('dr-x')]), 50))")
            check("the gear opens it, Close has the focus", opened == [True, True], opened)
            tab.eval("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}))")
            back = tab.eval("[document.getElementById('settings').classList.contains('on'), document.activeElement.id]")
            check("Escape closes it, and the gear has the focus again", back == [False, "settings-at"], back)
        finally:
            tab.close()


# --- the start page: ready -------------------------------------------------------------------

def test_everything_ready(project):
    page = start(project.ready())
    said = lines(page)
    check("this computer", said["This computer"] == ("green", "ready: This computer is ready."), said)
    check("the phone, by the model adb gives", said["The phone"] == ("green", "ready: The phone is connected: Pixel_8."), said)
    check("the app, and which build", said["The app"] == ("green", f"ready: {APP} can be measured on the benchmark build."), said)
    check("the headline says the app can be checked, the line under it what a press records, and not which app",
          page.one("h1").text == "Ready to check the app" and page.one("p", "dash-sub").text == "5 launches to record",
          (page.one("h1").text, page.one("p", "dash-sub").text))
    again = page.all("a", "rd-again")
    check("Refresh reads the page anew, the repository with it (#931), and is not the screen's one step now: "
          "an icon button, named for a screen reader (#1490)",
          len(again) == 1 and again[0].attrs["href"].endswith("/the-token-of-a-test/anew")
          and again[0].attrs["class"] == "ib rd-again" and again[0].attrs["aria-label"] == "Refresh"
          and again[0].text == "", [a.attrs for a in again])


def test_a_level_is_never_colour_alone(project, adb):
    adb.listing = ""
    page = start(project.app().config().agents())
    words = [item.all("span", "vh")[0].text for item in page.one("ul", "ready").all("li")]
    check("each sentence says its state to a reader who cannot see the icon",
          words == ["not checked:", "in the way:", "ready:"], words)
    check("and every icon is hidden from that reader", all(s.attrs.get("aria-hidden") == "true" for s in page.all("svg")))


def test_no_phone(project, adb):
    adb.listing = ""
    page = start(project.ready())
    tone, text = lines(page)["The phone"]
    check("red, in the words collect stops with", tone == "red" and text == (
        "in the way: The phone is not ready: adb sees no devices at all. Plug in a phone or start an emulator."), text)
    again = page.one("a", "rd-again")
    check("Refresh is an icon button: the primary one is the head's", "primary" not in again.attrs["class"])
    check("the head says what is missing", page.one("h1").text == "A phone is needed", page.one("h1").text)
    check("and the button waits for the phone, pointing at its row, which says the reason and what to do",
          "disabled" in page.one("button", id="check-go").attrs and page.one("p", id="check-hint").text
          == "Not yet: the Phone row under Readiness says what is in the way.", page.one("p", id="check-hint").text)
    check("what scan says of the devices is under All settings",
          "none attached" in setting(page, "The phone").text, setting(page, "The phone").text)


def test_several_phones(project, adb):
    adb.listing = ONE + EMULATOR
    tone, text = lines(start(project.ready()))["The phone"]
    check("red, with both named and how to pick", tone == "red" and "several devices connected: EXAMPLE0001, emulator-5554" in text
          and "runner.device in local.yml" in text, text)
    check("and not by a flag the page does not have (#1282)", "--device" not in text, text)


def test_several_phones_before_the_setup_and_local_yml_names_one(project, adb):
    """With two devices and no echolot.yml yet, the line asked for
    `runner.device` in `local.yml` and did not read it until **Set it up**
    had written echolot.yml; it also named `--device`, which `echolot ui`
    has not (#1282). The page reads local.yml alone before the setup."""
    adb.listing = ONE + EMULATOR
    project.app().agents().doctor()
    site = site_of(project)
    tone, text = lines(read(get(site).body))["The phone"]
    check("red, with both named", tone == "red" and "several devices connected: EXAMPLE0001, emulator-5554" in text, text)
    check("and only what works from the page: the list under the line, or runner.device in local.yml",
          "Pick the one to record on under Phone on the start page" in text and "runner.device in local.yml" in text
          and "--device" not in text, text)
    (project.root / "local.yml").write_text("runner:\n  device: EXAMPLE0001\n", encoding="utf-8")
    check("Refresh", get(site, "anew").status == 303)
    tone, text = lines(read(get(site).body))["The phone"]
    check("green, the one local.yml names", tone == "green"
          and text.startswith("ready: The phone is connected: Pixel_8."), text)
    found = read(get(site).body).one("p", id="device-found").text
    check("and marked in the list under the rows", "the marked one is recorded on" in found, found)
    check("and still no echolot.yml", not (project.root / "echolot.yml").exists())


def test_a_local_yml_that_does_not_load_before_the_setup_is_no_device_named(project, adb):
    adb.listing = ONE + EMULATOR
    project.app().agents().doctor()
    (project.root / "local.yml").write_text("runner:\n  device: [EXAMPLE0001\n", encoding="utf-8")
    tone, text = lines(start(project))["The phone"]
    check("the page is drawn, and says how to pick", tone == "red" and "runner.device in local.yml" in text, text)


def test_collect_with_several_phones_still_names_its_flag(adb):
    """`collect` has `--device`: its sentence keeps it (#1282)."""
    adb.listing = ONE + EMULATOR
    with pytest.raises(runner.RunnerError) as e:
        runner.pick_device(None)
    check("--device and runner.device", str(e.value) == (
        "several devices connected: EXAMPLE0001, emulator-5554. "
        "Pick one with --device <serial>, or runner.device in local.yml."), str(e.value))


def test_several_phones_and_the_config_names_one(project, adb):
    adb.listing = ONE + EMULATOR
    project.ready()
    (project.root / "local.yml").write_text("runner:\n  device: emulator-5554\n", encoding="utf-8")
    page = start(project)
    tone, text = lines(page)["The phone"]
    check("the one collect would record on", tone == "green"
          and text.startswith("ready: The phone is connected: sdk_gphone64, an emulator."), text)
    warning = page.one("span", id="emulator-warning").text
    check("with the warning an emulator carries (#1390)",
          "Timings on an emulator do not describe a phone: the CPU, GPU and scheduler are the host's." in warning, warning)


def test_a_phone_that_has_not_allowed_debugging(project, adb):
    adb.listing = LOCKED
    tone, text = lines(start(project.ready()))["The phone"]
    check("red, and what to do on its screen", tone == "red" and "debugging not authorised" in text
          and "Allow USB debugging?" in text, text)


def test_no_adb_on_this_computer(project, adb):
    adb.listing = None
    page = start(project.ready())
    tone, text = lines(page)["The phone"]
    check("red, and where adb comes from", tone == "red" and "adb not found" in text and "platform-tools" in text, text)
    check("scan's own note is in the settings", "adb is not on PATH, so no device was asked"
          in setting(page, "What scan noted").text, setting(page, "What scan noted").text)


def test_an_app_that_cannot_be_measured(project):
    page = start(project.app(profileable=False).config().agents().doctor())
    tone, text = lines(page)["The app"]
    check("red: a recording would show nothing of it", tone == "red" and "cannot be measured yet" in text, text)
    check("with what to add and where", '<profileable android:shell="true" />' in text
          and "app/src/main/AndroidManifest.xml" in text, text)
    check("and scan's verdict behind it", "profileable: no" in setting(page, APP).text, setting(page, APP).text)


@pytest.mark.parametrize("lang", ["en", "ru"])
def test_an_app_that_cannot_be_measured_heads_the_page_with_it(project, lang):
    """#1668: under a red App row the head said Ready to check the app, and
    the Check card said to install the build first, a build that still could
    not be measured. The head says the app is not ready, and the Check card
    names the App row's step, before the install, in the page's language."""
    site = site_of(project.app(profileable=False).config().agents().doctor())
    page = read(get(site, Cookie=f"{i18n.COOKIE}={lang}").body)
    with i18n.use(lang):
        head, step, install = (i18n.t("dash.head.no_app"), i18n.t("setup.first.line.profileable"),
                               i18n.t("setup.first.line.install"))
    check("the page is in its state", page.one("div", "dash").attrs["data-state"] == dash.NO_APP)
    check("its head says the app is not ready", page.one("h1").text == head, page.one("h1").text)
    first = page.one("aside", id="setup-first").text
    check("the Check card names the App row's step", first.startswith(step) and install not in first, first)


@pytest.mark.parametrize("lang", ["en", "ru"])
def test_the_check_card_says_the_app_rows_step_once(project, lang):
    """#1706: under a red App row the Check card's note named the row's step,
    and the line beside the launches pointed at the row again. The note
    stays, and the line says nothing of it, in the page's language."""
    site = site_of(project.app(profileable=False).config().agents().doctor())
    page = read(get(site, Cookie=f"{i18n.COOKIE}={lang}").body)
    with i18n.use(lang):
        step = i18n.t("setup.first.line.profileable")
        pointer = i18n.t("start.form.why_row", row=i18n.t("dash.ready.app"))
    card = page.one("section", id="check").text
    check("the note names the step, once", card.count(step) == 1, card)
    check("and the line beside the launches does not point at the row again",
          pointer not in card and page.one("p", id="check-hint").text == "", card)


def test_an_app_with_debug_builds_only(project):
    tone, text = lines(start(project.app(gradle=DEBUG_ONLY).config().agents().doctor()))["The app"]
    check("red: a debug build is not what a user gets", tone == "red" and "only debuggable builds" in text, text)


SUFFIXED = GRADLE.replace("debug { isDebuggable = true }", 'debug { isDebuggable = true; applicationIdSuffix = ".debug" }')


def test_a_config_that_measures_the_debug_build(project):
    page = start(project.app(gradle=SUFFIXED).config(LAUNCH.replace(f"package: {APP}", f"package: {APP}.debug"))
                 .agents().doctor())
    tone, text = lines(page)["The app"]
    check("red: the package is the debug build's, and the page never says it is the benchmark one (#812)",
          tone == "red" and "is the debug build" in text and "benchmark build." not in text, text)
    check("with the package of the build to measure instead",
          f"project.package in echolot.yml to {APP}, the benchmark build's" in text, text)
    check("All settings names the same build", setting(page, "Build to measure").text.startswith("debug."),
          setting(page, "Build to measure").text)


def test_a_config_whose_package_no_build_makes(project):
    tone, text = lines(start(project.app(gradle=SUFFIXED).config(LAUNCH.replace(f"package: {APP}", "package: com.example.old"))
                             .agents().doctor()))["The app"]
    check("red: what answers to that name is not this code (#812)",
          tone == "red" and "is not a package this project's build script makes" in text
          and f"{APP}.debug" in text and "can be measured" not in text, text)


def test_a_package_whose_suffix_is_not_read(project):
    unread = GRADLE.replace('create("benchmark") { initWith(getByName("release")) }',
                            'create("benchmark") { initWith(getByName("release")); applicationIdSuffix = Suffixes.BENCH }')
    tone, text = lines(start(project.app(gradle=unread).agents()))["The app"]
    check("green, and the name may be another build's on the phone (#812)", tone == "green"
          and "can be measured on the benchmark build." in text
          and f"adb shell pm list packages {APP} lists" in text, text)


def test_a_report_card_says_a_run_and_what_the_cli_says_of_its_window(project):
    """"browseScroll: The launch takes 23.6 s" for a journey with no end
    anchor, and no word of the windows that diverged (#927). With no limit
    the head says the time, and the board does not say it again (#1686)."""
    from echolot import plain
    rep = make([entry("main_thread_waits", [row("worker", 700.0)])], duration=23600.0, startup=False, runs=5)
    rep["window"] |= {"duration_ms_min": 9000.0, "duration_ms_max": 30000.0,
                      "start_anchor": {"glob": "browse_start", "matches": 5}, "end_anchor": None}
    page = start(project.ready().report(data=plain.annotate(rep)))
    card = board_card(page)
    check("the time in the head, not again on the board, and never a launch",
          page.one("h1").text.endswith("— 23.6 s") and "23.6 s" not in card.text
          and "launch takes" not in page.text, (page.one("h1").text, card.text))
    notes = page.one("div", id="more-notes-board").text
    check("with what report.md says of its window, behind More, above the lanes (#1504, #1516), the repeats "
          "apart and the missing end mark in the page's words, without the window (#1546, #1560)",
          "The repeats' times differ 3.3-fold" in notes and "Repeat windows" not in notes
          and "No end mark in the scenario" in notes and "No end anchor" not in notes
          and card.one("div", "bd-warn").one("a", "dr-o").attrs["href"] == "#more-notes-board", notes)


def test_a_config_whose_code_is_elsewhere(project):
    tone, text = lines(start(project.config().agents().doctor()))["The app"]
    check("not known is grey, never red: the reports still open", tone == "grey" and "not in this folder" in text, text)
    page = start(project.report())
    check("and the report is offered, at the board's foot (#1516)", [a.text for a in page.all("a", "btn")
          if "primary" not in a.attrs["class"]] == [] and page.one("a", "bd-go").text == "See the report",
          [a.text for a in page.all("a", "btn")])


def test_no_app_and_no_config(project):
    page = start(project.agents())
    tone, text = lines(page)["The app"]
    check("red, and where to start instead", tone == "red" and "Start echolot ui in the folder of the app's project" in text, text)
    check("the headline says what is in the way, and names no app", page.one("h1").text == "Set the project up",
          page.one("h1").text)


def test_a_repository_that_cannot_be_read_and_one_whose_builds_cannot(project):
    def unreadable(root):
        raise OSError("permission denied")
    project.config().agents().doctor()
    said = lines(start(project, ready.Sources(scan=unreadable, pick_device=lambda serial: "EXAMPLE0001")))
    check("the page is drawn without it: the phone by its serial", said["The phone"] == (
        "green", "ready: The phone is connected: EXAMPLE0001."), said)
    check("and the app is not known", said["The app"][0] == "grey", said)
    facts = scan_mod.Facts(root=str(project.root), app={
        "module": ":app", "dir": "app", "manifest": "app/src/main/AndroidManifest.xml", "build_script": None,
        "launcher": ".MainActivity", "application_id": APP, "namespace": APP, "process": None,
        "profileable": True, "application_class": None},
        devices=[{"serial": "EXAMPLE0001", "state": "device", "model": "Pixel_8", "device": "shiba", "emulator": False}])
    page = start(project, ready.Sources(scan=lambda root: facts, pick_device=lambda serial: "EXAMPLE0001"))
    check("an app whose variants cannot be read can be measured, and the page says what it does not know",
          lines(page)["The app"] == ("green", f"ready: {APP} can be measured. Which build to take could not be read "
                                     "from its build script."), lines(page)["The app"])
    check("the settings say the same", "names no variant echolot can read" in setting(page, "Build to measure").text)


def test_the_self_check_never_ran_failed_and_passed(project):
    project.app().config().agents()
    tone, text = lines(start(project))["This computer"]
    check("never: not known, and what checks it", tone == "grey" and "echolot doctor" in text, text)
    project.doctor(failed=("the launch window",))
    page = start(project)
    row = next(li for li in page.one("ul", "ready").all("li") if li.attrs["data-row"] == "computer")
    check("failed: red, and More goes to the self-check's card, which runs it",
          row.attrs["data-tone"] == "red" and row.one("a", "rd-go").attrs["href"] == "#doctor"
          and page.all("article", id="doctor"), row.attrs)
    check("which says no report is to be trusted, in the drawer its More opens (#1456)",
          "no report made on this computer can be trusted" in page.one("div", id="more-doctor").text
          and page.one("article", id="doctor").one("a", id="more-doctor-at").attrs["href"] == "#more-doctor")
    check("and the next step is the self-check, pressed on the page",
          page.one("form", id="doctor-form").attrs["action"] == "/the-token-of-a-test/doctor")
    check("status's own line is behind it", "1 check(s) FAILED" in setting(page, "This computer").text)
    project.doctor()
    check("passed: green", lines(start(project))["This computer"][0] == "green")


# --- the start page: the next step ------------------------------------------------------------

@pytest.fixture
def reads_only(monkeypatch):
    """The server without the addresses that take a press: its start page
    reads only, and the step a person takes by hand is a command to copy."""
    monkeypatch.setattr(ui, "ROUTES", [r for r in ui.ROUTES if not r.name.startswith(("check", "setup"))])


def next_of(page) -> tuple[str, str | None]:
    section = next(s for s in page.all("section") if s.attrs.get("aria-labelledby") == "next-h")
    code = section.all("code", id="next-cmd")
    return section.all("p")[0].text if not section.all("div", "callout") else section.all("p", "measure")[0].text, (
        code[0].text if code else None)


def test_a_first_visit(project, adb, reads_only):
    adb.listing = ""
    page = start(project.app())
    text, command = next_of(page)
    check("the step is init", command == "echolot init" and "not set up in this project yet" in text, (text, command))
    check("the settings say there is no config, and show what scan would start one from",
          "None yet" in setting(page, "Config").text and "window: {name: launch" in setting(page, "A config to start from").text)
    check("no card of reports before there is one (#1504)", "No report yet" not in page.text and not page.all("ul", "reps"))
    check("the path ahead is there from the first visit, quiet where nothing is to show yet",
          [a.text for a in ways(page)] == ["Overview"]
          and [s.text for s in off(page)] == ["Report", "Agent's answer", "Comparison"])


def test_no_config_yet(project, reads_only):
    page = start(project.app().agents().doctor())
    text, command = next_of(page)
    check("an agent writes it", "no echolot.yml" in text and command == "echolot guide setup", (text, command))
    main_mod.main(["init", "--into", str(project.root), "--for", "claude", "--no-input", "--no-doctor"])
    project.doctor()
    text, command = next_of(start(project))
    check("through the door this project chose", command == "/echolot", command)


def test_a_config_that_does_not_load(project):
    page = start(project.app().config(LAUNCH + "  end: {name: x}\n").agents().doctor())
    text, command = next_of(page)
    check("nothing to copy: the config is to be fixed", command is None and "does not load" in text, (text, command))
    check("what is wrong is said in the settings", "two ways to say where the window is" in setting(page, "Config").text)
    check("and status's line is behind the step", "fix echolot.yml" in setting(page, "The next step").text)


def test_the_lines_behind_a_config_that_does_not_load_name_it_as_the_project_has_it(project):
    """The step `next_step` builds behind the sentence is drawn under All
    settings, as `next` says it, and like the Config row it names the file
    from the project's folder: the whole path was the one thing on the page
    that named it otherwise."""
    gone = LAUNCH.replace("  process:", "  source_root: src\n  process:")
    page = start(project.app().config(gone).agents().doctor())
    behind, config = setting(page, "The next step").text, setting(page, "Config").text
    check("the step's own line, as `next` says it",
          "next: fix echolot.yml — it does not load: echolot.yml, line 3: project.source_root" in behind, behind)
    for name, text in (("The next step", behind), ("Config", config)):
        check(f"{name}: no folder before the file",
              str(project.root / "echolot.yml") not in text
              and str(project.root.resolve() / "echolot.yml") not in text, text)


def test_nothing_recorded_yet_then_recorded(project, reads_only):
    project.ready()
    text, command = next_of(start(project))
    check("record", command == "echolot collect -c echolot.yml -n 5" and "no recordings of coldStart yet" in text, (text, command))
    project.traces(n=2)
    text, command = next_of(start(project))
    check("then read them, each file named", command == (
        "echolot analyze .echolot/traces/coldStart_iter000.perfetto-trace "
        ".echolot/traces/coldStart_iter001.perfetto-trace -c echolot.yml") and "2 of them" in text, (text, command))


@pytest.mark.parametrize("press", [True, False], ids=["with the button", "reading only"])
@pytest.mark.parametrize("build", ["first", "setup", "broken", "record", "analyze", "several", "open"])
def test_the_page_says_what_echolot_says(project, monkeypatch, build, press):
    """Every line shown as the CLI's is a line `echolot` and `echolot scan`
    print here, and the command to copy is in the `next` line. Where the
    button takes the step, there is no command to copy and the line is kept."""
    if not press:
        monkeypatch.setattr(ui, "ROUTES", [r for r in ui.ROUTES if not r.name.startswith(("check", "setup"))])
    project.app()
    if build != "first":
        project.agents().doctor()
    if build in ("record", "analyze", "open"):
        project.config(ANCHORS)
    if build == "broken":
        project.config("project: [\n")
    if build == "several":
        project.config(SEVERAL).traces("feedScroll")
    if build in ("analyze", "open"):
        project.traces().report()
    if build == "open":
        project.hunt(1, "why is it slow", "open", current=True, touched_at="2026-11-11T09:30:00+00:00")
    # The page and the CLI are asked one after the other, and an age is read
    # off the clock to the second ("newest 0s ago"): on a busy machine a
    # second passed between them and the two lines differed by it (#1116).
    # Both read the one moment, as a page and a terminal opened together do.
    now = time.time()
    monkeypatch.setattr(when_mod, "time", types.SimpleNamespace(time=lambda: now))
    page = start(project)
    status = said_by(["status"] if (project.root / "echolot.yml").is_file() else [])
    scan = said_by(["scan"]).replace("**", "")
    listed = said_by(["hunt", "--list"])
    behind = [(p.one("span", "who").text, p.text[len(p.one("span", "who").text):].strip())
              for p in page.all("p", "says") if p.all("span", "who")]
    check("there are such lines", len(behind) >= 4, behind)
    check("the report's and the investigation's among them", build != "open" or (
        any(words.startswith("report: ") for _, words in behind)
        and {"echolot hunt --list"} <= {who for who, _ in behind}), behind)
    for who, words in behind:
        source = {"echolot": status, "echolot scan": scan, "echolot hunt --list": listed}[who]
        key, _, value = words.partition(": ")
        flat = re.sub(r"\s+", " ", source).replace("`", "")
        check(f"`{who}` says it: {words[:60]}", value in flat or words in flat, source[-600:])
    # A step the page takes itself: the recording and the reading, and, where
    # there is no config yet, setting the project up.
    by_hand = build in ("record", "analyze", "several", "first", "setup")
    shown = [s for s in page.all("section") if s.attrs.get("aria-labelledby") == "next-h"]
    # The step stands under the Check card, setup's or the self-check's: a
    # state whose layout has none of them (a report, an investigation) does
    # not say it on the page (#1504).
    under = page.one("div", "dash").attrs["data-state"] in ("setup", "pc_failed", "no_phone", "ready")
    check("the step the button takes is not said twice", bool(shown) == ((not press or not by_hand) and under), build)
    check("and `next`'s own line is under All settings all the same", "next: " in setting(page, "The next step").text)
    _, command = next_of(page) if shown else (None, None)
    if command and command.startswith("echolot "):
        check("the command is the one `next` names", command in status.rsplit("\nnext", 1)[-1], status[-400:])


def test_an_open_investigation_is_the_agents_to_resume(project):
    project.ready().traces().report()
    project.hunt(1, "why <i>is</i> it slow", "open", current=True, touched_at="2026-11-11T09:30:00+00:00")
    page = start(project)
    question = page.one("section", id="investigation").one("p", "inv-q").text
    check("the page is the investigation's, its question as text", question == "“why <i>is</i> it slow”"
          and page.one("div", "dash").attrs["data-state"] == "hunting" and not page.one("div", "dash-grid").all("i"),
          question)
    check("and the agent's way in, under All settings", "echolot guide" in setting(page, "The next step").text)


def test_a_layer_edited_here_does_not_stop_the_step(project):
    main_mod.main(["init", "--into", str(project.root), "--for", "claude", "--no-input", "--no-doctor"])
    project.app().config().doctor()
    skill = project.root / ".claude" / "skills" / "echolot" / "SKILL.md"
    skill.write_text(skill.read_text(encoding="utf-8") + "\nours\n", encoding="utf-8")
    # With no record of what was installed, a file that differs may be an edit made here.
    (project.root / ".claude" / "echolot-layer.json").unlink()
    page = start(project)
    go = page.one("button", id="check-go")
    check("the step is still the recording, and the button takes it", go.text == "Check the app" and "disabled" not in go.attrs,
          go.attrs)
    check("and what only a person can settle is said beside it", "may carry edits made here" in page.one("div", "callout").text
          and "echolot init --all" in page.one("div", "callout").text, page.one("div", "callout").text)


def test_the_command_copies_as_it_is_written(project, reads_only):
    project.app().config(SEVERAL).agents().doctor()
    page = start(project)
    code = page.one("code", id="next-cmd")
    check("the text is the command, to the letter", code.raw() == "echolot collect -c echolot.yml -n 5 --scenario coldStart", code.raw())
    check("each word stays whole where it fits", [w.text for w in code.all("span", "w")] == code.raw().split(" "))
    button = page.one("button", data_copy="next-cmd")
    check("the button is script's, and hidden where script is off", "needs-js" in button.attrs["class"])


# --- the start page: all settings -------------------------------------------------------------

def test_all_settings_of_a_launch_window(project):
    page = start(project.ready())
    fold = page.one("div", id="settings")
    check("it is a drawer, which the gear opens", fold.attrs["class"] == "drawer" and fold.attrs["role"] == "dialog"
          and fold.one("h2").text == "All settings")
    # The config is one written by hand, and its limit is on a line of its
    # own: the page sets it as it sets the limit of a file it wrote (#818).
    # The sound at the end of a run is this browser's, not the project's (#1470).
    check("nothing of the project's in it can be changed but the time limit: the number of launches is beside the"
          " button (#1331)",
          [(i.attrs.get("name"), i.attrs.get("form"), i.attrs.get("value")) for i in fold.all("input")
           if i.attrs.get("type") != "hidden" and i.attrs.get("id") != "sound-on"] == [("limit", None, "0.5")]
          and not fold.all("select") and not fold.all("textarea")
          and [b.text for b in fold.all("button") if "data-chime-play" not in b.attrs] == ["Set the limit"],
          [i.attrs for i in fold.all("input")])
    check("the build, and whether to measure on it, in scan's words",
          "benchmark. Measure on it: yes — release-like and profileable. It installs as com.example.app."
          in setting(page, "Build to measure").text, setting(page, "Build to measure").text)
    check("the others are named too", "debug: no — debuggable" in setting(page, "Build to measure").text)
    check("how it runs", "runner.mode: launch" in setting(page, "How it runs on the phone").text)
    check("the window is the launch", "window: launch" in setting(page, "What is measured").text
          and "reportFullyDrawn" in setting(page, "What is measured").text)
    check("runs and their length, with where each number is from",
          setting(page, "Runs").text == "5, the default." and setting(page, "Each run records for").text == "12 s, the default.")
    check("the field of launches starts at the same number, the one collect takes (#825)",
          page.one("form", id="check-form").one("input", id="launches").attrs["value"] == "5")
    check("the limit, as a person says it and as the config writes it",
          setting(page, "Time limit").text.startswith("0.5 s (budget_ms: 500)"), setting(page, "Time limit").text)
    check("the thresholds", "All 17 checks run on their built-in thresholds." in setting(page, "Thresholds").text)
    check("and the versions", re.match(r"echolot \S+ · trace_processor \S+$", setting(page, "Toolchain").text),
          setting(page, "Toolchain").text)


def test_all_settings_of_anchors_a_command_and_tuned_thresholds(project):
    page = start(project.app().config(ANCHORS).agents().doctor())
    check("where it starts", setting(page, "Starts at").text == "bindApplication.")
    check("where it closes, and that a person confirmed it",
          setting(page, "Ends at").text == "reportFullyDrawn() for MainActivity. Confirmed by you in the config.")
    check("the command that runs it", "adb shell am start -W -n com.example.app/.MainActivity"
          in setting(page, "How it runs on the phone").text)
    check("the runs the config asks for", setting(page, "Runs").text.startswith("3, from runner.iterations."))
    check("and for how long", setting(page, "Each run records for").text == "9 s, from runner.duration_ms.")
    check("no limit, and how one is set", "None is set" in setting(page, "Time limit").text
          and "budget_ms" in setting(page, "Time limit").text)
    thresholds = setting(page, "Thresholds")
    check("how many are the config's", "1 of 16 checks run on thresholds set in the config, the other 15 on the built-in ones. "
          "1 more is switched off in the config." in thresholds.text, thresholds.text)
    each = {li.all("code")[0].text: li.text for li in thresholds.one("ul", "each").all("li")}
    check("each threshold with where it comes from", "min_slice_ms 40, built-in is 16 set in the config" in each["main_thread_block"]
          and each["io_wait"].endswith("min_io_wait_ms 20 built-in") and each["frame_jank"].endswith("switched off in the config"),
          (each["main_thread_block"], each["io_wait"], each["frame_jank"]))
    check("a pattern is no threshold", "glob" not in thresholds.text)
    check("status's line is behind it", "thresholds from the config" in thresholds.text)


def test_a_project_that_runs_a_macrobenchmark(project, adb):
    bench = project.root / "benchmark" / "src" / "main" / "java" / "com" / "example" / "benchmark"
    bench.mkdir(parents=True)
    (bench / "StartupBenchmark.kt").write_text(
        "package com.example.benchmark\nimport androidx.benchmark.macro.junit4.MacrobenchmarkRule\n"
        "class StartupBenchmark {\n    @get:Rule val rule = MacrobenchmarkRule()\n    @Test\n    fun startup() = Unit\n}\n",
        encoding="utf-8")
    page = start(project.app().config(BENCHMARK).agents().doctor())
    check("the button runs the benchmark, says who decides how long and what it does to the app on the phone",
          page.one("button", id="check-go").text == "Check the app" and page.one("p", id="check-hint").text == (
              "This runs the project's macrobenchmark, which decides how many launches it takes: often a few minutes. "
              f"It puts its own build of {APP} on the phone and removes it when it ends. "
              "Nothing in your code changes."), page.one("p", id="check-hint").text)
    check("the phone was asked whether the app is on it, by pm path and nothing more",
          ["adb", "-s", "EXAMPLE0001", "shell", f"pm path {APP} || true"] in adb.asked, adb.asked)
    adb.apps.add(APP)
    check("an app that is on the phone is said to go, with its data", start(project).one("p", id="check-hint").text == (
        "This runs the project's macrobenchmark, which decides how many launches it takes: often a few minutes. "
        f"It takes {APP} off this phone, and the app's data with it, to put its own build there, and removes that "
        "build too when it ends. Nothing in your code changes."), start(project).one("p", id="check-hint").text)
    project.config(BENCHMARK + '  gradle_args:\n    - "-Pandroid.injected.androidTest.leaveApksInstalledAfterRun=true"\n')
    check("a config that keeps the measured build says so", start(project).one("p", id="check-hint").text.endswith(
        f"It takes {APP} off this phone, and the app's data with it, to put its own build there, which stays "
        "installed after it. Nothing in your code changes."), start(project).one("p", id="check-hint").text)
    adb.listing, adb.asked = "", []
    page = start(project)
    check("with no phone the button waits for one, and the phone is asked for its list alone",
          "disabled" in page.one("button", id="check-go").attrs
          and all(args[:2] == ["adb", "devices"] for args in adb.asked), adb.asked)
    adb.listing = ONE
    project.config(BENCHMARK)
    check("with no number of launches to set, and none sent", not page.all("input", name="launches")
          and "echolot collect -c echolot.yml" in [pre.text for pre in setting(page, "What a press runs").all("pre")])
    check("how it runs is the gradle task", "./gradlew :benchmark:connectedBenchmarkAndroidTest"
          in setting(page, "How it runs on the phone").text, setting(page, "How it runs on the phone").text)
    check("the benchmark decides the runs", "The macrobenchmark decides" in setting(page, "Runs").text)
    check("and no length of a run is claimed", "Each run records for" not in page.one("dl", "props").text)
    check("the crumb names its scenario", "startup" in page.one("span", "crumb").text)


def test_a_project_with_several_scenarios(project):
    project.app().config(SEVERAL).agents().doctor().traces("feedScroll")
    project.report(".echolot/out/feedScroll", within=True)
    site = site_of(project)
    page = read(get(site).body)
    check("the page is about the first, and says so", "names 2 scenarios. This page is about coldStart"
          in setting(page, "Config").text and "feedScroll" in setting(page, "Config").text, setting(page, "Config").text)
    check("status's line of each is under All settings", "scenario: feedScroll · own thresholds · 3 trace(s)"
          in setting(page, "Recordings and reports").text, setting(page, "Recordings and reports").text)
    cards = page.one("div", "opts").all("input", type="radio")
    check("each scenario is a choice, the one the page is about chosen",
          [(c.attrs["value"], "checked" in c.attrs) for c in cards] == [("record:coldStart", True), ("record:feedScroll", False)],
          [c.attrs for c in cards])
    check("and what a press runs names its scenario",
          setting(page, "What a press runs").all("pre")[0].text == "echolot collect -c echolot.yml -n 5 --scenario coldStart")
    rows = page.one("table", "sc").one("tbody").all("tr")
    check("each scenario's last report, or that it has none", [r.attrs["data-scenario"] for r in rows]
          == ["coldStart", "feedScroll"] and "No report yet" in rows[0].text and not rows[0].all("a")
          and rows[1].one("a").attrs["href"].endswith("/report/feedScroll"), [r.text for r in rows])
    check("the first scenario has no report, so Report leads nowhere yet",
          [a.text for a in ways(page)] == ["Overview"]
          and "Report" in [s.text for s in off(page)])
    check("the other one's opens", get(site, "report/feedScroll").status == 200)
    check("a name the config does not have is no page", get(site, "report/nope").status == 404
          and get(site, "report/coldStart").status == 404)
    each = {li.all("code")[0].text: li.text for li in setting(page, "Thresholds").one("ul", "each").all("li")}
    check("the thresholds are the first scenario's", each["frame_jank"].endswith("built-in"), each["frame_jank"])
    project.hunt(1, "the feed stutters", "open", current=True, scenario="feedScroll")
    page = read(get(site_of(project)).body)
    each = {li.all("code")[0].text: li.text for li in setting(page, "Thresholds").one("ul", "each").all("li")}
    check("with an investigation open, the page is about its scenario", "This page is about feedScroll" in setting(page, "Config").text
          and "min_frames 2, built-in is 3" in each["frame_jank"] and each["frame_jank"].endswith("set for this scenario"),
          each["frame_jank"])



@pytest.mark.parametrize("lang", ["en", "ru"])
def test_a_report_with_no_scenario_of_its_own_heads_the_page_under_its_own_name(project, lang):
    """#1792: with two scenarios and the last report the second one's, a
    report written before reports named their scenario, the start page's
    head said "feedScroll" and its top line "coldStart", the scenario the
    config is about. The top line names the scenario of the report the head
    is about, and the report's own page names no other."""
    project.app().config(SEVERAL).agents().doctor().traces("feedScroll")
    data = known()
    data.pop("scenario", None)
    project.report(".echolot/out/feedScroll", data=data)
    site = site_of(project)
    cookie = {"Cookie": f"echolot-lang={lang}"}
    page = read(get(site, **cookie).body)
    crumb = page.one("span", "crumb").text
    check("the head is about the second scenario's report", page.one("h1").text.startswith("feedScroll"),
          page.one("h1").text)
    check("the top line names it, and not the other", "feedScroll" in crumb and "coldStart" not in crumb, crumb)
    opened = read(get(site, "report/feedScroll", **cookie).body).one("span", "crumb").text
    check("its page names no other scenario", "coldStart" not in opened, opened)

THREE = SEVERAL + """  openCart:
    start: {name: cart_open_start}
    end: {name: cart_open_end}
"""


def scenario_report(name: str, duration: float, budget: float | None, hours: int) -> dict:
    """A report of one scenario: its launch, its limit, and when it was recorded."""
    data = plain.annotate(make([entry("gc_pressure", [])], duration=duration, budget=budget))
    made = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    return {**data, "scenario": name, "generated_at": made, "recorded_at": made}


def test_several_scenarios_are_a_table_of_their_last_reports(project):
    """#1460: a row for each scenario, with its pill, a bar to its limit
    and the time the head says, when it was recorded, and Report. The page
    is about the first, within its limit: over it, the page's cards are the
    checks and the agent's, and no table (#1504)."""
    project.app().config(THREE).agents().doctor()
    project.report(".echolot/out/coldStart", scenario_report("coldStart", 300.0, 500.0, 26))
    project.report(".echolot/out/feedScroll", scenario_report("feedScroll", 1920.0, 500.0, 2))
    project.report(".echolot/out/openCart", scenario_report("openCart", 480.0, None, 5))
    site = site_of(project)
    page = read(get(site).body)
    card = page.one("section", id="scenarios")
    check("the card is the Scenarios one", card.one("h2").text == "Scenarios", card.text)
    rows = card.one("table", "sc").one("tbody").all("tr")
    check("three rows, one a scenario, in the config's order",
          [r.attrs["data-scenario"] for r in rows] == ["coldStart", "feedScroll", "openCart"], [r.text for r in rows])
    check("each with the id in mono", [r.one("span", "mono").text for r in rows] == ["coldStart", "feedScroll", "openCart"])
    check("and the report's pill", [r.one("span", "st").text for r in rows]
          == ["Within the limit", "Over the limit", "No time limit"], [r.text for r in rows])
    check("over the limit, the bar is full and red; within, as far as the time goes",
          rows[1].one("span", "sc-bar").attrs["class"] == "sc-bar over" and "width:100.0%" in rows[1].one("i").attrs["style"]
          and rows[0].one("span", "sc-bar").attrs["class"] == "sc-bar" and "width:60.0%" in rows[0].one("i").attrs["style"],
          [r.raw() for r in rows[:2]])
    check("the times as the head and the verdict say them; with no limit, a dash and no bar",
          [r.one("span", "sc-v").text for r in rows] == ["300 ms", "1.9 s · 3.8×", "—"] and not rows[2].all("span", "sc-bar"),
          [r.text for r in rows])
    check("how many times the limit is red, as the bar is", rows[1].one("span", "sc-x").text == "· 3.8×"
          and ".sc-x { color: var(--red); }" in page.one("style").text and not rows[0].all("span", "sc-x"))
    check("on a screen wide enough for its columns the bar is at most 200 px",
          "@media (min-width: 761px) { .sc-bar { max-width: 200px; }" in page.one("style").text)
    other = card.one("div", "sc-top").one("a", "dr-o")
    drawer = page.one("div", id="more-scenario")
    check("Other scenario opens a drawer that says where a scenario is written and who writes one",
          other.text == "Other scenario" and other.attrs["href"] == "#more-scenario"
          and drawer.one("h2").text == "Other scenario" and "scenarios:" in drawer.text and "/echolot" in drawer.text,
          other.attrs)
    check("over the limit, how many times the limit it takes, as the report's verdict says it",
          "3.8 times as long" in get(site, "report/feedScroll").body, rows[1].text)
    check("when each was recorded", [r.one("td", "sc-at").text for r in rows] == ["26 hours ago", "2 hours ago", "5 hours ago"],
          [r.text for r in rows])
    links = [r.one("a", "sc-go") for r in rows]
    check("Report opens each one's own report", [a.attrs["href"] for a in links]
          == [f"/{site.token}/report/{name}" for name in ("coldStart", "feedScroll", "openCart")]
          and all(get(site, a.attrs["href"].split("/", 2)[2]).status == 200 for a in links), [a.attrs for a in links])
    check("and says whose it is", [a.attrs["aria-label"] for a in links]
          == ["Report of coldStart", "Report of feedScroll", "Report of openCart"])
    check("the links are one Tab stop", "data-rove" in card.one("tbody").attrs)
    check("in place of the list of reports", not page.all("ul", "reps"))


@pytest.mark.parametrize("width", [1440, 390])
def test_the_scenarios_table_keeps_to_the_screen(chrome, project, width):
    """At a desk a row is one line; at a phone's width it is three: the name
    and the pill, the bar and the time, when and Report. Nothing runs past
    the screen."""
    project.app().config(THREE).agents().doctor()
    for name, took, budget in (("coldStart", 380.0, 500.0), ("feedScroll", 640.0, 500.0), ("openCart", 480.0, None)):
        project.report(f".echolot/out/{name}", scenario_report(name, took, budget, 2))
    with running(project) as server:
        tab = chrome.page(width, 900, reduce=True)
        try:
            tab.goto(f"http://{ui.HOST}:{server.site.port}/{server.site.token}/")
            past = tab.eval(f"{PAST_SCREEN}({width})")
            check("nothing runs past the screen", past == [] and tab.eval("document.documentElement.scrollWidth") <= width, past)
            # A line is the cells whose middles stand within a few pixels of each other.
            lines = tab.eval("[...document.querySelectorAll('table.sc tbody tr')].map(tr => [...tr.children]"
                             ".filter(c => c.firstChild && c.getClientRects().length).map(c => { const r = c.firstElementChild ? "
                             "c.firstElementChild.getBoundingClientRect() : c.getBoundingClientRect(); "
                             "return r.top + r.height / 2; }).sort((a, b) => a - b)"
                             ".filter((y, i, ys) => !i || y - ys[i - 1] > 4).length)")
            # On a phone the row with no limit drops its dash (#1789): two lines.
            check("a row is one line at a desk, three on a phone", lines == ([1] * 3 if width > 760 else [3, 3, 2]),
                  lines)
        finally:
            tab.close()


@pytest.mark.parametrize("lang", ["en", "ru"])
def test_on_a_phone_no_value_of_the_scenarios_table_stands_without_its_label(chrome, project, lang):
    """#1789: at 390 px the table's column heads are not shown, and the
    dash a scenario with no limit has under To the limit stood on a line of
    its own, saying nothing. The row drops it there; the pill says there is
    no limit. At a desk, under its head, it stays."""
    project.app().config(THREE).agents().doctor()
    for name, took, budget in (("coldStart", 380.0, 500.0), ("feedScroll", 640.0, 500.0), ("openCart", 480.0, None)):
        project.report(f".echolot/out/{name}", scenario_report(name, took, budget, 2))
    shown = ("[...document.querySelectorAll('table.sc tbody :is(th, td)')]"
             ".filter(c => c.getClientRects().length && c.offsetParent).map(c => c.innerText.trim())")
    with running(project) as server:
        base = f"http://{ui.HOST}:{server.site.port}/{server.site.token}/"
        for width in (390, 1280):
            tab = chrome.page(width, 900, reduce=True)
            try:
                tab.goto(base)
                tab.eval(f"document.cookie = 'echolot-lang={lang}; path=/'")
                tab.goto(base)
                cells = tab.eval(shown)
                bare = [c for c in cells if c in ("—", "-", "–")]
                if width == 390:
                    check("no cell is a dash alone", not bare, cells)
                    pill = tab.eval("document.querySelector('tr[data-scenario=openCart] .st').innerText")
                    from echolot.pages import i18n
                    check("the pill says there is no limit", pill == i18n.catalog(lang)["level.no_limit"], pill)
                else:
                    check("at a desk the dash stays, under its head", bare == ["—"], cells)
            finally:
                tab.close()


def test_over_the_limit_a_row_says_how_many_times_the_limit_it_takes(project):
    """Every row over its limit has a full red bar, so the bar alone does not
    tell 1.9 s against 0.5 s from 0.6 s against 0.5 s: the ratio beside the
    time does, rounded as the verdict's sentence rounds it. The page is
    about the first, at its limit: over it, the page has no table (#1504)."""
    project.app().config(THREE).agents().doctor()
    project.report(".echolot/out/coldStart", scenario_report("coldStart", 500.0, 500.0, 2))
    project.report(".echolot/out/feedScroll", scenario_report("feedScroll", 640.0, 500.0, 2))
    project.report(".echolot/out/openCart", scenario_report("openCart", 1919.0, 520.0, 2))
    rows = start(project).one("table", "sc").one("tbody").all("tr")
    said = [r.one("span", "sc-v").text for r in rows]
    check("the time and the ratio the verdict says: 1.92 s against 0.52 s, 3.7 times as long",
          said[2] == "1.92 s · 3.7×" and json.loads((project.root / ".echolot/out/openCart/report.json").read_text())
          ["verdict"]["text"].endswith("takes 1.92 s. You allowed 0.52 s, so it takes 3.7 times as long."), said)
    check("a little over says it too, under a second in whole milliseconds", said[1] == "640 ms · 1.3×", said)
    check("at the limit, within it: no ratio", said[0] == "500 ms", said)
    check("both bars full", [r.one("i").attrs["style"] for r in rows[1:]] == ["width:100.0%"] * 2)
    ru = read(get(site_of(project), **{"Accept-Language": "ru"}).body).one("table", "sc").one("tbody").all("tr")[2]
    ru = ru.one("span", "sc-v").text
    check("and in Russian, in its own units and decimal sign", ru == "1,92 с · 3,7×", ru)


def test_one_scenario_has_no_table(project):
    project.ready().traces().report()
    page = start(project)
    check("no Scenarios card", not page.all("table", "sc") and not page.all("section", id="scenarios"))
    check("the report is the board's, which stands in place of its card (#1516)",
          page.all("section", id="board") and not page.all("li", "rep"))


# --- the reports ------------------------------------------------------------------------------

def board_card(page):
    """The board's card, which says what the report's own card would and
    stands in its place on a start page with a board (#1516)."""
    return page.one("section", id="board")


def test_a_start_page_with_a_board_draws_no_report_card(project):
    """Where the board stands, it says the report's lines and its card is not
    drawn under it; where there is no board, the report's card is (#1516)."""
    project.ready().traces().report()
    page = start(project)
    card = board_card(page)
    foot = card.one("div", "bd-foot")
    check("the board, with the way to the report at its foot and nothing the head says again",
          foot.one("a", "bd-go").text == "See the report" and "Made from" not in foot.text
          and "The launch takes" not in foot.text and not foot.all("div", "bd-made"), foot.text)
    check("and no card of the report under it", not page.all("li", "rep") and not page.all("ul", "reps")
          and not page.all("h2", id="reps-h"), [h.text for h in page.all("h2")])
    data = known()
    data["detectors"], data["summary"] = [], {"detectors_run": 6, "detectors_fired": 6}
    page = start(project.report(data=data))
    check("a report with no checks to lay out: no board, and the report's card", not page.all("section", id="board")
          and len(page.all("li", "rep")) == 1, [h.text for h in page.all("h2")])


def test_no_report_yet(project):
    site = site_of(project.ready().traces())
    page = read(get(site).body)
    check("no card of reports while there is none, and nothing to open (#1504)", not page.all("ul", "reps")
          and [a.text for a in page.all("a", "btn")] == [])
    reply = get(site, "report")
    check("its address is a page that says so", reply.status == 404 and "No report yet" in reply.body)
    check("with the way back", read(reply.body).one("a", "btn").attrs["href"] == f"/{site.token}/")


class _Shown(HTMLParser):
    """The text a page shows, a piece per text node, its scripts and styles left out."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pieces: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.skip += tag in ("script", "style")

    def handle_endtag(self, tag: str) -> None:
        self.skip -= tag in ("script", "style") and self.skip > 0

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.pieces.append(data)


def _figures(body: str) -> list[str]:
    """Every figure with a unit a page shows: a time, a ratio, a share."""
    shown = _Shown()
    shown.feed(body)
    return [f for piece in shown.pieces for f in re.findall(r"\d+[.,]\d+ ?(?:с|мс|раза|s|ms|×)",
                                                            piece.replace("\xa0", " "))]


def test_a_russian_page_writes_its_decimals_with_a_comma(project):
    """On a page in Russian a figure is "1,9 с", "в 3,8 раза": the start page
    and the report, the head, the cards and the verdict alike. In English it
    is "1.9 s", as the CLI and the report's files write it (#1517)."""
    project.ready().traces().report()
    site = site_of(project)
    for path in ("", "report"):
        ru = [f for f in _figures(get(site, path, **{"Accept-Language": "ru"}).body) if re.search("с|мс|раза|×", f)]
        check(f"/{path}: there are figures in Russian", len(ru) >= 4, ru)
        check(f"/{path}: none with a point", not [f for f in ru if "." in f], ru)
        en = _figures(get(site, path).body)
        check(f"/{path}: in English none with a comma", en and not [f for f in en if "," in f], en)
    report = json.loads((project.root / ".echolot/out/report.json").read_text(encoding="utf-8"))
    check("the report's file is as it was", "1.9 s" in report["verdict"]["text"], report["verdict"]["text"])


def test_the_reports_verdict_is_said_in_the_pages_language(project):
    """The Reports card's pill and its line, and the report's head, follow the
    page's language: the sentence is read anew from the report's figures
    with the catalog's messages, and not printed as the file's English
    (#1513)."""
    project.ready().traces().report()
    site = site_of(project)
    ru = read(get(site, **{"Accept-Language": "ru"}).body)
    card = board_card(ru)
    # Over the limit the head's line says how it stands to it, and no figure
    # has a pill to say it again.
    sub = ru.one("p", "dash-sub").text
    check("the head's line is Russian", "в 3,8 раза дольше лимита" in sub and not ru.all("span", "st"), sub)
    check("no English verdict is left on the card", not any(
        said in card.text for said in ("Over the limit", "The launch takes", "You allowed", "times as long")),
          card.text)
    head = read(get(site, "report", **{"Accept-Language": "ru"}).body)
    check("the report's head says it in Russian too, its time apart",
          head.one("h1").text == "Запуск длится 1,9 с" and head.one("h1").one("span", "pg-num").text == "1,9 с"
          and head.one("p", "pg-sub").all("span")[0].text == "За пределами лимита", head.one("h1").text)
    english = board_card(read(get(site).body))
    check("in English the board's foot leaves the sentence to the head, which shows the time (#1516)",
          "You allowed" not in english.one("div", "bd-foot").text, english.text)


def test_the_report_is_drawn_from_the_file_when_it_is_asked_for(project):
    project.ready().traces().report()
    (project.root / ".echolot" / "out" / "report.html").write_text("<p>an old page on disk</p>", encoding="utf-8")
    site = site_of(project)
    page = read(get(site).body)
    card = board_card(page)
    check("the start page gives its first line and its level",
          "3.8 times as long as the limit" in page.one("p", "dash-sub").text and "1.9 s" in page.one("h1").text,
          page.one("h1").text)
    check("the board's foot does not say again how many launches, which the head's figures give; how many checks "
          "found something is the board's lanes", "Made from" not in card.one("div", "bd-foot").text
          and "checks found" not in card.text and card.one("p", "sc-sub").text.startswith("6 checks"), card.text)
    check("status's line of it is under All settings", "report: .echolot/out/report.json" in
          setting(page, "Recordings and reports").text and "3 of 6 detectors fired" in
          setting(page, "Recordings and reports").text, setting(page, "Recordings and reports").text)
    body = get(site, "report").body
    check("the page is the report's, not the file beside it", "an old page on disk" not in body
          and "What echolot checked" in body and read(body).one("h1").text == "The launch takes 1.9 s")
    check("the request for an agent names the report as the project does", ".echolot/out/report.json" in body
          and "the last report" in body)
    data = known()
    data["window"]["duration_ms"] = 400.0
    del data["verdict"]
    project.report(data=data)
    check("a new report is a new page at once", read(get(site, "report").body).one("h1").text == "The launch takes 400 ms",
          read(get(site, "report").body).one("h1").text)


def test_how_a_report_was_made_is_said_in_sentences(project):
    """The facts of status's line, `…, 2h ago · 3 run(s) · 3 of 6 detectors
    fired · made with an older config`, as a beginner reads them: at the
    board's foot all but how many checks found something, which its lanes
    say; that is in what the page says of the report (`ready.latest`'s
    `plain`), on the report's card where no board stands (#1516)."""
    from echolot import state
    project.ready().traces()
    made = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")

    def card(**changes) -> str:
        data = known()
        data["generated_at"] = made
        for key, value in changes.items():
            if key == "window":
                data["window"].update(value)
            else:
                data[key] = value
        project.report(data=data)
        page = start(project)
        line = setting(page, "Recordings and reports").text
        board = page.all("section", id="board")
        said = (board[0].one("div", "bd-foot") if board else page.one("ul", "reps").one("li").all("p")[1]).text
        check("the board's foot leaves how it was made to the head and how many found something to its lanes; the "
              "report's card, with no board, says them", bool(board) == ("checks found" not in said and "found anything"
                                                                        not in said and "Made " not in said), (board, said))
        st = state.project_state(project.root, str(project.root / "echolot.yml"))
        return ready.latest(st)[0]["plain"], line

    text, line = card()
    check("when, from how many launches, how many checks found something",
          text == "Made 2 hours ago from 3 launches. 3 of the 6 checks found something.", text)
    check("the same facts as status's line", "2h ago · 3 run(s) · 3 of 6 detectors fired" in line, line)
    text, _ = card(traces=["one.perfetto-trace"])
    check("one launch", text.startswith("Made 2 hours ago from one launch."), text)
    text, _ = card(window={"startup": None})
    check("a stretch that is no launch is a run", text.startswith("Made 2 hours ago from 3 runs."), text)
    quiet = [{key: value for key, value in det.items() if key != "attention"} | {"rows": []}
             for det in known()["detectors"]]
    text, _ = card(detectors=quiet)
    check("nothing found: no check has a row", text.endswith("None of the 6 checks found anything."), text)
    text, _ = card(detectors=[], summary={"detectors_run": 6, "detectors_fired": 6})
    check("a report without its checks is read off its summary",
          text.endswith("Each of the 6 checks found something."), text)
    text, line = card(config={"sha": "0123456789ab"})
    check("the config changed since", text.endswith("The settings have changed since.") and "made with an older config" in line,
          (text, line))
    text, line = card(config={"defaults": True})
    check("made without the config's thresholds", text.endswith("It was made on the built-in thresholds, not the config's.")
          and "made with --defaults" in line, (text, line))
    text, _ = card(generated_at=None)
    check("a report that does not say when", text.startswith("Made from 3 launches."), text)


def test_the_card_of_a_report_whose_anchor_missed_says_so(project):
    from tests.test_report_page import missed_report
    project.ready().traces().report(data=missed_report())
    card = board_card(read(get(site_of(project)).body))
    check("the board carries the warning, above its lanes (#1516)",
          "did not find where this scenario ends" in card.one("div", "bd-warn").text
          and "The launch takes" not in card.text, card.text)


@pytest.mark.parametrize("lang", ["en", "ru"])
def test_the_start_page_says_a_missed_end_as_the_report_does(project, lang):
    """#1554: the board's warning row is the report's one message, in the
    page's language, and what the CLI says of the anchor is behind its More:
    no second row says it."""
    from tests.test_report_page import missed_report
    project.ready().traces().report(data=missed_report())
    page = read(get(site_of(project), **{"Accept-Language": lang}).body)
    warn = board_card(page).one("div", "bd-warn")
    rows = [c for c in warn.all("div", "callout") if "app_marker" in c.text]
    check("one row about the missed end", len(rows) == 1, [c.text for c in warn.all("div", "callout")])
    said = rows[0].one("p").text
    check("in the page's language", ("echolot did not find where this scenario ends" in said) == (lang == "en")
          and ("не нашёл, где заканчивается этот сценарий" in said) == (lang == "ru"), said)
    opens = rows[0].one("a", "dr-o").attrs["href"].lstrip("#")
    told = page.one("div", id=opens).text
    check("its More adds the reason and the step, not what the row says",
          "echolot probe" in told and "app_marker" not in told, told)


def test_a_report_from_before_the_plain_keys(project):
    old = known()
    del old["verdict"]
    for det in old["detectors"]:
        del det["plain"], det["attention"]
        det.pop("checked", None)
        det.pop("reason", None)
    project.ready().traces().report(data=old)
    site = site_of(project)
    home = read(get(site).body)
    check("it is read as `report --plain` reads it", "times as long as the limit" in home.one("p", "dash-sub").text
          and "1.9 s" in home.one("h1").text and "0.5 s" in home.one("dl", "dash-kpis").text
          and board_card(home).all("div", "lanes"), home.one("h1").text)
    page = read(get(site, "report").body)
    check("and its page has a level for every check", len(rows_of(page)) == 6
          and all(level_of(page, did) for did in rows_of(page)))
    check("the file is not touched", json.loads((project.root / ".echolot/out/report.json").read_text()) == old)


@pytest.mark.parametrize("text", ["", "{ cut short", "[1, 2]", "5", '{"kind": "comparison"}', '{"schema": 1}'])
def test_a_file_that_is_no_report(project, text):
    project.ready().traces()
    (project.root / ".echolot" / "out").mkdir(parents=True)
    (project.root / ".echolot" / "out" / "report.json").write_text(text, encoding="utf-8")
    site = site_of(project)
    page = read(get(site).body)
    check("the start page offers nothing to open", [a.text for a in page.all("a", "btn")] == [])
    reply = get(site, "report")
    check("and its address says why", reply.status == 404 and ("does not read" in reply.body or "No report yet" in reply.body))


@pytest.mark.parametrize("how", ["detectors", "rows", "markers"])
def test_a_report_with_a_part_analyze_never_writes(project, how):
    """#555: `"detectors": "x"` or rows that are an object answered 500."""
    from tests.test_cli_errors import _damaged
    project.ready().traces().report(data=_damaged(how))
    site = site_of(project)
    page = read(get(site).body)
    check("the start page offers nothing to open", [a.text for a in page.all("a", "btn")] == [], page.text)
    reply = get(site, "report")
    check("and its address says why", reply.status != 500 and "does not read" in reply.body, reply.body[-600:])


@pytest.fixture
def berlin(monkeypatch):
    """This machine's clock in Central European time, for the test and no
    longer. A Python built without `time.tzset` cannot change it once started:
    there the test runs only when the whole run is under TZ=Europe/Berlin."""
    monkeypatch.setenv("TZ", "Europe/Berlin")
    reset = getattr(time, "tzset", None)
    if reset:
        reset()
    if datetime(2026, 10, 15, 15, 38, tzinfo=timezone.utc).astimezone().strftime("%H:%M") != "17:38":
        pytest.skip("this Python cannot change its clock's zone: run it under TZ=Europe/Berlin")
    yield
    monkeypatch.undo()
    if reset:
        reset()


def test_one_moment_reads_the_same_on_the_start_page_and_the_answer_page(project, berlin):
    """In local time on both pages: the answer page said UTC, two hours off
    what the start page and hunt --show said (#734). Both say the day as
    people say it, with no zone (#1758)."""
    # Within its limit, with two investigations: the page has the card of them (#1504).
    project.ready().report(within=True).hunt(4, "and before that", reports=1)
    project.hunt(5, "why is it slow", reports=1, conclusion="the lock is held over a read",
                 opened_at="2026-10-15T15:38:00+00:00", closed_at="2026-10-15T15:42:03+00:00")
    site = site_of(project)
    start = next(li.text for li in read(get(site).body).one("ul", "invs").all("li") if li.text.startswith("#5"))
    check("the start page says the day it opened as people say it, and how long it ran",
          "15 October" in start and ", 17:38 · concluded" in start and "It ended, after 4 minutes." in start, start)
    check("with no zone and no ISO date", "CEST" not in start and "2026-10-15" not in start, start)
    reply = get(site, "hunt/5/answer")
    about = dict((d.one("dt").text, d.one("dd").text) for d in read(reply.body).one("dl", "props").all("div"))
    # The answer page says the day as people say it, on the same clock (#1758).
    check("the answer page says the same moments", reply.status == 200 and about["Opened"].startswith("15 October")
          and about["Opened"].endswith(", 17:38") and ", 17:42, after " in about["Closed"], about)
    check("and no time in UTC", "UTC" not in read(own_face(reply.body)).text)
    shown = said_by(["hunt", "--show", "5"])
    check("the clock hunt --show reads", "17:38" in shown and "17:42" in shown, shown)


@pytest.mark.parametrize("lang, opened, closed, today", [
    ("en", "15 October", "15 October", "today"),
    ("ru", "15 октября", "15 октября", "сегодня"),
])
def test_about_says_when_the_investigation_opened_and_closed_as_people_say_it(project, berlin, lang, opened, closed,
                                                                             today):
    """#1758: About's Opened and Closed read "2026-10-15 17:38 CEST", while
    the line on the report it is set against and the row "After which
    change" say a day as people do (#1736, #1744). They say it the same way:
    "15 October, 17:38" or "today, 17:38", in local time with no zone, and
    the moment itself in the `<time>`'s title."""
    project.ready().report(within=True)
    project.hunt(5, "why is it slow", reports=1, conclusion="the lock is held over a read",
                 opened_at="2026-10-15T15:38:00+00:00", closed_at="2026-10-15T15:42:03+00:00")
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0).isoformat()
    project.hunt(6, "and since", reports=1, conclusion="the lock is held over a read", opened_at=now, closed_at=now)
    site = site_of(project)

    def about(n):
        page = read(get(site, f"hunt/{n}/answer", **{"Accept-Language": lang}).body)
        return {d.one("dt").text: d.one("dd") for d in page.one("dl", "props").all("div")}

    rows = about(5)
    keys = ("Opened", "Closed") if lang == "en" else ("Открыто", "Закрыто")
    year = "" if datetime.now().year == 2026 else " 2026"
    check("opened: the day and month, the local clock, no zone",
          rows[keys[0]].text == f"{opened}{year}, 17:38", rows[keys[0]].text)
    check("closed: the same, and how long it took",
          rows[keys[1]].text.startswith(f"{closed}{year}, 17:42, "), rows[keys[1]].text)
    for key, iso in zip(keys, ("2026-10-15T15:38:00+00:00", "2026-10-15T15:42:03+00:00"), strict=True):
        stamp = rows[key].one("time").attrs
        check(f"{key}: the moment itself on hover", stamp.get("title") == iso == stamp.get("datetime"), stamp)
    rows = about(6)
    clock = datetime.fromisoformat(now).astimezone().strftime("%H:%M")
    check("a day that is today says so", [rows[k].text for k in keys] == [f"{today}, {clock}"] * 2,
          [rows[k].text for k in keys])


@pytest.mark.parametrize("lang, key, day", [("en", "Last worked on", "15 October"),
                                            ("ru", "Последняя работа", "15 октября")])
def test_about_says_when_an_open_investigation_was_last_worked_on_as_people_say_it(project, berlin, lang, key, day):
    """#1786: while an investigation is open, About said when it opened as
    people say a day (#1758) and when it was last worked on as a stamp,
    "2026-10-15 17:51 CEST". The row says it as the rows above it do: in
    local time with no zone, and the moment itself in the `<time>`'s title."""
    project.ready().report(within=True)
    project.hunt(5, "why is it slow", "open", reports=1, current=True,
                 opened_at="2026-10-15T15:38:00+00:00", touched_at="2026-10-15T15:51:00+00:00")
    page = read(get(site_of(project), "hunt/5/answer", **{"Accept-Language": lang}).body)
    rows = {d.one("dt").text: d.one("dd") for d in page.one("dl", "props").all("div")}
    year = "" if datetime.now().year == 2026 else " 2026"
    check("the day and month, the local clock, no zone", rows[key].text == f"{day}{year}, 17:51", rows[key].text)
    stamp = rows[key].one("time").attrs
    check("the moment itself on hover", stamp.get("title") == "2026-10-15T15:51:00+00:00" == stamp.get("datetime"),
          stamp)


@pytest.mark.parametrize("lang, label", [("en", "Compared with"), ("ru", "С чем сравнивали")])
def test_about_says_what_the_investigation_was_compared_with(project, lang, label):
    """#1795: About's row for what the investigation set its builds against
    was labelled "After which change" / «После какой правки». It says what
    the comparison was against, so it is "Compared with" /
    «С чем сравнивали», and the old label is gone."""
    project.ready().report(within=True)
    project.hunt(5, "why is it slow", reports=1, conclusion="the lock is held over a read",
                 closed_at="2026-11-15T09:18:00+00:00", since="the 2.4 release")
    page = read(get(site_of(project), "hunt/5/answer", **{"Accept-Language": lang}).body)
    rows = {d.one("dt").text: d.one("dd").text for d in page.one("dl", "props").all("div")}
    check("the row is labelled by what it holds", rows.get(label) == "the 2.4 release", rows)
    check("and the old label is gone", not {"After which change", "После какой правки"} & set(rows), rows)


def test_the_investigations_and_what_each_filed(project):
    project.ready().traces().report()
    project.hunt(1, "why is it <slow>", reports=3, conclusion="the lock is held over a read", closed_at="2026-11-11T11:00:00+00:00")
    project.hunt(2, "the list stutters", "abandoned", reports=0)
    project.hunt(3, "over the limit", "open", reports=2, current=True)
    (project.root / ".echolot/hunts/3/reports/002.json").write_text("{ cut short", encoding="utf-8")
    site = site_of(project)
    page = read(get(site).body)
    # The open one is the Investigation card's (#1462); the list has the others.
    card = page.one("section", id="investigation")
    items = page.one("ul", "invs").all("li")
    check("newest first, as hunt --list has them", [i.one("b").text for i in items] == ["#2", "#1"])
    check("the open one is said to be open", card.one("p", "sc-sub").text.startswith("Open"), card.one("p", "sc-sub").text)
    check("what it did, in sentences, and what it came to", (
        "The app was recorded 3 times and 3 reports were kept. It ended, after 2 hours.") in items[1].text
        and "the lock is held over a read" in items[1].text, items[1].text)
    check("one that never recorded", "The app was not recorded and no report was kept. It ended." in items[0].text,
          items[0].text)
    figures = [f.text for f in card.all("div", "inv-f")]
    check("and the open one in figures: its rounds, what they recorded, no answer yet",
          figures == ["2rounds", "3recordings", "—causes"], figures)
    body = page.one("div", "dash-grid").text
    check("the CLI's shorthand is not on the first screen", not re.search(r"\(s\)|detectors fired|\d+[smhd] ago", body), body)
    behind = setting(page, "Investigations").text
    check("it is under All settings, as hunt --list prints it", "3 collect(s) · 3 analyze(s) · open for 2h · 3 report(s) kept"
          in behind and 'concluded "why is it <slow>"' in behind and "hunt: " in behind, behind)
    check("a question is text", "why is it <slow>" in items[1].text and not page.all("slow"))
    listed = said_by(["hunt", "--list"])
    check("every question and conclusion is one hunt --list prints",
          all(q in listed for q in ("why is it <slow>", "the list stutters", "over the limit", "the lock is held over a read")))
    check("its own page, then each report it filed", [a.attrs["href"].split("/hunt/")[1] for a in items[1].all("a")]
          == ["1/answer", "1/report/1", "1/report/2", "1/report/3"])
    check("the link says what the page shows: an answer, the rounds of one that was left",
          [a.text for a in (items[0].all("a")[0], items[1].all("a")[0])] == ["Its rounds", "Agent's answer"])
    check("a report that does not read is said, not linked",
          [a.text for a in card.all("a")] == ["Round 1"]
          and "Its report is on disk and does not read as a report." in card.text, card.text)
    check("an investigation that filed none links to its page alone", [a.text for a in items[0].all("a")] == ["Its rounds"])
    archived = read(get(site, "hunt/1/report/2").body)
    check("an archived report is a report page", archived.one("h1").text == "The launch takes 1.9 s")
    check("that says which one it is", "investigation 1, report 2" in archived.one("span", "crumb").text)
    check("its request names the file, and not as the last report",
          ".echolot/hunts/1/reports/002.json" in archived.one("dialog", "ask").attrs["data-tail"]
          and "the last report" not in archived.one("dialog", "ask").attrs["data-tail"])
    check("no step is this page", [a.attrs.get("aria-current") for a in ways(archived)] == [None, None, None])
    for path in ("hunt/3/report/2", "hunt/2/report/1", "hunt/9/report/1", "hunt/1/report/4", "hunt/0/report/1"):
        check(f"{path} is no page", get(site, path).status == 404)


# --- an investigation's page ------------------------------------------------------------------

STATES = {
    # the state of the fixture: what the page's first word is, and what the start page calls the link
    "many": ("Investigation finished", "Agent's answer"),
    "one": ("Investigation finished", "Agent's answer"),
    "nothing": ("Investigation finished", "Agent's answer"),
    "gone": ("Investigation finished", "Agent's answer"),
    "text": ("Investigation finished", "Agent's answer"),
    "open": ("Investigation in progress", "The rounds so far"),
    "open-empty": ("Investigation in progress", "The rounds so far"),
    "left": ("Investigation left unfinished", "Its rounds"),
}
# The rail to the other pages, All settings, and the switch between the languages: a page on disk has none (#1368).
STEPS_NAV = re.compile(r'<nav class="rail".*?</nav>|<form method="post" action="[^"]*" class="lang".*?</form>'
                       r'|<a class="ib" href="[^"]*#settings".*?</a>|<span class="phone [^"]*">.*?(?=<form|<button type="button")',
                       re.S)
# The place the answer's page keeps for a button, with whatever the server put there.
BUTTON = re.compile(r'(<div class="rowf" id="check-again-action">).*?(</div>)', re.S)
# ... and the line under that button, which the card of the command holds.
NOTE = re.compile(r'<p class="small sub[^"]*" id="again-note"[^>]*>.*?</p>', re.S)


HUNT_PAGES = ("", "report", "answer", "hunt/1/answer", "hunt/1/report/1")


@pytest.mark.parametrize("field, value", [("reports", "abc"), ("n", "x"), ("traces", 7), ("opened_at", 5),
                                          ("question", 5), ("touched_at", [1]), ("status", 1), ("collects", "3")])
def test_a_hunt_json_with_a_field_of_the_wrong_type_draws_every_page(project, field, value):
    """#580: `"n": "x"` answered 500 on the start page, the report page and
    the agent's answer, and `"reports": "abc"`, `"traces": 7` or a number in
    `opened_at` on the start page and the answer. Now the field reads as
    unknown, and every page is drawn from what still reads."""
    project.ready().traces().report().hunt(1, "why is it slow", "open", reports=3, current=True,
                                           touched_at="2026-11-11T09:30:00+00:00", traces=[".echolot/traces"])
    path = project.root / ".echolot" / "hunt.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), field: value}), encoding="utf-8")
    site = site_of(project)
    for page in HUNT_PAGES:
        reply = get(site, page)
        check(f"/{page} is drawn", reply.status != 500 and "could not be drawn" not in reply.body, reply.body[:300])
    check("the start page and the answer are there", get(site).status == 200 and get(site, "answer").status == 200)
    # The Investigation card says it (#1462); with no number it can read it by, the list.
    home = read(get(site).body)
    cards = home.all("section", id="investigation")
    said = [q.text for q in (cards[0] if cards else home.one("ul", "invs").one("li")).all("p")]
    check("the investigation is said, with no question nobody asked",
          any("why is it slow" in q for q in said) == (field != "question") and "5" not in said, said)


@pytest.mark.parametrize("text", ['{"n": 1, "question": "why is', "", "[1]", "null"])
def test_a_hunt_json_that_does_not_load_is_said_on_the_start_page(project, text):
    """#580: a hunt.json that does not load read as no investigation on the
    start page. Now the page says the file does not load, where the
    investigations are, or the board where they are not."""
    project.ready().traces().report().hunt(1, "why is it slow", "open", reports=3, current=True)
    (project.root / ".echolot" / "hunt.json").write_text(text, encoding="utf-8")
    site = site_of(project)
    reply = get(site)
    check("the start page is drawn", reply.status == 200, reply.body[:300])
    home = read(reply.body)
    body = home.one("div", "dash-grid").text
    check("and says the file does not load", ".echolot/hunt.json does not load" in body
          and "the open investigation is unknown" in body, body)
    warned = home.one("section", id="board").one("div", "bd-warn").text
    check("on the board, above its lanes, where no card of investigations says it (#1516)",
          ".echolot/hunt.json does not load" in warned and body.count(".echolot/hunt.json does not load") == 1, warned)
    for page in HUNT_PAGES[1:]:
        check(f"/{page} is drawn", get(site, page).status != 500)


@pytest.mark.parametrize("state", sorted(STATES))
def test_an_investigations_page_in_each_state(project, demo_report, state):
    """Every investigation has a page, whatever it came to: the answer with
    its causes, the text it was closed with, the rounds so far of one still
    open, the rounds of one that was left."""
    says, link = STATES[state]
    hunt, reports = fx.states(demo_report)[state]
    project.ready().investigation(hunt, reports)
    site = site_of(project)
    last, numbered = get(site, "answer"), get(site, f"hunt/{fx.N}/answer")
    check("the last one and the one by its number are the same page", last.status == 200 and last.body == numbered.body,
          (last.status, numbered.status))
    page = read(last.body)
    check("it says its state first", page.one("p", "pg-sub").all("span")[0].text == says, page.one("p", "pg-sub").all("span")[0].text)
    steps = ways(page)
    check("the answer is a step of the path, and this page is it", [a.text for a in steps] == ["Overview", "Agent's answer"]
          and [a.attrs.get("aria-current") for a in steps] == [None, "page"], [a.text for a in steps])
    # What `echolot hunt --show --html` writes, and the path to the other pages.
    # The served page says its moments in local time, with the zone (#734).
    on_disk = answer_page.render(hunt, reports, again=main_mod._check_again_line(project.root, site.config, hunt, reports),
                                 local_time=True)
    served = NOTE.sub("", BUTTON.sub(r"\1\2", STEPS_NAV.sub("", last.body))).replace(kit.SERVED, kit._POLICY)
    check("but for the path, the button, what a served page may do and its clock, it is the page hunt --show --html writes",
          served == on_disk)
    first = read(get(site).body)
    if state.startswith("open"):
        # Open, the start page is the investigation's, and its head leads to its page (#1504, #1462, #1698).
        go = first.one("a", id="dash-go")
        check("the start page's link leads to the investigation's page", go.text.strip() == "Open the investigation"
              and go.attrs["href"] == f"/{site.token}/hunt/{fx.N}/answer", go.text)
    else:
        check("ended, the start page has no card of it: the rail leads to it",
              not first.all("ul", "invs") and item(first, "Agent's answer").attrs["href"] == f"/{site.token}/answer")
    if state in ("many", "one", "text"):
        check("with the line that checks the app again", fx.AGAIN in page.text, page.text[-400:])


def test_the_answer_is_drawn_when_asked_for_and_not_read_from_disk(project, demo_report):
    states = fx.states(demo_report)
    hunt, reports = states["open"]
    project.ready().investigation(hunt, reports)
    stale = project.root / ".echolot" / "hunts" / str(fx.N) / "answer.html"
    stale.write_text("<p>a page written while it was open</p>", encoding="utf-8")
    site = site_of(project)
    body = get(site, "answer").body
    check("the page is drawn, not the file", "a page written while it was open" not in body and "Investigation in progress" in body)
    project.investigation(*states["many"])
    body = get(site, "answer").body
    check("the investigation closed: the answer takes the page's place at once", "Investigation finished" in body
          and read(body).all("article", "cause"), body[:200])
    check("the file on disk is as it was", stale.read_text(encoding="utf-8") == "<p>a page written while it was open</p>")


def test_which_investigation_the_step_leads_to(project, demo_report):
    states = fx.states(demo_report)
    project.ready()
    site = site_of(project)
    check("no investigation: no step to follow, and the address says there is none",
          "Agent's answer" not in [a.text for a in ways(read(get(site).body))]
          and get(site, "answer").status == 404 and "No investigation yet" in get(site, "answer").body)
    check("a number no investigation has", get(site, "hunt/7/answer").status == 404
          and "No such investigation" in get(site, "hunt/7/answer").body)
    old, old_reports = states["text"]
    project.investigation({**old, "n": 1}, old_reports, current=False)
    project.investigation(*states["open"]).report()
    steps = ways(read(get(site).body))
    check("Overview, Report, Agent's answer", [a.text for a in steps] == ["Overview", "Report", "Agent's answer"]
          and steps[2].attrs["href"] == f"/{site.token}/answer")
    newest = read(get(site, "answer").body)
    check("the step is the newest investigation, open or not", newest.one("p", "pg-sub").all("span")[0].text == "Investigation in progress")
    earlier = read(get(site, "hunt/1/answer").body)
    check("an earlier one has its page, and no step is it", earlier.one("p", "pg-sub").all("span")[0].text == "Investigation finished"
          and [a.attrs.get("aria-current") for a in ways(earlier)] == [None, None, None])
    report = read(get(site, "report").body)
    check("the report leads on to it", [a.text for a in ways(report)] == ["Overview", "Report", "Agent's answer"])


# --- the pages themselves ---------------------------------------------------------------------

def test_a_name_from_the_project_cannot_become_markup(project):
    nasty = '"><script src=x></script><img onerror=alert(1)>`</code>'
    project.app().agents().doctor().traces().report()
    project.config(ANCHORS.replace("adb shell am start -W -n com.example.app/.MainActivity",
                                   "echo '<script>alert(1)</script>' `x`"))
    project.hunt(1, nasty, "open", current=True, conclusion=nasty)
    body = get(site_of(project)).body
    page = read(body)
    check("one script and one style, the page's own", len(page.all("script")) == 2 and len(page.all("style")) == 1
          and not page.all("img"))
    check("the names are there as text", nasty in page.one("section", id="investigation").text
          and "<script>alert(1)</script>" in setting(page, "How it runs on the phone").text)


def test_ids_are_unique_and_the_page_is_light_dark_and_a_phones(project):
    project.ready().traces().report().hunt(1, "why", reports=2)
    page = start(project)
    ids = [n.attrs["id"] for n in page.walk() if "id" in n.attrs]
    check("no id twice", len(ids) == len(set(ids)), sorted(i for i in set(ids) if ids.count(i) > 1))
    check("the viewport is the device's", page.one("meta", name="viewport").attrs["content"].startswith("width=device-width"))
    check("both schemes are announced", page.one("meta", name="color-scheme").attrs["content"] == "light dark")
    check("the language is said", page.one("html").attrs["lang"] == "en")
    check("one headline", len(page.all("h1")) == 1)


def test_the_start_pages_own_styles_keep_to_the_tokens_and_to_themselves():
    css = kit.asset("start.css")
    literal = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(")
    check("no colour of its own", not literal.search(css), literal.findall(css))
    check("nothing is fetched by it", not any(word in css for word in ("url(", "@import", "@font-face")))
    mine = set(re.findall(r"\.([a-z][a-z0-9-]*)", re.sub(r"/\*.*?\*/", "", css, flags=re.S)))
    shared = "".join(kit.asset(n) for n in ("base.css", "tiles.css", "picks.css", "report.css", "answer.css"))
    theirs = set(re.findall(r"\.([a-z][a-z0-9-]*)", re.sub(r"/\*.*?\*/", "", shared, flags=re.S)))
    # A class the start page styles and another sheet styles too is one it
    # means to build on (`mo` is the page's motion, on the root, `beating`
    # the loop of a page that waits, `i` a drawn icon, `h2` a heading,
    # which a card sets at a card title's size, and `st` a pill, which a
    # figure sets without its icon's room, and `level` the two columns
    # that end level, which `base.js` sets on either page); any other
    # meeting of the two is an accident. The answer's own sheet is never in
    # the same page, and is held to the same: a name means one thing in the
    # package.
    meant = {"page", "ico", "rowf", "mo", "beating", "i", "h2", "st", "level"} & mine
    check("no class of it is another sheet's by accident", not (mine & theirs) - meant, sorted((mine & theirs) - meant))
    check("the tokens are the shared ones", not _blocks(css, ":root {"))


def test_the_pieces_are_written_into_the_page_in_order(project):
    body = get(site_of(project.ready())).body
    at = [body.index(kit.asset(n)) for n in start_page.CSS + start_page.JS]
    check("each in whole, in the order named", at == sorted(at))
    check("and they are inside the package", all((PAGES / n).is_file() for n in start_page.CSS + start_page.JS))


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not here to parse the script")
def test_the_script_parses():
    done = subprocess.run(["node", "--check", str(PAGES / "start.js")], capture_output=True, text=True)
    check("start.js is JavaScript", done.returncode == 0, done.stderr)


def test_what_a_reader_gets_with_script_switched_off(project):
    site = site_of(project.ready())
    page = read(get(site).body)
    form = page.one("form", id="check-form")
    go = page.one("button", id="check-go")
    check("the button is a form's, the head's: a press is sent as it is", form.attrs["method"] == "post"
          and form.attrs["action"] == f"/{site.token}/check" and go.attrs["type"] == "submit"
          and go.attrs["form"] == "check-form")
    check("with what it is about written into it", form.one("input", type="hidden").attrs == {
        "type": "hidden", "name": "what", "value": "record:coldStart"})
    check("and the number of launches is its field, checked by the browser before a press is sent",
          form.one("input", id="launches").attrs["type"] == "number" and "required" in form.one("input", id="launches").attrs)
    needs = [n for n in page.walk() if "needs-js" in (n.attrs.get("class") or "").split()]
    check("nothing on the page needs script but the switch of the theme and the sound at the end of a run, which"
          " are not shown without it", [n.attrs.get("id") for n in needs] == ["theme", "sound"], [n.tag for n in needs])
    check("Refresh is a link, and with no report there is nothing else to open",
          not page.all("a", "btn") and page.one("a", "rd-again").attrs["aria-label"] == "Refresh",
          {a.text for a in page.all("a", "btn")})
    check("a page that shows no run does not load itself again", "http-equiv=\"refresh\"" not in get(site).body)
    check("and All settings opens by its address, which shows it with script off as well",
          page.one("a", id="settings-at").attrs["href"].endswith("#settings") and page.one("div", id="settings").one("a", "dr-x")
          .attrs["href"] == "#settings-at")


@pytest.mark.parametrize("lang, sub, said", [
    ("en", "What needs attention first", "checks, what needs attention first. Each says"),
    ("ru", "Сначала то, что требует внимания", "проверок, сначала то, что требует внимания. Каждая говорит"),
])
def test_the_reports_checks_card_says_what_needs_attention_first_as_the_start_page_does(project, lang, sub, said):
    """The served report's Checks card and its Details say what comes first in
    the start page's words, "needs attention" / «требует внимания», and no
    catalog says that a check needs or waits for the reader."""
    project.ready().traces().report()
    card = read(get(site_of(project), "report", Cookie=f"{i18n.COOKIE}={lang}").body).one("article", "sum")
    check("the card's line under its title", card.one("p", "t-sub").text == sub, card.one("p", "t-sub").text)
    details = card.one("details", "foot").all("p")[0].text
    check("and its Details, in the same words", said in details, details)
    left = {(path.name, hit) for path in sorted((PAGES / "locales").glob("*.json"))
            for hit in ("требуют вас", "ждёт вас", "need you", "wait for you")
            if hit in path.read_text(encoding="utf-8")}
    check("no catalog says a check needs or waits for the reader", not left, sorted(left))


# --- the command ------------------------------------------------------------------------------

def serve(project: Project, monkeypatch, capsys, *, opener=None, port=None, open_browser=True, stop=None):
    """`ui.serve` up to the moment it would wait: Ctrl-C comes at once."""
    seen = {}

    def forever(self, poll_interval=0.5):
        seen["site"] = self.site
        if stop:
            stop(self)
        raise KeyboardInterrupt
    monkeypatch.setattr(ui.Server, "serve_forever", forever)
    code = ui.serve(project.root, "echolot.yml", port=port, open_browser=open_browser,
                    opener=opener or (lambda url: True))
    out, err = capsys.readouterr()
    return code, out, err, seen.get("site")


def test_it_opens_the_browser_on_the_address_and_leaves_cleanly_on_ctrl_c(project, monkeypatch, capsys):
    project.ready()
    opened = []
    code, out, err, site = serve(project, monkeypatch, capsys, opener=lambda url: opened.append(url) or True)
    check("exit 0 after Ctrl-C", code == 0, (code, err))
    check("the address is what it prints, alone on stdout", out == site.address + "\n", out)
    check("and what the browser is opened with, token included", opened == [site.address]
          and re.fullmatch(rf"http://127\.0\.0\.1:{site.port}/[A-Za-z0-9_-]{{32,}}/", site.address), opened)
    check("it says how to stop, and that it stopped", "Ctrl-C stops it" in err and "echolot ui stopped." in err, err)
    with socket.socket() as probe:
        probe.bind((ui.HOST, site.port))
    check("the port is free again", True)


def test_no_open_prints_the_address_and_leaves_the_browser_alone(project, monkeypatch, capsys):
    project.ready()
    opened = []
    code, out, err, site = serve(project, monkeypatch, capsys, opener=opened.append, open_browser=False)
    check("not opened", code == 0 and opened == [])
    check("the address is printed", out.strip() == site.address and "No browser" not in err, (out, err))


@pytest.mark.parametrize("opener", ["says no", "raises"])
def test_a_browser_that_cannot_be_opened(project, monkeypatch, capsys, opener):
    project.ready()

    def refuse(url):
        if opener == "raises":
            raise webbrowser.Error("no runnable browser")
        return False
    code, out, err, site = serve(project, monkeypatch, capsys, opener=refuse)
    check("the server runs all the same", code == 0 and site is not None)
    check("the address is on stdout", out.strip() == site.address, out)
    check("and the terminal says to open it by hand", "No browser could be opened from here: open the address above yourself." in err, err)


def test_a_port_can_be_named(project, monkeypatch, capsys):
    project.ready()
    with socket.socket() as probe:
        probe.bind((ui.HOST, 0))
        free = probe.getsockname()[1]
    code, out, _, site = serve(project, monkeypatch, capsys, port=free)
    check("it listens there", code == 0 and site.port == free and f":{free}/" in out, (site.port, free))


def test_a_port_that_is_taken(project, monkeypatch, capsys):
    project.ready()
    with running(project) as first:
        taken = first.site.port
        code, out, err, site = serve(project, monkeypatch, capsys, port=taken)
        check("refused with exit 2, before anything is printed or opened", code == 2 and out == "" and site is None, (code, out))
        check("and says what to do", f"port {taken} on 127.0.0.1 is taken" in err and "Leave --port out" in err, err)
        status, _, _ = ask(first, f"/{first.site.token}/")
        check("the first server is untouched", status == 200)


def test_two_servers_at_once(project, tmp_path_factory):
    project.ready().report()
    other = Project(tmp_path_factory.mktemp("other")).app().config(BENCHMARK).agents()
    with running(project) as one, running(other) as two:
        check("each on its own port, with its own token", one.site.port != two.site.port and one.site.token != two.site.token)
        a = ask(one, f"/{one.site.token}/report")
        b = ask(two, f"/{two.site.token}/")
        check("each shows its own project", a[0] == 200 and "What echolot checked" in a[2] and b[0] == 200
              and "startup" in read(b[2]).one("span", "crumb").text)
        check("neither takes the other's token", ask(one, f"/{two.site.token}/")[0] == 403
              and ask(two, f"/{one.site.token}/")[0] == 403)
        check("nor a request named for the other", ask(one, f"/{one.site.token}/", host=two.site.host)[0] == 403)


def test_the_command_line(project, monkeypatch, capsys):
    project.ready()
    seen = {}

    def serve_double(root, config, **kw):
        seen.update(root=root, config=config, **kw)
        return 0
    monkeypatch.setattr(ui, "serve", serve_double)
    check("echolot ui", main_mod.main(["ui"]) == 0 and seen["root"] == project.root and seen["port"] is None
          and seen["open_browser"] is True, seen)
    check("the config is the project's", Path(seen["config"]) == project.root / "echolot.yml")
    main_mod.main(["ui", "--port", "8123", "--no-open"])
    check("--port and --no-open", seen["port"] == 8123 and seen["open_browser"] is False, seen)
    capsys.readouterr()
    for bad in ("0", "70000", "http", "-1"):
        with pytest.raises(SystemExit) as stopped:
            main_mod.main(["ui", "--port", bad])
        check(f"--port {bad} is no port", stopped.value.code == 2 and "port" in capsys.readouterr().err)
    with pytest.raises(SystemExit):
        main_mod.main(["ui", "--help"])
    said = capsys.readouterr().out
    flat = " ".join(said.split())
    check("the help says what it is, what its button runs and what it will not do", "127.0.0.1" in said
          and "--no-open" in said and "`collect`, `analyze --html`" in flat and "as the commands they are" in flat
          and "Reading a page writes nothing" in flat, said)


def test_the_command_through_main_runs_until_ctrl_c(project, monkeypatch, capsys):
    project.ready().report()
    asked = {}

    def forever(self, poll_interval=0.5):
        asked["reply"] = ui.answer(self.site, "GET", f"/{self.site.token}/report", {"Host": self.site.host})
        raise KeyboardInterrupt
    monkeypatch.setattr(ui.Server, "serve_forever", forever)
    monkeypatch.setattr(webbrowser, "open", lambda url: True)
    code = main_mod.main(["ui", "--no-open"])
    out = capsys.readouterr().out
    check("exit 0, the address printed", code == 0 and re.fullmatch(r"http://127\.0\.0\.1:\d+/[\w-]+/\n", out), out)
    check("and while it ran, it served this project's report", asked["reply"].status == 200
          and "What echolot checked" in asked["reply"].body)


@pytest.mark.skipif(os.name != "posix", reason="Ctrl-C is sent as SIGINT")
def test_ctrl_c_ends_the_real_process_with_exit_0(project):
    """The whole command as a process: it prints its address, answers, and
    leaves on Ctrl-C with exit 0 while a connection is still held open."""
    project.app().config().agents().doctor()
    # `python -m echolot ui`, with Ctrl-C as a terminal delivers it (`support.CTRL_C`).
    run = f"{support.CTRL_C}; import runpy; runpy.run_module('echolot', run_name='__main__', alter_sys=True)"
    proc = subprocess.Popen([sys.executable, "-c", run, "ui", "--no-open"], cwd=project.root,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env={**os.environ, "ECHOLOT_NO_RECORD": "1", "PYTHONPATH": str(ROOT)})
    try:
        address = proc.stdout.readline().strip()
        check("the first line of stdout is the address", re.fullmatch(r"http://127\.0\.0\.1:\d+/[\w-]{32,}/", address), address)
        port = int(address.split(":")[2].split("/")[0])
        conn = http.client.HTTPConnection(ui.HOST, port, timeout=10)
        conn.request("GET", "/")
        check("it answers, and refuses a request without the token", conn.getresponse().status == 403)
        conn.close()
        idle = socket.create_connection((ui.HOST, port))    # a browser's spare connection, saying nothing
        proc.send_signal(signal.SIGINT)
        code = proc.wait(timeout=30)
        idle.close()
    finally:
        if proc.poll() is None:
            proc.kill()
    err = proc.stderr.read()
    check("exit 0", code == 0, (code, err[-300:]))
    check("it said that it stopped, and no traceback", "echolot ui stopped." in err and "Traceback" not in err, err[-300:])
    check("and wrote nothing", not (project.root / ".echolot" / "log" / "collect.json").exists()
          and sorted(p.name for p in (project.root / ".echolot").iterdir()) == ["hosts.json", "log"])


def test_it_is_among_the_commands_a_person_types():
    said = main_mod.build_parser().format_help()
    yours = said.split("Yours:")[1].split("The pipeline:")[0]
    check("listed under Yours, after status", re.search(r"status\s.*\n\s+ui\s+a page in the browser", yours), yours)
    check("and it has its place in the order", "ui" in main_mod.ORDER)


# --- the small things of #556 ------------------------------------------------------

@pytest.mark.parametrize("command", [["ui", "--no-open"], ["status"], ["status", "--next"]])
def test_a_config_named_and_not_there_stops_as_analyze_stops(command, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    served = []
    monkeypatch.setattr(ui, "serve", lambda *a, **kw: served.append(a) or 0)
    out, err = io.StringIO(), io.StringIO()
    with recorder.isolated(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main_mod.main([*command, "-c", str(tmp_path / "nope" / "echolot.yml")])
    check("exit 2, nothing served, nothing about the working directory",
          code == 2 and not served and out.getvalue() == "", (code, served, out.getvalue()))
    check("the error is analyze's", err.getvalue().strip()
          == f"error: config not found: {(tmp_path / 'nope' / 'echolot.yml').resolve()}", err.getvalue())


def test_a_first_visit_leaves_the_terminal_that_runs_the_page_quiet(project, monkeypatch, capsys):
    """`echolot ui` hands its pages the config by its full path, there or not. Before setup there is
    none, and every start page printed "error: config not found" on the terminal beside it, while the
    page rightly offered Set it up. The page reads what `echolot` says of a project not set up yet."""
    project.app()
    pages = []

    def forever(self, poll_interval=0.5):
        pages.extend(get(self.site) for _ in range(2))
        raise KeyboardInterrupt
    monkeypatch.setattr(ui.Server, "serve_forever", forever)
    with recorder.isolated():
        code = main_mod.main(["ui", "--no-open"])
    out, err = capsys.readouterr()
    check("two start pages, of a project with no config", code == 0 and [p.status for p in pages] == [200, 200]
          and not (project.root / "echolot.yml").exists(), (code, [p.status for p in pages]))
    check("the terminal says where the page is and how to stop it, and nothing else",
          [line for line in err.splitlines() if line.strip()]
          == [f"echolot ui shows {project.root.resolve()}. Ctrl-C stops it.", "echolot ui stopped."], err)
    page = read(pages[-1].body)
    check("the page has `echolot`'s own line on the config", "config: none — no echolot.yml here" in page.text,
          page.text[:400])
