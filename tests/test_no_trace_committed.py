#!/usr/bin/env python3
"""No Perfetto trace is committed to the repository, as it is or packed.

The repository is public, and a recording of a real app carries its package,
its class names, paths from the machine that built it and maybe an account
name. Traces stay out of it: a test builds the one it needs in code, with
`echolot/fixture.py`. `.gitignore` keeps the usual names out of `git add .`,
and does nothing for a trace under another name or one added with `-f`; this
test fails on every file `git ls-files` lists that is a trace by its name or
by its bytes, alone or inside a gzip, bzip2, xz, tar or ZIP archive.

A trace is a protobuf `Trace`: field 1, `packet`, again and again, each a
length-delimited `TracePacket`. Its first byte is then 0x0a, which is also a
newline and begins plenty of files that are no trace, so the byte alone says
nothing. What is read is the head of a file, up to `HEAD` bytes, as packets:
it is a trace when that head is nothing but field 1, each packet runs to the
next one's tag or past the end of what was read, each parses as a
`TracePacket`, and one of them sets a field the protos know. Text or another
binary format can pass one packet by chance; passing every one, up to the
last byte of the head, it does not.
"""

from __future__ import annotations

import bz2
import contextlib
import gzip
import io
import lzma
import shutil
import subprocess
import tarfile
import zipfile
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import BinaryIO, ContextManager

import pytest
from google.protobuf.message import DecodeError
from perfetto.protos.perfetto.trace import perfetto_trace_pb2 as pb

from echolot import fixture

ROOT = Path(__file__).resolve().parent.parent

# A name a trace is saved under: Perfetto's own two, and the `.pb` and
# `.trace` that a macrobenchmark and Android Studio write.
TRACE_SUFFIXES = (".perfetto-trace", ".pftrace", ".pb", ".trace")
# How a name says a file is packed; `x.pftrace.gz` is a trace by its name.
PACKED_SUFFIXES = (".gz", ".bz2", ".xz", ".zip", ".tar", ".tgz")

# How many bytes of each file, and of each file inside an archive, are read
# as packets. A trace's first packet larger than this is read whole, up to
# `FIRST_PACKET`, far past any packet Perfetto writes.
HEAD = 64 * 1024
FIRST_PACKET = 16 * 1024 * 1024
# How deep archives are opened inside one another: a trace in a ZIP of
# `.tar.gz` files is three down.
DEPTH = 4

_GZIP = b"\x1f\x8b"
_BZIP2 = b"BZh"
_XZ = b"\xfd7zXZ\x00"
_ZIP = b"PK\x03\x04"
_TAR = b"ustar"  # at byte 257 of a tar archive

_PACKET_TAG = 0x0A  # field 1, wire type 2: Trace.packet


def _varint(buf: bytes, at: int) -> tuple[int, int] | None:
    """The varint at `at` and where it ends; None when `buf` ends first or
    it runs past ten bytes."""
    value = 0
    for i in range(at, min(len(buf), at + 10)):
        value |= (buf[i] & 0x7F) << (7 * (i - at))
        if buf[i] < 0x80:
            return value, i + 1
    return None


def _first_packet_end(head: bytes) -> int | None:
    """Where the first packet of a trace ends, when `head` opens as one."""
    if head[:1] != bytes([_PACKET_TAG]):
        return None
    length = _varint(head, 1)
    return None if length is None else length[1] + length[0]


def is_trace(head: bytes) -> bool:
    """Whether `head` is the start of a Perfetto trace: every field in it is
    a packet that parses as a `TracePacket`, the last one may run past the
    end of `head`, and one of them sets a field the protos know."""
    at, known = 0, False
    while at < len(head):
        if head[at] != _PACKET_TAG:
            return False
        length = _varint(head, at + 1)
        if length is None:
            break
        size, start = length
        if start + size > len(head):
            break
        packet = pb.TracePacket()
        try:
            packet.ParseFromString(head[start:start + size])
        except DecodeError:
            return False
        known = known or bool(packet.ListFields())
        at = start + size
    return known


def _head(stream: BinaryIO) -> bytes:
    """The first `HEAD` bytes, or the whole first packet when a trace's is
    longer and no longer than `FIRST_PACKET`."""
    head = stream.read(HEAD)
    end = _first_packet_end(head)
    if end is not None and len(head) < end <= FIRST_PACKET:
        head += stream.read(end - len(head))
    return head


def _named_as_trace(name: str) -> bool:
    path = Path(name.lower())
    while path.suffix in PACKED_SUFFIXES:
        path = path.with_suffix("")
    return path.suffix in TRACE_SUFFIXES


Opener = Callable[[], ContextManager[BinaryIO]]


def _unpacked(opener: Opener, unpack: Callable[[BinaryIO], BinaryIO]) -> Opener:
    """A way to open what `unpack` reads out of the stream `opener` opens,
    which closes both."""
    @contextlib.contextmanager
    def opened() -> Iterator[BinaryIO]:
        with opener() as raw, unpack(raw) as stream:
            yield stream
    return opened


def _members(opener: Opener, head: bytes) -> Iterator[tuple[str, str, Opener]]:
    """What a stream that is an archive packs, as a label to print, a file
    name and a way to open it: the one stream gzip, bzip2 or xz packs, or
    each file of a tar or ZIP archive."""
    if head.startswith(_GZIP):
        yield "gunzipped", "", _unpacked(opener, lambda raw: gzip.GzipFile(fileobj=raw))
    elif head.startswith(_BZIP2):
        yield "bunzipped", "", _unpacked(opener, bz2.BZ2File)
    elif head.startswith(_XZ):
        yield "unpacked from xz", "", _unpacked(opener, lzma.LZMAFile)
    elif head.startswith(_ZIP):
        with opener() as raw, zipfile.ZipFile(raw) as packed:
            for item in packed.infolist():
                if not item.is_dir():
                    yield item.filename, item.filename, lambda item=item: packed.open(item)
    elif head[257:257 + len(_TAR)] == _TAR:
        with opener() as raw, tarfile.open(fileobj=raw, mode="r:") as packed:
            for item in packed.getmembers():
                if item.isfile():
                    yield item.name, item.name, lambda item=item: packed.extractfile(item)


def traces_in(opener: Opener, name: str, depth: int = 0) -> Iterator[str]:
    """Where a trace is in a file: the file itself, or the way to it through
    the archives it is packed in, `data.zip: inner/x.bin: gunzipped`."""
    if _named_as_trace(name):
        yield "named as a trace"
        return
    with opener() as stream:
        head = _head(stream)
    if is_trace(head):
        yield "begins as a trace does"
        return
    if depth >= DEPTH:
        return
    try:
        for label, inner, open_inner in _members(opener, head):
            for found in traces_in(open_inner, inner, depth + 1):
                yield f"{label}: {found}"
    except (OSError, EOFError, ValueError, NotImplementedError, RuntimeError,
            zipfile.BadZipFile, tarfile.TarError, lzma.LZMAError, zlib.error) as e:
        # What cannot be unpacked cannot be cleared: an encrypted ZIP, a
        # packing Python does not read, an archive cut short.
        yield f"could not be unpacked to look inside ({type(e).__name__}: {e})"


def _tracked() -> list[str]:
    """The files git tracks here; skips where this is no git checkout of its
    own, as in an unpacked sdist."""
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=ROOT,
                         capture_output=True, text=True)
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != ROOT:
        pytest.skip(f"{ROOT} is not a git checkout of its own: {top.stderr.strip() or top.stdout.strip()}")
    listed = subprocess.run(["git", "ls-files", "-z", "--cached"], cwd=ROOT,
                            capture_output=True, check=True).stdout
    return [name for name in listed.decode("utf-8", "surrogateescape").split("\0") if name]


def test_no_trace_is_committed():
    found = []
    for name in _tracked():
        path = ROOT / name
        # A symlink is committed as the path it names, and a submodule as a
        # commit of another repository; a file deleted here is in no tree.
        if path.is_symlink() or not path.is_file():
            continue
        found += [f"{name}: {why}" for why in traces_in(lambda path=path: path.open("rb"), name)]
    if found:
        pytest.fail(
            "a Perfetto trace is tracked by git:\n  " + "\n  ".join(found) + "\n"
            "Traces stay out of the repository: a recording carries the app's package, "
            "class names and paths from the machine that made it. A test builds the "
            "trace it needs in code, with echolot/fixture.py. Take the file out of the "
            "index with `git rm --cached <file>`.", pytrace=False)


def test_a_trace_is_seen_under_any_name_and_packed(tmp_path):
    """The check above passes on a tree with a trace in it if this reading
    stops seeing one; so it is held to the fixture's trace, as it is and
    packed, and to files that open with a newline and are none."""
    trace = fixture.build()
    tar = io.BytesIO()
    with tarfile.open(fileobj=tar, mode="w") as packed:
        item = tarfile.TarInfo("logs/output.dat")
        item.size = len(trace)
        packed.addfile(item, io.BytesIO(trace))
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w") as packed:
        packed.writestr("inner/results.bin", gzip.compress(trace))
    files = {
        "data.bin": trace,
        "data.gz": gzip.compress(trace),
        "data.xz": lzma.compress(trace),
        "data.tgz": gzip.compress(tar.getvalue()),
        "data.zip": zipped.getvalue(),
        # The head of a long trace ends mid-packet.
        "long.bin": trace * (2 * HEAD // len(trace) + 1),
        "empty.pftrace": b"",
        "notes.txt": b"\n" + b"text that opens with a newline\n" * 100,
        "packed.txt.gz": gzip.compress(b"\n\n# a heading\n"),
        "broken.zip": b"PK\x03\x04 and nothing of a ZIP after",
    }
    said = {}
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
        said[name] = list(traces_in(lambda name=name: (tmp_path / name).open("rb"), name))
    assert said == {
        "data.bin": ["begins as a trace does"],
        "data.gz": ["gunzipped: begins as a trace does"],
        "data.xz": ["unpacked from xz: begins as a trace does"],
        "data.tgz": ["gunzipped: logs/output.dat: begins as a trace does"],
        "data.zip": ["inner/results.bin: gunzipped: begins as a trace does"],
        "long.bin": ["begins as a trace does"],
        "empty.pftrace": ["named as a trace"],
        "notes.txt": [],
        "packed.txt.gz": [],
        "broken.zip": ["could not be unpacked to look inside (BadZipFile: File is not a zip file)"],
    }
