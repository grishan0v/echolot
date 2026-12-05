#!/usr/bin/env bash
# The checks CI runs on a pull request, run here: on a laptop, or in the
# sandbox of the Copilot coding agent, which has no runner to push to and
# wait on. .github/workflows/copilot-setup-steps.yml installs everything this
# needs before the agent's firewall goes up.
#
#   scripts/check.sh                 every section, in the order below
#   scripts/check.sh tests lint      the sections named
#   scripts/check.sh --list          the sections, one a line
#
# Every section named runs, whatever happened to the one before, and a
# summary at the end says which failed; the exit status is 1 when any did.
# A tool that is not installed fails its section with the command that
# installs it: a check that was skipped is not a check that passed.
#
# What CI runs that this cannot: CodeQL, links to other sites (`links` reads
# the ones inside the repository only), zizmor's audits that ask GitHub about
# each pinned action (they run here when GH_TOKEN is set), pip-audit, and the
# Python versions between 3.10 and 3.14 that main runs and a pull request
# does not. tests/test_check_script.py holds this file to the workflows.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

SECTIONS=(tests lint coverage python310 package workflows docs links)
PY310="${ECHOLOT_PY310:-.venv-3.10/bin/python}"

need() {
  # need <command> <how to install it>
  command -v "$1" > /dev/null 2>&1 && return 0
  echo "not installed: $1. Install it with: $2" >&2
  return 1
}

# pytest on every core, with the coverage `coverage` reads (checks.yml,
# `selfchecks`).
section_tests() {
  need pytest "pip install -e '.[dev]'" || return 1
  pytest -q -n auto --cov=echolot --cov-report=xml
}

# ruff and vulture, as the 3.14 leg of `selfchecks` runs them.
section_lint() {
  need ruff "pip install -e '.[dev]'" && need vulture "pip install -e '.[dev]'" || return 1
  ruff check . && vulture
}

# The lines this branch changed that no test ran: CI fails a pull request
# under 80%. It reads the coverage.xml `tests` wrote, and needs origin/main.
section_coverage() {
  need diff-cover "pip install -e '.[dev]' (Python 3.11 or newer)" || return 1
  if [ ! -f coverage.xml ]; then
    echo "no coverage.xml: run the tests section first" >&2
    return 1
  fi
  if ! git rev-parse --verify --quiet origin/main > /dev/null; then
    echo "no origin/main to compare with: git fetch origin main" >&2
    return 1
  fi
  diff-cover coverage.xml --compare-branch=origin/main --fail-under=80
}

# The oldest Python the package supports, the other leg of a pull request's
# matrix, from a virtualenv of its own.
section_python310() {
  if [ ! -x "$PY310" ]; then
    echo "no Python 3.10 environment at $PY310. Make one with:" >&2
    echo "  python3.10 -m venv .venv-3.10 && .venv-3.10/bin/pip install -e '.[dev]'" >&2
    return 1
  fi
  "$PY310" -m pytest -q -n auto
}

# The `package` job: the README on PyPI, the artefacts, a smoke test of each.
section_package() {
  bash scripts/check_package.sh
}

# workflowlint.yml: actionlint, then zizmor with the repository's config.
section_workflows() {
  need actionlint "pip install -r scripts/check-tools.txt" \
    && need zizmor "pip install -r scripts/check-tools.txt" || return 1
  local status=0 offline=()
  [ -n "${GH_TOKEN:-}" ] || offline=(--offline)
  actionlint || status=1
  zizmor "${offline[@]}" --config .github/zizmor.yml .github/workflows action.yml || status=1
  return "$status"
}

# docs.yml: the site in every language, built strict.
section_docs() {
  need zensical "pip install -e '.[docs]'" || return 1
  python docs/site.py && zensical build --strict || return 1
  local cfg
  for cfg in build/mkdocs-*.yml; do
    [ -e "$cfg" ] || continue
    zensical build --config-file "$cfg" --strict || return 1
  done
}

# linkcheck.yml, inside the repository: files and their headings.
section_links() {
  need lychee "the lychee release that copilot-setup-steps.yml downloads" || return 1
  lychee --offline --config lychee.toml --no-progress \
    README.md README.*.md SECURITY.md CONTRIBUTING.md 'docs/**/*.md'
}

if [ "${1:-}" = "--list" ]; then
  printf '%s\n' "${SECTIONS[@]}"
  exit 0
fi

wanted=("$@")
[ "${#wanted[@]}" -gt 0 ] || wanted=("${SECTIONS[@]}")
for name in "${wanted[@]}"; do
  if ! declare -F "section_$name" > /dev/null; then
    echo "no section $name; the sections are: ${SECTIONS[*]}" >&2
    exit 2
  fi
done

failed=()
for name in "${wanted[@]}"; do
  echo "=== $name"
  "section_$name" || failed+=("$name")
done

echo
if [ "${#failed[@]}" -gt 0 ]; then
  echo "failed: ${failed[*]} (passed: $(( ${#wanted[@]} - ${#failed[@]} )) of ${#wanted[@]})"
  exit 1
fi
echo "all ${#wanted[@]} passed: ${wanted[*]}"
