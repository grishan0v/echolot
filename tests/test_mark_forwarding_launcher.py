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
