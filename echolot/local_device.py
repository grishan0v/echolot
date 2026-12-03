"""The device picked on the start page, written as `runner.device` in
`local.yml` (#1390).

`local.yml` is the file of this computer, beside `echolot.yml`, and the
device is a fact of this computer: which of the phones on its cable a
recording goes to. `collect` reads it there, and the start page reads it
there before the first **Set it up** too (#1282), so a pick is in force
everywhere the moment it is written, with nothing to refresh.

A press writes one line and nothing else. The file as a person left it keeps
every other line, comment and blank as it was: the line that names the
device has its value replaced; a `runner:` block without one gets the line
added, at the indent of the block's first key; a file without a `runner:`
block gets one at its end; a file that is not there is written with that
block alone. Whatever is written is held to one test before it is put in
place: the file must read back as it read before, with `runner.device` the
serial picked and nothing else changed. A file this cannot be done to — a
flow mapping, a value spread over lines, YAML that does not load — is not
touched, and the press says which line to edit instead (`Unwritten`).

The serial itself is never taken on the page's word: the press is held
against the devices adb lists at that moment (`echolot/ui.py`), and it is
written as YAML that loads back to the same text.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml
from yaml.nodes import MappingNode, ScalarNode

from . import atomic

SECTION, KEY = "runner", "device"
# What a serial adb prints may hold: `R58NB3P6X9M`, `emulator-5554`,
# `192.168.1.20:5555`, `adb-R58NB3P6X9M-abc._adb-tls-connect._tcp`.
SERIAL = re.compile(r"[\w.:@\-]{1,128}")


class Unwritten(Exception):
    """A press that wrote nothing: why, as a word the page says in its own
    language (`unread`, `shape`, `by_hand`), and the line to edit, where
    there is one."""

    def __init__(self, reason: str, line: int | None = None):
        super().__init__(reason)
        self.reason, self.line = reason, line


def scalar(serial: str) -> str:
    """The serial as YAML that loads back to the same text: plain where it
    can be, double-quoted where plain would read as a number or anything
    else."""
    try:
        if yaml.safe_load(serial) == serial and SERIAL.fullmatch(serial):
            return serial
    except yaml.YAMLError:
        pass
    return json.dumps(serial)


def _expected(text: str, serial: str) -> Any:
    """What the file should read as once the device is written."""
    data = yaml.safe_load(text) if text.strip() else None
    data = dict(data) if isinstance(data, dict) else {}
    runner = data.get(SECTION)
    data[SECTION] = {**(runner if isinstance(runner, dict) else {}), KEY: serial}
    return data


def _pair(node: MappingNode, key: str) -> tuple[Any, Any]:
    return next(((k, v) for k, v in node.value if isinstance(k, ScalarNode) and k.value == key), (None, None))


def _eol(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _appended(text: str, serial: str) -> str:
    """The text with a `runner:` block of its own at its end."""
    eol = _eol(text)
    if text and not text.endswith(("\n", "\r")):
        text += eol
    return f"{text}{SECTION}:{eol}  {KEY}: {scalar(serial)}{eol}"


def with_device(text: str | None, serial: str) -> str:
    """`text`, the file as it is (None where there is none), with
    `runner.device` set to `serial` and nothing else changed; `Unwritten`
    where that cannot be done by one line."""
    if text is None:
        return _appended("", serial)
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        raise Unwritten("unread", mark.line + 1 if mark is not None else None) from None
    if root is None:
        new = _appended(text, serial)
    elif not isinstance(root, MappingNode) or root.flow_style:
        raise Unwritten("shape", root.start_mark.line + 1)
    else:
        name, block = _pair(root, SECTION)
        if name is None:
            new = _appended(text, serial)
        elif not isinstance(block, MappingNode) or block.flow_style or not block.value:
            raise Unwritten("by_hand", name.start_mark.line + 1)
        else:
            new = _in_block(text, block, serial)
    try:
        holds = yaml.safe_load(new) == _expected(text, serial)
    except yaml.YAMLError:
        holds = False
    if not holds:
        raise Unwritten("by_hand", None)
    return new


def _in_block(text: str, block: MappingNode, serial: str) -> str:
    """The text with the device written inside the `runner:` block there is."""
    key, value = _pair(block, KEY)
    if key is not None:
        at = key.start_mark.line
        if (not isinstance(value, ScalarNode) or value.start_mark.line != at or value.end_mark.line != at
                or value.style not in (None, "'", '"')):
            raise Unwritten("by_hand", at + 1)
        return text[:value.start_mark.index] + scalar(serial) + text[value.end_mark.index:]
    first = block.value[0][0].start_mark
    lines = text.splitlines(keepends=True)
    start = sum(len(line) for line in lines[:first.line])
    indent = lines[first.line][:first.column]
    if indent.strip():
        raise Unwritten("by_hand", first.line + 1)
    return text[:start] + f"{indent}{KEY}: {scalar(serial)}{_eol(text)}" + text[start:]


def write(path: Path, serial: str) -> None:
    """Write `serial` as `runner.device` in the `local.yml` at `path`,
    creating the file where there is none. `Unwritten` and nothing written
    where the file does not take it; OSError where the disk does not."""
    if not SERIAL.fullmatch(serial):
        raise Unwritten("serial")
    try:
        text: str | None = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = None
    except UnicodeDecodeError:
        raise Unwritten("unread") from None
    new = with_device(text, serial)
    if new != text:
        atomic.write_text(path, new)
