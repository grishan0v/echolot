"""Pages for a person: the report, and what comes after it, as HTML.

A page is one file that opens from disk: no network, nothing fetched, its
face (Mona Sans, from `fonts/`) written into it, inline SVG, plain CSS and a
little script. The same input gives the same bytes. A page is tiles on a soft
ground: `base.css` says how colour is spent, and `kit` has the pieces.

What a page is made of is kept apart from the page, so that the next one is
arranged from the same pieces:

    kit.py          the pieces as Python: the document and its face, the
                    frame, a tile's head and figure, drawn icons, a level's
                    icon and chip, a fold, a chart, the table with its filter
                    and panel (the answer's and the comparison's), the tick,
                    the tile that leads to the agent, its pill, the request
    base.css/.js    tokens, type, tiles, levels, folds, buttons, charts, the tooltip
    fonts/          Mona Sans, two files as Google Fonts serves them, and OFL.txt
    table.css/.js   the filter by level, the table as a grid, the panel
    picks.css/.js   the tick, the tile that leads to the agent and its pill,
                    the request to copy
    report.css      what is the report's alone: the launch, the time limit,
                    the checks as tiles, report.md as HTML
    start.css/.js   what is the start page's alone: ready, the command to copy,
                    the reports there are, all settings

    report_page.py  the report: `echolot analyze --html`, `echolot report --html`
    md.py           the Markdown that report.md is written in, as HTML
    start_page.py   the start page of `echolot ui`, and a page with one thing to say

    answer.css/.js  what is the answer's alone: its columns, the rounds of an
                    investigation, the command to copy
    answer_page.py  an investigation and the agent's answer:
                    `echolot hunt --show [n] --html`, `echolot hunt --done --html`

    setup.css/.js   what is setup's alone: the files a press writes, the words
                    of `echolot scan` under a sentence of the page's
    setup_page.py   the part of the start page that sets a project up: the
                    question, the time limit, what a press writes, the button

    compare.css     what is the comparison's alone: the notes under its verdict,
                    the two lanes of a before-and-after chart, its columns
    compare_page.py two reports compared: `echolot compare --html`, and the
                    page "After the fix" of `echolot ui`

    dig.css         what is Dig deeper's alone: the screen before an agent
                    starts, the agent at work, the form where script is off
    dig.js          the dialog's Start, the request to copy, one press
    dig_poll.js     the agent's page asking how far it is, while it works
    dig_page.py     an agent `echolot ui` starts from a report: the way to it,
                    the screen before it starts, the agent on its
                    investigation's page, which one runs on the start page

    timeline.css/.js what is the timeline's alone: the line over Perfetto UI,
                    the frame, and the script that hands it the trace
    timeline_page.py a moment of a report in Perfetto UI, with its trace:
                    `echolot ui` alone, which has the recording to hand over

A new page takes the `.css` and `.js` it needs by name in `kit.document`,
adds a stylesheet for its own columns, and builds its body from `kit`.
"""
