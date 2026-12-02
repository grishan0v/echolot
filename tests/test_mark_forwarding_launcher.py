"""`echolot mark` where the launcher only forwards to another Activity (#1109).

A splash Activity that draws nothing starts the main Activity and finishes.
`mark` proposed the splash's `onCreate` and looked no further, so the marker
bracketed the hand-over and none of the first screen's work. The Activity
the launcher starts is proposed beside it, with a note that says so.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import mark, selftest  # noqa: E402
from tests.support import check  # noqa: E402

PKG = "app/src/main/java/com/example/app"

SPLASH_JAVA = """package com.example.app;

public class SplashActivity extends AppCompatActivity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        View content = findViewById(android.R.id.content);
        content.getViewTreeObserver().addOnPreDrawListener(() -> false);
        executor.execute(() -> {
            openDatabase();
            runOnUiThread(() -> {
                startActivity(new Intent(this, MainActivity.class));
                finish();
            });
        });
    }
}
"""

MAIN_JAVA = """package com.example.app;

public class MainActivity extends AppCompatActivity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.main);
    }
}
"""

SPLASH_KT = """package com.example.app

class SplashActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        startActivity(Intent(this, MainActivity::class.java))
        finish()
    }
}
"""

MAIN_KT = """package com.example.app

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            AppTheme { Home() }
        }
    }
}
"""

# Starts the sign-in screen only when signed out, and builds its own screen
# otherwise.
GATE_KT = """package com.example.app

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!signedIn()) {
            startActivity(Intent(this, SignInActivity::class.java))
            finish()
            return
        }
        setContentView(R.layout.main)
    }
}
"""

SIGN_IN_KT = """package com.example.app

class SignInActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.sign_in)
    }
}
"""

# Builds its own screen, and opens settings on a click: no forward.
OWN_SCREEN_KT = """package com.example.app

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.main)
        findViewById<View>(R.id.settings).setOnClickListener {
            startActivity(Intent(this, SettingsActivity::class.java))
        }
    }
}
"""

SETTINGS_KT = """package com.example.app

class SettingsActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.settings)
    }
}
"""


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def repo(root: Path, launcher: str, files: dict[str, str]) -> Path:
    _write(root, "settings.gradle", "include ':app'\n")
    _write(root, "app/build.gradle", "plugins { id 'com.android.application' }\n"
                                     'android { namespace "com.example.app" }\n')
    others = "".join(f'<activity android:name=".{Path(n).stem}" />' for n in files if Path(n).stem != launcher)
    _write(root, "app/src/main/AndroidManifest.xml",
           '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application>'
           f'<activity android:name=".{launcher}" android:exported="true">{selftest._LAUNCHER_FILTER}'
           f"</activity>{others}</application></manifest>\n")
    for name, text in files.items():
        _write(root, f"{PKG}/{name}", text)
    return root


def _started(pl: mark.Plan) -> list[str]:
    return sorted(Path(p.file).name for p in pl.proposals if p.kind == "activity_oncreate")


@pytest.mark.parametrize("files", [{"SplashActivity.java": SPLASH_JAVA, "MainActivity.java": MAIN_JAVA},
                                   {"SplashActivity.kt": SPLASH_KT, "MainActivity.kt": MAIN_KT}],
                         ids=["java", "kotlin"])
def test_the_activity_a_splash_forwards_to_is_proposed(tmp_path: Path, files: dict[str, str]) -> None:
    pl = mark.plan(repo(tmp_path, "SplashActivity", files))
    main = next(n for n in files if n.startswith("Main"))
    check("both onCreates are proposed", _started(pl) == sorted([main, next(iter(files))]),
          [(p.kind, p.file, p.what) for p in pl.proposals])
    forwarded = next(p for p in pl.proposals if p.kind == "activity_oncreate" and p.file.endswith(main))
    check("the forwarded one says the launcher starts it", "SplashActivity" in forwarded.what
          and forwarded.applicable, forwarded)
    launcher = next(p for p in pl.proposals if p.kind == "activity_oncreate" and "Splash" in p.file)
    check("each has a marker of its own", forwarded.marker != launcher.marker, (forwarded.marker, launcher.marker))
    check("a note says the launcher forwards", any("SplashActivity" in n and "MainActivity" in n
                                                   and "forwards" in n for n in pl.notes), pl.notes)


def test_the_forwarded_activity_s_compose_root_is_proposed(tmp_path: Path) -> None:
    pl = mark.plan(repo(tmp_path, "SplashActivity", {"SplashActivity.kt": SPLASH_KT, "MainActivity.kt": MAIN_KT}))
    check("setContent of the Activity that builds the first screen",
          any(p.kind == "set_content" and p.file.endswith("MainActivity.kt") for p in pl.proposals),
          [(p.kind, p.file) for p in pl.proposals])


def test_a_launcher_that_forwards_on_a_condition_gets_both(tmp_path: Path) -> None:
    pl = mark.plan(repo(tmp_path, "MainActivity", {"MainActivity.kt": GATE_KT, "SignInActivity.kt": SIGN_IN_KT}))
    check("both onCreates", _started(pl) == ["MainActivity.kt", "SignInActivity.kt"],
          [(p.kind, p.file) for p in pl.proposals])
    check("and the line", any("forwards" in n and "SignInActivity" in n for n in pl.notes), pl.notes)


def test_a_launcher_that_builds_its_own_screen_is_unchanged(tmp_path: Path) -> None:
    pl = mark.plan(repo(tmp_path, "MainActivity", {"MainActivity.kt": OWN_SCREEN_KT,
                                                     "SettingsActivity.kt": SETTINGS_KT}))
    check("only the launcher's onCreate", _started(pl) == ["MainActivity.kt"],
          [(p.kind, p.file) for p in pl.proposals])
    check("and no line", not any("forwards" in n for n in pl.notes), pl.notes)


SERVICE_SPLASH_KT = """package com.example.app

class SplashActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        startService(Intent(this, SyncService::class.java))
        startActivity(Intent(this, MainActivity::class.java))
        finish()
    }
}
"""

SERVICE_KT = """package com.example.app

class SyncService : Service() {
    override fun onCreate() {
        super.onCreate()
    }
}
"""


def test_a_service_the_launcher_starts_is_no_screen(tmp_path: Path) -> None:
    root = repo(tmp_path, "SplashActivity", {"SplashActivity.kt": SERVICE_SPLASH_KT, "MainActivity.kt": MAIN_KT})
    _write(root, f"{PKG}/SyncService.kt", SERVICE_KT)
    pl = mark.plan(root)
    check("the Activity is proposed, not the service", _started(pl) == ["MainActivity.kt", "SplashActivity.kt"],
          [(p.kind, p.file) for p in pl.proposals])
    check("and the line names the Activity alone",
          any("forwards to MainActivity:" in n for n in pl.notes), pl.notes)


# The launcher names the Activity it starts by a string: two constants of its
# companion object, one per form factor (#1252).
BY_STRING_KT = """package com.example.app

class StartActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val intent = Intent().setClassName(this, if (isTv()) TV_MAIN else MOBILE_MAIN)
        startActivity(intent)
        finish()
    }
    companion object {
        const val MOBILE_MAIN = "com.example.app.MainActivity"
        const val TV_MAIN = "com.example.app.tv.TvMainActivity"
    }
}
"""

TV_MAIN_KT = """package com.example.app.tv

class TvMainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.tv_main)
    }
}
"""


def _by_string(root: Path, launcher_kt: str) -> Path:
    repo(root, "StartActivity", {"StartActivity.kt": launcher_kt, "MainActivity.kt": MAIN_KT})
    _write(root, "app/src/main/java/com/example/app/tv/TvMainActivity.kt", TV_MAIN_KT)
    manifest = root / "app/src/main/AndroidManifest.xml"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace(
        "</application>", '<activity android:name=".tv.TvMainActivity" /></application>'), encoding="utf-8")
    return root


def test_a_launcher_that_names_its_target_by_a_constant_is_followed(tmp_path: Path) -> None:
    pl = mark.plan(_by_string(tmp_path, BY_STRING_KT))
    check("all three onCreates", _started(pl) == ["MainActivity.kt", "StartActivity.kt", "TvMainActivity.kt"],
          [(p.kind, p.file) for p in pl.proposals])
    check("the line names both, in the order written",
          any("forwards to TvMainActivity or MainActivity:" in n for n in pl.notes), pl.notes)


@pytest.mark.parametrize("call", [
    'Intent().setClassName(this, "com.example.app.MainActivity")',
    'Intent().setClassName("com.example.app", "com.example.app.MainActivity")',
    'Intent().setComponent(ComponentName(this, "com.example.app.MainActivity"))',
    'Intent().apply { component = ComponentName(packageName, ".MainActivity") }',
], ids=["setClassName", "setClassName-package", "setComponent", "component"])
def test_a_literal_class_name_is_followed(tmp_path: Path, call: str) -> None:
    launcher = BY_STRING_KT.replace("if (isTv()) TV_MAIN else MOBILE_MAIN", "XX").replace(
        "Intent().setClassName(this, XX)", call)
    pl = mark.plan(_by_string(tmp_path, launcher))
    check("the launcher and the one it names", _started(pl) == ["MainActivity.kt", "StartActivity.kt"],
          [(p.kind, p.file) for p in pl.proposals])


def test_a_string_that_names_no_declared_activity_is_left_out(tmp_path: Path) -> None:
    launcher = BY_STRING_KT.replace('"com.example.app.MainActivity"', '"com.example.app.MissingActivity"')
    pl = mark.plan(_by_string(tmp_path, launcher))
    check("only the declared one", _started(pl) == ["StartActivity.kt", "TvMainActivity.kt"],
          [(p.kind, p.file) for p in pl.proposals])


BY_STRING_JAVA = """package com.example.app;

public class StartActivity extends Activity {
    private static final String MOBILE_MAIN = "com.example.app.MainActivity";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Intent intent = new Intent();
        intent.setComponent(new ComponentName(this, MOBILE_MAIN));
        startActivity(intent);
        finish();
    }
}
"""


def test_a_java_constant_is_followed(tmp_path: Path) -> None:
    pl = mark.plan(repo(tmp_path, "StartActivity", {"StartActivity.java": BY_STRING_JAVA,
                                                     "MainActivity.java": MAIN_JAVA}))
    check("both onCreates", _started(pl) == ["MainActivity.java", "StartActivity.java"],
          [(p.kind, p.file) for p in pl.proposals])


def test_the_launcher_s_rows_come_before_the_ones_it_forwards_to(tmp_path: Path) -> None:
    # "MainActivity.kt" sorts before "SplashActivity.kt" by path: the
    # launcher's row comes first all the same.
    pl = mark.plan(repo(tmp_path, "SplashActivity", {"SplashActivity.kt": SPLASH_KT, "MainActivity.kt": MAIN_KT}))
    order = [Path(p.file).name for p in pl.proposals if p.kind == "activity_oncreate"]
    check("the launcher first", order == ["SplashActivity.kt", "MainActivity.kt"],
          [(p.kind, p.file) for p in pl.proposals])


# Rule A: a place in a branch that tests the Intent's action is a screen a
# launch from the icon does not open (#1252).
def _activity(name: str) -> str:
    return (f"package com.example.app\n\nclass {name} : ComponentActivity() {{\n"
            "    override fun onCreate(savedInstanceState: Bundle?) {\n"
            "        super.onCreate(savedInstanceState)\n"
            "        setContentView(R.layout.main)\n    }\n}\n")


def _launcher(body: str) -> str:
    return ("package com.example.app\n\nclass StartActivity : Activity() {\n"
            "    override fun onCreate(savedInstanceState: Bundle?) {\n"
            "        super.onCreate(savedInstanceState)\n"
            f"{body}"
            "        finish()\n    }\n}\n")


def _plan_of(tmp_path: Path, body: str, *names: str) -> mark.Plan:
    files = {"StartActivity.kt": _launcher(body)} | {f"{n}.kt": _activity(n) for n in names}
    return mark.plan(repo(tmp_path, "StartActivity", files))


@pytest.mark.parametrize("branch", [
    "if (Intent.ACTION_SEARCH == intent.action) {",
    "if (intent.action == Intent.ACTION_SEARCH || intent.action == ACTION_SEARCH_GMS) {",
    'if (action != null && action == "com.example.app.SEARCH") {',
    'if (action?.startsWith("com.example.app.search:") == true) {',
    "if (Intent.ACTION_SEARCH.equals(getIntent().getAction())) {",
], ids=["equals-left", "or", "string", "startsWith", "java-equals"])
def test_a_branch_on_the_intent_s_action_is_left_out_and_said(tmp_path: Path, branch: str) -> None:
    body = (f"        {branch}\n"
            "            startActivity(Intent(this, SearchActivity::class.java))\n"
            "            finish()\n            return\n        }\n"
            "        startActivity(Intent(this, MainActivity::class.java))\n")
    pl = _plan_of(tmp_path, body, "MainActivity", "SearchActivity")
    check("the search screen is not proposed", _started(pl) == ["MainActivity.kt", "StartActivity.kt"],
          [(p.kind, p.file) for p in pl.proposals])
    check("a note says which branch and why", any(
        "SearchActivity where it tests the Intent's action (" in n and "ACTION_MAIN" in n for n in pl.notes),
        pl.notes)


def test_a_when_branch_on_the_action_is_left_out(tmp_path: Path) -> None:
    body = ("        when (intent.action) {\n"
            "            Intent.ACTION_SEND -> {\n"
            "                startActivity(Intent(this, ShareActivity::class.java))\n            }\n"
            "            else -> {\n"
            "                startActivity(Intent(this, MainActivity::class.java))\n            }\n        }\n")
    pl = _plan_of(tmp_path, body, "MainActivity", "ShareActivity")
    check("the share screen is not proposed, the else branch is",
          _started(pl) == ["MainActivity.kt", "StartActivity.kt"], [(p.kind, p.file) for p in pl.proposals])
    check("and said", any("ShareActivity where it tests the Intent's action (intent.action == Intent.ACTION_SEND)"
                          in n for n in pl.notes), pl.notes)


@pytest.mark.parametrize("branch", [
    "if (intent.action == Intent.ACTION_MAIN) {",
    "if (isTv()) {",
    "if (BuildConfig.BETA && !seen) {",
    'if (intent.hasExtra("target")) {',
    "if (savedInstanceState == null) {",
    "if (intent.action != Intent.ACTION_SEARCH) {",
    "if (!Intent.ACTION_SEARCH.equals(intent.action)) {",
    "if (isTv() || intent.action == Intent.ACTION_SEARCH) {",
], ids=["action-main", "tv", "build-flag", "extra", "saved-state", "not-equal", "negated", "or-other"])
def test_a_branch_a_launch_from_the_icon_may_take_stays(tmp_path: Path, branch: str) -> None:
    body = (f"        {branch}\n"
            "            startActivity(Intent(this, OtherActivity::class.java))\n"
            "            finish()\n            return\n        }\n"
            "        startActivity(Intent(this, MainActivity::class.java))\n")
    pl = _plan_of(tmp_path, body, "MainActivity", "OtherActivity")
    check("both are proposed", _started(pl) == ["MainActivity.kt", "OtherActivity.kt", "StartActivity.kt"],
          [(p.kind, p.file) for p in pl.proposals])
    check("nothing is said left out", not any("tests the Intent's action" in n for n in pl.notes), pl.notes)


# Rule B: the cap of 3 counts places, and the names one call picks between
# take one (#1252).
def test_the_cap_counts_places_and_a_choice_of_two_takes_one(tmp_path: Path) -> None:
    body = ("        if (first) startActivity(Intent(this, AActivity::class.java))\n"
            "        else if (second) startActivity(Intent(this, BActivity::class.java))\n"
            "        else if (third) startActivity(Intent().setClassName(this, if (tv) TV_MAIN else MAIN))\n"
            "        else startActivity(Intent(this, DActivity::class.java))\n")
    launcher = _launcher(body).replace("\n}\n", "\n    companion object {\n"
                                       '        const val MAIN = "com.example.app.MainActivity"\n'
                                       '        const val TV_MAIN = "com.example.app.TvActivity"\n    }\n}\n')
    files = {"StartActivity.kt": launcher} | {f"{n}.kt": _activity(n) for n in
                                              ("AActivity", "BActivity", "MainActivity", "TvActivity", "DActivity")}
    pl = mark.plan(repo(tmp_path, "StartActivity", files))
    check("three places, four Activities",
          _started(pl) == ["AActivity.kt", "BActivity.kt", "MainActivity.kt", "StartActivity.kt", "TvActivity.kt"],
          [(p.kind, p.file) for p in pl.proposals])
    check("the fourth place is said", any("also starts DActivity, not proposed" in n for n in pl.notes), pl.notes)


def test_a_service_takes_no_place(tmp_path: Path) -> None:
    body = ("        startService(Intent(this, SyncService::class.java))\n"
            "        startActivity(Intent(this, AActivity::class.java))\n"
            "        startActivity(Intent(this, BActivity::class.java))\n"
            "        startActivity(Intent(this, MainActivity::class.java))\n")
    root = repo(tmp_path, "StartActivity", {"StartActivity.kt": _launcher(body)}
                | {f"{n}.kt": _activity(n) for n in ("AActivity", "BActivity", "MainActivity")})
    _write(root, f"{PKG}/SyncService.kt", SERVICE_KT)
    pl = mark.plan(root)
    check("the three Activities", _started(pl) == ["AActivity.kt", "BActivity.kt", "MainActivity.kt",
                                                   "StartActivity.kt"], [(p.kind, p.file) for p in pl.proposals])


def test_places_named_by_class_and_by_string_keep_the_order_written(tmp_path: Path) -> None:
    body = ("        if (signedOut) startActivity(Intent(this, SignInActivity::class.java))\n"
            '        else startActivity(Intent().setClassName(this, "com.example.app.MainActivity"))\n')
    pl = _plan_of(tmp_path, body, "MainActivity", "SignInActivity")
    check("in the order written", any("forwards to SignInActivity or MainActivity:" in n for n in pl.notes),
          pl.notes)


# Under the cap: a launcher that forwards to four Activities, and a Room
# database in the same module. The places are written in an order that is
# not the order of their paths.
FOUR_PLACES = ("        if (first) startActivity(Intent(this, ZActivity::class.java))\n"
               "        else if (second) startActivity(Intent().setClassName(this, if (tv) TV_MAIN else MAIN))\n"
               "        else startActivity(Intent(this, BActivity::class.java))\n")

DATABASES_KT = """package com.example.app

object Databases {
    fun open(c: Context) = Room.databaseBuilder(c, AppDb::class.java, "app.db").build()
    fun cache(c: Context) = Room.databaseBuilder(c, CacheDb::class.java, "cache.db").build()
}
"""


def _four(root: Path) -> Path:
    launcher = _launcher(FOUR_PLACES).replace("\n}\n", "\n    companion object {\n"
                                              '        const val MAIN = "com.example.app.MainActivity"\n'
                                              '        const val TV_MAIN = "com.example.app.TvActivity"\n    }\n}\n')
    files = {"StartActivity.kt": launcher, "Databases.kt": DATABASES_KT} | {
        f"{n}.kt": _activity(n) for n in ("ZActivity", "TvActivity", "MainActivity", "BActivity")}
    return repo(root, "StartActivity", files)


def test_forwarded_rows_to_mark_by_hand_do_not_crowd_out_the_database(tmp_path: Path) -> None:
    pl = mark.plan(_four(tmp_path))
    rows = [(p.kind, Path(p.file).name) for p in pl.proposals]
    check("the onCreates --apply can mark, then both Room rows",
          [k for k, _ in rows] == ["activity_oncreate"] * 5 + ["room_open"] * 2, rows)
    check("the forwarded setContentView rows are the ones past the cap", pl.hidden == 4, pl.hidden)


def test_forwarded_rows_keep_the_order_the_launcher_forwards_in(tmp_path: Path,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mark, "CAP", 99)
    pl = mark.plan(_four(tmp_path))
    rows = [(p.kind, Path(p.file).stem) for p in pl.proposals]
    forwarded = ["ZActivity", "TvActivity", "MainActivity", "BActivity"]
    check("the launcher's onCreate, then the forwarded ones in the order written, not by path",
          [n for k, n in rows if k == "activity_oncreate"] == ["StartActivity", *forwarded], rows)
    check("their setContentView rows in the same order",
          [n for k, n in rows if k == "set_content_view"] == forwarded, rows)
    check("the forwarded rows to mark by hand come last",
          rows[-4:] == [("set_content_view", n) for n in forwarded], rows)
