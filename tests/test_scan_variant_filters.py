"""`echolot scan` on a module whose script turns some of its variants off (#1074).

A benchmark module of an open-source browser applies androidx.baselineprofile,
which gives it `benchmarkRelease` and `nonMinifiedRelease` beside `release`,
and then builds two of them only:

    androidComponents {
        beforeVariants(selector().all()) { variant ->
            variant.enable = variant.buildType in ["release", "nonMinifiedRelease"]
        }
    }

`scan` listed `connectedBenchmarkReleaseAndroidTest` and drafted it, a task
`./gradlew` does not have. It reads the filter now, `beforeVariants` and the
older `variantFilter`, for each variant as the lambda sees it: what it turns
off has no task, and the app's variants none of the remaining tasks runs
against are not the one to start from. A condition on anything but the
variant is not read, and the output and the draft say so. The app's own
`variantFilter` leaves its variants out of the table the same way.

The release build of that app takes the CI's signing keys where they are and
`signingConfig = null` where they are not: the variant the remaining task
installs is unsigned on any other machine. The output says it may be, from
the `null` in one branch of the build type's `if`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import scan  # noqa: E402
from tests.support import check  # noqa: E402

APP = """
plugins {
    id 'com.android.application'
    id 'androidx.baselineprofile'
}

android {
    namespace 'com.example.app'
    defaultConfig { applicationId "com.example.app" }
    buildTypes {
        debug { applicationIdSuffix ".debug" }
        release {
            minifyEnabled true
            if (project.hasProperty('useUploadSigning')) {
                signingConfig = signingConfigs.upload
            } else {
                println "Signing properties not found, release artifacts will not be signed."
                signingConfig = null
            }
        }
    }
    flavorDimensions "store"
    productFlavors {
        internal { dimension "store" }
        fdroid { dimension "store" }
        play { dimension "store" }
    }
    variantFilter { variant ->
        def names = variant.flavors*.name
        if (names.contains("fdroid") && variant.buildType.name == "debug") {
            // no fdroidDebug
            setIgnore(true)
        }
    }
}
"""

MANIFEST = """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
  <application>
    <activity android:name=".MainActivity">
      <intent-filter>
        <action android:name="android.intent.action.MAIN" />
        <category android:name="android.intent.category.LAUNCHER" />
      </intent-filter>
    </activity>
  </application>
</manifest>
"""

PROFILEABLE = """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
  <application><profileable android:shell="true" /></application>
</manifest>
"""

FILTER = """androidComponents {
    beforeVariants(selector().all()) { variant ->
        variant.enable = variant.buildType in ["release", "nonMinifiedRelease"]
    }
}
"""

BENCH_SCRIPT = """
plugins {
    id 'com.android.test'
    id 'androidx.baselineprofile'
}

android {
    namespace 'com.example.macrobenchmark'
    defaultConfig { missingDimensionStrategy "store", "internal" }
    buildTypes {
        release { signingConfig signingConfigs.debug }
    }
    targetProjectPath = ":app"
}

FILTER
"""

BENCH = """
package com.example.macrobenchmark

import androidx.benchmark.macro.StartupMode
import androidx.benchmark.macro.StartupTimingMetric
import androidx.benchmark.macro.junit4.MacrobenchmarkRule

class StartupBenchmark {
    @get:Rule val rule = MacrobenchmarkRule()

    @Test
    fun startup() = rule.measureRepeated(
        packageName = "com.example.app",
        metrics = listOf(StartupTimingMetric()),
        startupMode = StartupMode.COLD,
    ) { startActivityAndWait() }
}
"""

TASK = ":macrobenchmark:connected{}AndroidTest"


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def repo(root: Path, app: str = APP, filter: str = FILTER) -> Path:
    _write(root, "settings.gradle", "include ':app', ':macrobenchmark'\n")
    _write(root, "build.gradle", "")
    _write(root, "app/build.gradle", app)
    _write(root, "app/src/main/AndroidManifest.xml", MANIFEST)
    # `internal` is profileable by its own manifest, as the browser's is.
    _write(root, "app/src/internal/AndroidManifest.xml", PROFILEABLE)
    _write(root, "app/src/main/java/com/example/app/App.kt", "package com.example.app\nclass App\n")
    _write(root, "macrobenchmark/build.gradle", BENCH_SCRIPT.replace("FILTER", filter))
    _write(root, "macrobenchmark/src/main/java/com/example/macrobenchmark/StartupBenchmark.kt", BENCH)
    return root


def test_the_tasks_are_those_of_the_variants_it_builds(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    b = facts.benchmarks[0]
    check("benchmarkRelease is off", b["off"] == ["benchmarkRelease"] and not b["unsure"], b)
    check("and has no task",
          scan.gradle_tasks(b, facts.variants) == [TASK.format("Release"), TASK.format("NonMinifiedRelease")],
          scan.gradle_tasks(b, facts.variants))
    text = scan.render(facts)
    check("the list names the two",
          "- gradle tasks, by the variants: `:macrobenchmark:connectedReleaseAndroidTest`, "
          "`:macrobenchmark:connectedNonMinifiedReleaseAndroidTest` —" in text, text)
    check("and says which is off, and by what",
          "- beforeVariants in macrobenchmark/build.gradle turns off `benchmarkRelease`: gradle has no "
          "`:macrobenchmark:connectedBenchmarkReleaseAndroidTest`" in text, text)


def test_the_draft_measures_what_the_task_installs(tmp_path: Path) -> None:
    """The task left runs against `internalRelease`: the package, the
    mapping and the variant the draft names are that one's, and the line
    says what the module turned off and how to measure that instead."""
    facts = scan.describe(repo(tmp_path), devices=False)
    chosen = scan.preferred(facts.variants)
    check("internalRelease, which the task runs against", chosen["name"] == "internalRelease", chosen)
    off = {v["name"] for v in facts.variants if v.get("benchmark_off")}
    check("the benchmark builds are marked", {"internalBenchmarkRelease", "playBenchmarkRelease"} <= off, off)
    text = "\n".join(scan.skeleton(facts))
    check("the task that exists", f'gradle_task: "{TASK.format("Release")}"' in text, text)
    check("its mapping", "mapping: app/build/outputs/mapping/internalRelease/mapping.txt" in text, text)
    check("the evidence says why",
          "beforeVariants in macrobenchmark/build.gradle turns its benchmarkRelease off, so the task runs "
          "against internalRelease, not internalBenchmarkRelease" in text, text)
    words = scan.render(facts)
    check("the output says what to change to measure the benchmark build",
          "`:macrobenchmark` turns its `benchmarkRelease` off (beforeVariants in macrobenchmark/build.gradle), "
          "so none of its tasks runs against `internalBenchmarkRelease`" in words
          and "let that script build `benchmarkRelease` too; "
              "`:macrobenchmark:connectedBenchmarkReleaseAndroidTest` then runs against it" in words, words)


def test_a_release_that_may_be_unsigned_is_said_to_be(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    words = scan.render(facts)
    check("in the output",
          "It may be built unsigned: buildTypes.release of app/build.gradle sets `signingConfig = null` "
          "in one branch" in words, words)
    text = "\n".join(scan.skeleton(facts))
    check("and in the draft's evidence",
          "buildTypes.release of app/build.gradle sets signingConfig = null in one branch" in text, text)
    # The plugin's build type is not built as release's block says: nothing
    # is said of it where it is the one to start from.
    plain = scan.describe(repo(tmp_path / "plain", filter=""), devices=False)
    check("the plugin's benchmark build without the filter",
          scan.preferred(plain.variants)["name"] == "internalBenchmarkRelease", plain.variants)
    check("and no word of signing for it", "unsigned" not in scan.render(plain), scan.render(plain))


def test_how_a_build_type_signs(tmp_path: Path) -> None:
    check("set", scan._signing("signingConfig signingConfigs.release") == "set")
    check("set to null", scan._signing("minifyEnabled true\nsigningConfig = null") == "null")
    check("null in an if", scan._signing("if (x) {\n signingConfig = null\n}") == "null in a branch")
    check("null in a one-line if", scan._signing('if (System.getenv("CI") == null) signingConfig = null')
          == "null in a branch")
    check("null on the line under an if",
          scan._signing("if (!file('keys').exists())\n    signingConfig null") == "null in a branch")
    check("null after an else", scan._signing("if (keys) { }\nelse signingConfig = null") == "null in a branch")
    check("null after a call is outright",
          scan._signing('proguardFiles(getDefaultProguardFile("x"))\nsigningConfig = null') == "null")
    check("null after a statement on the line is outright",
          scan._signing("isMinifyEnabled = true; signingConfig = null") == "null")
    check("null after a parenthesis this did not see open is outright",
          scan._signing("x)\nsigningConfig = null") == "null")
    check("Kotlin's if-expression",
          scan._signing("signingConfig = if (keys) signingConfigs.getByName(\"r\") else null")
          == "null in a branch")
    check("silent", scan._signing("minifyEnabled true") is None)
    check("signingConfigs is another block", scan._signing("signingConfigs { release { } }") is None)


def test_the_app_s_own_filter_leaves_its_variants_out(tmp_path: Path) -> None:
    facts = scan.describe(repo(tmp_path), devices=False)
    names = [v["name"] for v in facts.variants]
    check("no fdroidDebug", "fdroidDebug" not in names and "internalDebug" in names, names)
    check("said where", facts.app["variants_off"] == {"names": ["fdroidDebug"],
                                                      "by": "variantFilter in app/build.gradle"},
          facts.app)
    check("and in the output", "`fdroidDebug` is not built: variantFilter in app/build.gradle turns it off."
          in scan.render(facts), scan.render(facts))


def test_a_condition_not_read_is_said_and_drops_nothing(tmp_path: Path) -> None:
    filt = """androidComponents {
    beforeVariants { variant ->
        if (System.getenv("CI") != null) {
            variant.enable = false
        }
    }
}
"""
    facts = scan.describe(repo(tmp_path, filter=filt), devices=False)
    b = facts.benchmarks[0]
    check("nothing off, everything unsure",
          not b["off"] and b["unsure"] == ["release", "benchmarkRelease", "nonMinifiedRelease"], b)
    check("the tasks are all listed", len(scan.gradle_tasks(b, facts.variants)) == 3)
    check("the draft is as without the filter",
          scan.preferred(facts.variants)["name"] == "internalBenchmarkRelease", facts.variants)
    words = scan.render(facts)
    check("the output quotes the condition",
          "which of its variants gradle builds is decided where this does not read it, "
          '`if (System.getenv("CI") != null)` of beforeVariants in macrobenchmark/build.gradle' in words
          and "may not exist" in words, words)
    text = "\n".join(scan.skeleton(facts))
    check("and the draft's evidence, with how to see the tasks",
          "if (System.getenv('CI') != null)" in text
          and "`./gradlew :macrobenchmark:tasks --all | grep connected` lists the tasks there are" in text, text)


def test_a_condition_on_a_gradle_property_in_the_lambda_is_read(tmp_path: Path) -> None:
    """The `if` is read as it is around the filter: one that runs only with
    `-Pci` runs in no build the draft starts, and nothing is unsure."""
    filt = """androidComponents {
    beforeVariants { variant ->
        if (project.hasProperty("ci")) {
            variant.enable = false
        }
    }
}
"""
    facts = scan.describe(repo(tmp_path, filter=filt), devices=False)
    b = facts.benchmarks[0]
    check("nothing off, nothing unsure, nothing needed",
          not b["off"] and not b["unsure"] and not b.get("needs") and not b["filter_unread"], b)
    check("the tasks are all listed", len(scan.gradle_tasks(b, facts.variants)) == 3)
    words = scan.render(facts)
    check("no condition said", "does not read it" not in words and "-Pci" not in words, words)


def test_every_variant_off_drafts_no_task(tmp_path: Path) -> None:
    filt = "androidComponents { beforeVariants { it.enable = false } }\n"
    facts = scan.describe(repo(tmp_path, filter=filt), devices=False)
    text = "\n".join(scan.skeleton(facts))
    check("no task", 'gradle_task: "?"' in text, text)
    check("and why", "turns off every variant of the module: no task runs it" in text, text)


def test_one_build_type_off_in_the_kotlin_dsl(tmp_path: Path) -> None:
    """Only `nonMinifiedRelease` off: the benchmark build is still the one to
    start from, and nothing is said of a variant passed over."""
    filt = """androidComponents {
    beforeVariants(selector().withBuildType("nonMinifiedRelease")) { variantBuilder ->
        variantBuilder.enable = false
    }
}
"""
    facts = scan.describe(repo(tmp_path, filter=filt), devices=False)
    b = facts.benchmarks[0]
    check("its task alone is gone",
          scan.gradle_tasks(b, facts.variants) == [TASK.format("Release"), TASK.format("BenchmarkRelease")],
          scan.gradle_tasks(b, facts.variants))
    check("the benchmark build", scan.preferred(facts.variants)["name"] == "internalBenchmarkRelease")
    check("no line for it", "let that script build" not in scan.render(facts))


def test_a_release_the_module_does_not_declare(tmp_path: Path) -> None:
    """AGP gives every module `debug` and `release`, and the list leaves them
    out unless the module declares them. One the filter names and keeps is
    one whose task runs: without it, the module would have had no task."""
    root = repo(tmp_path)
    script = root / "macrobenchmark/build.gradle"
    script.write_text(script.read_text(encoding="utf-8").replace(
        "        release { signingConfig signingConfigs.debug }\n", ""), encoding="utf-8")
    facts = scan.describe(root, devices=False)
    b = facts.benchmarks[0]
    check("release is there", b["build_types"][0] == "release" and "debug" not in b["build_types"], b)
    check("and its task",
          scan.gradle_tasks(b, facts.variants) == [TASK.format("Release"), TASK.format("NonMinifiedRelease")],
          scan.gradle_tasks(b, facts.variants))


def test_the_tests_of_a_test_module_are_the_module(tmp_path: Path) -> None:
    """`enableAndroidTest` is an app's or a library's: in a `com.android.test`
    module it turns nothing off, and a condition on it is not a doubt."""
    filt = """androidComponents {
    beforeVariants { (it as HasAndroidTestBuilder).enableAndroidTest = project.file("src/androidTest").exists() }
}
"""
    facts = scan.describe(repo(tmp_path, filter=filt), devices=False)
    b = facts.benchmarks[0]
    check("nothing off or unsure", not b["off"] and not b["unsure"], b)


def _variant(name: str, build_type: str, flavors: tuple[str, ...] = ()) -> dict:
    return {"name": name, "build_type": build_type, "flavor_names": list(flavors),
            "flavor": scan._flavor_word(list(flavors)) or None}


TYPES = [_variant("release", "release"), _variant("benchmarkRelease", "benchmarkRelease"),
         _variant("nonMinifiedRelease", "nonMinifiedRelease"), _variant("debug", "debug")]
FLAVOURED = [_variant(f + b.capitalize(), b, (f,)) for f in ("internal", "fdroid", "play") for b in ("debug", "release")]


def _off(script: str, variants: list[dict] = TYPES, keys: tuple[str, ...] = ("enable",)) -> dict:
    return scan.turned_off(scan._strip(script), variants, keys)


def test_the_forms_a_filter_is_written_in() -> None:
    cases = [
        ("Groovy's `in` a list", 'androidComponents { beforeVariants { v -> v.enable = v.buildType in ["release"] } }',
         TYPES, ["benchmarkRelease", "nonMinifiedRelease", "debug"]),
        ("Kotlin's `!in` listOf",
         'androidComponents { beforeVariants { it.enable = it.buildType !in listOf("debug", "benchmarkRelease") } }',
         TYPES, ["benchmarkRelease", "debug"]),
        ("an `if` over two lines",
         'androidComponents { beforeVariants { b ->\n  if (b.buildType == "debug" ||\n      b.buildType == '
         '"nonMinifiedRelease") {\n    b.enable = false\n  }\n} }',
         TYPES, ["nonMinifiedRelease", "debug"]),
        ("a selector by build type", 'androidComponents { beforeVariants(selector().withBuildType("debug")) '
         '{ it.enable = false } }', TYPES, ["debug"]),
        ("a selector by name pattern", 'androidComponents { beforeVariants(selector().withName('
         'Pattern.compile(".*Release"))) { it.enable = false } }', TYPES,
         ["benchmarkRelease", "nonMinifiedRelease"]),
        ("a selector by flavour and build type", 'androidComponents { beforeVariants(selector()'
         '.withFlavor("store" to "fdroid").withBuildType("debug")) { it.enable = false } }',
         FLAVOURED, ["fdroidDebug"]),
        ("productFlavors and a pair, with an else",
         'androidComponents { beforeVariants { if (it.productFlavors.contains("store" to "play") && '
         'it.buildType == "release") { it.enable = false } else { it.enable = true } } }',
         FLAVOURED, ["playRelease"]),
        ("Kotlin's variantFilter, on `this`",
         'android { variantFilter { if (buildType.name == "debug" && flavors.map { it.name }.contains("play")) '
         'ignore = true } }', FLAVOURED, ["playDebug"]),
        ("Groovy's flavors.any", 'android { variantFilter { variant -> if (variant.flavors.any { it.name == '
         '"internal" } && variant.buildType.name == "release") variant.ignore = true } }',
         FLAVOURED, ["internalRelease"]),
        ("getters", 'android { variantFilter { variant -> if (variant.getBuildType().getName().equals("debug")) '
         'variant.setIgnore(true) } }', TYPES, ["debug"]),
    ]
    for name, script, variants, want in cases:
        got = _off(script, variants)
        check(name, got["off"] == want and not got["unsure"], got)


def test_what_is_not_read_is_unsure() -> None:
    got = _off('androidComponents { beforeVariants { if (it.buildType == "debug" || '
               'project.hasProperty("x")) it.enable = false } }')
    check("an `||` true of debug alone decides it; the rest are unsure",
          got["off"] == ["debug"] and got["unsure"] == ["release", "benchmarkRelease", "nonMinifiedRelease"], got)
    got = _off('androidComponents { beforeVariants { it.enable = when (it.buildType) { "debug" -> false; '
               'else -> true } } }')
    check("a `when`", got["unsure"] == [v["name"] for v in TYPES] and got["unread"], got)
    got = _off('androidComponents { beforeVariants(selector().withBuildType(types)) { it.enable = false } }')
    check("a selector not read", got["unsure"] == [v["name"] for v in TYPES], got)
    got = _off('androidComponents { beforeVariants { it.enableUnitTest = false } }')
    check("local tests are no part of being built", not got["off"] and not got["unsure"] and not got["by"], got)
    got = _off('androidComponents { onVariants { it.enable = false } }')
    check("onVariants comes too late to turn one off", not got["off"] and not got["by"], got)
    got = _off('// androidComponents { beforeVariants { it.enable = false } }')
    check("a comment is no filter", not got["off"], got)


def test_a_filter_in_the_build_code_is_said_not_read(tmp_path: Path) -> None:
    """A convention plugin's `beforeVariants` applies to modules of every
    kind its text does not tell apart: the variants stay, and a note says
    what decides."""
    root = repo(tmp_path, filter="")
    _write(root, "settings.gradle", "includeBuild('build-logic')\ninclude ':app', ':macrobenchmark'\n")
    _write(root, "build-logic/build.gradle.kts", "plugins { `kotlin-dsl` }\n"
           'gradlePlugin { plugins { register("app") { id = "example.app"; '
           'implementationClass = "AppPlugin" } } }\n')
    _write(root, "build-logic/src/main/kotlin/AppPlugin.kt",
           "class AppPlugin : Plugin<Project> {\n  override fun apply(target: Project) {\n"
           "    target.extensions.configure<ApplicationAndroidComponentsExtension> {\n"
           '      beforeVariants { if (target.hasProperty("lean")) it.enable = false }\n'
           "    }\n  }\n}\n")
    script = root / "app/build.gradle"
    script.write_text(script.read_text(encoding="utf-8").replace(
        "id 'com.android.application'", "id 'com.android.application'\n    id 'example.app'"), encoding="utf-8")
    facts = scan.describe(root, devices=False)
    check("the note names the file and the plugin",
          any("beforeVariants in build-logic/src/main/kotlin/AppPlugin.kt, which the plugin `example.app` "
              "app/build.gradle applies runs" in n for n in facts.notes), facts.notes)
    check("and no variant is left out", "fdroidRelease" in [v["name"] for v in facts.variants])
