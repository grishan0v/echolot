"""The app's icon, read once at setup from the app module's sources and
written beside the reports: `.echolot/out/app-icon.png` or `app-icon.svg`.

No phone and no APK: the icon is where the manifest says, in the module's
`res` folders. The manifests, the placeholder's value and the folders are
those of the variant `scan` drafts (`scan.preferred`), the most particular
source set first, as the Android Gradle plugin merges them:

    its name    `android:icon` of the source manifests, else `android:roundIcon`;
                a placeholder, `${appIcon}`, takes the variant's
                `manifestPlaceholders`: its build type's, then its flavours',
                then defaultConfig's
    its file    `src/<set>/res/<mipmap|drawable>[-qualifiers]/<name>.<png|webp|xml>`,
                each qualifier taken from the first set that has it

What is written:

    a PNG               its bytes: the densest of the folders
    a WebP              an SVG holding the densest as a data URI: echolot
                        has no WebP decoder
    an adaptive icon    an SVG of 72 by 72: the background and the
                        foreground on the 108 canvas, cut to the 72 in its
                        middle, the corners rounded to 6
    a vector drawable   an SVG of its viewport

A vector drawable's `pathData` is SVG path syntax, and its colours are SVG's
once `#AARRGGBB` is split into a colour and an opacity. What SVG has no
plain word for is not drawn: a gradient, a theme attribute, a tint, an
`<inset>` or a `<layer-list>`, and an icon from a library or the platform.
Then the densest bitmap of the same name is taken where there is one, and
otherwise no file is written and `reason` says why. The same tree gives the
same bytes: ids are counted, numbers printed one way.
"""

from __future__ import annotations

import base64
import contextlib
import html
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import mark
from . import scan as scan_mod

FOLDER = Path(".echolot") / "out"
NAME = "app-icon"
SUFFIXES = (".svg", ".png")
_KIND = {".svg": "image/svg+xml", ".png": "image/png"}

_ANDROID = "{http://schemas.android.com/apk/res/android}"
_SVG = "http://www.w3.org/2000/svg"
# An adaptive icon's layers are drawn on a canvas of 108; a launcher shows
# the 72 in its middle.
_CANVAS = 108.0
_SHOWN = 72.0
_CORNER = 6.0
# The dpi each density qualifier stands for. A folder with none is mdpi's.
_DENSITY = {"ldpi": 120, "mdpi": 160, "tvdpi": 213, "hdpi": 240, "xhdpi": 320, "xxhdpi": 480, "xxxhdpi": 640}
_MIME = {".png": "image/png", ".webp": "image/webp"}
_REF = re.compile(r"@\+?(?:(?P<package>[\w.]+):)?(?P<type>[\w-]+)/(?P<name>[\w.]+)$")
_PLACEHOLDER = re.compile(r"\$\{\s*([\w.-]+)\s*\}$")
_APPLICATION = re.compile(r"<application\b([^>]*)>")
_PLACEHOLDERS = re.compile(r"\b(?:add)?[mM]anifestPlaceholders?\b")


@dataclass(frozen=True)
class Icon:
    """The icon as it is written, `suffix` and `data`, with `source`, the
    file it was read from, from the root; or `reason`, why there is none."""
    suffix: str | None = None
    data: bytes = b""
    source: str | None = None
    reason: str | None = None

    @property
    def path(self) -> Path | None:
        """Where it goes, from the root; None where there is no icon."""
        return FOLDER / (NAME + self.suffix) if self.suffix else None


class _Unbuilt(Exception):
    """An icon that is not drawn here, and why, in words."""


# --- which file ---------------------------------------------------------------

def read(root: Path, facts: scan_mod.Facts | None) -> Icon:
    """The app's icon as `scan` reads the app module and its variant."""
    if facts is None or not facts.app:
        return Icon(reason="no app module was found")
    app = facts.app
    variant = scan_mod.preferred(facts.variants) or {}
    sets = _sets(variant)
    module = root / app["dir"]
    named = mark.source_sets(root / app["build_script"], root) if app.get("build_script") else {}
    main = root / app["manifest"]
    manifests = [(named.get(s) or mark.SourceSet()).manifest or module / "src" / s / "AndroidManifest.xml"
                 for s in sets[:-1]] + [main]
    res = [module / "src" / s / "res" for s in sets]
    if main.parent != module / "src" / "main":
        # A module laid out the older way keeps `res` beside its manifest.
        res.append(main.parent / "res")
    res = [d for d in dict.fromkeys(res) if d.is_dir()]
    value = _declared(manifests)
    if value is None:
        return Icon(reason="the app's manifest names no android:icon and no android:roundIcon")
    key = _PLACEHOLDER.match(value)
    if key:
        found = _placeholder(root, app, facts, variant, key.group(1))
        if found is None:
            return Icon(reason=f"the manifest's icon is `{value}`, and the build script sets no string for it "
                               f"in the manifestPlaceholders of {variant.get('name') or 'defaultConfig'}")
        value = found
    try:
        return _icon(value, res, root)
    except _Unbuilt as e:
        return Icon(reason=str(e))


def written(root: Path) -> tuple[Path, str] | None:
    """The icon an earlier setup wrote under `root`, and its media type, as
    `echolot ui` serves it; None where there is none."""
    for suffix in SUFFIXES:
        path = root / FOLDER / (NAME + suffix)
        if path.is_file():
            return path, _KIND[suffix]
    return None


def save(root: Path, facts: scan_mod.Facts | None) -> dict[str, Any]:
    """Read the icon and write it under `FOLDER`, in place of one an earlier
    setup wrote. What became of it, for the run's facts: the file and where
    it was read from, or the reason there is none."""
    icon = read(root, facts)
    folder = root / FOLDER
    try:
        for suffix in SUFFIXES:
            if suffix != icon.suffix:
                with contextlib.suppress(FileNotFoundError):
                    (folder / (NAME + suffix)).unlink()
        if icon.path is not None:
            folder.mkdir(parents=True, exist_ok=True)
            part = root / icon.path.with_name(icon.path.name + ".part")
            part.write_bytes(icon.data)
            os.replace(part, root / icon.path)
    except OSError as e:
        return {"reason": f"{icon.path or FOLDER} could not be written: {e.strerror or e}"}
    if icon.path is None:
        return {"reason": icon.reason}
    return {"file": icon.path.as_posix(), "from": icon.source}


def _sets(variant: dict[str, Any]) -> list[str]:
    """The source sets of a variant, the most particular first, `main` last."""
    flavors = variant.get("flavor_names") or []
    words = [variant.get("name"), variant.get("build_type"), variant.get("flavor") if len(flavors) > 1 else None,
             *flavors]
    return [*dict.fromkeys(w for w in words if w and w != "main"), "main"]


def _declared(manifests: list[Path]) -> str | None:
    """`android:icon` of the first manifest that sets it, else the first
    `android:roundIcon`."""
    tags = []
    for mf in manifests:
        try:
            text = mf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        tags += [m.group(1) for m in _APPLICATION.finditer(mark._XML_COMMENT.sub("", text))]
    for attr in ("icon", "roundIcon"):
        for tag in tags:
            m = re.search(rf'\bandroid:{attr}\s*=\s*"([^"]*)"', tag)
            if m:
                return m.group(1).strip()
    return None


def _placeholder(root: Path, app: dict[str, Any], facts: scan_mod.Facts, variant: dict[str, Any],
                 key: str) -> str | None:
    """The string the variant's `manifestPlaceholders` set for `key`: its
    build type's, and those it starts from with `initWith`, then its
    flavours' in the order of their dimensions, then defaultConfig's. None
    where none of the module's script sets it to a string."""
    try:
        whole = (root / app["build_script"]).read_text(encoding="utf-8", errors="replace")
    except (KeyError, TypeError, OSError):
        return None
    stext = scan_mod.android_block(scan_mod._strip(whole))
    bodies: list[str] = []
    types, _ = scan_mod.build_type_blocks(stext)
    by_name = {b["name"]: b for b in facts.build_types}
    name, seen = variant.get("build_type"), set()
    while name and name not in seen:
        seen.add(name)
        bodies += [body for n, body, _ in reversed(types) if n == name]
        name = (by_name.get(name) or {}).get("init_with")
    flavors = scan_mod.entries(scan_mod.block(stext, "productFlavors") or "")
    for flavor in variant.get("flavor_names") or []:
        bodies += [body for n, body in reversed(flavors) if n == flavor]
    bodies.append(scan_mod.block(stext, "defaultConfig") or "")
    for body in bodies:
        found = _set_in(body, key)
        if found is not None:
            return found
    return None


def _set_in(body: str, key: str) -> str | None:
    """The last string a block's `manifestPlaceholders` set `key` to, however
    it is written: `manifestPlaceholders["k"] = "v"`, `+= mapOf("k" to "v")`,
    `.put("k", "v")`, Groovy's `[k: "v"]`."""
    k = re.escape(key)
    said = re.compile(rf"""(?:["']{k}["']|\b{k}\b)\s*(?:\]\s*=|\bto\b|:|,|=)\s*["']([^"'$]+)["']""")
    found = None
    for m in _PLACEHOLDERS.finditer(body):
        one = said.search(_statement(body, m.end()))
        found = one.group(1).strip() if one else found
    return found


def _statement(text: str, i: int) -> str:
    """From `i` to the end of the statement it is in: the line's end or a
    `;`, past brackets that are still open."""
    depth, j = 0, i
    while j < len(text):
        ch = text[j]
        if ch in "\"'":
            k = text.find(ch, j + 1)
            j = len(text) if k < 0 else k + 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth < 0:
                break
        elif ch in "\n;" and depth == 0:
            break
        j += 1
    return text[i:j]


def _files(ref: str, res: list[Path]) -> dict[str, Path]:
    """The files of a resource of the app's, `@mipmap/ic_launcher`, by the
    folder they are in: each qualifier taken from the first `res` folder that
    has it, as the merger takes it."""
    m = _REF.match(ref.strip())
    if not m:
        raise _Unbuilt(f"`{ref}` names no resource")
    if m.group("package"):
        whose = "the platform's" if m.group("package") == "android" else f"the package {m.group('package')}'s"
        raise _Unbuilt(f"`{ref}` is {whose}, not in the app module's sources")
    kind, name = m.group("type"), m.group("name")
    found: dict[str, Path] = {}
    for folder in res:
        for d in sorted(folder.iterdir()):
            parts = d.name.split("-")
            if parts[0] != kind or "night" in parts or not d.is_dir() or d.name in found:
                continue
            f = next((d / (name + ext) for ext in (".xml", ".png", ".webp") if (d / (name + ext)).is_file()), None)
            if f is not None:
                found[d.name] = f
    if not found:
        raise _Unbuilt(f"`{ref}` is in no res folder of the app module: a library's, or one made at build time")
    return found


def _dpi(folder: str) -> int:
    for part in folder.split("-")[1:]:
        if part in _DENSITY:
            return _DENSITY[part]
        m = re.fullmatch(r"(\d+)dpi", part)
        if m:
            return int(m.group(1))
    return _DENSITY["mdpi"]


def _densest(found: dict[str, Path]) -> Path | None:
    bitmaps = [(_dpi(d), d) for d, f in found.items() if f.suffix in _MIME]
    return found[max(bitmaps)[1]] if bitmaps else None


def _xml(found: dict[str, Path]) -> Path | None:
    """The XML of a resource, the one in an `anydpi` folder first."""
    xmls = sorted(("anydpi" not in d, d) for d, f in found.items() if f.suffix == ".xml")
    return found[xmls[0][1]] if xmls else None


def _icon(ref: str, res: list[Path], root: Path) -> Icon:
    """The icon `ref` names, drawn: its XML where it has one, an adaptive
    icon in `anydpi` first, else its densest bitmap."""
    found = _files(ref, res)
    bitmap, xml = _densest(found), _xml(found)
    if xml is not None:
        try:
            return Icon(".svg", _drawn(xml, res).encode(), mark._rel(xml, root))
        except _Unbuilt as e:
            if bitmap is None:
                raise _Unbuilt(f"{mark._rel(xml, root)}: {e}") from None
    assert bitmap is not None   # `_files` found a file, and it is no XML
    data = bitmap.read_bytes()
    if bitmap.suffix == ".png":
        return Icon(".png", data, mark._rel(bitmap, root))
    image = _image(bitmap, 1, data)
    return Icon(".svg", f'<svg xmlns="{_SVG}" viewBox="0 0 1 1">{image}</svg>\n'.encode(), mark._rel(bitmap, root))


# --- drawn as SVG ---------------------------------------------------------------

class _Ids:
    """Ids for the clip paths of one SVG, counted from the first."""

    def __init__(self) -> None:
        self.n = 0

    def next(self) -> str:
        self.n += 1
        return f"c{self.n}"


def _drawn(path: Path, res: list[Path]) -> str:
    """An adaptive icon or a vector drawable as one SVG."""
    el = _parse(path)
    tag = _local(el.tag)
    if tag == "adaptive-icon":
        ids = _Ids()
        layers = [_layer(child, part, res, ids) for part in ("background", "foreground") for child in el.findall(part)]
        if not layers:
            raise _Unbuilt("an adaptive icon with no background and no foreground")
        lo = _n((_CANVAS - _SHOWN) / 2)
        side = _n(_SHOWN)
        return (f'<svg xmlns="{_SVG}" width="{side}" height="{side}" viewBox="{lo} {lo} {side} {side}">'
                f'<clipPath id="shown"><rect x="{lo}" y="{lo}" width="{side}" height="{side}" rx="{_n(_CORNER)}"/>'
                f'</clipPath><g clip-path="url(#shown)">{"".join(layers)}</g></svg>\n')
    if tag == "vector":
        w, h = _viewport(el)
        return f'<svg xmlns="{_SVG}" viewBox="0 0 {_n(w)} {_n(h)}">{_vector(el, res, _Ids(), w, h)}</svg>\n'
    raise _Unbuilt(f"a `<{tag}>` drawable, which is not drawn here")


def _layer(el: ET.Element, part: str, res: list[Path], ids: _Ids) -> str:
    """One layer of an adaptive icon, on the canvas of 108."""
    ref = el.get(_ANDROID + "drawable")
    if ref is None:
        raise _Unbuilt(f"the {part} is drawn inline, not named by android:drawable")
    side = _n(_CANVAS)
    named = _REF.match(ref.strip())
    if ref.startswith("#") or (named and named.group("type") == "color"):
        return f'<rect width="{side}" height="{side}"{_paint("fill", ref, 1.0, res)}/>'
    found = _files(ref, res)
    xml = _xml(found)
    if xml is None:
        bitmap = _densest(found)
        assert bitmap is not None   # `_files` found a file, and it is no XML
        return _image(bitmap, _CANVAS, bitmap.read_bytes())
    inner = _parse(xml)
    tag = _local(inner.tag)
    if tag != "vector":
        raise _Unbuilt(f"the {part} is a `<{tag}>` drawable, which is not drawn here")
    return _vector(inner, res, ids, _CANVAS, _CANVAS)


def _vector(el: ET.Element, res: list[Path], ids: _Ids, width: float, height: float) -> str:
    """A `<vector>`'s paths, its viewport scaled to `width` by `height`."""
    if el.get(_ANDROID + "tint"):
        raise _Unbuilt("a vector drawable with a tint")
    vw, vh = _viewport(el)
    alpha = _number(el.get(_ANDROID + "alpha"), 1.0)
    scale = "" if (vw, vh) == (width, height) else f' transform="scale({_n(width / vw)} {_n(height / vh)})"'
    opacity = f' opacity="{_n(alpha)}"' if alpha < 1 else ""
    return f"<g{scale}{opacity}>{_children(el, res, ids)}</g>"


def _viewport(el: ET.Element) -> tuple[float, float]:
    vw = _number(el.get(_ANDROID + "viewportWidth"), 0.0)
    vh = _number(el.get(_ANDROID + "viewportHeight"), 0.0)
    if vw <= 0 or vh <= 0:
        raise _Unbuilt("a vector drawable with no viewport")
    return vw, vh


def _children(el: ET.Element, res: list[Path], ids: _Ids) -> str:
    """A vector's or a group's paths and groups, in order. A `<clip-path>`
    clips what comes after it in the same group."""
    out, opened = [], 0
    for child in el:
        tag = _local(child.tag)
        if tag == "path":
            out.append(_path(child, res))
        elif tag == "group":
            out.append(f"<g{_transform(child)}>{_children(child, res, ids)}</g>")
        elif tag == "clip-path":
            cid = ids.next()
            d = html.escape(child.get(_ANDROID + "pathData") or "", quote=True)
            out.append(f'<clipPath id="{cid}"><path d="{d}"/></clipPath><g clip-path="url(#{cid})">')
            opened += 1
        else:
            raise _Unbuilt(f"a `<{tag}>` in a vector drawable, which is not drawn here")
    return "".join(out) + "</g>" * opened


def _path(el: ET.Element, res: list[Path]) -> str:
    if len(el):
        raise _Unbuilt("a path painted by an `<aapt:attr>`: a gradient, which is not drawn here")
    d = el.get(_ANDROID + "pathData") or ""
    if not d or d.startswith(("@", "?")):
        raise _Unbuilt(f"a path whose data is `{d}`, not the path itself")
    attrs = f'd="{html.escape(d, quote=True)}"'
    fill = el.get(_ANDROID + "fillColor")
    if fill:
        attrs += _paint("fill", fill, _number(el.get(_ANDROID + "fillAlpha"), 1.0), res)
        if el.get(_ANDROID + "fillType") == "evenOdd":
            attrs += ' fill-rule="evenodd"'
    else:
        attrs += ' fill="none"'
    stroke = el.get(_ANDROID + "strokeColor")
    width = _number(el.get(_ANDROID + "strokeWidth"), 0.0)
    if stroke and width > 0:
        attrs += _paint("stroke", stroke, _number(el.get(_ANDROID + "strokeAlpha"), 1.0), res)
        attrs += f' stroke-width="{_n(width)}"'
        for attr, svg in (("strokeLineCap", "stroke-linecap"), ("strokeLineJoin", "stroke-linejoin")):
            if el.get(_ANDROID + attr):
                attrs += f' {svg}="{html.escape(el.get(_ANDROID + attr) or "", quote=True)}"'
        if el.get(_ANDROID + "strokeMiterLimit"):
            attrs += f' stroke-miterlimit="{_n(_number(el.get(_ANDROID + "strokeMiterLimit"), 4.0))}"'
    return f"<path {attrs}/>"


def _transform(el: ET.Element) -> str:
    """A `<group>`'s transform, as Android applies it: about the pivot,
    scaled, then rotated, then moved."""
    def num(attr: str, default: float) -> float:
        return _number(el.get(_ANDROID + attr), default)
    px, py = num("pivotX", 0.0), num("pivotY", 0.0)
    tx, ty = num("translateX", 0.0), num("translateY", 0.0)
    sx, sy, r = num("scaleX", 1.0), num("scaleY", 1.0), num("rotation", 0.0)
    steps = []
    if tx + px or ty + py:
        steps.append(f"translate({_n(tx + px)} {_n(ty + py)})")
    if r:
        steps.append(f"rotate({_n(r)})")
    if (sx, sy) != (1.0, 1.0):
        steps.append(f"scale({_n(sx)} {_n(sy)})")
    if px or py:
        steps.append(f"translate({_n(-px)} {_n(-py)})")
    return f' transform="{" ".join(steps)}"' if steps else ""


def _paint(attr: str, value: str, alpha: float, res: list[Path]) -> str:
    rgb, own = _color(value, res)
    opacity = own * alpha
    return f' {attr}="{rgb}"' + (f' {attr}-opacity="{_n(opacity)}"' if opacity < 1 else "")


def _color(value: str, res: list[Path], depth: int = 0) -> tuple[str, float]:
    """A colour as SVG writes it, and its opacity: `#AARRGGBB` and its
    shorter forms, or a colour of the app's `values` named by `@color/`."""
    v = value.strip()
    if re.fullmatch(r"#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", v):
        h = v[1:] if len(v) > 5 else "".join(c * 2 for c in v[1:])
        h = h if len(h) == 8 else "ff" + h
        return "#" + h[2:].lower(), int(h[:2], 16) / 255
    m = _REF.match(v)
    if m and m.group("type") == "color" and not m.group("package") and depth < 8:
        found = _color_value(m.group("name"), res)
        if found is None:
            raise _Unbuilt(f"the colour `{value}` is in no values folder of the app module")
        return _color(found, res, depth + 1)
    raise _Unbuilt(f"the colour `{value}`: a theme attribute, a selector or another package's colour is not read here")


def _color_value(name: str, res: list[Path]) -> str | None:
    """`<color name="…">` of the app's `values` folders, the first set's first."""
    for folder in res:
        for f in sorted((folder / "values").glob("*.xml")):
            with contextlib.suppress(_Unbuilt):
                for el in _parse(f).iter("color"):
                    if el.get("name") == name and el.text:
                        return el.text.strip()
    return None


def _image(path: Path, side: float, data: bytes) -> str:
    uri = f"data:{_MIME[path.suffix]};base64,{base64.b64encode(data).decode('ascii')}"
    return f'<image width="{_n(side)}" height="{_n(side)}" href="{uri}"/>'


def _parse(path: Path) -> ET.Element:
    try:
        return ET.fromstring(path.read_bytes())
    except (OSError, ET.ParseError) as e:
        raise _Unbuilt(f"{path.name} does not read as XML ({e})") from None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _number(value: str | None, default: float) -> float:
    """An attribute's number, its unit (`dp`) left off; `default` where it is
    not set. A reference, `@dimen/…`, is not read."""
    if value is None:
        return default
    m = re.fullmatch(r"\s*(-?[\d.]+(?:[eE]-?\d+)?)\s*[a-z]*\s*", value)
    if not m:
        raise _Unbuilt(f"the value `{value}`, which is no number")
    try:
        return float(m.group(1))
    except ValueError:
        raise _Unbuilt(f"the value `{value}`, which is no number") from None


def _n(x: float) -> str:
    """A number as the SVG has it: four places at most, no trailing zeros."""
    s = f"{x:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s
