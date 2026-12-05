#!/usr/bin/env python3
"""The feature form asks for one change, said one way, and the test that shows it.

docs/planning.md#filing-an-issue says why: an agent handed several changes,
or a choice left open, reads the code and builds none of them. The form is
where the rule is in front of whoever files the issue, so the parts of it
that carry the rule are held here.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
FEATURE = ROOT / ".github" / "ISSUE_TEMPLATE" / "feature_request.yml"


def _items() -> dict[str, dict]:
    body = yaml.safe_load(FEATURE.read_text(encoding="utf-8"))["body"]
    return {item["id"]: item for item in body if "id" in item}


def test_the_proposal_asks_for_one_change_said_one_way():
    proposal = _items()["proposal"]
    said = proposal["attributes"]["description"]
    assert "One change" in said
    assert '"or"' in said and '"e.g."' in said, "the words that leave a choice open are named"
    assert "planning.md#filing-an-issue" in said


def test_how_to_check_it_is_required_and_follows_the_proposal():
    items = _items()
    order = list(items)
    assert items["check"]["attributes"]["label"] == "How to check it"
    assert items["check"]["validations"]["required"] is True
    assert order.index("check") == order.index("proposal") + 1


def test_the_author_confirms_the_issue_is_one_change():
    boxes = _items()["checks"]["attributes"]["options"]
    one = [box for box in boxes if box["label"].startswith("The proposal asks for one change")]
    assert len(one) == 1 and one[0]["required"] is True
