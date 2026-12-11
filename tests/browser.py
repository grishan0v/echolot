"""A headless Chrome for the tests that need a page to run: what the page's
motion leaves behind, what a tick moves, what a page asks the network for,
and a page as a picture (`Tab.screenshot`).

Chrome is driven over its DevTools protocol through two pipes
(`--remote-debugging-pipe`: commands in on fd 3, answers out on fd 4, each a
JSON text ended by a NUL), so nothing but the standard library is needed and
no port is opened. A test that needs it is skipped where no Chrome is found:
`ECHOLOT_CHROME`, or `google-chrome`, `chromium` and their kin on PATH, or the
usual place of Google Chrome on a Mac. GitHub's hosted Linux runners carry one.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
_MAC = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def find() -> str | None:
    """The Chrome these tests drive, or None."""
    named = os.environ.get("ECHOLOT_CHROME")
    if named:
        return named if Path(named).is_file() else None
    for name in _NAMES:
        found = shutil.which(name)
        if found:
            return found
    return _MAC if Path(_MAC).is_file() else None


class Chrome:
    """One headless Chrome, its pages opened one at a time."""

    def __init__(self, binary: str):
        self.profile = tempfile.mkdtemp(prefix="echolot-chrome-")
        down_r, down_w = os.pipe()   # commands, to Chrome's fd 3
        up_r, up_w = os.pipe()       # answers, from Chrome's fd 4

        def wire() -> None:
            # In the child, before exec: the two ends become fds 3 and 4. They
            # are moved out of the way first, in case either already is one.
            import fcntl
            a, b = fcntl.fcntl(down_r, fcntl.F_DUPFD, 100), fcntl.fcntl(up_w, fcntl.F_DUPFD, 100)
            os.dup2(a, 3)
            os.dup2(b, 4)

        # Every other descriptor of this process is closed on exec already
        # (Python opens them so); 3 and 4 are the ones dup2 left open. On
        # Linux a hosted runner may not let Chrome build its sandbox (its user
        # namespaces are held back), and the pages it opens are the tests' own.
        own = ["--no-sandbox"] if sys.platform.startswith("linux") else []
        self.proc = subprocess.Popen(
            [binary, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
             "--no-default-browser-check", "--disable-extensions", "--mute-audio", "--remote-debugging-pipe",
             *own, f"--user-data-dir={self.profile}", "about:blank"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=False, preexec_fn=wire)  # noqa: PLW1509 - the one way to put a pipe on fd 3 and 4
        os.close(down_r)
        os.close(up_w)
        self.out, self.into = os.fdopen(up_r, "rb", buffering=0), os.fdopen(down_w, "wb", buffering=0)
        self.n, self.buf, self.events = 0, b"", []

    def send(self, method: str, params: dict | None = None, session: str | None = None, wait: float = 30.0) -> dict:
        self.n += 1
        ident = self.n
        msg = {"id": ident, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.into.write(json.dumps(msg).encode() + b"\0")
        end = time.monotonic() + wait
        while time.monotonic() < end:
            reply = self._next()
            if reply.get("id") == ident:
                if "error" in reply:
                    raise RuntimeError(f"{method}: {reply['error'].get('message')}")
                return reply.get("result") or {}
            self.events.append(reply)
        raise TimeoutError(method)

    def _next(self) -> dict:
        while b"\0" not in self.buf:
            chunk = self.out.read(1 << 16)
            if not chunk:
                raise RuntimeError("Chrome went away")
            self.buf += chunk
        one, self.buf = self.buf.split(b"\0", 1)
        return json.loads(one)

    def page(self, width: int, height: int, *, reduce: bool = False, dark: bool = False,
             script: bool = True, watch: bool = False, opaque: bool = False) -> "Tab":
        """A new tab at that size, in the light or the dark scheme. `watch`
        notes every request it sends (`Tab.requests`). `opaque` asks for less
        transparency; without it the tab asks for none, whatever the machine
        it runs on is set to: headless Chrome follows the system's setting."""
        target = self.send("Target.createTarget", {"url": "about:blank"})["targetId"]
        session = self.send("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        tab = Tab(self, target, session)
        tab.send("Page.enable")
        tab.send("Runtime.enable")
        if watch:
            tab.send("Network.enable")
        tab.send("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1,
                                                        "mobile": width < 700})
        tab.send("Emulation.setEmulatedMedia", {"features": [
            {"name": "prefers-reduced-motion", "value": "reduce" if reduce else "no-preference"},
            {"name": "prefers-reduced-transparency", "value": "reduce" if opaque else "no-preference"},
            {"name": "prefers-color-scheme", "value": "dark" if dark else "light"}]})
        if not script:
            tab.send("Emulation.setScriptExecutionDisabled", {"value": True})
        return tab

    def close(self) -> None:
        try:
            self.send("Browser.close", wait=5.0)
        except Exception:  # noqa: BLE001 - it is going away either way
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        for f in (self.out, self.into):
            try:
                f.close()
            except OSError:
                pass
        shutil.rmtree(self.profile, ignore_errors=True)


# Two frames for what the page sets moving as it grows, then every animation to its end.
_LANDED = ("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
           ".then(() => Promise.all(document.getAnimations().map(a => a.finished))).then(() => true)")


class Tab:
    """One page of the Chrome."""

    def __init__(self, chrome: Chrome, target: str, session: str):
        self.chrome, self.target, self.session = chrome, target, session

    def send(self, method: str, params: dict | None = None) -> dict:
        return self.chrome.send(method, params, self.session)

    def goto(self, url: str) -> None:
        """Opens `url` and returns once it has loaded."""
        self.chrome.events.clear()
        self.send("Page.navigate", {"url": url})
        end = time.monotonic() + 30
        while time.monotonic() < end:
            if any(e.get("method") == "Page.loadEventFired" and e.get("sessionId") == self.session
                   for e in self.chrome.events):
                return
            self.chrome.events.append(self.chrome._next())
        raise TimeoutError(url)

    def requests(self) -> list[str]:
        """The address of every request the tab sent since it was last opened
        (`goto`), the page's own first; for a tab opened to watch them."""
        return [e["params"]["request"]["url"] for e in self.chrome.events
                if e.get("method") == "Network.requestWillBeSent" and e.get("sessionId") == self.session]

    def eval(self, expression: str) -> Any:
        """The value of an expression in the page, a promise awaited."""
        got = self.send("Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True})
        if "exceptionDetails" in got:
            raise RuntimeError(got["exceptionDetails"].get("exception", {}).get("description")
                               or got["exceptionDetails"].get("text"))
        return got.get("result", {}).get("value")

    def screenshot(self) -> bytes:
        """The whole page as a PNG, as tall as it is: the tab's viewport is
        stretched to the page's height for the shot, and what comes into view
        then has landed before it is taken."""
        width, height = self.eval("[document.documentElement.clientWidth, document.documentElement.scrollHeight]")
        self.send("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1,
                                                        "mobile": width < 700})
        self.eval(_LANDED)
        return base64.b64decode(self.send("Page.captureScreenshot", {"format": "png"})["data"])

    def close(self) -> None:
        self.chrome.send("Target.closeTarget", {"targetId": self.target})
