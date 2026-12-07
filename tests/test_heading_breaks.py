#!/usr/bin/env python3
"""A package name in a page's heading breaks after one of its dots, never
inside a part (#1131). On the start page the package is in the top bar's
crumb: the line under the headline says numbers, not the app (#1506).

A heading's `overflow-wrap: anywhere` breaks a word only where its line has
no other place to break, and a package name is one word to it: the start page
read "Let's see how fast com.example.mobile.androi / d is" at 800 px, and
"com.example.longpacka / gename is" at 375. `kit.heading` puts a `<wbr>`
after each dot of a dotted name; the browser half of this file lays the start
page out in a headless Chrome where one is found (`tests/browser.py`) and
reads where each line of the heading ends.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot.pages import kit  # noqa: E402
from tests import browser  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_ui import APP, LAUNCH, adb, get, project, site_of  # noqa: E402,F401

# The package of the field run's second sighting: 26 characters.
LONG = "com.example.mobile.android"


def test_a_dotted_name_breaks_after_its_dots_and_nowhere_else() -> None:
    check("each dot of the package, and the rest escaped as before",
          kit.heading(f"Let's see how fast {LONG} is")
          == "Let&#x27;s see how fast com.<wbr>example.<wbr>mobile.<wbr>android is",
          kit.heading(f"Let's see how fast {LONG} is"))
    check("a number is not a dotted name", kit.heading("Slower by 0.5 s") == "Slower by 0.5 s")
    check("a sentence's own full stop is not either",
          kit.heading("It held. Nothing moved.") == "It held. Nothing moved.")
    check("markup in the text is still text", kit.heading("<b>a.b</b>") == "&lt;b&gt;a.<wbr>b&lt;/b&gt;")


def test_the_start_page_crumb_writes_the_package_with_its_breaks(project) -> None:  # noqa: F811
    project.ready().config(LAUNCH.replace(APP, LONG))
    body = get(site_of(project)).body
    body = body.decode() if isinstance(body, bytes) else body
    at = body.find('<span class="crumb">')
    check("the start page's crumb", '<b class="mono">com.<wbr>example.<wbr>mobile.<wbr>android</b>'
          in body[at:body.find("</header>", at)], body[at:body.find("</header>", at)])


# The app's id in the crumb, line by line, as the browser laid it out.
LINES = """(() => { const h = document.querySelector('.crumb b'), out = []; let cur = '', top = null;
  const walk = document.createTreeWalker(h, NodeFilter.SHOW_TEXT);
  for (let n; (n = walk.nextNode());) for (let i = 0; i < n.length; i++) {
    const r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + 1);
    const b = r.getClientRects()[0]; if (!b) continue;
    if (top !== null && Math.abs(b.top - top) > 3) { out.push(cur); cur = ''; }
    top = b.top; cur += n.data[i]; }
  out.push(cur); return out; })()"""

CHROME = browser.find()


@pytest.fixture(scope="module")
def chrome():
    if CHROME is None:
        pytest.skip("no Chrome here to run the page")
    one = browser.Chrome(CHROME)
    try:
        yield one
    finally:
        one.close()


@pytest.mark.parametrize("width, height", [(375, 812), (390, 844), (800, 900)])
def test_at_a_phones_width_and_a_laptops_the_package_breaks_at_a_dot(chrome, project, tmp_path, width,  # noqa: F811
                                                                    height):
    project.ready().config(LAUNCH.replace(APP, LONG))
    body = get(site_of(project)).body
    path = tmp_path / f"start-{width}.html"
    path.write_bytes(body if isinstance(body, bytes) else body.encode())
    tab = chrome.page(width, height, reduce=True)
    try:
        tab.goto(path.as_uri())
        lines = tab.eval(LINES)
    finally:
        tab.close()
    check("the crumb says the whole name", "".join(lines) == LONG, lines)
    ends = [line for line in lines[:-1] if not line.endswith((" ", "."))]
    check("every line ends at a space or after a dot", not ends, lines)
