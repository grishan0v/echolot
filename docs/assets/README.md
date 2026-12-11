# The README's pictures

[← Docs index](../README.md) · [README](../../README.md)

The README shows three kinds of picture: the logo, which a designer drew,
its tables, which [render.py](render.py) draws and commits next to it, and
screenshots of `echolot ui`, one for each step of its walk through the page.
Change the script, then draw the tables again:

```bash
python docs/assets/render.py                     # the sample report, the tables' words, the .svg files
python docs/assets/render.py --preview /tmp/pv   # plus the README as four pages: light and dark, desktop and phone
```

The script first writes the sample report: what `analyze` prints for the
demo app, `echolot/demo.py`, into [Analysing](../analysing.md#an-example-report)
and its translations; the README showed it until it became a walk through the
page. Then the words under each table: the detectors' in the README, the one
of what to type in the agent in [The agent layer](../agent-layer.md#installing-the-plugin),
beside the plugin's install (`SHOWN_IN` in the script).
`tests/test_doc_samples.py` fails when the sample differs from the demo's
report, and
`tests/test_readme_pictures.py` draws everything once more and fails when a
committed file differs from what the script draws now.

## Why the tables are pictures

GitHub draws a Markdown table with a border round every cell and a stripe on
every other row, and its stylesheet is not the README's to change. A picture
can take the logo's colours and leave room between the rows.

What a picture takes away, the README gives back. The script writes the words
of each table under it, a row an item, folded into a `<details>` block, for a
screen reader, a search and a page with its images off; the picture's alt text
is one sentence that names the table. The words used to be the alt text
itself, 966 characters for the detectors: a screen reader says an alt in one
breath, with no way to skip a row, and wherever the alt is shown it is a wall
of text. Whatever a reader has to copy stays text: the install commands are
code blocks.

## Where the words come from

- the table of detectors: every file in `echolot/sql/detectors/`, by its
  `@title`, the heading its section has in the report. The order is
  `DETECTOR_ORDER` in the script, and a detector it does not place stops the
  script;
- the table of what to type: `ASK` in the script.

## The rules

- **The logo's colours.** The slate of its plate, `#262C33`, and the three
  colours its sphere runs through from the top down: mint, teal and blue. A
  row's dot takes the sphere's colour for its place in the table, and the
  line under the labels runs through all three. Everything else is a grey
  that sits in GitHub's page, and the slate is the ink on white.
- **Room, and no borders between the cells.** Small capitals for the labels,
  a hairline between the rows. The table sits on a card with round corners,
  for the reason below.
- **Two files a table, each for both themes.** `<name>-wide.svg` at the
  README's width, and `<name>-narrow.svg` for a phone, whose screen would
  shrink the wide one's words to five pixels. The README shows them through
  `<picture>`: the narrow one as a `<source>` that asks for the width alone,
  the wide one as the `<img>`, which is all PyPI keeps. No `<source>` picks
  by `prefers-color-scheme`: there it means the reader's system, while
  GitHub's page follows the theme picked on GitHub, and when the two
  disagree a light picture lands on a dark page with its text gone. So each
  file is drawn in the light colours, with CSS inside that repaints it dark.
  Inside a picture, Chrome answers `prefers-color-scheme` with the page's
  `color-scheme`, which GitHub sets from its own theme; a browser that asks
  the system instead still shows the table on its card, readable.
- **The logo is the one picture not drawn here.** The designer drew it twice,
  on its dark plate and with no background. The README shows
  `echolot-light.png`, the plate version, cut around the sphere with rounded
  corners, in both themes and on PyPI: on the plate, its white words read
  on any page. `echolot-dark.png`, the one with no background, is retired:
  shown for the dark theme by the system's choice, it put white words on a
  white page wherever GitHub was light and the system dark. Both are
  840 × 660, twice the size the README gives them, reduced to 256 colours
  with libimagequant: a quarter of the size, and no difference the eye can
  find.
- **The card for links, not drawn here either.** `social-preview.png` is what
  GitHub shows where a link to the repository is shared, and what the
  documentation site gives as `og:image` for a link to any of its pages: the plate version of
  the logo in the middle of a 1280 × 640 plate of the same slate, the size
  GitHub asks for. The logo takes the middle 550 × 446, so an app that crops
  the card to a square still shows all of it. GitHub takes the card only in
  Settings → General → Social preview and has no API for it, so a new one is
  uploaded there by hand. `tests/test_readme_pictures.py` holds it to that
  size and to GitHub's limit of 1 MB.
- **The plugin's icon and the site's, drawn here but not by render.py.**
  `plugins/echolot/.claude-plugin/icon.png` is what Claude's plugin directory
  shows beside the plugin's name: the logo's sphere of dots on the slate, the
  dots growing and brightening toward the viewer, in the sphere's three
  colours from the top down. [icon.py](icon.py) draws it, 1024 × 1024, with
  Pillow, which neither extra carries:
  `uv run --no-project --with pillow python docs/assets/icon.py`. The
  directory takes the icon once, at the first submission, so the script is
  kept for the next picture. `tests/test_plugin.py` holds the file to the
  directory's rules: a square PNG, 512 to 2048 px a side, under 2 MB. The
  same run writes `site-icon.png`, the same picture at 128 × 128, which the
  documentation site shows in its header and on the browser's tab. The
  slate stays behind the sphere there too: without it, at a tab's 16 px,
  the mint dots fade into a white page.
- **Flat SVG, system fonts.** GitHub's own font stacks, no web fonts: an SVG
  served from this repository cannot load them.
- **Full addresses.** The README names each picture at
  `https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/…`,
  since PyPI resolves nothing relative. The link check leaves these addresses
  out, because a new picture is not on `main` until its pull request merges;
  the test checks instead that each one names a file in the tree.
- **A file keeps its name for good.** A release on PyPI shows its README's
  pictures from `main` for as long as it is up. The ones the README showed up
  to 0.15.0 stay here as they are: the old logo, the hero, the animated
  session, the hunt loop, the cost of a hunt, the comparison, the logo with
  no background and the tables' light and dark pairs. `RETIRED` in
  the script lists them, nothing draws them any more, and the test fails when
  one goes. A new picture gets a new name.
- **No real project.** The names are the README's placeholders:
  `com.example.app`, `StoreRepository`.

## The screenshots of the page

`ui-dash-ready.png`, `ui-dash-setup.png`, `ui-dash-check.png`,
`ui-dash-report.png`, `ui-dash-compare.png` and `ui-dash-dig.png`, in English
here and in Russian under `ru/`, are the six steps of the README's walk
through `echolot ui`. No script draws them: they are taken by hand, from a
real run, and taken again when the part of the page they show changes.
[The page's own guide](../ui.md) shows `ui-dash.png`, `ui-dash-phone.png`,
`ui-dash-check.png`, `ui-dash-report.png` and `ui-dash-compare.png`, the last
three the README's own; the phone's at 390 px wide, the first screen of it,
and not scaled. `ui-ready.png`, `ui-setup.png`, `ui-check.png`,
`ui-report.png`, `ui-compare.png` and `ui-dig.png` are the walk's pictures
before the page became one screen: released READMEs still show them, so they
stay, and nothing names them any more.

- **A real app, never a private one.** A published open-source app checked on
  a real phone, or echolot's own demo app. Nothing on a screenshot may name a
  project that is not public: its package, its classes, its paths.
- **One language a set.** The English page for `README.md`, the Russian one,
  switched with the page's own `EN` / `RU`, for `README.ru.md`. What the page
  shows from the analysis stays English in both, as it does on the page.
- **The light theme, a desktop's width.** A headless Chrome, the one
  `tests/browser.py` drives, 1280 px wide at twice the pixels and with
  reduced motion, so every tile stands where it ends; cut to the part the
  step is about and scaled to 1760 px. The README shows each at 880 px.
- **Light enough for the repository.** Reduced to 256 colours or fewer,
  under 400 KB each; `tests/test_readme_pictures.py` holds the six of each
  language to being there, in the README's order, and to that size.
- **Full addresses**, as for the tables, and a new name for a new picture
  once a release has shown the old one.
