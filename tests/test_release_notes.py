#!/usr/bin/env python3
"""The labels a pull request gets, and the sections of the notes they lead to.

A release's notes are grouped by label (.github/release.yml), and the labels
are set when the release's tag is pushed, by the `labels` job of
.github/workflows/publish.yml, from the type each merged pull request's title
opens with or, when it opens with none, from the issues it closes. Both halves run only on GitHub, and only on a release tag, which
cannot be taken back. So the program the job runs is read out of the workflow
and run here, against a stand-in for `gh` that answers from a table and
writes down what it was asked to change.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "publish.yml"
RELEASE = ROOT / ".github" / "release.yml"
API = "repos/owner/repo"
TAG = "v0.2.0"

# The stand-in answers a read with what the table holds for its path, as the
# one page of it when the read asks for every page, and writes a change down
# instead of making it.
FAKE_GH = """\
#!{python}
import json, os, sys
args = sys.argv[1:]
if "-X" in args:
    with open(os.environ["FAKE_GH_LOG"], "a") as log:
        log.write(json.dumps(args) + "\\n")
    print("[]")
    sys.exit(0)
table = json.load(open(os.environ["FAKE_GH_STATE"]))
if args[-1] not in table:
    sys.exit(f"the stand-in for gh does not know: {{args}}")
print(json.dumps([table[args[-1]]] if "--slurp" in args else table[args[-1]]))
"""


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _program() -> str:
    """The python the job runs, read out of the workflow rather than copied."""
    steps = _workflow()["jobs"]["labels"]["steps"]
    body = re.search(r"<<'PY'\n(.*?)\n *PY\s*$", steps[0]["run"], re.S)
    assert body, "the labelling step is no longer a `python3 - <<'PY'` heredoc"
    return textwrap.dedent(body.group(1))


def _kinds() -> dict[str, str]:
    """The program's KINDS table, the type of a title and its label."""
    scope: dict = {}
    table = re.search(r"^KINDS = \{.*?^\}", _program(), re.S | re.M)
    assert table, "the program no longer declares KINDS"
    exec(table.group(0), scope)
    return scope["KINDS"]


def _release(tag: str, at: str, draft: bool = False) -> dict:
    return {"tag_name": tag, "created_at": at, "draft": draft}


def _pull(number: int, title: str, labels=(), merged: bool = True) -> dict:
    return {"number": number, "title": title,
            "labels": [{"name": name} for name in labels],
            "merged_at": "2026-11-20T10:00:00Z" if merged else None}


def _closes(*issues: tuple[int, list[str]]) -> dict:
    """GraphQL's answer for a pull request that closes these issues, each with its labels."""
    nodes = [{"number": number, "labels": {"nodes": [{"name": name} for name in labels]}}
             for number, labels in issues]
    return {"data": {"repository": {"pullRequest": {
        "closingIssuesReferences": {"nodes": nodes}}}}}


def _table(commits: dict, files: dict | None = None, releases=None,
           contains: dict | None = None, previous: str = "v0.1.0",
           closing: dict | None = None) -> dict:
    """What GitHub answers about a repository whose tag TAG was just pushed.

    `commits` maps each commit since `previous` to the pull requests GitHub
    says it belongs to, `files` a pull request to the files it changed,
    `contains` a release to how TAG compares with it, and `closing` a pull
    request to the issues it closes, as (number, labels). The GraphQL read
    ends with the pull request's number, which is what the stand-in keys on.
    """
    releases = [_release("v0.1.0", "2026-11-01T10:00:00Z")] if releases is None else releases
    contains = {"v0.1.0": "ahead"} if contains is None else contains
    table = {f"{API}/releases?per_page=100": releases,
             f"{API}/compare/{previous}...{TAG}?per_page=100":
                 {"commits": [{"sha": sha} for sha in commits]}}
    for tag, status in contains.items():
        table[f"{API}/compare/{tag}...{TAG}?per_page=1"] = {"status": status}
    for sha, pulls in commits.items():
        table[f"{API}/commits/{sha}/pulls"] = pulls
        for pull in pulls:
            table[f"{API}/pulls/{pull['number']}/files?per_page=100"] = [
                {"filename": name} for name in (files or {}).get(pull["number"], ())]
            table[f"number={pull['number']}"] = _closes(
                *(closing or {}).get(pull["number"], ()))
    return table


def _run(tmp_path: Path, table: dict):
    """Runs the job's program; returns how it ended, the changes, and its output."""
    run = Path(tempfile.mkdtemp(dir=tmp_path))   # a test may run it twice
    bin_dir = run / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH.format(python=sys.executable), encoding="utf-8")
    gh.chmod(0o755)
    state = run / "state.json"
    state.write_text(json.dumps(table), encoding="utf-8")
    log, output = run / "log", run / "output"
    done = subprocess.run(
        [sys.executable, "-"], input=_program(), capture_output=True, text=True,
        env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
             "FAKE_GH_STATE": str(state), "FAKE_GH_LOG": str(log),
             "GH_REPO": "owner/repo", "GITHUB_REF_NAME": TAG,
             "GITHUB_OUTPUT": str(output)},
    )
    changes = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return done, changes, output.read_text() if output.exists() else ""


def _label(tmp_path: Path, title: str, labels=(), files=(), closes=()) -> list[list[str]]:
    """Runs the program on a release that ships one pull request, #7; returns the changes."""
    return _label_and_log(tmp_path, title, labels, files, closes)[0]


def _label_and_log(tmp_path: Path, title: str, labels=(), files=(), closes=()):
    """The changes, and the line the log has for #7."""
    done, changes, _ = _run(tmp_path, _table({"a" * 40: [_pull(7, title, labels)]},
                                             files={7: files}, closing={7: closes}))
    assert done.returncode == 0, done.stderr
    line = [line for line in done.stdout.splitlines() if line.startswith("#7: ")]
    assert len(line) == 1, done.stdout
    return changes, line[0]


def _added(changes) -> set[str]:
    return {arg.removeprefix("labels[]=") for change in changes
            if change[2] == "POST" for arg in change if arg.startswith("labels[]=")}


def _removed(changes) -> set[str]:
    return {change[3].rsplit("/", 1)[1] for change in changes if change[2] == "DELETE"}


@pytest.mark.parametrize("title, label", [
    ("feat: a blind spot names what ran there", "enhancement"),
    ("fix(report): a whole count stays whole", "bug"),
    ("docs(readme): the quick start installs the plugin", "documentation"),
    ("build(deps): bump actions/checkout from 7.0.0 to 7.0.1", "maintenance"),
    ("ci!: one more job", "maintenance"),
    ("tests: the fixture names its device", "maintenance"),
])
def test_the_title_names_the_kind(tmp_path, title, label):
    assert _label(tmp_path, title) == [
        ["api", "-X", "POST", f"{API}/issues/7/labels", "-f", f"labels[]={label}"]]


def test_a_corrected_title_moves_the_pull_request(tmp_path):
    """From Features to Fixes, and dependabot's own labels stay."""
    changes = _label(tmp_path, "fix: it was a fix after all",
                     labels=["enhancement", "dependencies"])
    assert _added(changes) == {"bug"}
    assert _removed(changes) == {"enhancement"}


def test_the_title_says_where_the_kind_came_from(tmp_path):
    changes, line = _label_and_log(tmp_path, "fix: one")
    assert line == "#7: kind: bug, from the title; added: bug; removed: nothing"


def test_a_type_in_the_title_decides_over_the_issue_it_closes(tmp_path):
    """The title can be corrected up to the tag; the issue's label is a guess."""
    changes, line = _label_and_log(tmp_path, "feat: a new column",
                                   closes=[(12, ["bug"])])
    assert _added(changes) == {"enhancement"}
    assert "from the title" in line


def test_a_scoped_title_takes_the_kind_of_the_issue_it_closes(tmp_path):
    """The titles here open with a scope, and the issue already says the kind."""
    changes, line = _label_and_log(tmp_path, "pages: a link that moved still opens",
                                   closes=[(12, ["bug", "good first issue"])])
    assert changes == [
        ["api", "-X", "POST", f"{API}/issues/7/labels", "-f", "labels[]=bug"]]
    assert line == "#7: kind: bug, from issue #12; added: bug; removed: nothing"
    # A scope with an underscore is no type either.
    assert _added(_label(tmp_path, "frame_jank: one frame counted once",
                         closes=[(13, ["enhancement"])])) == {"enhancement"}


def test_issues_that_agree_give_their_kind_and_one_without_a_kind_has_no_say(tmp_path):
    changes, line = _label_and_log(tmp_path, "compare: two runs side by side",
                                   closes=[(14, ["enhancement"]), (12, ["enhancement"]),
                                           (13, ["question"])])
    assert _added(changes) == {"enhancement"}
    assert "from issues #12, #14" in line


def test_issues_that_disagree_leave_the_pull_request_as_it_is(tmp_path):
    """And the log says so, with each issue's kind, for a label put on by hand."""
    changes, line = _label_and_log(tmp_path, "scan: two things at once",
                                   closes=[(12, ["bug"]), (14, ["enhancement"])])
    assert changes == []
    assert line == ("#7: kind: none, the issues it closes disagree: #12 bug, "
                    "#14 enhancement; added: nothing; removed: nothing")
    # Two kinds on one issue is no answer either.
    assert _label(tmp_path, "scan: one", closes=[(12, ["bug", "maintenance"])]) == []


def test_no_type_and_no_kind_on_the_issues_leaves_the_pull_request_as_it_is(tmp_path):
    changes, line = _label_and_log(tmp_path, "report: an older title",
                                   closes=[(12, ["question"])])
    assert changes == []
    assert "kind: none, no type in the title, and no kind on an issue it closes" in line
    changes, line = _label_and_log(tmp_path, "Improve the help")
    assert changes == []
    assert "kind: none, no type in the title, and it closes no issue" in line
    # The type has to open the title, with its colon.
    assert _label(tmp_path, "a fix: in the middle") == []


def test_a_kind_already_on_a_pull_request_without_a_type_stays(tmp_path):
    """A label put on by hand, or by an earlier pass, outranks the issue's."""
    changes, line = _label_and_log(tmp_path, "report: an older title", labels=["bug"],
                                   closes=[(12, ["enhancement"])])
    assert changes == []
    assert "kind: bug, from a label already on it" in line


def test_a_label_already_there_is_not_set_again(tmp_path):
    assert _label(tmp_path, "fix: again", labels=["bug", "good first issue"]) == []


def test_a_change_to_a_detector_is_labelled_detector(tmp_path):
    changes = _label(tmp_path, "fix: counts a wait once",
                     files=["echolot/sql/detectors/monitor_contention.sql",
                            "tests/test_detectors.py"])
    assert _added(changes) == {"bug", "detector"}
    # One call for both.
    assert len(changes) == 1


def test_detector_is_never_taken_off(tmp_path):
    assert _label(tmp_path, "docs: what a detector reads",
                  labels=["detector", "documentation"],
                  files=["docs/detectors.md"]) == []


def test_each_pull_request_merged_since_the_previous_release_is_labelled_once(tmp_path):
    """Each commit names the pull request that merged it.

    A rebase merges one pull request as several commits, and a commit can
    also belong to a pull request still open; neither is labelled twice, nor
    at all for the open one.
    """
    feat, fix = _pull(3, "feat: one"), _pull(4, "fix: two")
    table = _table({"a" * 40: [feat], "b" * 40: [fix], "c" * 40: [fix],
                    "d" * 40: [_pull(9, "docs: still open", merged=False)],
                    "e" * 40: []})
    done, changes, output = _run(tmp_path, table)
    assert done.returncode == 0, done.stderr
    assert changes == [
        ["api", "-X", "POST", f"{API}/issues/3/labels", "-f", "labels[]=enhancement"],
        ["api", "-X", "POST", f"{API}/issues/4/labels", "-f", "labels[]=bug"]]
    assert "2 pull requests merged since v0.1.0" in done.stdout
    assert output == "previous=v0.1.0\n"


def test_the_range_starts_at_the_newest_release_this_tag_contains(tmp_path):
    """The start the notes of every release so far had, and `release` reuses it.

    0.18.1 was released from release/0.18 after 0.18.0, and 0.19.0 does not
    contain it: GitHub started the notes of 0.19.0 at 0.18.0. The list comes
    in any order, a draft is no release yet, and on a re-run this tag's own
    release may be there already. Each of those, taken for the start, would
    be a different tag.
    """
    releases = [
        _release("v0.0.9", "2026-10-01T10:00:00Z"),
        _release(TAG, "2026-11-20T10:00:00Z"),
        _release("v0.1.0", "2026-11-01T10:00:00Z"),
        _release("v0.3.0", "2026-11-25T10:00:00Z", draft=True),
        _release("v0.1.1", "2026-11-02T10:00:00Z"),
    ]
    contains = {"v0.0.9": "ahead", TAG: "identical", "v0.1.0": "ahead",
                "v0.3.0": "ahead", "v0.1.1": "diverged"}
    done, changes, output = _run(tmp_path, _table({"a" * 40: [_pull(7, "fix: one")]},
                                                  releases=releases, contains=contains))
    assert done.returncode == 0, done.stderr
    assert output == "previous=v0.1.0\n"
    assert _added(changes) == {"bug"}


def test_a_tag_with_no_release_before_it_stops_the_run(tmp_path):
    done, changes, output = _run(tmp_path, _table({}, releases=[], contains={}))
    assert done.returncode != 0
    assert f"no release before {TAG}" in done.stderr
    assert changes == []
    assert output == ""


def test_the_labels_are_set_before_the_notes_are_written():
    """`release` waits for `labels`, and starts its notes where `labels` started.

    `publish` does not wait for it: a failed labelling holds back the notes,
    never the upload to PyPI.
    """
    jobs = _workflow()["jobs"]
    assert set(jobs["release"]["needs"]) == {"publish", "labels"}
    assert "needs" not in jobs["labels"], "labels starts with the tag, alongside build"
    assert jobs["publish"]["needs"] == "build"
    assert jobs["labels"]["steps"][0]["id"] == "label"
    assert jobs["labels"]["outputs"] == {"previous": "${{ steps.label.outputs.previous }}"}
    create = [step for step in jobs["release"]["steps"]
              if "gh release create" in step.get("run", "")]
    assert len(create) == 1
    assert create[0]["env"]["PREVIOUS"] == "${{ needs.labels.outputs.previous }}"
    assert "--generate-notes" in create[0]["run"]
    assert '--notes-start-tag "$PREVIOUS"' in create[0]["run"]


def test_every_label_has_a_section():
    """A label no section names would land under Other, which is no grouping."""
    sections = yaml.safe_load(RELEASE.read_text(encoding="utf-8"))["changelog"]["categories"]
    named = {label for section in sections for label in section["labels"]}
    for label in {*_kinds().values(), "detector"}:
        assert label in named, f"{label} is set by the labels job and grouped by nothing"
    assert sections[-1]["labels"] == ["*"], "the last section must take the rest"
    assert sections[0]["labels"] == ["detector"], (
        "Detectors must come first: a pull request goes under the first "
        "section it matches, and a fix to a detector is about the detector"
    )


def test_the_labelling_holds_no_more_than_it_needs():
    """The job can write to pull requests, and to nothing else.

    It reads issues only for the labels of those a pull request closes.

    It runs on a tag push, never on a pull request, so no pull request's code
    runs in it. It checks out nothing and runs no action, and a title reaches
    the program only as JSON from the API, never inside the script. The trust
    PyPI gives this workflow, `id-token`, stays with `publish` alone.
    """
    workflow = _workflow()
    # PyYAML reads the key `on` as True.
    assert workflow[True] == {"push": {"tags": ["v*"]}}
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    job = jobs["labels"]
    assert job["permissions"] == {"contents": "read", "issues": "read",
                                  "pull-requests": "write"}
    assert "environment" not in job
    assert not any("uses" in step for step in job["steps"]), "no action runs in this job"
    for step in job["steps"]:
        assert "${{" not in step["run"], "an expression inside the script"
    held = {name: set(other.get("permissions") or {}) for name, other in jobs.items()}
    assert [name for name, scopes in held.items() if "id-token" in scopes] == ["publish"]
    assert [name for name, scopes in held.items() if "pull-requests" in scopes] == ["labels"]
    assert jobs["publish"]["permissions"] == {"id-token": "write"}
