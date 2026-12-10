"""A number and its unit or «%» on a page are joined by a no-break space
(#1793): at a narrow width a line broke between «−20» and «мс», «−3» and
«%», «700» and «мс»."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser

import pytest

from echolot import plain
from echolot.pages import compare_page, i18n, report_page
from tests.support import check
from tests.test_compare_page import comparison
from tests.test_ui_check import get, known, press, serving
from tests.test_ui_check import adb, project, quiet  # noqa: F401

# A digit, a plain space and a unit or sign: what a line may break at. Russian
# «с» is also the preposition of «3 с каждой стороны», which is no unit.
_LOOSE = re.compile(r"\d (?:(?:ms|s|min|h|KB|MB|GB|мс|мин|ч|КБ|МБ|ГБ)(?!\w)|с(?!\w)(?! (?:каждой|половиной)\b)|%)")


class _Text(HTMLParser):
    """The text a reader sees, outside scripts, styles and code, whose
    elements' text runs on as one string: «<b>57</b> мс» is «57 мс»."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        self.hidden += tag in ("script", "style", "code", "pre", "textarea")

    def handle_endtag(self, tag):
        self.hidden -= tag in ("script", "style", "code", "pre", "textarea")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def loose(html: str) -> list[str]:
    reader = _Text()
    reader.feed(html)
    text = "".join(reader.parts)
    return [text[max(0, m.start() - 25):m.end() + 5] for m in _LOOSE.finditer(text)]


@pytest.mark.parametrize("code", ["en", "ru"])
def test_the_report_page_joins_every_number_and_its_unit(marker_report, code):
    report = json.loads(json.dumps(plain.annotate(json.loads(json.dumps(marker_report)))))
    with i18n.use(code):
        page = report_page.render(report)
    found = loose(page)
    check("no plain space between a number and its unit", not found, found)


@pytest.mark.parametrize("code", ["en", "ru"])
def test_the_compare_page_joins_every_number_and_its_unit(demo_report, demo_changed_report, code):
    with i18n.use(code):
        page = compare_page.render(comparison(demo_report, demo_changed_report))
    found = loose(page)
    check("no plain space between a number and its unit", not found, found)


@pytest.mark.parametrize("code", ["en", "ru"])
def test_the_start_page_joins_every_number_and_its_unit(project, code):  # noqa: F811
    """The start page of the design's shot: «−20 мс (−3 %)» under Before and
    after, «700 мс» on its head."""
    project.ready().traces().report(data=known(budget=500.0, duration=710.0))
    site, _ = serving(project, window=690.0, budget=500.0)
    press(site, fields={"what": "record:coldStart"})
    page = get(site, Cookie=f"echolot-lang={code}").body
    check("the page says a move", "−20" in page, page[:200])
    found = loose(page)
    check("no plain space between a number and its unit", not found, found)
