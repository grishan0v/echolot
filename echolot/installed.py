"""What the phone has installed of a package: whether that build can be traced.

`collect` records the build on the phone, and whether a recording shows the
app at all is a fact of that build: `<profileable android:shell="true" />` in
its merged manifest, or `android:debuggable`. The source manifest is not where
to read it (#1281): a plugin may add the tag to the build type it makes (the
baseline-profile plugin's `benchmark…` ones do), and an old build on the phone
may lack a tag the sources have since gained.

The phone is asked once, by `read`, in one `adb shell` call: `pm path` names
the base APK, and the phone's own `unzip` hands over the one file wanted from
it, `AndroidManifest.xml`, a few tens of KB of binary XML, gzipped and in
base64 so it passes through adb's text. Nothing is pulled, written or
installed, and no tool is needed on this computer.

`dumpsys package` is not where to read it either: on an SM-A515F (Android 13)
it lists `DEBUGGABLE` among the flags of a debug build, and says nothing at all
of a build whose manifest has the profileable tag.
"""

from __future__ import annotations

import base64
import binascii
import gzip
import shlex
import struct
from dataclasses import dataclass
from typing import Any, Callable

from . import runner

# Resource ids of the framework's attributes (android.R.attr), how a binary
# manifest names them; a shrunk manifest may drop the names and keep these.
ATTR_ENABLED = 0x0101000E
ATTR_DEBUGGABLE = 0x0101000F
ATTR_SHELL = 0x01010594

# Chunk types of Android's binary XML (ResourceTypes.h).
_STRING_POOL = 0x0001
_XML = 0x0003
_START_ELEMENT = 0x0102
_RESOURCE_MAP = 0x0180
_UTF8 = 1 << 8
_BOOLEAN = 0x12
_STRING = 0x03

# Run on the phone. The base APK holds the manifest; `pm path` lists it
# first, and by its name where the app is split. A phone without gzip sends
# the manifest as it is; the reader takes either.
_SCRIPT = """\
apks=$(pm path {package} 2>/dev/null | sed -n 's/^package://p')
apk=$(echo "$apks" | grep '/base\\.apk$' | head -n 1)
[ -n "$apk" ] || apk=$(echo "$apks" | head -n 1)
if [ -z "$apk" ]; then echo echolot-none; exit 0; fi
echo "echolot-apk $apk"
z=cat; command -v gzip >/dev/null 2>&1 && z='gzip -c'
unzip -p "$apk" AndroidManifest.xml 2>/dev/null | $z | base64
echo
echo echolot-end
"""


@dataclass
class Build:
    """The build of a package on a phone. `installed` False: `pm path` lists
    no APK of it. `profileable` and `debuggable` are None when the manifest
    could not be read, which is not the same as a build without them."""
    package: str
    installed: bool
    apk: str | None = None
    profileable: bool | None = None
    debuggable: bool | None = None

    @property
    def traceable(self) -> bool | None:
        """Whether a recording shows the app: profileable or debuggable."""
        if self.profileable is None and self.debuggable is None:
            return None
        return bool(self.profileable or self.debuggable)


def read(device: str, package: str, run: Callable[..., str] | None = None) -> Build | None:
    """The build of `package` on `device`; None when the phone did not answer."""
    script = _SCRIPT.format(package=shlex.quote(package))
    try:
        out = (run or runner._run)(["adb", "-s", device, "shell", script], timeout=30)
    except (runner.RunnerError, UnicodeDecodeError):
        return None
    return parse(package, out)


def parse(package: str, out: str) -> Build | None:
    """What `_SCRIPT` printed, as a build."""
    lines = str(out or "").replace("\r", "").split("\n")
    if "echolot-none" in lines:
        return Build(package, installed=False)
    at = next((i for i, line in enumerate(lines) if line.startswith("echolot-apk ")), None)
    if at is None:
        return None
    build = Build(package, installed=True, apk=lines[at][len("echolot-apk "):].strip() or None)
    if "echolot-end" not in lines[at:]:
        return build
    body = "".join(lines[at + 1:lines.index("echolot-end", at)])
    try:
        data = base64.b64decode(body)
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        tags = elements(data)
    except (binascii.Error, OSError, EOFError, ValueError, struct.error, IndexError):
        return build
    if not tags or tags[0][0] != "manifest":
        return build
    build.profileable = False
    build.debuggable = False
    for name, attrs in tags:
        if name == "application":
            build.debuggable = _attr(attrs, ATTR_DEBUGGABLE, "debuggable") is True
        elif name == "profileable":
            # `android:enabled="false"` turns it off for the shell too.
            build.profileable = (_attr(attrs, ATTR_SHELL, "shell") is True
                                 and _attr(attrs, ATTR_ENABLED, "enabled") is not False)
    return build


def _attr(attrs: dict[Any, Any], rid: int, name: str) -> Any:
    return attrs[rid] if rid in attrs else attrs.get(name)


def elements(data: bytes) -> list[tuple[str, dict[Any, Any]]]:
    """Every start tag of a binary XML file, in order: its name and its
    attributes, each under its resource id where it has one and under its
    name too. A boolean reads as a bool, a string as a str, the rest as the
    raw number. ValueError where the file is not binary XML."""
    kind, head, _size = struct.unpack_from("<HHI", data, 0)
    if kind != _XML:
        raise ValueError("not binary XML")
    strings: list[str] = []
    ids: list[int] = []
    out: list[tuple[str, dict[Any, Any]]] = []
    pos = head
    while pos + 8 <= len(data):
        kind, head, size = struct.unpack_from("<HHI", data, pos)
        if size < 8:
            raise ValueError(f"a chunk of {size} bytes")
        if kind == _STRING_POOL:
            strings = _strings(data, pos, head)
        elif kind == _RESOURCE_MAP:
            ids = list(struct.unpack_from(f"<{(size - head) // 4}I", data, pos + head))
        elif kind == _START_ELEMENT:
            ext = pos + head
            _ns, name, start, step, count = struct.unpack_from("<IIHHH", data, ext)
            attrs: dict[Any, Any] = {}
            for i in range(count):
                _ans, key, raw, _vsize, _res0, dtype, value = struct.unpack_from(
                    "<IIIHBBI", data, ext + start + i * step)
                if dtype == _BOOLEAN:
                    got: Any = value != 0
                elif dtype == _STRING and value < len(strings):
                    got = strings[value]
                elif raw != 0xFFFFFFFF and raw < len(strings):
                    got = strings[raw]
                else:
                    got = value
                if key < len(ids) and ids[key]:
                    attrs[ids[key]] = got
                if key < len(strings):
                    attrs[strings[key]] = got
            out.append((strings[name] if name < len(strings) else "", attrs))
        pos += size
    return out


def _strings(data: bytes, pos: int, head: int) -> list[str]:
    count, _styles, flags, start, _style_start = struct.unpack_from("<IIIII", data, pos + 8)
    offsets = struct.unpack_from(f"<{count}I", data, pos + head)
    base = pos + start
    out = []
    for off in offsets:
        p = base + off
        if flags & _UTF8:
            _chars, p = _length8(data, p)
            n, p = _length8(data, p)
            out.append(data[p:p + n].decode("utf-8", "replace"))
        else:
            n, p = _length16(data, p)
            out.append(data[p:p + 2 * n].decode("utf-16-le", "replace"))
    return out


def _length8(data: bytes, p: int) -> tuple[int, int]:
    first = data[p]
    if first & 0x80:
        return ((first & 0x7F) << 8) | data[p + 1], p + 2
    return first, p + 1


def _length16(data: bytes, p: int) -> tuple[int, int]:
    (first,) = struct.unpack_from("<H", data, p)
    if first & 0x8000:
        (second,) = struct.unpack_from("<H", data, p + 2)
        return ((first & 0x7FFF) << 16) | second, p + 4
    return first, p + 2
