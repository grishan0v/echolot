#!/usr/bin/env python3
"""The labels that say whether an issue needs a device, and Copilot kept off the ones that do.

.github/workflows/device.yml runs only on GitHub, on an issue event, so the
program it runs is read out of it and run here with `DRY_RUN`, which prints
what it would do instead of doing it. The bodies it reads are made from the
issue forms' own options, so an option reworded in a form and not in the
program fails here first.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "device.yml"
FORMS = sorted((ROOT / ".github" / "ISSUE_TEMPLATE").glob("*_*.yml"))

NEEDS, NONE = "needs-device", "no-device"
COPILOT = {"login": "Copilot", "type": "Bot"}
PERSON = {"login": "someone", "type": "User"}
CHECKED = "made with gh\n\n## How to check it\n\nA test on a fixture.\n"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _step() -> dict:
    steps = _workflow()["jobs"]["device"]["steps"]
    assert len(steps) == 1, "the job is one step, the program below"
    return steps[0]


def _program() -> str:
    body = re.search(r"<<'PY'\n(.*?)\n *PY\s*$", _step()["run"], re.S)
    assert body, "the step is no longer a `python3 - <<'PY'` heredoc"
    return textwrap.dedent(body.group(1))


def _field(form: Path) -> dict:
    found = [item for item in yaml.safe_load(form.read_text(encoding="utf-8"))["body"]
             if item.get("id") == "device"]
    assert len(found) == 1, f"{form.name} asks what the issue takes {len(found)} times"
    return found[0]


def _answers() -> list[str]:
    """Every option of the question, from every form, in order."""
    return [option for form in FORMS for option in _field(form)["attributes"]["options"]]


def _body(answer: str) -> str:
    """An issue body the way GitHub renders a filled form."""
    return (f"### Problem to solve\n\nslow\n\n### What it takes\n\n{answer}\n\n"
            f"### How to check it\n\na test\n\n### LLM assistance\n\nnone\n")


def _plan(tmp_path: Path, action: str, *, body: str | None = "", labels=(), assignees=(),
          changes: dict | None = None) -> dict:
    event = {"action": action,
             "issue": {"number": 7, "body": body, "labels": [{"name": n} for n in labels],
                       "assignees": list(assignees)}}
    if changes is not None:
        event["changes"] = changes
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-"], input=_program(), capture_output=True, text=True,
        env={**os.environ, "GITHUB_EVENT_PATH": str(path), "GITHUB_REPOSITORY": "owner/repo",
             "DRY_RUN": "1"},
    )
    assert done.returncode == 0 and not done.stderr, done.stderr
    return json.loads(done.stdout)


def test_every_form_asks_and_requires_the_answer():
    assert FORMS, "no issue forms found: the files moved"
    for form in FORMS:
        field = _field(form)
        assert field["type"] == "dropdown"
        assert field["attributes"]["label"] == "What it takes"
        assert field["validations"]["required"] is True


@pytest.mark.parametrize("answer", _answers())
def test_each_answer_sets_one_label(tmp_path, answer):
    plan = _plan(tmp_path, "opened", body=_body(answer))
    want = NEEDS if answer.startswith("A device") else NONE
    assert plan["add"] == [want], answer
    assert plan["comments"] == []


def test_both_labels_are_some_form_answer():
    labels = set()
    for answer in _answers():
        labels |= {NEEDS if answer.startswith("A device") else NONE}
        assert answer.startswith(("A device", "The repository alone")), answer
    assert labels == {NEEDS, NONE}


def test_an_issue_without_a_form_or_a_label_needs_a_device(tmp_path):
    plan = _plan(tmp_path, "opened", body="made with gh, no sections")
    assert plan["add"] == [NEEDS]
    assert len(plan["comments"]) == 1 and NONE in plan["comments"][0]


def test_a_label_given_at_creation_is_kept(tmp_path):
    plan = _plan(tmp_path, "opened", body=CHECKED, labels=[NONE])
    assert plan == {"add": [], "remove": [], "unassign": [], "comments": []}


def test_a_changed_answer_swaps_the_label(tmp_path):
    answer = next(a for a in _answers() if a.startswith("A device"))
    plan = _plan(tmp_path, "edited", body=_body(answer), labels=[NONE],
                 changes={"body": {"from": "…"}})
    assert plan["add"] == [NEEDS] and plan["remove"] == [NONE]


def test_an_edit_of_the_title_leaves_a_label_set_by_hand(tmp_path):
    answer = next(a for a in _answers() if a.startswith("A device"))
    plan = _plan(tmp_path, "edited", body=_body(answer), labels=[NONE],
                 changes={"title": {"from": "…"}})
    assert plan["add"] == [] and plan["remove"] == []


@pytest.mark.parametrize("labels", [[], [NEEDS], [NONE, NEEDS]])
def test_copilot_is_unassigned_from_an_issue_that_is_not_no_device(tmp_path, labels):
    plan = _plan(tmp_path, "assigned", labels=labels, assignees=[COPILOT, PERSON])
    assert plan["unassign"] == ["Copilot"]
    assert any("unassigned" in text for text in plan["comments"])


def test_copilot_stays_on_a_no_device_issue(tmp_path):
    plan = _plan(tmp_path, "assigned", body=CHECKED, labels=[NONE], assignees=[COPILOT])
    assert plan["unassign"] == [] and plan["comments"] == []


def test_copilot_is_unassigned_when_the_label_changes_under_it(tmp_path):
    plan = _plan(tmp_path, "unlabeled", labels=[], assignees=[COPILOT])
    assert plan["unassign"] == ["Copilot"]


def test_a_person_is_never_unassigned(tmp_path):
    plan = _plan(tmp_path, "assigned", labels=[NEEDS], assignees=[PERSON])
    assert plan["unassign"] == []


def test_a_body_of_null_is_read_as_empty(tmp_path):
    """GitHub sends `"body": null` for an issue opened with no text at all."""
    plan = _plan(tmp_path, "opened", body=None)
    assert plan["add"] == [NEEDS]


def test_the_workflow_runs_with_what_it_needs_and_nothing_more():
    workflow = _workflow()
    on = workflow[True]   # PyYAML reads the key `on` as True.
    assert set(on) == {"issues"}
    assert set(on["issues"]["types"]) == {"opened", "edited", "labeled", "unlabeled", "assigned"}
    assert workflow["permissions"] == {}
    assert workflow["jobs"]["device"]["permissions"] == {"issues": "write"}
    step = _step()
    assert "uses" not in step, "no action runs: the step is the program"
    assert "${{" not in step["run"], "the event reaches the program from the file, not the script"
    assert "capture_output=True" in step["run"], "gh's output, which can carry the body, stays off the log"


@pytest.mark.parametrize("action", ["opened", "labeled", "edited", "assigned"])
def test_no_device_without_a_way_to_check_it_is_taken_off(tmp_path, action):
    plan = _plan(tmp_path, action, body="made with gh, no sections", labels=[NONE],
                 changes={"body": {"from": "…"}} if action == "edited" else None)
    assert plan["remove"] == [NONE] and plan["add"] == []
    assert any("How to check it" in text for text in plan["comments"])


@pytest.mark.parametrize("body", [
    "## How to check it\n\nA test on a fixture.\n",
    "### How to check it\r\n\r\nA test.\r\n### LLM assistance\r\n\r\nnone\r\n",
    "### Reproduction details\n\n1. run analyze on the demo set\n",
])
def test_a_check_section_keeps_the_label(tmp_path, body):
    plan = _plan(tmp_path, "labeled", body=body, labels=[NONE])
    assert plan == {"add": [], "remove": [], "unassign": [], "comments": []}


@pytest.mark.parametrize("filled", ["", "_No response_"])
def test_an_empty_check_section_counts_as_none(tmp_path, filled):
    body = f"### How to check it\n\n{filled}\n\n### LLM assistance\n\nnone\n"
    plan = _plan(tmp_path, "labeled", body=body, labels=[NONE])
    assert plan["remove"] == [NONE]


def test_copilot_goes_with_the_label(tmp_path):
    plan = _plan(tmp_path, "assigned", body="no sections", labels=[NONE], assignees=[COPILOT])
    assert plan["remove"] == [NONE] and plan["unassign"] == ["Copilot"]


def test_every_form_has_a_section_that_says_how_to_check(tmp_path):
    """An issue filed from either form keeps `no-device`: each asks for one, required."""
    sections = {"feature_request.yml": "check", "bug_report.yml": "reproduction"}
    for form in FORMS:
        found = [item for item in yaml.safe_load(form.read_text(encoding="utf-8"))["body"]
                 if item.get("id") == sections[form.name]]
        assert len(found) == 1 and found[0]["validations"]["required"] is True, form.name
