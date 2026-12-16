#!/usr/bin/env python3
"""The two steps of the action that reach GitHub, against a stand-in for it.

`ci.py baseline` and `ci.py comment` talk to GitHub's REST API through the
small client in action/ci.py. tests/test_action.py hands the logic above that
client a table of answers; here the client itself runs, through `ci.main` as a
step calls it, with the variables a runner sets, against a local HTTP server
that answers as GitHub does and keeps every request it was sent (#1827). What
it holds: the job's token goes to the API and never to the storage an
artifact's archive redirects to, an HTTP error is a warning and never fails
the step, and the comment is posted once and then edited.
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

_spec = importlib.util.spec_from_file_location("echolot_action_ci_github",
                                               ROOT / "action" / "ci.py")
ci = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = ci
_spec.loader.exec_module(ci)

TOKEN = "ghs_stand_in"
RUNS = "/repos/o/r/actions/workflows/nightly.yml/runs"


class StandIn:
    """What the server answers, and what it was asked.

    `routes` maps a method and a path, without its query, to a status and a
    body: bytes as they are, anything else as JSON. `redirects` maps a path to
    the path it sends the client on to. The comments of pull request 7 are
    kept, so that a POST is seen by the next GET.
    """

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], tuple[int, Any]] = {}
        self.redirects: dict[str, str] = {}
        self.comments: list[dict[str, Any]] = []
        self.asked: list[dict[str, Any]] = []
        self.url = ""

    def answer(self, method: str, path: str, query: dict, body: bytes) -> tuple[int, Any, dict]:
        if path in self.redirects:
            return 302, b"", {"Location": self.url + self.redirects[path]}
        if path == "/repos/o/r/issues/7/comments" and (method, path) not in self.routes:
            if method == "GET":
                page = int(query.get("page", ["1"])[0])
                return 200, self.comments[(page - 1) * 100:page * 100], {}
            self.comments.append({"id": 900 + len(self.comments),
                                  "body": json.loads(body)["body"]})
            return 201, self.comments[-1], {}
        if method == "PATCH" and path.startswith("/repos/o/r/issues/comments/"):
            mine = next(c for c in self.comments if str(c["id"]) == path.rsplit("/", 1)[1])
            mine["body"] = json.loads(body)["body"]
            return 200, mine, {}
        return (*self.routes.get((method, path), (404, {"message": "Not Found"})), {})


@pytest.fixture
def github(monkeypatch) -> StandIn:
    """The stand-in, serving on a port of its own, with the variables a runner
    sets pointed at it."""
    stand_in = StandIn()

    class Handler(BaseHTTPRequestHandler):
        def _serve(self) -> None:
            parts = urlsplit(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            stand_in.asked.append({"method": self.command, "path": parts.path,
                                   "query": parts.query,
                                   "authorization": self.headers.get("Authorization")})
            status, data, headers = stand_in.answer(self.command, parts.path,
                                                    parse_qs(parts.query), body)
            raw = data if isinstance(data, bytes) else json.dumps(data).encode()
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_PATCH = _serve

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    stand_in.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    # A proxy the machine running the tests has would take the requests away
    # from the stand-in.
    for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY",
                 "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("GITHUB_API_URL", stand_in.url)
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_RUN_ID", "10")
    monkeypatch.setenv("GITHUB_WORKFLOW_REF", "o/r/.github/workflows/nightly.yml@refs/heads/main")
    yield stand_in
    server.shutdown()
    server.server_close()


def _outputs(path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines())


def _archive(**files: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


# --- ci.py baseline ---------------------------------------------------------

def test_the_baseline_step_fetches_the_report_with_the_token_and_the_archive_without(
        github: StandIn, tmp_path: Path, monkeypatch) -> None:
    report = json.dumps({"detectors": [], "scenario": "coldStart"}).encode()
    github.routes[("GET", RUNS)] = (200, {"workflow_runs": [
        {"id": 10, "event": "push"},
        {"id": 6, "event": "schedule", "run_number": 41, "html_url": "https://example/runs/6"},
    ]})
    github.routes[("GET", "/repos/o/r/actions/runs/6/artifacts")] = (200, {"artifacts": [
        {"name": "echolot-report", "expired": False,
         "archive_download_url": f"{github.url}/repos/o/r/actions/artifacts/66/zip"},
    ]})
    github.redirects["/repos/o/r/actions/artifacts/66/zip"] = "/storage/66.zip?sig=signed"
    github.routes[("GET", "/storage/66.zip")] = (200, _archive(**{"report.json": report}))
    outputs = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(outputs))
    dest = tmp_path / "baseline"

    code = ci.main(["baseline", "--artifact", "echolot-report", "--branch", "main",
                    "--dest", str(dest)])
    check("the step passes", code == 0)
    check("and keeps the report the run kept", (dest / "report.json").read_bytes() == report)
    said = _outputs(outputs)
    check("the outputs name it, and the run it came from",
          said == {"path": str(dest / "report.json"), "run": "41",
                   "url": "https://example/runs/6", "note": ""}, said)

    asked = [(a["method"], a["path"], a["authorization"]) for a in github.asked]
    check("the workflow is the one the job runs, named by its file, on the branch, "
          "successful runs only",
          github.asked[0]["path"] == RUNS
          and {"branch": ["main"], "status": ["success"]}.items()
          <= parse_qs(github.asked[0]["query"]).items(), github.asked[0])
    check("the API is asked with the job's token, the archive's redirect followed",
          asked[:3] == [("GET", RUNS, f"Bearer {TOKEN}"),
                        ("GET", "/repos/o/r/actions/runs/6/artifacts", f"Bearer {TOKEN}"),
                        ("GET", "/repos/o/r/actions/artifacts/66/zip", f"Bearer {TOKEN}")],
          asked)
    check("and the storage it leads to never sees the token",
          asked[3:] == [("GET", "/storage/66.zip", None)], asked)


def test_a_refusal_is_a_warning_and_the_step_passes_with_no_baseline(
        github: StandIn, tmp_path: Path, monkeypatch, capsys) -> None:
    github.routes[("GET", RUNS)] = (403, {"message": "Resource not accessible by integration"})
    outputs = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(outputs))

    code = ci.main(["baseline", "--artifact", "echolot-report", "--branch", "main",
                    "--dest", str(tmp_path / "baseline")])
    out = capsys.readouterr().out
    check("the step passes", code == 0, out)
    check("with an annotation that says what the token needs",
          "::warning title=echolot::the token may not read this repository's runs (403" in out
          and "it needs `actions: read`" in out, out)
    said = _outputs(outputs)
    check("and no baseline", said.get("path") == "" and "actions: read" in said.get("note", ""),
          said)
    check("nothing was fetched past the refusal", len(github.asked) == 1, github.asked)


def test_an_archive_that_is_no_zip_is_passed_over_for_the_run_before(
        github: StandIn, tmp_path: Path, monkeypatch, capsys) -> None:
    report = b'{"detectors": []}'
    github.routes[("GET", RUNS)] = (200, {"workflow_runs": [
        {"id": 8, "event": "push", "run_number": 43, "html_url": "u/8"},
        {"id": 7, "event": "push", "run_number": 42, "html_url": "u/7"},
    ]})
    for run in (8, 7):
        github.routes[("GET", f"/repos/o/r/actions/runs/{run}/artifacts")] = (200, {"artifacts": [
            {"name": "echolot-report", "expired": False,
             "archive_download_url": f"{github.url}/storage/{run}.zip"}]})
    github.routes[("GET", "/storage/8.zip")] = (200, b"<html>not an archive</html>")
    github.routes[("GET", "/storage/7.zip")] = (200, _archive(**{"report.json": report}))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "outputs"))

    code = ci.main(["baseline", "--artifact", "echolot-report", "--branch", "main",
                    "--dest", str(tmp_path / "baseline")])
    out = capsys.readouterr().out
    check("the step passes, with a warning for the archive",
          code == 0 and "run 8: its `echolot-report` is not a zip archive; passed over" in out,
          out)
    check("and the run before it is the baseline",
          _outputs(tmp_path / "outputs")["run"] == "42"
          and (tmp_path / "baseline" / "report.json").read_bytes() == report)


# --- ci.py comment ----------------------------------------------------------

def _comment(out: Path, pr: str = "7") -> int:
    return ci.main(["comment", "--out", str(out), "--artifact", "echolot-report",
                    "--branch", "main", "--note", "no run of `nightly.yml` on `main` has "
                    "succeeded yet", "--pr", pr])


def test_the_comment_is_posted_once_and_edited_on_the_next_push(
        github: StandIn, tmp_path: Path, capsys) -> None:
    github.comments.append({"id": 1, "body": "a person's comment"})
    out = tmp_path / "out"
    out.mkdir()
    (out / "report.md").write_text("# Marker Report\n")

    first = _comment(out)
    (out / "comparison.md").write_text("# Comparison\n")
    second = _comment(out)
    said = capsys.readouterr().out
    check("both calls pass", first == second == 0, said)
    check("one posted, then the same one edited",
          "Comment posted on #7." in said and "Comment updated on #7." in said, said)

    mine = [c for c in github.comments if ci.marker("echolot-report") in c["body"]]
    check("the pull request holds one comment of the action's, beside the person's",
          len(github.comments) == 2 and len(mine) == 1, github.comments)
    check("and it says what the last push compared",
          "# Comparison" in mine[0]["body"] and "Nothing to compare against" not in mine[0]["body"],
          mine[0]["body"])
    writes = [(a["method"], a["path"], a["authorization"]) for a in github.asked
              if a["method"] != "GET"]
    check("written with the job's token",
          writes == [("POST", "/repos/o/r/issues/7/comments", f"Bearer {TOKEN}"),
                     ("PATCH", f"/repos/o/r/issues/comments/{mine[0]['id']}",
                      f"Bearer {TOKEN}")], writes)


def test_a_comment_refused_or_off_a_pull_request_is_a_warning(
        github: StandIn, tmp_path: Path, capsys) -> None:
    out = tmp_path / "out"
    out.mkdir()
    check("no pull request: nothing asked", _comment(out, pr="") == 0 and github.asked == [],
          github.asked)
    check("and the annotation says so",
          "this run is not on a pull request; nothing posted" in capsys.readouterr().out)

    github.routes[("POST", "/repos/o/r/issues/7/comments")] = (
        403, {"message": "Resource not accessible by integration"})
    code = _comment(out)
    said = capsys.readouterr().out
    check("a token that may not write: the step passes, with a warning",
          code == 0 and "the comment could not be posted (403" in said
          and "`pull-requests: write`" in said, said)
