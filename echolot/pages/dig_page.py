"""Dig deeper from the page: what `echolot ui` shows around an agent it starts.

Four pieces, each drawn from a reading of `echolot/dig.py` and judging
nothing itself:

- on the report, the way to it: a button in the request dialog that leads to
  the screen before anything starts, and the same as a form for a browser
  with script off (`report_parts`);
- that screen (`consent`): what will run, under whose account, for how long,
  what the agent may do and what it may not, what changes, what Stop does,
  and the way out, the request to copy;
- on the investigation's page, while the agent works and once it ended
  (`panel`): what it is doing, Stop, how long nothing has moved, how it
  ended, what it left in the code, and the presses that clear that up;
- on the start page, which of the two is running (`on_start`).

Everything is a form, so it works with script switched off: the page of a
run then loads itself again. With script on, the phase is asked for every two
seconds and the page is drawn anew when a round comes in or the run ends
(`dig_poll.js`).
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

from ..words import Figure, Said, Time
from . import answer_page, dash, i18n, kit
from .i18n import Html, markup, t
from .kit import e

CSS = ("dig.css",)
# The script of the report and of the screen before the agent starts, and the
# one that asks how far an agent is, for its investigation's page alone.
JS = ("dig.js", "dig_poll.js")
FORM_JS, POLL_JS = JS[:1], JS[1:]

Link = Callable[..., "str | None"]

# How often a page of a run loads itself again where script is off, in seconds.
REFRESH_S = 5
HEAD = f'<noscript><meta http-equiv="refresh" content="{REFRESH_S}"></noscript>\n'


def hidden(keys: Sequence[str], about: str | None = None) -> str:
    """A press's fields: the checks ticked, by key, and what the question is
    about where it is not the report alone (`dig.ABOUT`)."""
    return ("".join(f'<input type="hidden" name="pick.{e(key)}" value="1">' for key in keys)
            + (f'<input type="hidden" name="about" value="{e(about)}">' if about else ""))


def _why(why: str | Sequence[str] | None) -> str:
    """Why nothing can start: a sentence, or where each client has a reason
    of its own, each on a line of its own, and what follows on the next."""
    if not why:
        return ""
    if isinstance(why, str):
        return kit.prose(i18n.said(why))
    if len(why) == 1:
        return kit.prose(i18n.said(why[0]))
    return "".join(f'<span class="dig-why1">{kit.prose(i18n.said(w))}</span> <br>' for w in why)


def _laid_out(why: Any) -> bool:
    """Whether a reason comes with its ways past it (`dig.Ways`)."""
    return bool(getattr(why, "ways", None))


def _ways(why: Any, n: int) -> str:
    """A reason with its ways past it: what stands in the way, then the ways,
    a line each, every command on a line of its own with Copy beside it,
    then what comes after. Its `n` keeps the commands' ids apart where
    more than one reason is laid out (#1272)."""
    items = []
    for i, way in enumerate(why.ways):
        cid = f"dig-way-{n}-{i}"
        items.append("<li>" + f'<p>{kit.prose(i18n.said(way.say))}{":" if way.command else "."}</p>'
                     + (kit.command(cid, way.command, cid + "-said") if way.command else "")
                     + (f'<p class="small sub">{kit.prose(i18n.said(way.note))}</p>' if way.note else "") + "</li>")
    one = " one" if len(items) == 1 else ""
    return (f'<p>{kit.prose(i18n.said(why.lead))}</p><ul class="dig-ways{one}">{"".join(items)}</ul>'
            f'<p>{kit.prose(i18n.said(why.tail))}</p>')


def _why_callout(why: str | Sequence[str]) -> str:
    """The callout of a screen that cannot start, and the way out: the
    request to copy. A reason with ways past it is laid out (`_ways`); the
    others are sentences, as `_why` says them."""
    after = e(t("dig.below"))
    reasons = [why] if isinstance(why, str) else list(why)
    if not any(_laid_out(w) for w in reasons):
        return f'<div class="callout" id="dig-why">{kit.icon("yellow")}<p>{_why(why)} {after}</p></div>'
    if len(reasons) == 1:
        body = _ways(reasons[0], 0)
    else:
        body = "".join(f'<div class="dig-why1 stack gap-2">{_ways(w, n) if _laid_out(w) else f"<p>{kit.prose(w)}</p>"}'
                       "</div>" for n, w in enumerate(reasons))
    return (f'<div class="callout" id="dig-why">{kit.icon("yellow")}<div class="stack gap-3 dig-why-t">{body}'
            f'<p>{after}</p></div></div>')


# ---------------------------------------------------------------------------
# on the report


def _aside(aside: Sequence[str]) -> str:
    """Why each other client on this computer cannot start, a line each."""
    return "".join(f'<p class="small sub dig-aside">{kit.prose(w)}</p>' for w in aside)


def report_parts(checks: Sequence[dict[str, Any]], action: str, can: bool, why: str | Sequence[str] | None,
                 who: Sequence[str] = ("Claude Code",), aside: Sequence[str] = ()) -> dict[str, Any]:
    """What a served report adds: in the request dialog, the button that leads
    to the screen before the agent starts, or the reason there is none; and
    the same as a form for a browser with script off. `who` names the
    clients that can start, in the order the page offers them, and `aside`
    says why each other one on this computer cannot (`dig.aside`)."""
    hot = [c for c in checks if c["hot"]]
    if can:
        doer = (t("dig.ask.one", who=who[0], start=t("dig.start")) if len(who) < 2 else
                t("dig.ask.two", who=t("dig.or").join(who), start=t("dig.start")))
        ask = (f'<form method="post" action="{e(action)}" id="ask-start-form" class="stack gap-2">'
               f'<div class="rowf"><button type="submit" class="btn primary" id="ask-start">{e(t("dig.start_here"))}'
               f'</button></div><p class="small sub">{e(doer)}</p>{_aside(aside)}</form>')
    else:
        ask = f'<p class="small sub">{e(t("kit.ask.paste"))} {markup("dig.cannot", why=Html(_why(why)))}</p>'
    boxes = "".join(
        f'<li><label class="dig-pick"><input type="checkbox" name="pick.{e(c["key"])}" value="1">'
        f'{kit.icon(c["kind"])}<span>{e(c["title"])}</span></label></li>' for c in hot)
    dig = t("kit.dig")
    noscript = ('<noscript><section class="stack gap-3 dig-no-js" aria-labelledby="dig-h">'
                f'<h2 class="h2" id="dig-h">{e(dig)}</h2>'
                f'<p class="measure">{e(t("dig.noscript.can" if can else "dig.noscript.cannot", dig=dig))}</p>'
                f'<form method="post" action="{e(action)}" class="stack gap-3"><ul class="dig-picks">{boxes}</ul>'
                f'<div class="rowf"><button type="submit" class="btn primary">{e(dig)}</button></div></form>'
                '</section></noscript>')
    return {"ask": ask, "starts": can, "noscript": noscript, "css": CSS, "js": FORM_JS}


# ---------------------------------------------------------------------------
# the screen before anything starts


def _ms_in(text: Any) -> list[float]:
    """The milliseconds of each time a sentence says, in its order: the
    time, then the limit."""
    if isinstance(text, Time):
        return [text.ms]
    if not isinstance(text, Said):
        return []
    return [ms for part in (*text.parts, *text.args.values()) for ms in _ms_in(part)]


def _question(question: Any) -> str:
    """The question the agent gets as the screen says it, markup: in the
    page's language, its times in one unit to the digits the limit needs,
    as the answer's page says the same question (`answer_page.question_times`):
    "1.9 s … 0.5 s". Its label quotes it (`dig.consent.question`)."""
    ms = list(dict.fromkeys(_ms_in(question)))
    said = dict(zip(ms, answer_page.question_times(ms), strict=True))
    return kit.prose(i18n.said(question, times=lambda v: said[v]))


def _picked(picks: Sequence[dict[str, Any]]) -> str:
    return '<ul class="dig-list">' + "".join(
        f"<li>{kit.icon(c['kind'])}<span>{e(c['title'])}</span></li>" for c in picks) + "</ul>"


def _block(title: str, *paragraphs: str) -> str:
    body = "".join(f"<p>{p}</p>" if not p.startswith("<") else p for p in paragraphs if p)
    return f'<section class="dig-block"><h2 class="h3">{e(title)}</h2>{body}</section>'


def _code_list(items: Sequence[str]) -> str:
    items = [f"<code>{e(i)}</code>" for i in items]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + e(t("report.and")) + items[-1]


# The folders it may edit, named in its sentences where they are a few. More
# are a count there, and the list is said once, in a fold under what it may
# do: a project of eighty-five modules spelt every one of them out twice.
FOLDERS_NAMED = 3


def _where(paths: Sequence[str] | None) -> tuple[str, str, str]:
    """The folders it may edit as its sentences name them, the fold that
    lists them where they are too many to name there (`FOLDERS_NAMED`), and
    the folders alone, for a sentence that says what is outside them; all
    three markup."""
    allowed = e(t("dig.where.allowed"))
    if paths == [""]:
        return e(t("dig.where.any")), "", allowed
    listed = [p or "." for p in paths or []]
    if len(listed) > FOLDERS_NAMED:
        items = "".join(f"<li><code>{e(p)}</code></li>" for p in listed)
        return (e(t("dig.where.many", n=len(listed))),
                kit.fold(t("dig.where.fold", n=len(listed)), f'<ul class="dig-folders">{items}</ul>'),
                e(t("dig.where.many_bare", n=len(listed))))
    named = _code_list(listed) if listed else ""
    return (markup("dig.where.under", list=Html(named)), "", named) if listed else ("", "", allowed)


def consent(c: dict[str, Any], link: Link, steps: kit.Steps = ()) -> str:
    """The screen between a press of Dig deeper and the agent: everything a
    person agrees to by pressing Start, in plain words, and the way out.

    `c` holds: `question`, `picks`, `client` (`dig.Client`), `why` (why it
    cannot start now, or None), `paths` (the allowed folders, or None when
    they could not be read), `phone`, `rounds`, `changed`, `opening` and
    `running` (the two commands, as typed), `copy` (the request to copy),
    `action` (where Start is sent), `back` (the report), `keys` (what was
    ticked), `about` (what the question is about where it is not the report
    alone, sent on with Start), `reference` (the report before it, filed in
    the investigation as what it is set against, where there is one), `many` (more were ticked than one question takes), `others`
    (each other client that can start, by name, with the address of its own
    screen), `aside` (why each other client on this computer cannot),
    `build` (how the build measured gets on the phone, `dig.Build`, None
    where the config does not load), and
    what the client's adapter says of itself (`terms`): for
    Claude Code `own_allow` and `budget`, for Codex `trust`, `config`,
    `rules_file`, `other_rules` and `idle`.
    """
    client = c["client"]
    picks = c["picks"]
    name = "Codex" if client.key == "codex" else "Claude Code"
    # The question in the page's language; the request the agent gets says
    # it in English (#1713).
    asked = Html(_question(c["question"]))
    head = (f'<div class="stack gap-3"><h1 class="h1">{e(t("dig.consent.title"))}</h1>'
            f'<p class="lead">{markup("dig.consent.question", question=asked)}</p></div>')
    ticked = t("dig.consent.worse") if c.get("about") else t("dig.consent.ticked")
    parts = [head, f'<div class="stack gap-2"><p class="small sub">{e(ticked)}</p>'
                   f'{_picked(picks)}</div>']
    if c["many"]:
        parts.append(f'<div class="callout">{kit.icon("yellow")}<p class="small">'
                     f'{e(kit.many_note().replace("{n}", str(len(picks))))} '
                     f'<a class="lnk" href="{e(c["back"])}">{e(t("dig.back"))}</a></p></div>')
    if c["why"]:
        parts.append(_why_callout(c["why"]))
    starts = bool(c.get("action") and not c["why"])
    for other, action in c.get("others") or ():
        # Another client can do it too: its own screen, for its own terms; the
        # one next step where the client on this screen cannot start.
        parts.append(f'<form method="post" action="{e(action)}" class="rowf dig-other">{hidden(c["keys"], c.get("about"))}'
                     f'<p class="small sub">{e(t("dig.other", other=other))}</p><button type="submit" class="btn '
                     f'{"line" if starts else "primary"}">{e(t("dig.use_other", other=other))}</button></form>')
    if c.get("aside"):
        # Another client is on this computer and cannot do it: what it lacks,
        # with no button that leads to a screen that would refuse it (#819).
        parts.append(f'<div class="stack gap-2">{_aside(c["aside"])}</div>')
    where, folders, allowed = _where(c.get("paths"))
    if client.program and not c["why"]:
        terms = (_codex_terms(c, where, folders, allowed) if client.key == "codex" else
                 _claude_terms(c, where, folders))
        parts.append('<div class="stack gap-5 dig-terms">' + "".join(terms) + "</div>")
    buttons = []
    if starts:
        buttons.append(f'<form method="post" action="{e(c["action"])}" id="dig-start-form">{hidden(c["keys"], c.get("about"))}'
                       f'<button type="submit" class="btn primary press" id="dig-start">{e(t("dig.start"))}</button></form>')
    copy_first = not starts and not c.get("others")
    buttons.append(f'<button type="button" class="btn {"primary" if copy_first else "line"} needs-js" id="dig-copy" '
                   f'data-copy="dig-request">{e(t("kit.ask.copy"))}</button>')
    buttons.append(f'<a class="btn quiet" href="{e(c["back"])}">{e(t("dig.back"))}</a>')
    parts.append(f'<div class="rowf dig-go">{"".join(buttons)}<span class="vh" role="status" id="dig-copied"></span></div>')
    runs = "".join(f'<pre class="dig-cmd" tabindex="0">{e(line)}</pre>' for line in (c.get("opening"), c.get("running"))
                   if line)
    if runs and starts:
        filed = Html(markup("dig.filed", reference=c["reference"]) if c.get("reference") else "")
        parts.append(kit.fold(t("dig.exactly"), '<p class="small sub measure">'
                              f'{markup("dig.exactly_text", filed=filed, name=name)}</p>' + runs))
    parts.append(kit.fold(t("kit.ask.text"), f'<pre class="req" id="dig-request" tabindex="0">{e(c["copy"])}</pre>'))
    main = f'<main><div class="col stack gap-6 sheet">{"".join(parts)}</div></main>'
    page = f'<div class="page no-dock">{kit.topbar([None, None, t("kit.dig")], steps)}{main}</div>'
    return kit.document(t("dig.doc_title"), page, css=("base.css", "picks.css", *CSS), js=("base.js", *FORM_JS),
                        policy=kit.SERVED)


def _phone(c: dict[str, Any]) -> Html:
    return Html(markup("dig.phone_named", phone=Html(f"<b>{e(c['phone'])}</b>")) if c.get("phone") else e(t("dig.phone")))


def _tree(c: dict[str, Any]) -> str:
    changed = c.get("changed")
    tree = e(t("dig.tree"))
    if changed:
        tree += " " + e(t("dig.tree_changed", n=changed))
    return tree


def _does(c: dict[str, Any], where: str) -> str:
    return markup("dig.does", where=Html(where), phone=_phone(c), n=c["rounds"])


def _install(c: dict[str, Any]) -> str:
    """How it puts each build on the phone: through the macrobenchmark, with
    the command `project.install` names, refused where the agent may not
    run it, or, where it names none, that the agent has to find out how; on
    the device named to record on, where one is, as `ANDROID_SERIAL`."""
    build = c.get("build")
    if build is None:
        return ""
    if build.gradle:
        return e(t("dig.install.gradle"))
    device = " " + markup("dig.install.device", device=build.device) if build.device else ""
    if not build.install:
        return markup("dig.install.none") + device
    said = markup("dig.install.named", command=build.install)
    return said + (" " + markup("dig.install.refused", program=build.refused) if build.refused else "") + device


def _phone_build() -> str:
    return e(t("dig.phone_build"))


def _stay() -> Html:
    return Html(markup("dig.stay"))


def _claude_terms(c: dict[str, Any], where: str, folders: str = "") -> list[str]:
    """What Claude Code does, may do and changes, block by block. `folders`
    is the fold that lists the folders it may edit, where `where` counts
    them."""
    client = c["client"]
    who = "Claude Code" + (f" {client.version}" if client.version else "")
    account = Html(markup("dig.claude.account", account=Html(f"<b>{e(client.account)}</b>")) if client.account else "")
    # The number is in the sentence about what it costs, and nowhere else.
    cap = t("dig.cost.usd", usd=Figure(f"{c['budget']:g}"))
    money = Html(markup("dig.claude.money", budget=Html(f"<b>{e(cap)}</b>")))
    allow_more = ""
    if c.get("own_allow"):
        allow_more = f'<p>{markup("dig.claude.allow_more", list=Html(_code_list(c["own_allow"])))}</p>'
    return [
        _block(t("dig.block.who"), markup("dig.claude.who", who=who, account=account, money=money)),
        _block(t("dig.block.how_long"), markup("dig.how_long", stay=_stay())),
        _block(t("dig.block.does"), _does(c, where), _install(c)),
        _block(t("dig.block.may"),
               '<ul class="dig-may">'
               + "".join(f"<li><code>{e(name)}</code> {e(i18n.said(said))}</li>" for name, _, said in c["commands"])
               + f'<li>{markup("dig.claude.edit", where=Html(where), verdict=c["verdict"])}</li>'
               f'<li>{markup("dig.claude.read")}</li></ul>',
               folders, e(t("dig.claude.refused")), allow_more),
        _block(t("dig.block.changes"), _tree(c), _phone_build(), e(t("dig.record", name="Claude Code"))),
        _block(t("dig.block.stop"), e(t("dig.stop_text", name="Claude Code"))),
    ]


def _codex_terms(c: dict[str, Any], where: str, folders: str = "", allowed: str = "") -> list[str]:
    """What Codex does, may do and changes, block by block, where it differs
    from Claude Code: the trust it writes into the person's own settings,
    edits it cannot be kept from, no spending cap, and the watchdog.
    `folders` as for Claude Code, and `allowed` the folders it may edit
    alone, markup (`_where`)."""
    client = c["client"]
    who = "Codex" + (f" {client.version}" if client.version else "")
    how = Html(markup("dig.codex.how", how=Html(f"<b>{e(client.how)}</b>")) if client.how else "")
    allowed = Html(allowed or e(t("dig.where.allowed")))
    rules = Html(f"<code>{e(c.get('rules_file') or '.codex/rules/echolot.rules')}</code>")
    config = Html(f"<code>{e(c.get('config') or '~/.codex/config.toml')}</code>")
    more = ""
    if c.get("other_rules"):
        more = f'<p>{markup("dig.codex.more", list=Html(_code_list(c["other_rules"])))}</p>'
    trust = markup("dig.codex.trusted" if c.get("trust") == "trusted" else "dig.codex.trust", config=config)
    minutes = _minutes(c.get("idle") or 1800)
    return [
        _block(t("dig.block.who"), markup("dig.codex.who", who=who, how=how)),
        _block(t("dig.block.how_long"), markup("dig.codex.how_long", stay=_stay(), minutes=minutes)),
        _block(t("dig.block.does"), _does(c, where), _install(c)),
        _block(t("dig.block.may"),
               '<ul class="dig-may">'
               + "".join(f"<li><code>{e(name)}</code> {e(i18n.said(said))}</li>" for name, _, said in c["commands"])
               + f'<li>{markup("dig.codex.change", allowed=allowed)}</li>'
               f'<li>{e(t("dig.codex.sandbox"))}</li></ul>',
               folders, markup("dig.codex.rules", rules=rules), more),
        _block(t("dig.block.changes"), trust, _tree(c), markup("dig.codex.notes", allowed=allowed), _phone_build(),
               e(t("dig.record", name="Codex"))),
        _block(t("dig.block.stop"), e(t("dig.stop_text", name="Codex"))),
    ]


# ---------------------------------------------------------------------------
# on the investigation's page


def _minutes(seconds: float) -> str:
    whole = int(seconds // 60)
    if whole < 1:
        return t("dig.minutes.less")
    return t("dig.minutes.one") if whole == 1 else t("dig.minutes.n", n=whole)


# What the agent is doing, said in the page's language: the catalog's
# sentence for each of `dig._PHASES` and `dig.THINKING`, by its key. The
# English of each is the CLI's own words, which the self-check holds equal.
PHASE_SAID = {"record": "dig.phase.record", "install": "dig.phase.install", "build": "dig.phase.build",
              "put": "dig.phase.put", "read": "dig.phase.read", "compare": "dig.phase.compare",
              "unmark": "dig.phase.unmark", "mark": "dig.phase.mark", "answer": "dig.phase.answer",
              "look": "dig.phase.look", "phone": "dig.phase.phone", "echolot": "dig.phase.echolot",
              "think": "dig.phase.think"}


def phase_words(doing: dict[str, Any] | None) -> str:
    """What the agent is doing, in a few words of the page's language
    (#1600): the phase's sentence from the catalogs, or "Working" where
    nothing says it."""
    doing = doing or {}
    key = PHASE_SAID.get(doing.get("key") or "")
    return t(key) if key else t("dig.now.working")


def quiet_words(seen: dict[str, Any]) -> str:
    """The watchdog's sentence: nothing has moved for this long, and what was
    running then. Empty while things move (`dig.QUIET_S`)."""
    if not seen.get("stuck"):
        return ""
    long = _minutes(seen.get("quiet") or 0)
    doing = seen.get("phase") or {}
    if doing.get("key") not in (None, "think"):
        words = phase_words(doing)
        return t("dig.quiet.doing", long=long, words=words[:1].lower() + words[1:])
    if seen.get("ends_idle"):
        # A client that waits for an answer nobody gives, and that the job
        # ends once nothing has moved for that long.
        return t("dig.quiet.idle", long=long, who=_who(seen), ends=_minutes(seen["ends_idle"]))
    return t("dig.quiet.think", long=long)


def _ran(seen: dict[str, Any]) -> str:
    """How long it has worked and how many rounds it has, in a sentence. The
    question once a second carries it too, so that it does not stand still
    between two rounds."""
    rounds = seen.get("rounds") or 0
    return t("dig.ran", who=_who(seen), minutes=_minutes(seen.get("ran") or 0), n=rounds)


def _who(seen: dict[str, Any]) -> str:
    """The client of the run, by name: Claude Code where it says none."""
    return seen.get("who") or "Claude Code"


def _now(seen: dict[str, Any]) -> str:
    """What the agent is doing, in a sentence."""
    if seen.get("stopping") and seen.get("idle"):
        return t("dig.now.stopping_idle", minutes=_minutes(seen.get("ends_idle") or 0), who=_who(seen))
    if seen.get("stopping"):
        return t("dig.now.stopping", who=_who(seen))
    doing = seen.get("phase") or {}
    long = t("dig.now.for", minutes=_minutes(doing["for"])) if doing.get("for") else ""
    return f"{phase_words(doing)}{long}."


def _said(said: dict[str, Any] | None) -> str:
    if not said:
        return ""
    lines = said.get("lines") or [t("start.said.nothing")]
    where = (f'<p class="small sub">{markup("start.said.log", log=said["log"])}</p>' if said.get("log") else "")
    return (f'<div class="stack gap-2"><p class="small">{e(t("dig.said", who=said["who"]))}</p>'
            f'<pre class="dig-said" tabindex="0">{e(chr(10).join(lines))}</pre>{where}</div>')


def _left(seen: dict[str, Any], link: Link) -> str:
    """What the agent left in the code, as `hunt` counts it, and the press
    that takes it out.

    A tagged line the press leaves, each by its place, and never "no markers
    are left" while one is there: an agent's one-line `try { … } finally {
    …endSection() }` stayed after the press, and the page said the code was
    clean (#703)."""
    left = seen.get("left")
    if left is None:
        return ""
    out = []
    kept = left.get("kept") or []
    if left["markers"]:
        hand = left["markers"] - left["removable"]
        files = len(left["files"])
        text = markup("dig.left.markers", n=left["markers"], files=t("dig.left.files", n=files),
                      removable=left["removable"])
        text += e(t("dig.left.hand", n=hand)) if hand else "."
        out.append(f'<p class="measure">{text}</p>')
        out.append('<ul class="dig-files">' + "".join(f"<li><code>{e(f)}</code></li>" for f in left["files"][:12])
                   + (f'<li class="sub">{e(t("answer.round_more", n=files - 12))}</li>' if files > 12 else "") + "</ul>")
    elif left["lines"]:
        out.append(f'<p class="measure">{markup("dig.left.lines", n=left["lines"])}</p>')
    elif not kept:
        out.append(f'<p class="measure">{e(t("dig.left.none"))}</p>')
    if kept:
        n = len(kept)
        out.append(f'<p class="measure">{markup("dig.left.kept", n=n)}</p>')
        out.append('<ul class="dig-files">' + "".join(f"<li><code>{e(p)}</code></li>" for p in kept[:12])
                   + (f'<li class="sub">{e(t("answer.round_more", n=n - 12))}</li>' if n > 12 else "") + "</ul>")
    if left["markers"] or left["lines"] or kept:
        out.append(f'<p class="small sub measure">{e(t("dig.left.phone"))}</p>')
    action = link("dig-unmark")
    if seen.get("can_unmark") and action:
        out.append(f'<form method="post" action="{e(action)}" class="rowf">'
                   f'<button type="submit" class="btn line">{e(t("dig.unmark"))}</button>'
                   f'<span class="small sub">{markup("dig.unmark_runs")}</span></form>')
    return '<div class="stack gap-3">' + "".join(out) + "</div>"


def _close(seen: dict[str, Any], link: Link) -> str:
    action = link("dig-close")
    if not seen.get("can_close") or not action:
        return ""
    return (f'<div class="stack gap-2"><p class="measure">{e(t("dig.close.text"))}</p>'
            f'<form method="post" action="{e(action)}" class="rowf"><button type="submit" class="btn line">'
            f'{e(t("dig.close"))}</button></form></div>')


def _spent(seen: dict[str, Any]) -> str:
    """How long it ran, and what the client says it spent: Claude Code an
    estimate in dollars, Codex the tokens it counted, and of those, where it
    says, how many it read again from its cache."""
    bits = []
    if seen.get("ran"):
        bits.append(t("dig.spent.ran", minutes=_minutes(seen["ran"])))
    if seen.get("cost"):
        by = t("dig.spent.by_count") if seen.get("client") == "codex" else t("dig.spent.by_estimate")
        bits.append(t("dig.spent.and_cost" if bits else "dig.spent.cost", cost=i18n.said(seen["cost"]), by=by)
                    + (t("dig.spent.cached", cached=seen["cached"]) if seen.get("cached") else ""))
    return f'<p class="small sub">{e(" ".join(bits) + ".")}</p>' if bits else ""


# How much of one refused command the fold shows: its first line, cut here.
REFUSED_CHARS = 120


def one_line(said: str) -> str:
    """A refused command as one line: a heredoc that writes a whole file is
    its first line, and a long one is cut (#821)."""
    lines = [line for line in str(said).splitlines() if line.strip()]
    first = lines[0].strip() if lines else ""
    cut = len(lines) > 1 or len(first) > REFUSED_CHARS
    return (first[:REFUSED_CHARS].rstrip() + " …") if cut else first


def _refused(seen: dict[str, Any]) -> str:
    """What it tried and was refused, each as one line, folded, with whether
    it mattered: a refusal costs a turn and the run goes on."""
    refused = seen.get("denied") or []
    if not refused:
        return ""
    items = "".join(f"<li><code>{e(one_line(r))}</code></li>" for r in refused[:20])
    said = t("dig.refused.codex") if seen.get("client") == "codex" else t("dig.refused.claude")
    matters = t("dig.refused.answered") if seen.get("answered") else t("dig.refused.unanswered")
    return kit.fold(t("dig.refused.title", n=len(refused)),
                    f'<p class="small sub">{e(said)}</p><ul class="dig-files">{items}</ul>'
                    f'<p class="small sub">{e(matters)}</p>')


# How each file it changed outside the allowed folders is said.
_HOW = {"changed": "dig.how.changed", "new": "dig.how.new", "removed": "dig.how.removed"}


def _outside(seen: dict[str, Any]) -> str:
    """The files a client whose edits its grant cannot keep to the allowed
    folders changed outside them, whatever way it ended; nothing for one
    whose grant can (`dig` gives no `outside` then)."""
    found = seen.get("outside")
    if not found:
        return ""
    allowed = found.get("allowed") or []
    where = Html(_code_list([p or "." for p in allowed]) if allowed else e(t("dig.where.allowed")))
    if not found.get("checked"):
        return f'<p class="measure" id="dig-outside">{kit.prose(found.get("why") or "")}</p>'
    files = found.get("files") or []
    if not files:
        return f'<p class="measure" id="dig-outside">{markup("dig.outside.none", where=where, who=_who(seen))}</p>'
    count = len(files)
    items = "".join(f'<li><code>{e(f["path"])}</code> <span class="sub">'
                    f'{e(t(_HOW[f["how"]])) if f["how"] in _HOW else e(f["how"])}</span></li>' for f in files[:20])
    more = f'<li class="sub">{e(t("answer.round_more", n=count - 20))}</li>' if count > 20 else ""
    return (f'<div class="stack gap-2" id="dig-outside"><p class="measure">'
            f'<b>{markup("dig.outside.lead", who=_who(seen), n=count, where=where)}</b> {markup("dig.outside.text")}</p>'
            f'<ul class="dig-files">{items}{more}</ul></div>')


def panel(seen: dict[str, Any], link: Link) -> str:
    """The agent on its investigation's page: while it runs, what it is doing
    and Stop; once it ended, how, and what is left to clear up."""
    if seen["status"] == "running":
        stop = link("dig-stop")
        stopping = seen.get("stopping")
        button = (f'<form method="post" action="{e(stop)}" class="rowf"><button type="submit" class="btn line press"'
                  f'{" disabled" if stopping else ""}>{e(t("start.run.stop"))}</button>'
                  f'<span class="small sub">{e(t("dig.stop_ends", who=_who(seen)))}</span></form>' if stop else "")
        quiet = quiet_words(seen)
        now = _now(seen)
        ran = _ran(seen)
        poll = link("dig-state")
        rev = f'{seen.get("rounds")}:{seen.get("hunt_status")}'
        return (f'<section class="dig stack gap-3" id="dig" data-state="running" data-rev="{e(rev)}"'
                + (f' data-poll="{e(poll)}"' if poll else "") + f' aria-label="{e(t("dig.at_work"))}">'
                f'<div class="dig-now"><i class="beat" aria-hidden="true"></i><p><b id="dig-phase">{e(now)}</b></p></div>'
                f'<p class="small sub measure" id="dig-ran">{e(ran)}</p>'
                f'<div class="callout" id="dig-quiet"{"" if quiet else " hidden"}>{kit.icon("yellow")}'
                f'<p class="small" id="dig-quiet-t">{e(quiet)}</p></div>'
                f'{button}<p class="vh" role="status" id="dig-said">{e(now)}</p></section>')
    if seen["status"] == "done" and seen.get("verdict"):
        return (f'<section class="dig stack gap-2" id="dig" data-state="done"{_chime(dash.ANSWER)}>'
                f'<p class="small sub"><b>{e(i18n.said(seen["title"]))}</b> {kit.prose(i18n.said(seen["text"]))}</p>'
                f'{_spent(seen)}'
                f'{_refused(seen)}{_outside(seen)}</section>')
    parts = [f'<p class="measure"><b>{e(i18n.said(seen["title"]))}</b> {kit.prose(i18n.said(seen["text"]))}</p>',
             _spent(seen), _said(seen.get("said")), _refused(seen), _outside(seen), _left(seen, link),
             _close(seen, link)]
    # An agent that ended with no answer leaves its investigation open, for
    # the reader's next step, unless it broke.
    broke = seen["status"] in _BROKE
    return (f'<section class="dig stack gap-4" id="dig" data-state="{e(seen["status"])}"{_chime(dash.HUNTING, broke)}>'
            f'{"".join(parts)}</section>')


# How an agent's run ends in an error (`job`): not stopped by the reader.
_BROKE = ("failed", "interrupted")


def _chime(now: str, broke: bool = False) -> str:
    """What the page says when it answers an agent the reader watched end
    (`dash.chime`): the investigation's page is the agent's at work, and then
    its answer, or the investigation left open."""
    ended = dash.chime(dash.HUNTING, now, broke)
    return kit.chime(ended, dash.chime_said(ended, now))


def answer_parts(seen: dict[str, Any], link: Link) -> dict[str, Any]:
    """What the investigation's page adds for its agent: the panel, its
    styles, and while it runs the script that asks how far it is and the
    line that loads the page again where script is off."""
    going = seen["status"] == "running"
    # Once it ended with no answer, the investigation's own line ("each round
    # the agent records appears below") is no longer so: no agent works in it.
    lead = "" if going or seen.get("hunt_status") != "open" else e(t("dig.lead_ended"))
    return {"html": panel(seen, link), "css": CSS, "js": POLL_JS if going else (), "head": HEAD if going else "",
            "lead": lead}


def progress(seen: dict[str, Any] | None) -> str:
    """What a page of a run asks for while it runs: the phase, how long it
    has worked, the watchdog's sentence, and a mark that changes when the page
    has to be drawn anew."""
    seen = seen or {"status": "none"}
    now = _now(seen)
    going = seen.get("status") == "running"
    quiet = quiet_words(seen) if going else ""
    ran = _ran(seen) if going else ""
    rev = f'{seen.get("rounds")}:{seen.get("hunt_status")}'
    return (f'<div id="dig-now" data-state="{e(seen.get("status") or "none")}" data-rev="{e(rev)}" '
            f'data-said="{e(now)}" data-ran="{e(ran)}" data-quiet="{e(quiet)}" '
            f'data-stopping="{"1" if seen.get("stopping") else ""}"></div>')


# ---------------------------------------------------------------------------
# on the start page


def on_start(seen: dict[str, Any] | None, link: Link) -> str:
    """Which one is running, said on the start page: an agent the page
    started, with the way to its page. Nothing once it is no news."""
    if not seen or not seen.get("hunt"):
        return ""
    href = link("answer-of", n=seen["hunt"])
    go = f' <a class="lnk" href="{e(href)}">{e(t("start.again.how_far"))}</a>' if href else ""
    if seen["status"] == "running":
        doing = phase_words(seen.get("phase"))
        return (f'<div class="callout" id="dig-on"><p><b>{e(t("dig.on.lead"))}</b> '
                f'{e(doing)}.{go}</p></div>')
    if seen.get("can_close"):
        go = f' <a class="lnk" href="{e(href)}">{e(t("dig.on.left_link"))}</a>' if href else ""
        return (f'<div class="callout" id="dig-on">{kit.icon("yellow")}<p><b>{e(t("dig.on.ended"))}</b> '
                f'{e(i18n.said(seen["title"]))}{go}</p></div>')
    return ""
