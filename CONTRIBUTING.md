# Contributing

[README](README.md) · [Docs index](docs/README.md)

## Before writing code

Every improvement and every bug is a GitHub issue, and every open issue is a
card on the [Echolot Roadmap](https://github.com/users/grishan0v/projects/1).
[docs/planning.md](docs/planning.md) says how an issue is filed, how the board
sorts it, and which decisions an idea is checked against first.

Questions, and ideas that are not ready to be an issue yet, go to
[Discussions](https://github.com/grishan0v/echolot/discussions).

Issues, pull requests and Discussions all follow the
[Code of Conduct](CODE_OF_CONDUCT.md). A breach of it goes privately to the
address it gives, the same one [SECURITY.md](SECURITY.md) names.

## Working on the tool

```bash
pip install -e '.[dev]'
pytest                       # every check, including the ones doctor runs
pytest -n auto               # the same on every core, the way CI runs it
pytest -k uninstrumented     # one detector's claims, by name
ruff check .                 # the linter, which CI runs beside pytest
vulture                      # code nothing calls; CI runs it too
pytest -n auto --cov=echolot --cov-report=xml        # coverage.xml, for the line below
diff-cover coverage.xml --compare-branch=origin/main  # the lines you changed that no test ran
scripts/check.sh             # all of the above and the rest a pull request runs, in one go
```

[scripts/check.sh](scripts/check.sh) runs what CI runs on a pull request, as
sections: `tests`, `lint`, `coverage`, `python310`, `package`, `workflows`,
`docs` and `links`. `scripts/check.sh --list` prints them, and
`scripts/check.sh package docs` runs the ones named. Each section runs
whatever happened to the one before, and the summary names the ones that
failed. A section whose tool is missing fails with the command that
installs it: `pip install -r scripts/check-tools.txt` for the workflow
linters, the `docs` extra for the site. The `package` job of `checks.yml`
runs [scripts/check_package.sh](scripts/check_package.sh), the same file the
`package` section runs. `tests/test_check_script.py` fails when a workflow
changes a command, a threshold or a version and the script does not. What
the script cannot run is listed at its top: CodeQL, links to other sites,
and pip-audit. The Copilot coding agent's sandbox has everything else
installed by `.github/workflows/copilot-setup-steps.yml`.

`doctor` stays dependency-free: it walks the same lists itself, because it
runs on a user's laptop where pytest is not installed. A check in
`echolot/selftest.py` is `@check` when it reads a trace through
trace_processor — the fixture's report, one a cache there holds, or a trace of
its own: `doctor` runs it, and `init` and the start of every hunt with it. A
check of the CLI's own logic, which answers the same on every machine, is
`@logic`: pytest runs it, and `doctor --full`. `tests/test_selftest.py` fails a
`@check` that reads no trace, unless its `environment=` says what else of the
machine it holds.

`vulture` reads its settings from `[tool.vulture]` in `pyproject.toml`. When
it reports a name that is used where it cannot see, such as a field set on a
protobuf message or a method the standard library calls by name, add the name
to `vulture_whitelist.py` with the reason. `vulture --min-confidence 60` also
lists the functions nothing names, which need checking by hand.

`diff-cover` is what CI runs on a pull request's 3.14 leg: it puts a warning
on each changed line no test ran, and fails the pull request when fewer than
80% of its changed lines ran; `--fail-under=80` on the command above gives the
same answer here. A line that needs no test takes `# pragma: no cover` and
the reason. diff-cover needs Python 3.11 or newer, so on 3.10 the dev extra
installs without it.

A pull request that changes a workflow or the root `action.yml` also runs
`workflowlint`: actionlint and then zizmor, and any finding of either fails
it; `.github/workflows/workflowlint.yml` says what each one answers.
`pipx run zizmor .github/workflows action.yml` runs zizmor here with the
settings CI uses, from `.github/zizmor.yml`, and `GH_TOKEN=$(gh auth token)`
in front of it adds the audits that ask GitHub about each pinned action.

A test that holds text committed to the repository — a sample report, a page
of docs — to what the pinned perfetto prints, byte for byte, is marked
`@pytest.mark.pinned_output`. Raising the pin moves such text by design, and
the canary's leg on Perfetto's `main` reports these tests as what the next
release changes rather than as a breakage
([docs/determinism.md](docs/determinism.md#notice-before-the-bump)).

A new detector takes more than a new `.sql` file; the checklist is in
[docs/detectors.md](docs/detectors.md#adding-a-detector). The README's
pictures are drawn by a script, and [docs/assets/README.md](docs/assets/README.md)
says how.

### Comments and docstrings

A docstring says what holds: the invariant, in one paragraph. The issue a
change fixes goes in the commit message, where `git log -S` and `git blame`
find it, and stays out of the code. A story of a past bug stays in a comment
only where the code looks wrong without it: the reader would otherwise
"simplify" it back into the bug.

A comment does not count what can be counted. "The detectors whose
`@identity` names a second column" stays true when a detector lands; "seven
of the fifteen" did not, and `tests/test_docs.py` fails on a stated total of
shipped detectors that differs from `echolot/sql/detectors/`.

Files that do not follow this yet get it when a pull request touches them,
not in one sweep over the tree.

### The words of the pages

Every sentence a page of `echolot ui` writes itself is a message of a
catalog: `echolot/pages/locales/<code>.json`, one per language, and
`en.json` is the source. A page asks for one by its key, `t("start.refresh")`
or `markup(...)` for a sentence with a name in backticks (`echolot/pages/i18n.py`);
a script asks with `W('kit.copied')`, and `kit.document` writes the messages
it asks for into the page. A new sentence goes into `en.json` and into every
other catalog in the same commit.

A message names its placeholders, `{n}`, `{app}`. One that counts is an
object of plural forms, and passes `n`: the forms are the ones the
language's `@plural` rule names (English `one` and `other`, Russian `one`,
`few` and `many`), and the rule picks one, so the code never knows which
forms a language has. Commands, flags, file names, config keys and the
names of checks stay as they are, in backticks, in every language.

A new language is one file and nothing else: copy `en.json` to
`locales/<code>.json`, set `@name` to the language's name in itself and
`@plural` to its rule (CLDR's conditions for whole numbers: `n`, `%`, `=`,
`!=`, `a..b`, `and`, `or`, the last category with none), and translate every
message. The switch on the pages lists it from then on. `pytest` holds it to
`en.json`: the same keys, the same placeholders, the forms its rule names
(`selftest.catalog_faults`). It also draws every page in a marked language
and fails on any word it writes past the catalog, and on a sentence a script
writes as a string of its own (`tests/test_ui_language.py`): a new page, or a
new state of one, gets a case there.

A sentence echolot composes for the start page (`ready.py`, `check.py`,
`project_setup.py`) stays English where it is made, for the CLI, a report and
JSON, and names its message beside it: `Said("check.end.stopped", "Stopped.")`,
its placeholders as keywords, and several of them `joined` into one
(`echolot/words.py`). The page says it from the catalog in its language
(`i18n.localised`), and in English it reads the engine's string itself. Its
key goes into every catalog, `en.json`'s message the engine's English to the
letter, or into `ENGLISH_ON_PURPOSE` with why, and is written out whole where
it is named: `tests/test_engine_words.py` holds all three.

Where the pages word a sentence otherwise than the report does, as they say
"measurement" for the report's "window", `en.json`'s message is the page's,
and its `@was` keeps the report's English under the same key (`i18n.was`).
A page reads a report back by that English, the reports written before
included, and says the message, in English too; the report and the CLI keep
their words. `tests/test_report_measurement.py` holds each such sentence.

## The documentation site

`docs/` is also published as a site, with search, a tab for each group and a sidebar, to GitHub
Pages from `main`: <https://grishan0v.github.io/echolot/>. The pages stay Markdown written for GitHub and read the
same there. On the way to the site, [docs/site.py](docs/site.py) rewrites the
three things in them that are GitHub's: the navigation line under a title,
links that leave `docs/`, and `README.md` as a folder's first page.
[mkdocs.yml](mkdocs.yml) holds the default site's configuration and its nav;
[docs/languages.yml](docs/languages.yml) registers all available translations
(`docs/<lang>/` and `README.<lang>.md`), for which `docs/site.py` generates
`build/site-docs-<lang>/` and `build/mkdocs-<lang>.yml`. Every language gets
the theme from `mkdocs.yml`; only the language and the words on the
light/dark switch change. The logo and the favicon are
`docs/assets/site-icon.png`, drawn by [docs/assets/icon.py](docs/assets/icon.py),
and [docs/overrides/main.html](docs/overrides/main.html) adds the Open Graph
and Twitter tags a shared link unfurls from, with the repository's card,
`docs/assets/social-preview.png`.

```bash
pip install -e '.[docs]'
python docs/site.py && zensical build --strict   # default language (en)
zensical build --config-file build/mkdocs-ru.yml --strict  # translation (ru)
python docs/site.py && zensical serve            # to read it; run site.py again after an edit
```

A page uses only what renders in both places. GitHub's callouts
(`> [!NOTE]`) do; admonitions (`!!! note`) and content tabs (`=== "tab"`) show
as raw text on GitHub and are not used. Anchors are made the way GitHub makes
them, so a link to `page.md#a-heading` lands in both places, and the strict
build fails when it does not. A new page goes into a group in
`docs/README.md` and into the nav in `mkdocs.yml`; `tests/test_docs_site.py`
fails until both have it.

A translation is the whole page, not a summary of it: `docs/<lang>/page.md`
carries every section, table and code block that `docs/page.md` has, in the
same order. A pull request that changes an English page changes its
translation in the same commit, a `fix:` that adds one paragraph included.
`tests/test_docs.py` compares each pair by shape — headings with their levels,
tables with their rows, fenced blocks — and fails on the first spot where they
part, naming the English heading there. A page kept shorter on purpose goes
into `SHORTER_ON_PURPOSE` in that test, with the reason.

## Pull requests

A change reaches `main` through a pull request whose base is `main`. The
pull request template lists what it is checked against.

The title opens with the kind of change, `feat:`, `fix:`, `docs:`, `build:`,
`ci:`, `test:`, `refactor:` or `chore:`, with a scope if it helps,
`fix(report): …`, or with the scope alone, `report: …`. When a release is
tagged, the publish workflow labels each pull request it ships from the type
its title opens with; a title that opens with a scope alone takes the kind of
the issue the pull request closes, from that issue's `enhancement`, `bug`,
`documentation` or `maintenance` label. The notes are grouped by that label;
[docs/publishing.md](docs/publishing.md#how-the-notes-are-grouped) has the
sections.

## LLM assistance

A change written with an LLM is reviewed here on the same terms as any other.
What it has to carry is a plain account of how it was made, and a person who
answers for it.

**Say what the model did.** The pull request template has a section for it.
It says either that no LLM was used, or which tool ran one, which model, at
what effort (the reasoning level the tool was set to, `default` if none was
set) and which parts the model wrote or changed: the code, the tests, the
docs, the description itself. A model that only finished a line or fixed a
typo still counts; one sentence says so.

**The author is the person, not the model.** Whoever opens the pull request
has read the whole diff and can say why each line is there. They ran `pytest`
and `ruff` themselves instead of taking a model's word that they pass, and
they answer the questions asked in review themselves, rather than handing them
to a model and pasting its answer back.

The reason is where the cost of a change lands. A pull request a model wrote
from the text of an issue looks finished: it has tests, a description and a
confident tone. Whether it is right is found out in review, often by reading
it as closely as it would take to write the change, and it is the reviewer who
notices that a test asserts what the code does rather than what the issue
asked for, or that a detector was changed without a trace ever being opened.
Knowing that a model wrote a part tells the reviewer where to read harder, and
an author who understands the diff is someone the review can talk to.

A pull request with this section left empty, or one made of generated code its
author cannot explain, may be closed without a review. That closes the pull
request, not the idea: the issue stays open, and a change that answers for
itself is welcome.

The same holds for an issue. A model may help with the words, but the command,
the output and the steps in a bug report come from a run on the reporter's own
machine, and a bug that a model found by reading the source, with no run
behind it, is not a bug report. The issue forms ask about LLM assistance too.

**Autonomous agents and advertising.** A low-quality pull request that an
autonomous agent opened on its own, and that does not follow this
repository's rules (the title, the template's sections, the checks above), is
closed without a review and without a request for changes. An account that is
a showcase for a product or a service, and opens pull requests here only to
advertise itself, is blocked from the repository.

The `disclosure` workflow reads the section on every pull request opened from
outside the project and fails when it is missing, when neither answer is
ticked, when a model was used and the tool, the model, the effort or what it
did is left out, or when the last box is not ticked. It can see whether the
section was answered, not whether the answer is true; that stays with the
author. Pull requests from the repository's owner, members and collaborators,
and from apps installed on it such as dependabot, are not checked.
