#!/usr/bin/env bash
# The `package` job of .github/workflows/checks.yml, as a script, so that it
# runs the same on a runner, on a laptop and in the Copilot coding agent's
# sandbox (scripts/check.sh runs it as its `package` section). It wants the
# Python it runs under to be one pip can install into, the network to PyPI,
# and the pinned trace_processor that `doctor --full` reads at the end.
set -euo pipefail
cd "$(dirname "$0")/.."
RUNNER_TEMP="${RUNNER_TEMP:-$(mktemp -d)}"

# --- Check that the README badge matches the classifiers
#
# The badge in the README states a range; the classifiers state a list.
# One claim kept in two places, and the short badge is only worth having
# if something keeps them equal: a version added to the classifiers and
# forgotten in the README leaves the front page quietly wrong while every
# other check stays green. The matrix in `selfchecks` is a third copy,
# written out by hand, and nothing here compares it with either. The
# badge's colour is the README's business, so any colour passes.
python - <<'PY'
import re, tomllib

PREFIX = "Programming Language :: Python :: "
classifiers = tomllib.load(open("pyproject.toml", "rb"))["project"]["classifiers"]
versions = sorted(
    tuple(int(n) for n in c[len(PREFIX):].split("."))
    for c in classifiers
    if c.startswith(PREFIX) and c[len(PREFIX):].count(".") == 1
)
if not versions:
    raise SystemExit("pyproject.toml declares no Python X.Y classifiers")

# `--` in a shields path renders as one hyphen, so that is the form
# the badge URL carries and the form compared here.
want = "%d.%d--%d.%d" % (*versions[0], *versions[-1])

readme = open("README.md", encoding="utf-8").read()
found = re.search(r"img\.shields\.io/badge/(\d+\.\d+--\d+\.\d+)-\w+\?logo=python", readme)
if not found:
    raise SystemExit("README.md has no Python version badge in the expected shape")
if found.group(1) != want:
    raise SystemExit(
        f"README badge says {found.group(1).replace('--', '-')}, "
        f"classifiers say {want.replace('--', '-')}"
    )
print(f"README badge and classifiers agree: {want.replace('--', '-')}")
PY

# --- Check that the README renders on PyPI
#
# What the README will actually be on PyPI. readme_renderer is the
# renderer PyPI runs, and its Markdown support is an extra that neither
# twine nor readme_renderer itself depends on — without `[md]` installed
# the render is not merely unchecked, it is impossible.
#
# The interesting failure is the quiet one. The sanitiser works from an
# allow-list and it edits in place: an address it rejects is removed and
# the tag stays, so `<img alt="License">` reaches the page as an empty
# box while every count still matches. Counting tags proves nothing.
# The addresses themselves are what has to come out the other side.
python -m pip install --upgrade 'readme_renderer[md]'
python - <<'PY'
import re

source = open("README.md", encoding="utf-8").read()

from readme_renderer.markdown import render
html = render(source)
if html is None:
    raise SystemExit("README.md does not render on PyPI at all")

SRC = r'<img[^>]*\ssrc="([^"]+)"'
wanted = dict.fromkeys(re.findall(SRC, source))
arrived = set(re.findall(SRC, html))

# `&` comes out as `&amp;`, which is encoding rather than loss.
lost = [u for u in wanted
        if u not in arrived and u.replace("&", "&amp;") not in arrived]
if lost:
    raise SystemExit(
        "the sanitiser removed these image addresses; they would be "
        "empty boxes on PyPI:\n  " + "\n  ".join(lost)
    )
print(f"README renders; all {len(wanted)} image addresses survive")
PY

# --- Check that the README has no relative links
#
# The rule the comment below gives as its reason, enforced rather than
# stated. A relative link renders perfectly well — the step above will
# not object to one — and resolves against pypi.org, where the file it
# names does not exist. That is how the licence badge spent four
# releases pointing at nothing.
#
# README.md only. docs/*.md link to each other relatively and should:
# they are read on GitHub, they are never shipped to PyPI, and rewriting
# them as absolute URLs would pin every link to one branch name.
python - <<'PY'
import re

readme = open("README.md", encoding="utf-8").read()
links = re.findall(r'href="([^"]+)"', readme) + re.findall(r'\]\(([^)]+)\)', readme)

# An in-page anchor survives the trip: readme_renderer rewrites
# `#status` to `#user-content-status` and the heading id to match.
relative = sorted({u for u in links
                   if not u.startswith(("https://", "http://", "#", "mailto:"))})
if relative:
    raise SystemExit(
        "these links resolve against pypi.org and would go nowhere; "
        "use the full GitHub URL:\n  " + "\n  ".join(relative)
    )
print(f"README has no relative links ({len(links)} checked)")
PY

# --- Build and check the artefacts
#
# `twine check` validates the packaging metadata, and for a Markdown
# README that is all it does: its `_RENDERERS` table maps `text/markdown`
# to None with the comment "Rendering cannot fail", so it never opens
# README.md. The step above is the render this comment used to claim.
#
# Both run here rather than only at tag time. Relative links do not
# resolve on PyPI, which is why the README uses full GitHub URLs, and a
# check that waited for the tag would report it after the version was
# already published.
rm -rf dist
python -m pip install --upgrade build twine
python -m build
python -m twine check dist/*

# --- Install the sdist and the wheel into clean environments and smoke-test them
#
# `pip install -e '.[dev]'` in `selfchecks` proves the source tree works and
# never touches this. Only `[tool.setuptools.package-data]` — `sql/*.sql` and
# `sql/detectors/*.sql`, `guide/*.md`, and the `claude/` patterns — decides
# whether the wheel and the sdist built just above actually carry the
# detectors `doctor` runs, the pages `guide` prints and the layer `init`
# installs. An editable install answers all three from the checkout
# regardless of what that list says, so it cannot catch a name dropped from it.
#
# analyze.py (`SQL_DIR`) and layer.py (`GUIDE_DIR`, `CLAUDE_DIR`, which
# `guide` and `init` read) find their files by a path next to their
# own `__file__` — none of them raises ImportError if package-data
# was left out of the build; the directory is just empty on whoever
# installs it. Emptiness is what this asserts.
cat > "$RUNNER_TEMP/smoke.py" <<'PY'
import json
import sys
from pathlib import Path

import echolot

print(f"echolot {echolot.__version__} imported from {echolot.__file__}")

root = Path(echolot.__file__).parent
checks = {
    "sql/detectors/*.sql": sorted((root / "sql" / "detectors").glob("*.sql")),
    "guide/*.md": sorted((root / "guide").glob("*.md")),
    "claude/": [p for p in (root / "claude").rglob("*") if p.is_file()],
}
missing = [name for name, files in checks.items() if not files]
if missing:
    sys.exit(f"package-data missing from the installed package: {', '.join(missing)}")

for name, files in checks.items():
    print(f"  {len(files)} file(s) under {name}")

# The plugin, which setup.py copies in from plugins/echolot rather
# than package-data, for `echolot plugin cursor` (#399). Its
# manifests sit in folders whose names start with a dot, which a
# copy or a glob can leave out while the skills arrive.
plugin = root / "plugin"
skills = sorted(plugin.glob("skills/*/SKILL.md"))
if len(skills) != 4:
    sys.exit(f"the plugin carries {len(skills)} skills, not 4, at {plugin}")
for kind in (".claude-plugin", ".cursor-plugin"):
    manifest = plugin / kind / "plugin.json"
    if not manifest.is_file():
        sys.exit(f"the plugin has no {kind}/plugin.json at {plugin}")
    version = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    if version != echolot.__version__:
        sys.exit(f"{kind}/plugin.json says {version}, the package {echolot.__version__}")
print(f"  the plugin: {len(skills)} skills and both manifests, at {echolot.__version__}")
PY

workdir="$RUNNER_TEMP/package-smoke"
rm -rf "$workdir"
mkdir -p "$workdir"

check_artefact() {
  local artefact="$1" file="$2"
  local run_dir="$workdir/run-$artefact"
  local venv="$workdir/venv-$artefact"
  local home="$workdir/home-$artefact"

  mkdir -p "$run_dir" "$home/.cursor"
  python -m venv "$venv"
  "$venv/bin/pip" install --upgrade pip --quiet
  "$venv/bin/pip" install --quiet "$PWD/$file"

  # Every command below runs from outside the checkout: `echolot/`
  # sits right next to `dist/` here, and running from that directory
  # would let a bug in package-data hide behind the source tree
  # quietly answering the import instead of the installed artefact.
  ( cd "$run_dir" && "$venv/bin/python" "$RUNNER_TEMP/smoke.py" )
  ( cd "$run_dir" && "$venv/bin/echolot" --help > /dev/null )
  # The CLI's actual behaviour, not a stand-in for it: `doctor -q`
  # is the same three lines and the same exit code an agent or a
  # user's CI routes on, built on a synthetic trace rather than one
  # that would have to ship inside the package.
  #
  # `--full`, because plain `doctor` runs only the checks that read
  # a trace on this machine (#491). The checks of the CLI's own logic
  # run in pytest on an editable install, where the checkout answers
  # for package-data; here they read the files the build carried:
  # the layer `init` installs, the pages `guide` prints, the CSS, JS
  # and fonts written into every report.html (#1136).
  ( cd "$run_dir" && "$venv/bin/echolot" doctor -q --full )
  # The README's one line for Cursor, from the installed artefact,
  # into a home of its own: the copy Cursor would load (#399).
  ( cd "$run_dir" && HOME="$home" "$venv/bin/echolot" plugin cursor )
  test -f "$home/.cursor/plugins/local/echolot/.cursor-plugin/plugin.json"
}

sdist_file=$(ls dist/*.tar.gz)
wheel_file=$(ls dist/*.whl)

check_artefact sdist "$sdist_file" > "$workdir/log-sdist" 2>&1 &
pid_sdist=$!
check_artefact wheel "$wheel_file" > "$workdir/log-wheel" 2>&1 &
pid_wheel=$!

rc=0
sdist_rc=0
wheel_rc=0
wait "$pid_sdist" || sdist_rc=$?
wait "$pid_wheel" || wheel_rc=$?

echo "::group::sdist ($(basename "$sdist_file"))"
cat "$workdir/log-sdist"
echo "::endgroup::"
if [ "$sdist_rc" -ne 0 ]; then
  echo "::error::sdist smoke-test failed with exit code $sdist_rc"
  rc=1
fi

echo "::group::wheel ($(basename "$wheel_file"))"
cat "$workdir/log-wheel"
echo "::endgroup::"
if [ "$wheel_rc" -ne 0 ]; then
  echo "::error::wheel smoke-test failed with exit code $wheel_rc"
  rc=1
fi

exit "$rc"
