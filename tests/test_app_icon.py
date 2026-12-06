#!/usr/bin/env python3
"""Setup reads the app's icon from the app module's sources (`echolot/app_icon.py`).

What is pinned here:

  - the four projects of the issue: PNGs at each density give the densest;
    an adaptive icon with a vector background gives one SVG, cut to the 72
    of its 108 with rounded corners; a placeholder takes the variant's
    value and the variant's folder; no icon gives no file and a reason;
  - where the name comes from: `roundIcon`, a variant's manifest, a
    flavour's placeholder written in Groovy, `res` beside a manifest kept
    the older way;
  - what is drawn and how: a WebP, a bitmap layer, groups, clip paths and
    strokes, a lone vector; and each icon that is not drawn, with its reason,
    or the bitmap of the same name in its place;
  - that a second setup replaces the file, and that a file that cannot be
    written leaves a reason.

Nothing here needs a phone. The projects are made up, `com.example.app`.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import app_icon, scan  # noqa: E402
from tests.support import check  # noqa: E402

ANDROID = 'xmlns:android="http://schemas.android.com/apk/res/android"'
LAUNCHER = ('<intent-filter><action android:name="android.intent.action.MAIN" />'
            '<category android:name="android.intent.category.LAUNCHER" /></intent-filter>')
SCRIPT = """plugins { id("com.android.application") }
android {
    namespace = "com.example.app"
    defaultConfig {
        applicationId = "com.example.app"
        manifestPlaceholders["appIcon"] = "@mipmap/ic_launcher"
    }
    buildTypes {
        create("benchmark") {
            initWith(getByName("release"))
            manifestPlaceholders += mapOf("appIcon" to "@mipmap/ic_launcher_bench")
        }
    }
}
"""
RES = "app/src/main/res/"


def manifest(attrs: str = ' android:icon="@mipmap/ic_launcher"') -> str:
    return (f'<manifest {ANDROID}><!-- <application android:icon="@mipmap/commented_out"> -->'
            f'<application{attrs}><activity android:name=".MainActivity">{LAUNCHER}</activity>'
            '</application></manifest>\n')


def vector(side: int = 108, body: str = "", attrs: str = "") -> str:
    body = body or f'<path android:fillColor="#FF000000" android:pathData="M0,0h{side}v{side}h-{side}z"/>'
    return (f'<vector {ANDROID} android:width="108dp" android:height="108dp" android:viewportWidth="{side}" '
            f'android:viewportHeight="{side}"{attrs}>{body}</vector>\n')


def adaptive(back: str = "@color/brand", front: str = "@drawable/front") -> str:
    return (f'<adaptive-icon {ANDROID}><background android:drawable="{back}"/>'
            f'<foreground android:drawable="{front}"/></adaptive-icon>\n')


def project(root: Path, files: dict[str, str | bytes], script: str = SCRIPT, name: str = "build.gradle.kts") -> Path:
    for rel, body in {"settings.gradle.kts": 'include(":app")\n', f"app/{name}": script,
                      "app/src/main/AndroidManifest.xml": manifest(), **files}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(body if isinstance(body, bytes) else body.encode())
    return root


def facts_of(root: Path) -> scan.Facts:
    return scan.describe(root, devices=False)


def icon_of(root: Path, files: dict[str, str | bytes], script: str = SCRIPT, name: str = "build.gradle.kts") -> app_icon.Icon:
    return app_icon.read(root, facts_of(project(root, files, script, name)))


def written(root: Path) -> dict[str, bytes]:
    folder = root / app_icon.FOLDER
    return {p.name: p.read_bytes() for p in folder.iterdir()} if folder.is_dir() else {}


# --- the four projects of the issue ------------------------------------------------------------------

def test_of_pngs_at_each_density_the_densest_is_taken(tmp_path):
    project(tmp_path, {f"{RES}mipmap-{d}/ic_launcher.png": d.encode()
                       for d in ("ldpi", "mdpi", "hdpi", "xhdpi", "xxhdpi", "xxxhdpi", "560dpi", "nodpi")})
    said = app_icon.save(tmp_path, facts_of(tmp_path))
    check("the xxxhdpi file, as it is", written(tmp_path) == {"app-icon.png": b"xxxhdpi"}, written(tmp_path))
    check("and where it came from", said == {"file": ".echolot/out/app-icon.png",
                                              "from": f"{RES}mipmap-xxxhdpi/ic_launcher.png"}, said)


def test_an_adaptive_icon_with_a_vector_background_is_one_svg(tmp_path):
    project(tmp_path, {f"{RES}mipmap-anydpi-v26/ic_launcher.xml": adaptive(back="@drawable/back"),
                       f"{RES}mipmap-xxxhdpi/ic_launcher.png": b"older launchers",
                       f"{RES}drawable/back.xml": vector(24, '<path android:fillColor="@color/brand" '
                                                             'android:pathData="M0,0h24v24h-24z"/>'),
                       f"{RES}drawable/front.xml": vector(108, '<path android:fillColor="#80FFFFFF" '
                                                               'android:pathData="M30,30h48v48h-48z"/>'),
                       f"{RES}values/colors.xml": '<resources><color name="brand">@color/deep</color>'
                                                  '<color name="deep">#3366CC</color></resources>\n'})
    app_icon.save(tmp_path, facts_of(tmp_path))
    svg = written(tmp_path)["app-icon.svg"].decode()
    check("only the SVG", list(written(tmp_path)) == ["app-icon.svg"], written(tmp_path))
    check("cut to the 72 in the middle of 108, the corners rounded to 6", svg == (
        '<svg xmlns="http://www.w3.org/2000/svg" width="72" height="72" viewBox="18 18 72 72">'
        '<clipPath id="shown"><rect x="18" y="18" width="72" height="72" rx="6"/></clipPath>'
        '<g clip-path="url(#shown)">'
        '<g transform="scale(4.5 4.5)"><path d="M0,0h24v24h-24z" fill="#3366cc"/></g>'
        '<g><path d="M30,30h48v48h-48z" fill="#ffffff" fill-opacity="0.502"/></g>'
        '</g></svg>\n'), svg)


def test_a_placeholder_takes_the_variants_icon_from_the_variants_folder(tmp_path):
    project(tmp_path, {"app/src/main/AndroidManifest.xml": manifest(' android:icon="${appIcon}"'),
                       f"{RES}mipmap-xxxhdpi/ic_launcher.png": b"main",
                       "app/src/benchmark/res/mipmap-xxhdpi/ic_launcher_bench.png": b"benchmark"})
    facts = facts_of(tmp_path)
    check("the variant scan drafts is the benchmark build", scan.preferred(facts.variants)["name"] == "benchmark")
    said = app_icon.save(tmp_path, facts)
    check("its icon, from its own folder", written(tmp_path) == {"app-icon.png": b"benchmark"}
          and said["from"] == "app/src/benchmark/res/mipmap-xxhdpi/ic_launcher_bench.png", said)


def test_no_icon_is_no_file_and_a_reason(tmp_path):
    project(tmp_path, {"app/src/main/AndroidManifest.xml": manifest("")})
    said = app_icon.save(tmp_path, facts_of(tmp_path))
    check("nothing written", written(tmp_path) == {}, written(tmp_path))
    check("and why", said == {"reason": "the app's manifest names no android:icon and no android:roundIcon"}, said)


# --- where the name comes from -----------------------------------------------------------------------

def test_round_icon_where_there_is_no_icon(tmp_path):
    icon = icon_of(tmp_path, {"app/src/main/AndroidManifest.xml": manifest(' android:roundIcon="@mipmap/round"'),
                              f"{RES}mipmap-hdpi/round.png": b"round"})
    check("the round one", icon.data == b"round" and icon.path == app_icon.FOLDER / "app-icon.png", icon)


def test_the_variants_own_manifest_comes_before_main(tmp_path):
    icon = icon_of(tmp_path, {"app/src/benchmark/AndroidManifest.xml": manifest(' android:icon="@drawable/own"'),
                              "app/src/benchmark/res/drawable/own.png": b"own",
                              f"{RES}mipmap-hdpi/ic_launcher.png": b"main"})
    check("the benchmark build's", icon.data == b"own", icon)


def test_a_flavours_placeholder_written_in_groovy(tmp_path):
    script = """apply plugin: 'com.android.application'
android {
    namespace 'com.example.app'
    defaultConfig { applicationId 'com.example.app'; manifestPlaceholders = [appIcon: '@mipmap/ic_launcher'] }
    flavorDimensions 'store'
    productFlavors {
        free { dimension 'store'; isDefault = true
            manifestPlaceholders = [
                appIcon: '@mipmap/ic_free',
            ]
        }
        paid { dimension 'store'; manifestPlaceholders.put("appIcon", "@mipmap/ic_paid") }
    }
}
"""
    icon = icon_of(tmp_path, {"app/src/main/AndroidManifest.xml": manifest(' android:icon="${appIcon}"'),
                              f"{RES}mipmap-hdpi/ic_free.png": b"free", f"{RES}mipmap-hdpi/ic_paid.png": b"paid"},
                   script, "build.gradle")
    check("the default flavour's", icon.data == b"free", icon)


def test_a_placeholder_the_script_does_not_set(tmp_path):
    icon = icon_of(tmp_path, {"app/src/main/AndroidManifest.xml": manifest(' android:icon="${launcherIcon}"')})
    check("no file, and the placeholder named", icon.path is None and icon.reason ==
          "the manifest's icon is `${launcherIcon}`, and the build script sets no string for it in the "
          "manifestPlaceholders of benchmark", icon)


def test_a_placeholder_set_in_a_block_on_one_line(tmp_path):
    check("the statement ends where the block it is in closes",
          app_icon._set_in('run { manifestPlaceholders["appIcon"] = "@mipmap/a" }', "appIcon") == "@mipmap/a")


def test_a_placeholder_where_the_app_has_no_build_script(tmp_path):
    facts = facts_of(project(tmp_path, {"app/src/main/AndroidManifest.xml": manifest(' android:icon="${appIcon}"')}))
    assert facts.app is not None
    facts.app["build_script"] = None
    icon = app_icon.read(tmp_path, facts)
    check("no file, and the placeholder named", icon.path is None and "`${appIcon}`" in (icon.reason or ""), icon)


def test_res_beside_a_manifest_kept_the_older_way(tmp_path):
    script = SCRIPT.replace('    buildTypes {', '    sourceSets { getByName("main") { manifest.srcFile("AndroidManifest.xml") } }\n'
                                               '    buildTypes {')
    project(tmp_path, {"app/AndroidManifest.xml": manifest(), "app/res/mipmap-mdpi/ic_launcher.png": b"old"}, script)
    (tmp_path / "app/src/main/AndroidManifest.xml").unlink()
    icon = app_icon.read(tmp_path, facts_of(tmp_path))
    check("read from app/res", icon.data == b"old" and icon.source == "app/res/mipmap-mdpi/ic_launcher.png", icon)


def test_no_app_no_icon(tmp_path):
    check("no facts", app_icon.read(tmp_path, None).reason == "no app module was found")
    check("no app", app_icon.read(tmp_path, scan.Facts(root=str(tmp_path))).reason == "no app module was found")


# --- what is drawn -----------------------------------------------------------------------------------

def test_a_webp_is_held_in_an_svg(tmp_path):
    icon = icon_of(tmp_path, {f"{RES}mipmap-xxhdpi/ic_launcher.webp": b"RIFF"})
    check("an SVG with the WebP as a data URI", icon.data == (
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1">'
        b'<image width="1" height="1" href="data:image/webp;base64,UklGRg=="/></svg>\n'), icon)


def test_a_bitmap_layer_and_a_colour_written_in_place(tmp_path):
    icon = icon_of(tmp_path, {f"{RES}mipmap-anydpi/ic_launcher.xml": adaptive("#F00", "@mipmap/front"),
                              f"{RES}mipmap-mdpi/front.png": b"a", f"{RES}mipmap-xhdpi/front.png": b"b"})
    svg = icon.data.decode()
    check("the colour as a rect, the densest bitmap as an image of 108",
          '<rect width="108" height="108" fill="#ff0000"/><image width="108" height="108" '
          'href="data:image/png;base64,Yg=="/>' in svg, svg)


def test_groups_clip_paths_and_strokes(tmp_path):
    body = ('<group android:pivotX="12" android:pivotY="12" android:rotation="45" android:scaleX="2" '
            'android:translateX="1"><clip-path android:pathData="M0,0h12v12z"/>'
            '<path android:strokeColor="#40000000" android:strokeWidth="2dp" android:strokeLineCap="round" '
            'android:strokeLineJoin="bevel" android:strokeMiterLimit="8" android:fillColor="#123" '
            'android:fillType="evenOdd" android:fillAlpha="0.5" android:pathData="M1,1L2,2"/></group>'
            '<group><path android:pathData="M3,3"/></group>')
    icon = icon_of(tmp_path, {f"{RES}drawable/ic_launcher.xml": vector(24, body, ' android:alpha="0.5"'),
                              "app/src/main/AndroidManifest.xml": manifest(' android:icon="@drawable/ic_launcher"')})
    check("a lone vector is an SVG of its viewport, drawn as Android draws it", icon.data.decode() == (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><g opacity="0.5">'
        '<g transform="translate(13 12) rotate(45) scale(2 1) translate(-12 -12)">'
        '<clipPath id="c1"><path d="M0,0h12v12z"/></clipPath><g clip-path="url(#c1)">'
        '<path d="M1,1L2,2" fill="#112233" fill-opacity="0.5" fill-rule="evenodd" stroke="#000000" '
        'stroke-opacity="0.251" stroke-width="2" stroke-linecap="round" stroke-linejoin="bevel" '
        'stroke-miterlimit="8"/></g></g><g><path d="M3,3" fill="none"/></g></g></svg>\n'), icon.data)


GRADIENT = ('<path android:pathData="M0,0h108v108z" xmlns:aapt="http://schemas.android.com/aapt">'
            '<aapt:attr name="android:fillColor"><gradient/></aapt:attr></path>')


@pytest.mark.parametrize("files, reason", [
    ({f"{RES}mipmap-anydpi-v26/ic_launcher.xml": adaptive("#fff", "@drawable/front"),
      f"{RES}drawable/front.xml": vector(body=GRADIENT)},
     "app/src/main/res/mipmap-anydpi-v26/ic_launcher.xml: a path painted by an `<aapt:attr>`: a gradient, "
     "which is not drawn here"),
    ({"app/src/main/AndroidManifest.xml": manifest(' android:icon="@android:drawable/sym_def_app_icon"')},
     "`@android:drawable/sym_def_app_icon` is the platform's, not in the app module's sources"),
    ({"app/src/main/AndroidManifest.xml": manifest(' android:icon="@com.example.ui:mipmap/icon"')},
     "`@com.example.ui:mipmap/icon` is the package com.example.ui's, not in the app module's sources"),
    ({}, "`@mipmap/ic_launcher` is in no res folder of the app module: a library's, or one made at build time"),
    ({"app/src/main/AndroidManifest.xml": manifest(' android:icon="ic_launcher"')}, "`ic_launcher` names no resource"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": f'<inset {ANDROID}/>'},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: a `<inset>` drawable, which is not drawn here"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": "<adaptive-icon"},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: ic_launcher.xml does not read as XML "
     "(unclosed token: line 1, column 0)"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": f"<adaptive-icon {ANDROID}/>"},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: an adaptive icon with no background and no foreground"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": f"<adaptive-icon {ANDROID}><background><inset/></background>"
                                             "</adaptive-icon>"},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: the background is drawn inline, not named by android:drawable"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": adaptive(front="@drawable/front"),
      f"{RES}drawable/front.xml": f"<layer-list {ANDROID}/>", f"{RES}values/colors.xml": "<resources/>"},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: the colour `@color/brand` is in no values folder of the "
     "app module"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": adaptive("?attr/colorPrimary")},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: `?attr/colorPrimary` names no resource"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": adaptive("#ffff", "@drawable/front"),
      f"{RES}drawable/front.xml": f"<layer-list {ANDROID}/>"},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: the foreground is a `<layer-list>` drawable, "
     "which is not drawn here"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": adaptive("@android:color/white")},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: the colour `@android:color/white`: a theme attribute, "
     "a selector or another package's colour is not read here"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": vector(attrs=' android:tint="?attr/colorControlNormal"')},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: a vector drawable with a tint"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": vector().replace('android:viewportWidth="108"', "")},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: a vector drawable with no viewport"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": vector(body="<text/>")},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: a `<text>` in a vector drawable, which is not drawn here"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": vector(body='<path android:pathData="@string/shape"/>')},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: a path whose data is `@string/shape`, not the path itself"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": vector(attrs=' android:alpha="@dimen/half"')},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: the value `@dimen/half`, which is no number"),
    ({f"{RES}mipmap-anydpi/ic_launcher.xml": vector(attrs=' android:alpha="1.2.3"')},
     "app/src/main/res/mipmap-anydpi/ic_launcher.xml: the value `1.2.3`, which is no number"),
], ids=["gradient", "platform", "library", "nowhere", "no reference", "inset", "no xml", "empty", "inline",
        "no colour", "theme attribute", "layer list", "platform colour", "tint", "no viewport", "text", "path resource",
        "dimension", "no number"])
def test_an_icon_that_is_not_drawn_is_no_file_and_says_why(tmp_path, files, reason):
    icon = icon_of(tmp_path, {f"{RES}values/colors.xml": "<resources/>", **files})
    check("no file", icon.path is None and not icon.data, icon)
    check("and why", icon.reason == reason, icon.reason)


def test_an_icon_that_is_not_drawn_gives_way_to_the_bitmap_of_its_name(tmp_path):
    icon = icon_of(tmp_path, {f"{RES}mipmap-anydpi-v26/ic_launcher.xml": adaptive("#fff", "@drawable/front"),
                              f"{RES}drawable/front.xml": vector(body=GRADIENT),
                              f"{RES}mipmap-xxhdpi/ic_launcher.png": b"bitmap"})
    check("the PNG", icon.data == b"bitmap" and icon.suffix == ".png", icon)


# --- written once, in place of the last ---------------------------------------------------------------

def test_a_second_setup_replaces_the_file_and_a_failed_write_says_why(tmp_path, monkeypatch):
    project(tmp_path, {f"{RES}mipmap-xxhdpi/ic_launcher.png": b"png"})
    app_icon.save(tmp_path, facts_of(tmp_path))
    (tmp_path / f"{RES}mipmap-xxhdpi/ic_launcher.png").unlink()
    (tmp_path / f"{RES}mipmap-anydpi/ic_launcher.xml").parent.mkdir(parents=True)
    (tmp_path / f"{RES}mipmap-anydpi/ic_launcher.xml").write_text(vector(), encoding="utf-8")
    app_icon.save(tmp_path, facts_of(tmp_path))
    check("the SVG in place of the PNG", list(written(tmp_path)) == ["app-icon.svg"], written(tmp_path))
    (tmp_path / "app/src/main/AndroidManifest.xml").write_text(manifest(""), encoding="utf-8")
    said = app_icon.save(tmp_path, facts_of(tmp_path))
    check("and none where there is none now", written(tmp_path) == {} and "reason" in said, said)

    def refuse(self, data):
        raise PermissionError(13, "Permission denied")
    (tmp_path / "app/src/main/AndroidManifest.xml").write_text(manifest(), encoding="utf-8")
    monkeypatch.setattr(Path, "write_bytes", refuse)
    said = app_icon.save(tmp_path, facts_of(tmp_path))
    check("a file that cannot be written leaves the reason",
          said == {"reason": ".echolot/out/app-icon.svg could not be written: Permission denied"}, said)
