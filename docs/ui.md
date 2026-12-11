# The page in the browser

[← back to the documentation index](README.md) · **English** · [Русский](ru/ui.md)

`echolot` says where a project stands in a terminal, to someone who reads
terminals. `echolot ui` says the same on a page: whether everything is ready,
a button that checks the app, and the reports and the agent's answers there
are, each opened as a page. In a project that has no config yet it sets one
up first, for how the app opens. From a report it can start your own Claude
Code on the checks you flag, and show its work as it goes.

```bash
echolot ui              # starts it and opens the browser
echolot ui --no-open    # prints the address and leaves the browser alone
echolot ui --port 8123  # on this port instead of a free one
```

It runs until Ctrl-C. Start it in the project's folder, the one `echolot.yml`
is in or will be in; `-c` names a config elsewhere.

The page is a face for a person over the same commands and files. It reads the
project anew every time it is opened, with one exception: what `echolot scan`
reads of the repository is kept between two pages while nothing it read has
changed (see [the start page](#the-start-page)). An agent's path stays the
command line.

## The start page

<p>
  <img alt="The start page after a check over the limit: the launch time and how far over the limit it is, Dig deeper, the figures, the checks by level, the checks flagged for the agent, the launches, and the median before and after." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ui-dash.png" width="880">
</p>

The start page is one screen that says where the project stands and what to
do next. Its head is a headline, a line under it and one button, the step
the page offers. Under the head stand the figures of the last report, and
under them the cards, in two columns: what the head is about on the left,
what stands beside it on the right. The card **Check**, with the number of
launches and **Check again**, stands under both once there is a report. The
cards are those the moment calls for, and no more; the rest of this section
says what each says.

| the project | headline, and the line under it | the button |
|---|---|---|
| has no config, an older one, or one that does not read | "Set the project up", "Upgrade echolot", "Bring echolot's files up to date", "Fix the config" | **Set it up**, or none where the step is a command |
| failed its last self-check | "This computer did not pass its self-check" | **Check computer** |
| has no phone in force | "A phone is needed", or "Pick a phone to record on" with several connected | **Check the app**, off |
| is ready | "Ready to check the app" · "5 launches to record", or "5 recordings to read" for a set copied in | **Check the app**, or **Read the recordings** |
| is being checked | "Recording the app" · "Launch 3 of 5"; "Checking the app" while no launch is under way | **Stop** |
| ended a check short | "The recording stopped short" · "At launch 3, after 2 launches recorded", or "The reading did not finish" | **Check again** |
| has a report within its limit, or no limit | "coldStart — 420 ms" · "84% of the limit"; with no limit, "coldStart — 423 ms" · "No time limit" | **Check again** |
| has a report over its limit | "coldStart — 710 ms" · "1.4 times as long as the limit"; after a check that got faster than the one before, where the comparison has the launches to be sure of it, also "29% faster than the report before" | **Dig deeper** |
| has an investigation open, from the page or a terminal, even over the check before it | "Looking for the cause" · "Round 2" | **Stop** while the page's agent works; **Open the investigation** for one opened from a terminal, whose own agent works in it, and the card's foot does not say it again; else **Dig deeper** |
| has the agent's answer | "The agent has an answer" · "After 3 rounds" | **Check again** |

The headline of a report is its scenario and the time the verdict judges,
the median of the launches, in the limit's unit as the limit was set:
seconds for a limit of 100 ms and more, to a tenth or to as many digits as
the limit has, whole milliseconds under that, so a time and its limit never
read as "620 ms" and "0.5 s". Where the time and its limit are both under a
second, both are whole milliseconds, "710 ms" and "500 ms". With no limit, a
time under a second is said in whole milliseconds, "423 ms", and from a
second in seconds to a tenth; the report's page says its launches and its
main thread in the same unit, and so does the start page's Launches card
and its Before and after card, both sides and the move. Any other time a
page says, in a sentence, a check's figure and bars or a Perfetto link, is
whole milliseconds under a second, "57 ms", and seconds from one, to the
hundredth at most, "1.01 s". Times said together, in one sentence or one
check's bars, share a unit and a precision: the fewest digits one of them
takes, "1.9 s against a limit of 0.5 s", one more where two different times
would read alike, and the thousandth only for two under 10 ms apart.
The figures
under it are that time with where it stands against the limit, the limit,
how many checks need attention and how many launches the report read; a
figure the report does not have is left out. Where the head says the
time and how it stands to the limit, within the limit as over it, the
figures leave the time to it and keep the rest. They are not said again in the
cards. While a check records, the figures give way to the card
**Launches**, which follows it launch by launch.

Over the limit, the left column is the **Checks** board and the right one
**For the agent**, the checks flagged to dig into, **Launches**, the
fastest, the median and the slowest launch with how the main thread spent the
window, and **Before and after** once there is a comparison. Within the limit
**For the agent** is not there and **Dig deeper** waits on the report page.
While an investigation is open the left column is its card, and beside the
agent's answer it is **Causes**. Beside an open investigation the card
**Launches** of the check before it is not there: the investigation says
what it found. A check that records has its card.

<p>
  <img alt="The same start page at a phone's width: one column, and the pages' icons in a bar at the bottom." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ui-dash-phone.png" width="300">
</p>

At a phone's width the page is one column: the head, the button across the
screen, the figures two by two, then the cards in the order they stand in
the columns, left before right. The icons that lead to the other pages are a
bar at the bottom.

**Readiness**, a card of three lines, **Computer**, **Phone** and **App**. A
line that passes is a tick beside its name; where all three pass, the card is
titled **All ready** and holds one line of ticks, or **The config is in the
way** where `echolot.yml` is there and does not load: the lines are read
without it, and no recording starts until it is fixed. Any other line opens as a
row above the ticks: its icon, its name and a few words under it, and
**More**, which unfolds the sentence that says what is in the way and what to
do; on a page that offers **Check computer**, the computer's **More** goes to
that card instead. Every red row has its few words, the computer's too under
the head that says its self-check did not pass: "Self-check did not pass":

| row | green | red | grey |
|---|---|---|---|
| Computer | the last self-check passed | the last self-check did not pass: press **Check computer**, or run `echolot doctor` | no self-check has run here yet |
| Phone | the one `collect` would record on, by its model | none, several, or one that has not allowed debugging, in the sentence `collect` stops with; for several, what works from the page instead of `collect`'s `--device` | |
| App | a recording will show it, and which build to measure | it has no `<profileable android:shell="true" />`, or only debuggable builds | the config names it and its code is not in this folder |

Red is something in the way, and the row is drawn red. Grey is something
echolot cannot tell from here; it stops nothing. **Refresh**, the round arrow
at the card's head, reads everything anew. While the phone's or the app's row is red, the
line beside **Check the app** points at that row instead of saying its
sentence again, and while the self-check card is on the page, at that card;
a press that reaches the server all the same is refused with the sentence
whole. A red app row, under a phone that is ready, heads the page with "The
app is not ready to measure", and the Check card's note before the first
check names the row's step ahead of the install: make the build profileable,
or build and install it again. The line beside the launches then says
nothing of why a press cannot run: the note above it has said it.

**Whether the app can be traced is the installed build's.** `collect`
records the build on the phone, so where the phone is connected and has the
app installed, the app's line reads that build's
merged manifest: profileable by the shell, or debuggable, is green, whatever
the source manifests say. A plugin may add the tag to the build type it makes
(the baseline-profile plugin's `benchmark…` ones do), and no source manifest
has it then. A build that is neither keeps the line red, and the line names
the build installed on the phone as what lacks the tag; where the module's
source manifest already has it, the line says so and asks only to build and
install again, since the build on the phone was made before the edit. The app
is the config's `project.package`, or, before **Set it up**, the package the
build script installs, so the line reads the same before setup and after it. The phone is asked in
one `adb shell` call: `pm path` names the base APK, and the phone's own
`unzip` hands over its `AndroidManifest.xml`, a few tens of KB; nothing is
pulled to disk or installed. With no phone, no build of the package on it, or
a manifest that does not read, the line reads the source manifests, as
`echolot scan` does.

The phone's row says the model of the device in force, or how many are
connected. **With several devices connected** the row lists them under it,
each by its model alone, and the list is the choice: each device is a button
with a radio's ring at its end, filled on the one in force. While none is,
the page's head asks to pick a phone to record on. The list is one stop of
Tab, which comes to the device in force, and the arrow keys move along it.
Each device is labelled by its model and serial for a screen reader and on
hover, and an emulator has an icon of its own, a phone on a screen. Pressing a
device writes that device as `runner.device` in
`local.yml`, the file beside `echolot.yml` that a serial belongs in, and
makes the file where there is none, before the first **Set it up** too:

```yaml
runner:
  device: EXAMPLE0001
```

The browser comes back to the start page and the row ends in a check, with
nothing to refresh. The page reads the same file `collect`
does, so the CLI records on that device from then on; `--device` and
`ANDROID_SERIAL` still win over it there. The device in force stands on
the selected surface with a ring, and another can be pressed later, whenever
more than one is attached. A device adb lists and cannot use (`unauthorized`,
`offline`) is off: it presses nothing and says why beside its serial. With
one device and nothing else attached, there is nothing to pick and no list.
Hovering an icon changes its border and colour; under
`prefers-reduced-motion: reduce` the change is not animated.

A pick writes one line and changes nothing else in the file: the line that
names the device has its value replaced; a `runner:` block without one gets
the line added; a file without that block gets it at its end. The pick is
held against the devices adb lists at the press, not against the page that
offered them, and nothing is written during a recording. A file one line
cannot change — `runner: {device: …}` written as a flow mapping, YAML that
does not load — is left as it is, and the page says which line to edit.

**An emulator** can be picked like a phone, and the line names it as one.
While it is the device, the line carries a warning: timings on an emulator do
not describe a phone, since the CPU, GPU and scheduler are the host's. Use it
to try echolot out, not to measure. In `gradle` mode the round passes the
`EMULATOR` suppress to the macrobenchmark, which refuses an emulator
otherwise, and the round's progress says it did. The report says the
recordings were made on an emulator, and `compare` refuses an emulator's
round against a phone's ([Comparing](compare.md#an-emulator-against-a-phone)).

**The repository is read once, not at every page.** What the page says of the
app, its builds and its benchmark comes from `echolot scan`, and on a
repository of a million lines `scan` takes seconds of CPU on an idle machine
and more than a minute on a busy one. So the server keeps what it read, with a
stamp of the files, and reads the repository again on the next page after:

- a build script, a `settings.gradle(.kts)`, a version catalog, a manifest or
  `.gitmodules` changed, came or went; a manifest is an `AndroidManifest.xml`,
  or the file a build script names with `manifest.srcFile`, whatever its name;
- a file of the build code changed (`buildSrc`, the builds the settings
  include, and a script the app's or a benchmark's script applies with
  `apply from:`);
- a source of a benchmark module changed;
- a source file came or went anywhere.

A source edited in any other module does not read it again: nothing `scan`
says follows from it. The stamp is one walk of the tree with a `stat` of the
files that count; a constant a benchmark names from another module's file is
not in it, and **Refresh** reads the repository anew as well. Under **All
settings** the page says when it was last read. The phone is asked at every
page, as before: it comes and goes without a file changing. For a
macrobenchmark's config it is also asked whether the app is installed, for the
line beside the button, unless something is running.

**What to do next** is there when the next step is neither the button's nor
[a setup the page does itself](#setting-a-project-up): `echolot init` where
it brings an older install up to date, and the agent's command where the step
is an agent's (writing an `echolot.yml` the page cannot draft, resuming an
investigation). It is the step `echolot` names, said in a plain sentence, with
the command to copy. Where `echolot.yml` does not load, the sentence says to
fix it, and what echolot says is wrong with the file is quoted under it, as
the terminal prints it.

**Self-check** stands in its place after a self-check that did not pass. It
names the checks that failed, as the run log keeps them, and **Check computer**
runs `doctor`'s checks from the page: the same checks over the same
trace_processor as `echolot doctor -q` run here, with the same line in the run
log. The rows are drawn again with the checks that failed this time, each
with what it found under **More**; where all passed, the whole page is read
anew, as **Refresh** reads it, so the head and **Readiness** follow at once.
With script switched off the press comes back to the start
page, which reads the new verdict. The checks take about a minute, and the
server draws no other page meanwhile.

**Reports** lists the last report of each scenario, with its level, its first
line, when it was made and from how many launches, and how many checks found
something. Then every investigation but the one the Investigation card
shows: what was asked, how many times the app
was recorded, how long it has been open or when it ended, what it came to,
and the reports it filed. A report opens as [the report page](analysing.md#the-report-as-a-page),
drawn from its `report.json` at that moment; a file that does not read is
said, not linked.

Where the config names several scenarios, the card **Scenarios** takes the
place of their reports in that list: a row for the last report of each. A row
has the scenario's name, its id in mono, the report's level as a pill, a bar
from zero to the time limit with the time in the head's units, how long ago
it was recorded, and **Report ›**, which opens it. Over the limit the bar is
full, and beside the time stands how many times the limit it takes, as the
verdict says it, in red as the bar is: "1.9 s · 3.8×". With no limit the
cell is a dash: a time with no limit to go to is no distance to one, and of a
`window: whole` scenario it is only the recording's length. At a phone's
width, where no column head stands over it, the row leaves the dash out:
the pill already says there is no limit. On a wide screen the
bar is at most 200 px. A scenario with no report
yet, or with a file that does not read, says so in its pill and has no link.
A scenario whose report is still the one from before the config named several
scenarios has a line right under its row that says so in a sentence of its
own, *coldStart's report is still at `.echolot/out/report.json`*, and where
its next report goes.
**Other scenario ›** beside the card's title opens a panel that says where a
scenario is written, under `scenarios:` in `echolot.yml`, and that the agent
gives a journey no scenario measures a scenario of its own.
On a phone's width each row takes three lines. The rows' links are one Tab
stop, moved with the arrow keys.

Once there is a report, the card **Checks** lays the report's checks out by
level. **Needs attention** and **Worth a look** are open
lanes side by side, each with its first three checks and the rest behind
"N more", which opens in place; alone, a lane shows four across the card.
**Fine** and **Not checked** are a folded row each that names its checks and
opens in place too. A check's title opens what it found in a drawer, with why
it matters and the way to it on the report. **What the colours mean ›** in the card's head
says how a level is chosen. Over the limit, a check that found something has
a flag beside its title, and the ones the report suggests starting from are
flagged already: the card **For the agent** lists what is flagged, and the
head's **Dig deeper** hands those checks to
[the screen before an agent starts](#dig-deeper-from-the-page). With nothing
flagged, the card says so and **Dig deeper** waits. The board stands in
place of the report's own card in **Reports**: what the report says of its
window, such as an anchor that missed, and a `hunt.json` that does not load
stand in a row above the lanes; **See the report** stands at its foot. The
page says the notes on what was measured in its own words and language, as
the report page does: recordings that gave nothing to measure, repeats far
apart, a start or end mark that matched late, missed, never ended or ended
on a screen that handed over, a scenario with no marks, a main thread
already blocked when the measurement began, ends the recording lost, boot
receivers, repeats that ended two ways or started from another state,
launches that ended elsewhere or had not ended, first launches since an
install; `report.md` keeps its own. The
foot does not say again what the head and its figures say: how long it took
against the limit, and from how many launches. Only where the head shows no
time, as in a report that does not say how long it took, does the foot say the
verdict's sentence. A report
from before the config named several scenarios says there where it is, unless
the card **Scenarios** says it under its row, and
every link to it opens it, its comparison too: until the scenario has a
report of its own, the report page reads the one shown here. How
many checks found something is the lanes' to say. A report with no checks to
lay out keeps its card.

Once a check has been compared with the one before it, the card **Before and
after** sets the two side by side: each one's median as a bar, on one axis
that ends at the limit, or past it with the limit's line across both bars
where a time is over it, and the median at the end of each row. Under the
bars, in words, stand the move and how sure the comparison is of it
("+0.70 s (+49%) · 95% sure", or why it cannot be: too few launches; where
the launches scatter too much to hold a move past a fifth and more of them
would settle it, how many a side would ("16 launches a side to be sure",
and, where the Check card's field of launches is under that number and can
be set to it, ": set 16 in Launches"); no
clear change, where they would not or no such move was there; "The same
recordings on both sides: nothing to compare" where
both sides read one set of recordings) and, where the two were not recorded alike, what differed
("The phone ran hot in one recording"). The line under its title counts the
launches of each side, and names the investigation's round where that is
"Before", the one the answer's **Check again** compared with. **More ›**
says how a move is called and opens the comparison's page. Where this card
stands, the Check card does not say the comparison again. The move is in the
unit and to the digits of the head's time, and in whole milliseconds where
those digits would say it only as under their least step: "−20 ms (−3%)",
not "−under 0.1 s".

A comparison that holds a change for the worse is the page's news whether or
not the report crossed a limit, and with no limit set, as every project starts
after **Set it up**, it decides the page: the head says the change as the
comparison's page heads ("Slower by 289 ms"), the line under it the two times
and how sure the comparison is of the move ("It went from 423 ms to 712 ms,
68% more · too few launches to be sure"), **Dig deeper** is the head's press,
and the Before and after card stands beside the board with no line of the
move under its bars: the head's line has said the move and how sure. A report
over
its limit keeps its time in the head. A move short of a change, or one for
the better, leaves the page on the report.

While an investigation is open, and beside the agent's answer, the card
**Investigation** shows it. Under its title it says how long the
investigation has gone on, "Open for 27 days", or how long it ran once
closed, "Closed after 2 hours", in the words the list of investigations
uses. It gives the question in quotes and three
figures: the rounds it filed, the launches they recorded, and the causes of
its answer, or a dash while it has none. Under them come the last four
rounds as steps. Each step's round opens its report and says what changed
against the round before: the time it took and its move since then, "1.8 s,
−0.1 s since round 3", so the steps read as the investigation went. The
first round, or one after a round with no time, says what it measured. A
report that does not read is said, not linked. The steps are one Tab stop,
moved with the arrow keys. While an agent the page started works in it, a
blue **agent at work** pill stands in the card's head. The round it is in,
the last one the head counts, is one step that says what the agent does at
the moment, with a pulse in place of the tick; before its first round that
step is **Now**. **Open the investigation ›** at the card's foot
opens [its page](#the-other-pages), with every round. The **Reports** list does
not show this investigation again.

Beside the agent's answer, the card **Causes** gives each cause the answer
names a row, in the agent's order. On a row's first line stand its title,
which opens that cause on the answer's page, and its figures: what it costs
as measured, "223 ms", and what its fix should win back, "est. 120–160 ms
back", the agent's estimate. Under it stand what to do, the first line of
the fix, cut where the row ends, and how sure the agent is: "confident",
"likely" or "a guess", the words the answer's page says it in under a
cause's Details. Then the places in the code, in mono,
by file and line, with how many more the cause names past two. The figures
are as exact as the answer's page gives them, in one unit for the card:
milliseconds, or seconds once one of them is a second or more. The rows are
one Tab stop. The card lists the first five causes and counts the rest,
which are on the answer's page.

## Setting a project up

On a project with no `echolot.yml` the start page asks **What do you want to
check?** and answers it with **How the app opens**, from the tap on its icon
until the first screen is there; a macrobenchmark of the launch gives two ways
to it, below. It is the one scenario nobody has to
describe: its window is the launch as the phone records it
([`scenario.window: launch`](analysing.md#a-window-that-is-the-launch)), and
`echolot scan` drafts the whole config for it from the build files. An app
that opens on a splash screen and then goes on to its main screen by itself
is measured up to the main screen's first frame, and the report's first line
says where the splash's frame was: "The launch takes 0.7 s. It runs past
SplashActivity's first frame at 0.2 s: the app went on to MainActivity by
itself, and the start was not over."

**Set it up** writes that draft as `echolot.yml`: the text `echolot scan`
prints under "A config to start from", with two lines of comment above it.
Where echolot was never set up in the project it also runs `echolot init`:
the files for an agent, the lines in `.gitignore`, and the self-check of this
computer, which takes about a minute. That part runs as a process beside the
server, so the page shows it under way and moves on to the button by itself.

Before the press the page says two things.

**Whose app it is**: the name the app installs under and the build that will
be measured, as `scan` read them. The app is a module that applies
`com.android.application`: where its launcher Activity is declared by a
library it depends on, as in a repository of several apps that share one,
the application is the app and the library is not. Where several
applications have a launcher, the page names the one taken, why, and the
packages each of them installs as. Where the draft's
`instrumentation.allowed` leaves modules out, another app, a JVM program, a
test module or one the app does not depend on, `scan`'s note that names
them stands there too
([how the list is drafted](mark.md#what-comes-next-the-build)). This is what the page asks you to confirm,
because it is what you can recognise, and the press is the answer. Nothing in
the file is marked as confirmed by a person (`_source: confirmed_by_user`):
every value keeps `scan`'s own mark and its evidence. You looked at two names,
not at the process pattern or the runner's numbers, and an agent that later
finds one of those wrong can still put it right.

**What it writes**, under a fold: every file, by what it is for, and the text
of the config. Every file is new, except a `.gitignore` or a
`.claude/settings.json` of your own, which get lines added. `echolot.yml` is
created or nothing is: one that exists, or that appears between the page and
the press, stops the press, and the page says that nothing was written.

**The time limit** is a sentence with a field in it, "It should take no
longer than … seconds", from 0.1 to 60. It is optional, and it is written as
`scenario.budget_ms`, in milliseconds. With a limit the report's first line
says whether the app opens fast enough. Without one it says how long the
launch takes and holds that against nothing: its level is "no time limit".
A report whose window is not the scenario's, because an anchor matched
nothing, is "not checked" with a limit too, and its card on the start page
says what was not found.

The limit is one line of the file, under the scenario's window, with a
comment of the page's own; with no limit the same line is there commented
out. Most people know the number only once the first report says "No time
limit is set", so the page can set or change it later, in that line or in
the limit's line of any `echolot.yml`: see
[The time limit, later](#the-time-limit-later).

**Something else**, one screen or one action, stays an agent's setup: it has
to learn from the code how to get there and where the wait begins and ends.
The page says so in one line under the button, with the command to copy.

**Where the page cannot set a project up** it says why in a sentence of its
own, with `echolot scan`'s words under it, and the step stays the one under
**What to do next**:

| what `scan` found | the page says |
|---|---|
| no module and no manifest at all | that no Android app is in this folder |
| modules, and no manifest of theirs declares a launcher Activity | which module folders it read, and how it reads a manifest: a module's `src/main/AndroidManifest.xml`, or the file its build script names with `manifest.srcFile`; the step stays, and an agent can set the project up |
| a launcher Activity only in a library that no application module here depends on | that it could not read the app's name from the build files: a library is never installed, and its namespace is no package |
| an `applicationId`, or a suffix of the build to measure, set in a way `scan` does not read (a constant or an enum entry of `buildSrc` or `build-logic`, or a string in the root build script's `ext`, it does read; an app that sets none installs as its namespace, which `scan` takes) | that it could not read the app's name from the build files |

A macrobenchmark that measures the launch (`StartupTimingMetric`) gives the
question two answers, each with what it needs. **How the app opens, by the
project's macrobenchmark**: the same window, run by the benchmark, which
builds the app, signs it and installs it on the phone before it measures, so
its build has to work on this computer, and a check takes minutes. **How the
app opens, on the build on your phone**: echolot opens the app as it is
installed (`runner.mode: launch`) and builds nothing; you install the build
you want measured. The benchmark's answer is chosen when the page opens,
unless `scan` reads the build the benchmark measures as unsigned
(`signingConfig = null`, one set only inside an `if`, or none that anything gives it): a phone installs no APK that is not signed, so the page chooses the
build on the phone, and the benchmark's card says why in `scan`'s words. Each
answer writes its own text, and the fold shows the one chosen. The runner of
the build on the phone says in its evidence which benchmark it stands in for.
Where `scan` drafts several scenarios for the benchmark, one for each test of
a class that starts or compiles the app in different ways or one for each
class, the file holds them all and the time limit goes under the first, the
one a check takes. A class's tests go in the order of how close each comes to
what users run: a cold start before a warm and a hot one, and of those, the
test that compiles the app with its baseline profile, as an install from the
Play Store has it, before one that leaves the profile out, one that compiles
all of the app, and one that compiles none of it. A macrobenchmark that
measures a section of its own, or names no metric `scan` reads, needs where
its window begins and ends picked from a trial recording, so the page offers
how the app opens on the build on your phone alone, as for an app with no
benchmark. A line beside the app's name names the benchmark and says an agent
can set it up afterwards.

Some steps come first, as before: files written by a newer echolot, a
self-check that did not pass, and `echolot init` in a project that has an
older echolot's files or has already chosen its agents. There `init` brings
files up to date and says itself which, so it stays a command to copy; once
it ran, the page offers the config. A server started with `-c` naming another
file sets nothing up: the page creates `echolot.yml` and no file under a name
somebody typed.

**A config with no scenario** measures everything a recording holds. The page
shows the lines that make the launch its scenario, to copy and add by hand.
It writes into no file that is yours.

**After setup** the page is the button's. Until the scenario has been
recorded once it also says what stands between the two. In `launch` mode
echolot opens what is installed on the phone and installs nothing, so the
page asks the phone whether the app is there (`pm path`, a read): where it
is, the note says a check measures that build as it is, and that a change to
the code reaches a check once the new build is installed; where it is not,
that the build has to be put there first. It names the gradle task that
installs the build the config measures, where the build files say one: the
task `mark --apply` names first, [by the same
rule](mark.md#what-comes-next-the-build), and where that build is a guess of
more builds than anyone picks from, it says so in the same words. Here the
page can know more than `mark --apply`, which has no phone: where the phone
has the app and its APK is, byte for byte, one this computer built of one of
those builds (AGP names the variant in the `output-metadata.json` beside each
APK under the app module's `build/outputs/apk` and `build/intermediates/apk`),
the page names that build's task and says no guess. The phone is asked for
the base APK's size and SHA-256 (`stat`, `sha256sum`) in one `adb shell`
call, and only where such an APK is built here to hold it to. An APK built
elsewhere, or two builds here alike, leave the guess. Where
`scan` reads that build as unsigned, that task alone, with the four arguments
that sign it with this computer's debug key, since Android Studio runs no
build that is not signed. The command is the one `mark --apply`, `collect`
and the report give first, word for word, and so are the words around it:
that the debug key takes the place of any key the build script signs with,
so a phone that has the app signed with another key refuses the build until
the app is uninstalled, its data with it, and, where the debug key is not on
this computer yet, before the command, to build any debug variant once
first, which makes it. Where the build the config
measures is not one to install, a debuggable one for instance, the page
names the first build `mark --apply` names, signed the same way where `scan`
reads it as unsigned. A recording that ended with none made leaves the
note where it was. And the phone has to be connected, which its line under
**Ready** says. A macrobenchmark builds and installs the
app itself; where `scan` reads the build it installs as unsigned
(`signingConfig = null`, one set only inside an `if`, or none that anything gives it) and `runner.gradle_args` names no key to sign with, the page says that the
build is, or may be, unsigned and would not install, and gives the four
arguments that [sign it with this computer's debug
key](collecting.md#gradle--the-macrobenchmark-writes-its-own).

**When setup does not finish**, `echolot.yml` is written already. If `echolot
init` failed, the page shows the last lines it printed and the file with all
of them; if it was cut short (`echolot ui` stopped, the terminal closed), the
page says so. Either way the step under **What to do next** takes it from
there.

### The time limit, later

The same sentence with its field, "It should take no longer than … seconds",
stands in the time limit's tile beside the verdict of the report the page
shows, folded under **Change the limit** (**Set a limit** where none is set,
open where the report was made with another limit), and under **All
settings › Time limit**, with the limit in force in it and the line of
`echolot.yml` a press changes. **Set the limit** writes the number; an empty
field takes the limit off.

Which file the page may change is a matter of what it holds, not of who wrote
it: a config written by hand, by `echolot scan` or by an agent gets the field
as the page's own does, and so does each scenario of a config that names
several (the report of a scenario sets that scenario's limit). A press
changes exactly one line of `echolot.yml`, or adds one:

- a `budget_ms` line under the scenario gets the new number, and keeps
  everything else on it, your comment and your spacing included. An empty
  field turns it into a comment, `# budget_ms: 500`, which the next press with
  a number turns back. The line the page wrote itself is written as the page
  writes it, its seconds brought up to date;
- `budget_ms` commented out under the scenario is that line: a press takes
  the `#` off;
- a scenario with no `budget_ms` at all gets the page's own line, as the
  first of its keys and at their indentation;
- a scenario written on one line, `{name: coldStart, budget_ms: 500}`, gets
  the new number; the page cannot take that limit off, and says so.

Every other byte of the file stays as it is, your comments, blank lines and
the order of the keys included. The file is written beside the old one, read
back first (it has to say what it said before with that one limit changed,
for every scenario), loaded the way every command loads it, and only then put
in its place, so nothing ever reads half of it.

The page changes nothing, says why in a sentence, and names the line to edit
where:

- the scenario is written on one line with no limit in it, or its limit is
  not a number on its own line: on the line below the key, or taken from an
  anchor elsewhere;
- `local.yml` beside it sets the limit, which wins over `echolot.yml`;
- `echolot.yml` is a link to another file or has a second name, does not
  load, or `echolot ui` was started with `-c` and reads another file;
- the file changed between the page and the press. The page knows which file
  it showed you, and a press that finds another one writes nothing. The same
  press sent twice is one press.

`analyze` reads the limit when it reads the recordings, so after a change the
report is still the one made with the old limit. The page says so and offers
**Read the recordings again**: the button's own reading of the recordings
that are here, without the phone, and with no comparison after it, since the
recordings are the same. The verdict changes when that report is written;
the page works none out by itself. Until then the report's **Time limit**
card names the limit now set, with nothing drawn against it.

A report written to disk by `analyze --html` has no field: a file cannot
change a config.

## Check the app

One button records the app, reads the recordings and shows the report. It runs
what you would run by hand, as the commands they are, so the report is the one
the terminal gives:

```bash
echolot collect -c echolot.yml -n 3
echolot analyze .echolot/traces/coldStart_iter*.perfetto-trace -c echolot.yml --html
```

The line beside the button says what a press does before you press it: how
many launches, about how long, and that nothing in your code changes. The
length comes from the config: the launches times `runner.duration_ms`, a few
seconds around each launch, and the reading. The reading is what one
recording took to read on this computer: the median, recording by recording,
of the last five `analyze`s of the scenario in the run log, 2.5 s before the
project has read any. Not the last `analyze` alone: one that read a new build's
R8 mapping for the first time took 29 s for its one recording, where the reads
after it took 1–2 s each from the cache, and the line said "about 4 minutes"
for a check that took a minute and a half. With a macrobenchmark
(`runner.mode: gradle`) the benchmark decides how many launches it takes, and
the line says so. Once a round of it has been recorded, the line also says how
many recordings that round left and about how long a press takes: the last
round's time from the run log, and the reading after it, "20 the last time,
about 9 minutes". It also says what the round does to the app on the phone:
the benchmark's task takes the app off it, the app's data with it, to install
its own build, and removes that build when it ends unless `runner.gradle_args`
keep it, as `scan`'s draft does
([`gradle` mode](collecting.md#gradle--the-macrobenchmark-writes-its-own)).
Where the phone has the app now, the line names it: "It takes
`com.example.app` off this phone, and the app's data with it, to put its own
build there, which stays installed after it." For that line the page asks the
phone whether the app is there (`pm path`), and only while nothing runs.

With `runner.cooldown`, the phone may wait to cool down before each launch, up
to `timeout_s` (3 minutes) each, and less once the reading stops falling.
Where the scenario's last sets waited, the line counts what a launch most
often waited then (the median of their kept launches, from the run log's
`cooled_s`, which a set that ended well and one that was stopped both note)
and says so: "That counts the phone cooling down before each launch: about 40
seconds each the last times, and a wait can take up to 3 minutes." Before any
set waited, it says the most the waits can add, as the bound it is: "at most
3 minutes each, or less once it stops cooling, so at most 15 minutes more". A
macrobenchmark's round waits once, before its task, where `max_c` is set.

**When it cannot run** the button is disabled and the line says why:

| what is in the way | the line says |
|---|---|
| no phone, several, or one that has not allowed debugging | the phone's line under **Ready** as it is: the sentence `collect` stops with, and what to do |
| an app a recording would not show, or one with debuggable builds only | the same, from the app's line |
| the project is not set up, the config does not load, or there is no `echolot.yml` and the page cannot [set one up](#setting-a-project-up) | that the step under **What to do next** comes first |
| a setup is still under way | that echolot is checking this computer, and the button comes once it is done |
| the last self-check did not pass | that no report made here could be trusted |
| an investigation is open | that an agent works with the recordings, and its answer comes first |
| a recording runs already, started from a terminal or by an agent | what it is and how far, and to wait for it |

A press that reaches the server all the same is held against the project as
it stands at that moment, and refused with the same sentence.

<p>
  <img alt="A check under way: launch 3 of 5 is opening the app, two launches are recorded, and the stages of the launch with what each took." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ui-dash-check.png" width="880">
</p>

**A run in progress** changes the head: which launch it is ("Launch 2 of 5")
under its headline, and **Stop** for its button. The card **Launches** under
it has a cell for each launch, the stages of the launch under way, each with
how long it has been in it, and a list with a row for reading the recordings
and, when a comparison follows, one for that. It has no button of its own,
and does not count the launch again. The cell under way fills; the ones to
come are outlined and empty, and the one under way says, when its recording
runs, how much of the trace is left ("7 s left of 12 s"). The card **Check**
is not on the page while it runs: nothing in it could be pressed then.
A launch goes through its stages in order: closing the app, cooling down
(with `runner.cooldown`), starting the trace, opening the app (or running the
scenario), recording, and saving the trace. Each says what it took, and the
one under way breathes; on a phone the page shows that one and the next. A
cell fills as its launch goes on and never further than the run is: a stage
weighs what it took in the launches before; the recording moves by the
trace's own clock, the window perfetto ends it at (`runner.duration_ms`);
any other stage moves
towards most of its share and stops short of its end until it ends, so a
stage that hangs holds the cell still while its time goes on, and one that
took more than twice as long as before says so. A recorded launch gets its
tick and rings once. A row that stands for a whole step, as reading the
recordings does, says how long that step has run, to the second. While it
runs, the mark in the top bar pings slowly. You can watch the phone meanwhile:
the app opens and closes by itself.

**A wait for the phone to cool** (`runner.cooldown`) is said in a row of its
own under the stages, in numbers: the reading and the target; how long it has
waited, and that it waits at most `timeout_s` (3 min), or less once the
reading stops falling, and then records the launch as the phone is. Its fold
**Details** holds the readings so far on a chart as wide as the wait's limit,
the sensor, the reading before the set the target comes from, and why it
waits. A launch recorded warmer than its target keeps an amber dot
on its cell.

A macrobenchmark's round is one block: its name with the time since the press,
a cell for each launch it is expected to make, and a line of four stages,
**Building the app**, **Getting the app ready on the phone** (the task installs
its builds and the benchmark prepares the app), **Launching** (with "7 of 20
written on the phone" under it as the benchmark writes a trace for each launch)
and **Collecting the traces**. The line of stages is the one place that says
where the round is, and the stage under way shows how long it has been in it.
Each stage stands in a column as wide as the others, its name centred under
its mark, every name starting on one line and the stage's time on a line of
its own under its name; the stage under way is marked by colour and weight and
is no taller than when it waits. On a phone the stages are a list, the one
under way and the next. The count is of the launches recorded so far, against
the recordings the round before left. A round that hangs in its build stops
there while its time goes on, and one that runs well moves on a launch at a
time ([how `collect` knows](collecting.md#while-it-runs-and-when-it-fails)).

The block moves with the rest of the page. After the press the part of the
page that checks the app grows to hold it, its pieces come in one after
another and its stages draw: the line to a stage grows, then its mark lands.
A stage that ends gets its tick, the line grows to the next one and that one's
mark lands at its end; the cells fill on the same curve. When the round's
recordings are gathered its stages and cells fade where they stand and the
rest glides up, and when the run ends Stop goes the same way and the page
carries on with how it ended. Where the system asks for less motion, all of
it simply changes.

The page learns how far a run is from two files: the run's own
(`.echolot/log/check.json`) and the one `collect` writes as each stage of a
launch begins, and as a macrobenchmark's round goes
(`.echolot/log/collect.json`, the file `echolot` reads its `collect` line
from). A page loaded again, a second tab and an `echolot ui`
started again all show the same run. The one thing the server keeps is the
readings of a wait for the phone, for its chart: the file holds the last one,
so a server started during a wait draws its line from then on.

**Stop** ends the recording, keeps the recordings already finished and
analyses nothing. The command in progress is asked to end the way Ctrl-C asks,
so a recording puts back what it changed on the phone. The page then says
what was kept: "Stopped. 2 recordings are kept, and nothing was analysed."
Those recordings are there to be read, and the list of what is of no further
use, below, does not offer them. The sentence counts what is still on disk:
a recording deleted since, by `echolot clean --all` or **Delete**, is no
longer said to be kept.

**One check runs at a time.** A second press, from another tab too, starts
nothing and is told what is running.

**How a run ends**, each said in a sentence of the page's own:

| it | the page shows |
|---|---|
| finished | the report it wrote: the Checks board says how many checks stand at each level, with **See the report** at its foot, and the Check card has **Check again**. The run has no card of its own then; where its report is not the one the board shows (recordings from elsewhere, another scenario's), its card says "Done. The short version:" and the counts, with **See the report** beside **Check again** |
| was stopped | what was kept |
| failed | which step did not finish and what was kept; then a red row with the last line the command printed and the command as you would type it, and its fold **Output** with the last lines as it printed them and the file with all of them; for a macrobenchmark, also `.echolot/log/gradle.log`, everything its task printed. A command that printed nothing says so first, with the command on a line under it and nothing to unfold; for a macrobenchmark, the file with everything gradle printed is under it |
| was cut short from outside (`echolot ui` stopped, the terminal closed, the computer asleep) | that it was cut short, and what was kept. A run whose process is gone is never shown as still running |

Above that sentence the run stays drawn the way it was while it went: a cell
for each launch, and for a launch that did not finish, its stages as they
stood when it ended, what each took and the one it ended in marked, and
its cell marked "!". Where a launch failed, the head says where the recording
stopped short ("At launch 3, after 2 launches recorded") and the card says no
sentence of the end under it. A macrobenchmark's round says the same of
itself. Where every launch was recorded and the reading of them did not
finish, the head says that ("The reading did not finish"), not that the
recording stopped short, and the card says only what was kept.

Ctrl-C in the terminal of `echolot ui` ends a check that is running, the way
**Stop** does, and the page of the next start says that it was cut short.

**What a stopped or failed recording left** that is of no further use is
said in a row of the run's card, **Delete** at its end, that counts the entries of its list
(of the Check card, after a run that wrote the report on show, as is what a comparison found):
"This attempt left 3 items (12 MB) that won't help later." A fold under it
lists each entry, where it is, its size and what it is: part of a set that never got all its repeats, the
macrobenchmark's copy of a recording echolot kept, a recording left on the
phone. **Delete** removes exactly that list and nothing else, and nothing
is deleted without the press: a list that changed since the page was drawn,
or a recording that runs, deletes nothing and says why. The recordings a
failed round kept to explain its failure, and the ones a stopped round
recorded, which the page offers to read, are not in the list until a later
round of the scenario passes; after a run that ended well, the line names
them as earlier attempts'. What is listed, and what never is, is the same
as `echolot clean`'s: [What a failed or stopped round
leaves](collecting.md#what-a-failed-or-stopped-round-leaves).

A run's last word stays on the start page while it is the latest thing that
happened, for a day at most. Once a recording is made or a report written
some other way, or the day is over, the page shows the project as it stands.
So it does once the config no longer measures the run's scenario the way the
run did: the scenario is gone from it, or is recorded another way, as after
[the switch to the build on the phone](#measure-the-build-on-the-phone-instead).

**Check again** is the button once a report exists. It does the same and then
compares the new report with the one before it:

```bash
echolot compare .echolot/out/before.json -c echolot.yml --html
```

`analyze` writes the new report over the last one, so the last one is copied
to `before.json` beside it first. What `compare` writes stays where it writes
it, `comparison.md`, `comparison.json` and `comparison.html` beside the report.
The start page says what came of it in the words of the comparison's
[plain reading](compare.md#a-plain-reading), "Faster by 0.7 s. The launch went
from 2.12 s to 1.42 s, 33% less. Measured on 3 launches before and 3 after.",
and **See what changed** leads to the page of the comparison, **After the
fix**.

**Recordings that are already there** are read without the phone: when a
scenario has recordings newer than its report, or recordings and no report,
the button is **Read the recordings**, and it runs `analyze` alone. **Record
again** beside it leaves them and records anew, and the line under it says what
that takes: the launches, about how long, and that the phone is needed. Recordings in a folder
elsewhere are read from the page too: see [below](#recordings-made-elsewhere).

### Measure the build on the phone instead

A macrobenchmark's check that ends before its round wrote a single trace
stopped at what the benchmark does on this computer before it measures
anything: its build, the JDK the build wants, the key that signs it, the
phone's taking of the APK. Under what the command said, the page offers the
way that needs none of that, **Measure the build on the phone instead**:
echolot opens the app as it is installed on the phone, the way it does in a
project with no macrobenchmark, and builds nothing. A round that wrote traces
before it failed, which are kept beside the set, gets no such offer: the
benchmark runs here.

The link leads to a screen, and the screen changes nothing. It shows what a
press takes out of `echolot.yml`, the scenario or the scenarios and the
runner, line for line as they are in the file, and what it puts in their
place: the scenario and the runner **Set it up** writes for the build on the
phone, one scenario, the launch, as `echolot scan` drafts it. Every other
section stays to the byte, comments included, and the screen names them. The
time limit of the scenario the check was about comes along, in the line the
page changes it in.

A press keeps the file as it was first, as
`.echolot/echolot.macrobenchmark.yml`, where git does not see it: to measure
with the macrobenchmark again once its build can be made here, copy it back
over `echolot.yml`. The new file is read back before it takes the old one's
place: it has to say what the old one did with those sections in place of the
old ones, and load as a config of echolot's own launches. The start page then
has **Check the app** for the build on the phone, and the note before the
first check says how that build gets there.

The page leaves the file alone, and says why, where `echolot.yml` is a link,
does not load, already has echolot open the app itself, or is not written as
sections that each start a line; where `local.yml` beside it says what to
measure or how, which would win over the new lines; and where the config
measures a package that none of the app's builds installs as. The press
carries the fingerprint of the file as the screen showed it: a file changed
since is left as it is, and the same press sent twice is answered as the
first was. While a check or a recording runs, or an investigation is open,
the press waits.

### Recordings made elsewhere

A CI artefact someone downloaded, a macrobenchmark's output folder, a
recording a colleague sent: **Trace files from elsewhere**, a fold under the button,
reads them without the phone. Type the folder they are in, as a path on this
computer (`~/Downloads/benchmark-results`, a path from the project's folder,
or a whole one), and press **Look in this folder**. A browser cannot hand a
path to a local server through a file field, only the bytes, so the field is
text. While a check runs, the fold is not on the start page, with the rest
of the card **Check**: it waits for the check to finish.

Looking analyses nothing. The next screen says what the folder holds, by
the names of its files:

| what is there | the screen says |
|---|---|
| recordings `collect` named, `coldStart_iter002.perfetto-trace` | how many of the scenario `coldStart`, how large, when the newest was made, and whether your config names that scenario |
| a macrobenchmark's, `StartupBenchmark_startup_iter002_2026-11-20-14-02-12.perfetto-trace` (or `.trace`) | the same, of the test `StartupBenchmark_startup`; a folder of several sittings is said, and how many recordings the latest holds: that one is read, as [`analyze` reads such a folder](analysing.md#a-sets-directory) |
| names that say no scenario | how many, under **Names that say no scenario** |
| several of these | a card each, to choose one: a report is of one scenario |
| none in the folder, some in folders inside it | a button for each such folder, which looks in it |
| no such folder, a file that is no recording, a folder that cannot be opened | that, and the field again |

A recording is a file whose name ends in `.perfetto-trace`, `.pftrace` or
`.trace`, in the folder itself; a single recording can be named by itself.

When a recording was made is by its own clock, not by when the file came to
this computer: the date a macrobenchmark writes into its names, read as this
computer's local time, else the wall clock the phone's tracing service
writes at the head of every trace. A set copied or downloaded this morning
gives the day it was recorded. Only where none of a group's recordings
carries either is it dated by the files' time, and the screen says so: *the
newest made 27 minutes ago by the files' time*.
After a macrobenchmark round that failed, the start page says where the
recordings it made are kept, and the fold opens with that folder filled in.
Beside them it says what `collect` found in the recordings of the test that
failed: that the app reached the scenario's end and the test failed after
it, or that the app did not get there
([how it is read](collecting.md#while-it-runs-and-when-it-fails)).

**Read them** runs `analyze` over the recordings chosen, as the button does,
so the report is the one the terminal gives:

```bash
echolot analyze ~/Downloads/ci/coldStart_iter*.perfetto-trace -c echolot.yml --html -o .echolot/out/elsewhere
```

A macrobenchmark's test is read from its folder, `analyze ~/Downloads/ci
--test StartupBenchmark_startup …`, so that `analyze` takes its latest
sitting and says what it left out. Its files named one by one were every
sitting in one median (#1090).

They become **a report of their own**, in `.echolot/out/elsewhere`, never
the report of a scenario. Someone else's recordings read as your scenario's
report would stand beside this phone's runs in the next comparison: the
scenarios' reports, and what **Check again** compares with, stay as they
were. The next folder read takes its place. The config's scenario gives the
window they are read with, chosen on the screen where the config names
several (the one the names say, where they say one), and `--scenario` names
it.

The read is a run like the button's: one at a time, **Stop** stops it, the
start page shows its row and how it ended, "Done. The short version: 4
recordings from `~/Downloads/ci`, read as a report of their own", and **See
the report** opens it. **Reports** lists it after the scenarios' reports,
under its own name, with its time, when it was made and where its recordings
came from, and **See the folder's report**. Where the board is the
scenario's report, the list names that one first, with its time and when it
was made, and **See the report** opens it as the board's foot does; neither
entry says the verdict's sentence again. It is refused for the reasons the
button is (an investigation open, a recording running, the setup not done)
and when the recordings it was to read are no longer in the folder.

**Several scenarios** in the config are cards to choose from, each with what it
measures in words and where it stands: not checked yet, or recordings that
wait. When it was last checked is the **Scenarios** table's to say. A
scenario cut by marks in the app's code names them in a line under its
sentence, "In the code: `feed_scroll_start` → `feed_scroll_end`". The
scenario goes to the commands as `--scenario`.

Where the cards are tests of one benchmark that start or compile the app in
different ways, the first line of each says how, in words, with the test's
name under it: "The launch, as users get it from the Play Store", "The launch
without the baseline profile", "The launch with nothing compiled ahead of
time", or "The warm launch" beside "The cold launch". The sentence under the
name says what the benchmark does to the app before it measures, and what that
makes of the numbers. The page reads this from each scenario's
`window._evidence`, where `scan` wrote the test's `StartupMode` and
`CompilationMode`. The card closest to what users run is marked **Start
here** and is the one chosen when the page opens, unless an open
investigation is about another.

Right after a check ends done, the page is about the scenario it checked,
whichever card was chosen before: its card is the chosen one, and the top
bar, the head, the checks and the card **Launches** are its report's, for as
long as the run is on show. An open investigation keeps the page on its own
scenario. With several scenarios, the card of a run, **Launches** or
**Steps**, names the scenario the run is of.

**The number of launches** for one press is the field **Launches** in the
card **Check**, with **−** and **+** on either side when script is on, a
whole number from 1 to 20; the two stop at its ends. The browser holds back a press with
anything else, with script on or off, and the server refuses it again on a
press that records launches; a press that reads recordings, or runs a
macrobenchmark, takes no number and is not held to one. It
starts at the number the last check of the same scenario recorded from the
page, so **Check again** after ten launches records ten, and the comparison
sets ten against ten. Otherwise it starts at `runner.iterations` in the
config, the number `echolot collect` takes in a terminal (5 where the config
does not say; 3 where its value is not a whole number). **Check again** on a
comparison's page and on an investigation's page records the number the
field starts at for its scenario. Three is quick and already shows how much
the launches differ; to be sure which changes hold, a comparison needs four a
side, or three against five. It goes to `collect` as `-n`. Nothing writes it
to `echolot.yml` or `local.yml`: the last check's number is read back from
the file the check itself left in `.echolot/log/`, and a terminal's `echolot
collect` keeps recording `runner.iterations`. A macrobenchmark has no field:
its test decides how many launches it takes. With several scenarios, the
field is hidden while a macrobenchmark's card is chosen; with script off it
stays, and that card says the number beside the button is not used for it.
**All settings** says where the
number starts and lists the commands a press runs, with the number in the
field.

**With script switched off** in the browser everything above works: the
button and Stop are forms, and the page of a run loads itself again every few
seconds. With script on the list is redrawn in place once a second, and the
button and its line follow the choice of a scenario and the number of launches
as you change them.

With script on, the start page also changes state without loading again: when
a run starts or ends, an agent ends or a hunt closes, including one started
from a terminal, the page draws its new state in place. It asks the server
every two seconds while it waits. A card that stays keeps its place and what
you did on it, such as an open fold or a number typed; a card that comes new
fades in, and nothing moves where the system asks for less motion. A phone
plugged in or out still shows once the page is loaded again.

## The other pages

A rail of icons at the left of every page leads to them: **Overview** (the
start page), **Report**, **Agent's answer**, **Comparison**. An icon's name
shows beside it as you point at it or reach it with Tab. An icon leads to its
page once that page has something to show; until then it stays in its place,
grey and leading nowhere, so the way ahead can be seen from the first visit.
The page you are on has the light surface and a ring, and going from one page
to the next, that mark slides along the rail. On a narrow screen the rail is
a bar at the bottom, each icon with its name under it.

With several scenarios in the config, **Report** and **Comparison** are
those of the scenario the page is on: the one picked on the card **Check** of
the start page, and on a report or a comparison, the scenario it is of. Each
stays grey while that scenario has no report, or no comparison beside it.

The top bar says what the page is about: the app, then the scenario. On
the start page that is the scenario of the report under the heading,
which may differ from the config's first scenario. Beside
them, on the start page, a chip names the phone a check records on by its
model, with its Android version under it. The version is asked of the phone
once while the server runs, and not while a check records on it: then the
chip says the one it gave before. At the right end of the bar a switch turns the page dark or light; the
new theme spreads from it over the page. Until it is pressed, a page follows
the system's theme; once pressed, the choice holds for the pages of that
browser tab. The last button, **All settings**, opens the fold of that name
on the start page, from any page.

On the start page the app's id opens with the app's icon, the file setup
wrote beside the reports (`.echolot/out/app-icon.png` or `app-icon.svg`), as
high as a line of text. The server sends it to the page and to no one else.
The **App** row of **Readiness** and **Is this your app?** under **What do
you want to check?** open with it too. Where there is no icon yet, the first
letter of the id's last part stands in its place: N for `com.example.notes`.

**The language.** Before the theme's switch, a second one says which language
the pages speak, `EN` or `RU`, and opens a list of every language there is,
each by its own name. A choice is a form to the server, which the browser
remembers for the pages of `echolot ui` on this computer, across reloads and
restarts, and the page comes back in that language as you left it: where it
was scrolled, the folds you opened, what you flagged, chose and typed. Until a
language is chosen, a page speaks the one `ECHOLOT_LANG` names (`en`, `ru`),
else the first of your browser's languages there is one for, else English.
A page answered to a press (the screen before an agent starts) cannot be
drawn again by its address, so a switch there goes to the page the press was
made on, as a reload of it does. A page written to disk by `analyze --html`,
`compare --html` or `hunt --show --html` has no switch: it is in
`ECHOLOT_LANG`'s language, else in English.

The words a page writes itself are translated. What echolot's analysis says
and a page only shows stays in English, as the CLI does: the notes on the
window above the checks, the report's Markdown under the technical tile, the
lines behind **All settings** (though its verdict on each build, whether
to measure on it, is the page's), a duration such as `1 min 5 s` on the other pages, what the agent wrote. A
report's verdict is the page's: its word and its sentence, "The launch takes
1.9 s. You allowed 0.5 s, so it takes 3.8 times as long.", are said from the
report's figures in the page's language, on the start page and in the
report's head. So is a comparison's verdict, on the Check card and at the
top of the comparison's page: its headline and its sentence are said from
the comparison's facts, which way it moved and by how much, the two times,
the share, the launches a side and why nothing was compared, so a page in
another language says what was measured and leaves out the rest of the
reading's reasons, and says the direction once: «Быстрее на 0,4 с: было
1,9 с, стало 1,5 с (−22 %)» on the Check card. Where both times are under
a second, the comparison's page says them in whole milliseconds, in its
head and on its chart, «было 170 мс, стало 400 мс (+135 %)», and the Check
card in seconds to the hundredth, as the start page says its other times,
«было 0,17 с, стало 0,40 с (+135 %)»: in tenths of a second the same move
read «0,2 с … 0,4 с (+136 %)», a share its figures do not give. The note of
the limit under that head says the time in its unit too, and the limit as
it was set, and under its bold «В пределах лимита.» only the facts:
«Запуск длится 400 мс, вы задали 5 с.». The report's page keeps its seconds,
and under its «В пределах лимита» says «Вы задали 5,0 с.».
`comparison.json`,
`comparison.md` and the terminal keep the reading's English. So is what each check found, on its tile and on the start
page's board, said from its rows, and "the main thread" where a bar or a row
names it; a name from the trace stays as the trace writes it. A tile names
a row without its package and its file and line, beside its figure, on its
bars and in the sentence under them: `FeedScreen` for
`com.example.app.ui.FeedScreen (FeedScreen.kt:24)`. The headline's and a
bar's tooltip hold the whole name, and Details writes every row whole. Where
**Calls to the system or to other apps** found calls on the main thread, the
tile **Heavy work on the main thread** leaves its `binder transaction` to
it: its figure, its bars and its sentence are of the heaviest of its other
pieces, and only its Details lists the calls. A check's technical
line, why a check could not run and a stretch no section names are the
page's too, and so are the captions under the bars in its Details and their
unit, a phrase at a time: "blocked in `readSession`" reads
"заблокирован в `readSession`". So is why the answer's page cannot show a
measurement the answer cites, which echolot says in English everywhere
else. A figure a page
writes is written as its language writes one: "1.9 s" in English, "1,9 с"
in Russian, and so is a size: "1.5 GB" and "1,5 ГБ", in the row of what
failed attempts left, in its list, and in what a folder of recordings from
elsewhere holds. That page says every line in its language too, from what
the folder holds to the note on whose report it becomes. One value is
written one way: a time in a caption under a bar has the precision of the
bar's own figure, "56 ms" beside "56 ms", a tile's headline and its
sentence write the first row's time as the bar under them does, "180 ms"
over "180 ms" and "180 ms of its own work" where the report says "0.2 s of
its own work", and a
page joins every number and its unit or percent sign with a no-break space,
in either language and the colour key's included, "57 ms", «1,2 с»,
«−3 %», so that a line never breaks between them. A run on the start page is the
page's own: its stages, its steps, how each stands and how long it has taken
are said in the page's language (`1 мин 5 с`). So is what the start page says
of the project, though echolot composes it: the ready lines and their states,
what to do next, the button, the line beside it and why it cannot be pressed,
how a check ended, the reports and investigations listed, and what **Set it
up** offers, writes and says while it runs. A command, a path, a package and
a scenario's name stay as they are inside the translated sentence, and so
does what a command printed and what `echolot scan` reads, quoted in it. Every page `echolot ui`
serves speaks Russian in its own words, and so does what the server says of
a page it cannot draw or a request it refuses; what the server prints in the
terminal stays English, as the CLI does. The request a report hands an agent
stays in English in every language: it is written for the agent, and the
server hands its own agent the same text. A new language is one file,
`echolot/pages/locales/<code>.json`, and `CONTRIBUTING.md` says how.

**How the pages move.** A page arrives the way an echo comes back: the mark's
arcs light up, the tiles come in reading order, the launch time rolls up to
its value and the bars grow to theirs. It is over in under a second, and
everything can be clicked from the first moment. A flag sends the check's name
to the tile that leads to the agent (see [Dig deeper](#dig-deeper-from-the-page)),
**Details** opens a check's tile to the full width while the tiles around it
move aside, and a square of the overview leads to its check with a ring. Where
the system asks for less motion, nothing travels: what changes fades in its
place. With script switched off the pages stand still, and nothing on them is
hidden.

<p>
  <img alt="The report page: the launch time and its limit, the launches, the checks by level, Dig deeper and the checks that found the most." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ui-dash-report.png" width="880">
</p>

<p>
  <img alt="The comparison page: slower by 287 ms, the launch before and after, and the checks that got worse." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ui-dash-compare.png" width="880">
</p>

- **Report** is the last report of the scenario the start page is about.
  Under its verdict, and in each check's details, a moment of the report
  opens in Perfetto UI: the scenario's window, and the longest occurrence of
  a check's first rows ([On the timeline](analysing.md#on-the-timeline)).
  The link leads to a page of the server's that holds Perfetto UI in a frame,
  zoomed to the moment with its thread pinned, and hands it the recording:
  one click instead of finding the file, the process, the thread and the
  moment. A moment whose recording is not on disk any more has no link. An
  investigation's reports and the report of recordings from elsewhere have
  the same links. A scenario whose window is the whole recording runs as
  long as it was set to, so its length says nothing of the app: its report
  heads with what the checks found ("2 checks worth a look"), draws no
  fastest, median and slowest of that length, and its Time limit card names
  the recording, not a launch.
- **Agent's answer** is the newest investigation as
  [a page](agent-layer.md#the-answer-as-a-page), the one
  `echolot hunt --show --html` writes, drawn at that moment from the
  investigation's record and the reports it filed. What it shows follows the
  investigation: the answer with its causes once the agent closed it with one,
  the text it was closed with, or, while it is still open, the rounds so far,
  with the answer taking the page's place when it closes.
- Every earlier investigation has the same page behind the first link of its
  row on the start page. The link says what it leads to: "Agent's answer",
  "The rounds so far" for one still open, "Its rounds" for one that was left
  when the next question was asked.

- **Comparison** is [the comparison as a page](compare.md#the-comparison-as-a-page):
  the last report against the one before it. It is there once a report has
  been compared and the comparison is of the report the **Report** step shows:
  after a report written since from other recordings, or with another config,
  it is of the one before, and is not shown. The same recordings read again
  with the same config are the same report. So are they read again after a
  new time limit (`budget_ms`), which changes the verdict and not what was
  measured: the comparison stays, and says it was made before the limit
  changed. An investigation's agent reads
  them again on its first step, and writes the last report anew as every
  `analyze` does; the comparison stays, and says under its verdict when they
  were read again and by which investigation. A comparison whose sides do not
  keep when their recordings began, one written before they did, is not shown
  once a report was written after it.
  It is drawn from `comparison.json` at that moment, so it needs the plain
  reading in it, which `compare --html` and `compare --plain` write; a
  comparison made in a terminal with neither flag is a table for a terminal,
  and the step stays away. With several scenarios each has its own, behind
  the link of its own run. The page ends with what to do next: **Dig deeper
  into what got worse**, with the checks that got worse flagged (also under
  the verdict, when something got worse; see
  [Dig deeper from the page](#dig-deeper-from-the-page)), **See the report**,
  the report the comparison's "After" is, and **Check again**, the start
  page's press for the scenario. On that report, a check the comparison
  found worse carries a mark that says so and leads back to the comparison:
  "Worse since the last check", or "Worse than round 1 of investigation #3"
  after the answer's **Check again**.

On the answer's page **Check again** stands beside the line that page gives to
copy, and runs what that line runs: `collect`, `analyze`, and `compare`
against the first report the investigation filed, which is the app as it was
before anyone touched it. Its `collect` records as many launches as the start
page's field starts at for the scenario; the line, run in a terminal, records
`runner.iterations`. The run is shown on the
start page, and there the comparison's row and the sentence under the run
name that report: "Comparing with round 1 of investigation #5", "It was
compared with round 1 of investigation #5". A press on the start page
compares with the report before it, and says that.

**All settings** is a fold. It says where the number of launches beside the
button starts, lists the commands a press runs, and holds, read-only, what the page reads for you, with
the words `echolot` and `echolot scan` say about each row. The page says
things in sentences, in its language; the terminal's own lines are here, in
English and in the terminal's font, as the terminal prints them:

- the config, and the scenario the page is about (the open investigation's,
  else that of a check that just ended, else the first);
- the build to measure, and whether to measure on each of the others;
- how the scenario runs on the phone: `runner.mode` with its command or its
  gradle task;
- where the scenario starts and ends, or that it is the launch itself
  (`window: launch`);
- how many runs, and for how long each records; with a macrobenchmark, that
  the benchmark decides;
- the time limit, `budget_ms`, with the field that sets or changes it where
  the file holds it on a line of its own, whoever wrote it, and otherwise why
  not and the line to edit;
- the thresholds: how many checks run on the config's, and each one with
  where it comes from: built-in, set in the config, set for this scenario,
  or switched off;
- the versions of echolot and of trace_processor;
- what `echolot` prints behind the sentences above the fold: of the
  self-check, the devices, the next step, the recordings and the reports, and
  what `echolot hunt --list` prints of the investigations.

Under them is **Sound**, which needs script. When a recording you started
from the start page, or an agent you started from its investigation's page,
ends while the page is open, the page that says how it ended plays a short
sound: two tones up when the report or the answer is ready, two tones down
when the run failed or the phone went away, one soft tone when the page waits
for you. The sound is on until you switch it off there; the browser remembers
the choice, and a button for each sound plays it. With the sound on or off, a
tab in the background says the same in its title, `● Report ready — echolot`,
until you go back to it, and a screen reader hears the same words, a failure
as an alert. A page you open yourself says nothing.

## Dig deeper from the page

A report says what is slow; an agent finds where in the code and what to
change. On a report, flag the checks to start from and press **Dig deeper**.
Each flag sends the check's name to its row in the Dig deeper tile, or to the
count of the pill at the bottom when the tile is out of view, and the count and
the button answer as it lands. The tile keeps three rows for the flagged checks,
so a flag moves nothing on the page; with nothing flagged, the line that says
so stands first and the place for the rows under the button beside it; with
more than three flagged, the third row says how many more. **Clear** beside the count takes every flag off.
The button beside **Dig deeper** flags where to start: the checks that need attention, or
with none of those the two that found the largest thing. It is drawn as a
button, filled apart from its tile, since it is the tile's one action. One investigation
answers one question, so the request
([as the report puts it together](analysing.md#the-report-as-a-page)) leads
with one, carries the report's warnings, and lists the flagged rows as its
evidence. With more than three flagged, the page says that one investigation
looks at one question and suggests flagging three at most; the button that
flags where to start never flags more, and of more than three that need
attention it flags the three that found the largest thing.

Where `echolot compare` left a comparison of this very report beside it
(`comparison.json`, whose newer side is this report, or the same recordings
read with the same config, or with a new time limit), the request the report's
dialog and the screen before the start give to copy, and the one the agent
is handed, carry what it found worse: the rows new in every run of this report, and the rows that
grew and hold ([Holds](compare.md#the-holds-column)), in the comparison's
order, at most eight, each marked `new in 5 of 5 runs` or `grew for sure`. They come after the
report's warnings and before its rows. A comparison of another report (two
files named by hand, or one made before the last `analyze` of other
recordings or with another config) adds nothing, nor
one that says the two cannot be compared; where the thresholds of the two
sides differ, a row it calls new says nothing and is left out, and so is a
marker the hunt planted under the config's prefix. The request a person
copies is the one the agent is handed, up to what a run with nobody there
has to know, which only the agent gets.

**Dig deeper into what got worse**, on the comparison's page, leads to the
same screen before the start, with the checks that got worse flagged: the
ones the report can take, since a check that found nothing above its limit
there cannot be flagged. Its question is about the change: "`coldStart` got
worse since the report before it, in the checks below, as `echolot compare`
found them". It asks that while the comparison is of this report and finds
something worse in it; once the app was checked again, the question is the
report's own. Dig deeper on the report asks the same change while the
investigation it opens is set against the report before it (below), and the
report's own question otherwise.

**Set against the report before it.** While that comparison is of this
report and finds something worse in it, the investigation Dig deeper opens,
from the report's page as from the comparison's, has a reference: the
comparison's older side, the report before it on disk (`before.json` beside
the report, after **Check again**), filed in the investigation as its
report 1 before the agent starts. It is no round of the investigation's:
the start page's **Investigation** card and the investigation's page say it
apart, above the rounds, as "Before: report 1 of <when>, <its time>", and
neither counts it with the rounds or their recordings. A round is numbered
by the report it filed, so the first one after it is Round 2. The investigation's question names the
change: "What made coldStart 0.5 s slower than the report before it?" where
the comparison calls the window slower, "What got worse in coldStart since
the report before it?" where it does not. The screen before the start and
the request the agent gets ask the same change, in the longer words above,
not the time limit: the screen in the page's language, the request in
English. `--since` says "what changed since
the report before it, written <when>", and so does the request's last line.
The agent is told that report 1 is the reference, the build before the
change, that the recordings behind the report are round 2, and how its
verdict names report 1 in `against`; so the answer's page says "Set against
the report before it, report 1", with the day it was written as the report
says it ("today, 08:31", the moment itself on hover), and its causes are what
changed since then
([A hunt with no reference](agent-layer.md#a-hunt-with-no-reference) says
what one build alone answers). A report with no comparison beside it, or one
whose comparison found nothing worse, opens with `--since unknown` and
`Reference: none`, as before.

**The question in the page's words.** The investigation keeps its question
as the CLI wrote it, in English, and beside it the facts it was asked from:
which question, the scenario and its times in milliseconds (`asked` in
`hunt.json`). The investigation's page, its About row and the start page's
Investigation card say the question from those facts, in the page's
language, with both times in one unit and the page's figures: "What makes
coldStart take 1.9 s against a time limit of 0.5 s?", «Почему coldStart
занимает 1,9 с при лимите 0,5 с?». Both take the digits the limit needs, up
to hundredths of a second: a limit set at 520 ms reads "0.52 s", and the time
beside it "1.92 s". A question typed in at `echolot hunt`,
or one that names what echolot did not find, is said as it was written.
The screen before the start says the question the agent gets by the same
rule, in quotes after its label: "The question it gets: “coldStart takes
1.9 s, the median of 3 launches, against a time limit of 0.5 s. …”". The
request the agent gets keeps the CLI's English, "1,920 ms" and "500 ms".

The dialog has **Copy the request**, for an agent of your own, and, where
the page can start one, **Start it from here**. echolot has no model of its
own: what it starts is Claude Code or Codex, the one installed on this
computer, under your own account. The button is there when Claude Code is
installed, is 2.1.259 or newer, and says it is signed in (`claude auth
status`), or when Codex is installed, is 0.159 or newer, says it is signed in
(`codex login status`) and the project has what it needs
([below](#with-codex)); otherwise the dialog says what is missing, for each
one installed here, and the request is to copy. Where one can start and the
other is installed and cannot, the dialog and the screen before the start
say why that one cannot, such as the rules Codex needs and the
`echolot init --for …,codex` that writes them. Cursor is not started from the
page yet: its request is copied.

**Which `echolot` the agent runs.** The agent runs `echolot` through its
shell, and which one that is depends on your shell, not on the page: Codex
runs every command in your login shell (`zsh -lc`), and Claude Code from a
snapshot of a login shell that sourced `~/.zshrc` (or `~/.bashrc`) first. A
profile that puts another folder first in `PATH`, such as an older echolot
installed with pipx in `~/.local/bin`, would have the investigation run on
another echolot than the page that reads it. So the page puts its own folder
first in the agent's `PATH`, and the screen before the start asks the
client's shell, the way the client runs a command and with that same
environment, which `echolot` it finds. Where that is another echolot of
another version, or one that does not say its version, the screen names it
and the page's own, and offers no **Start**; a press is refused the same.
It says how the other one was installed where its path says so (a link
into pipx's or `uv tool`'s folder, Homebrew's `Cellar`, or a virtual
environment), and offers, in this order: the command that puts the page's
version there (`pipx install --force echolot==0.20.0`, say), the one that
removes it (`pipx uninstall echolot`), and the line that puts the page's
folder first in `PATH`, with the file it goes at the end of. That file is
the last of the profiles the client's shell reads that you have (for zsh
`~/.zshenv`, `~/.zprofile` and `~/.zlogin`, and for Claude Code
`~/.zshrc` after them), since on a Mac `/etc/zprofile` reorders `PATH`
after `~/.zshenv`; where one of them has a line that puts the other
echolot's folder in `PATH`, the screen names it, and the new line comes
after it. The page runs none of these: you do, in a terminal. Another install of the same version runs as the page's.
Where the client's shell finds no `echolot` at all, the screen gives the
same line and the same file to put it in. The ways are a list, one a line,
each command on a line of its own with **Copy** beside it, as on the start
page, so that at a phone's width a command breaks only between its words.
The report's dialog does not ask, as it does not ask the phone.

Every client needs a folder to put its markers in: with none in
`instrumentation.allowed`, the page starts no agent. The dialog has no
**Start it from here** then, and says so once, with where to name the
folders (`echolot.yml`, under `instrumentation:`) and how
(`allowed: ["app/src/main", "feature/*/src/main"]`); no screen offers one
client in place of the other. The `echolot.yml` that **Set it up** writes
names the folders `scan` found the app's code in.

**Before anything starts**, one screen says what a press of **Start** agrees
to, in plain words:

- **Who does it**: Claude Code, its version and the account it is signed in
  with. It counts against your plan or your API key like any session of
  yours, and stops by itself at about $10 of usage by its own estimate.
- **How long**: usually tens of minutes. `echolot ui` has to keep running, and
  the phone connected and unlocked: closing `echolot ui` stops the agent too.
- **What it does**: temporary markers into the folders `instrumentation.allowed`
  names, a rebuild, the app put on the phone and recorded again, for up to
  `loop.max_rounds` rounds; at the end the markers taken out and the answer
  written down. Up to three folders are named in the screen's sentences; more
  are a count there ("the app's 85 source folders"), listed once, in a fold
  under what it may do. Then how it puts each build on the phone: with the
  command `project.install` names, which the agent's request names too; in
  gradle mode, through the macrobenchmark; and where the config names none,
  that the agent will have to find out how to install a signed build of the
  variant first. A command that starts with anything but `echolot`,
  `./gradlew` or `adb` is said to be refused. Where a device is named to
  record on, the agent's run has `ANDROID_SERIAL` set to it, so `./gradlew`
  installs on that device alone, and the screen and the request say so.
- **What it may do without asking**, exactly: `echolot` (any command),
  `./gradlew` (any task), `adb` (any command on the phone), editing files
  under the allowed folders, and writing `.echolot/verdict.json`. It reads the
  project and runs commands that only read. Everything else is refused
  without asking anyone: git, downloads, any other program, any other file.
  A question it wants to ask is refused the same way, and it goes on with
  what it has. Allow rules in the project's own `.claude/settings.json` apply
  too, and the screen names any beyond echolot's.
- **What changes**: the code on disk while it works, with nothing committed
  (and how many files were already changed); the phone keeps a build with
  markers until the app is built again; Claude Code keeps its own record of
  the session, as for every session.
- **Stop**: ends Claude Code and everything it started.

The same screen has the two commands that start, and the request in full,
with **Copy the request** as the way out. A press of **Start** runs them one
after the other, in the project's folder:

```text
echolot hunt "<the question>" --since unknown
claude -p "<the request>" --output-format json --permission-mode dontAsk --permission-prompts none --setting-sources project --max-budget-usd 10 --allowedTools "Bash(echolot *)" "Bash(./gradlew *)" "Bash(adb *)" "Edit(/app/src/main/**)" "Edit(/.echolot/verdict.json)"
```

Where a comparison found the report worse, `--since` names the change since
the report before it instead, and that report is filed in the investigation
between the two ([above](#dig-deeper-from-the-page)). The server builds both
from the config and the report on disk, never from what the browser sent: a press names flagged checks, and they are matched
against the report as it is at that moment. There is one `Edit(…)` rule per
entry of `instrumentation.allowed`, and with none listed the page starts
nothing. No permission is bypassed: `dontAsk` refuses what no rule allows,
`--permission-prompts none` refuses a prompt nobody is there to answer, and
`--setting-sources project` leaves your own settings, hooks and plugins out
while the project's commands for Claude Code, which `echolot init` installs,
come in. The request says that nobody is at the keyboard, which investigation
is open for it (every `collect` and `analyze` goes into it with `--hunt <n>`)
and on which recordings, what it may do, and to close the investigation with
its verdict. Where **Start** is pressed on a page in another language than
English, it asks for the prose of the answer in the page's language, with the
code, commands and paths in it left as they are: the answer is read there.

**While it works**, its investigation's page is where the browser goes. The
rounds come in as they always do (each report it files, round by round), and
above them a line says what the agent is doing, beside a dot that breathes; the
line rolls over to the next as the agent moves on. It is read from what runs
under it and never from what it prints: building the app, putting it on the phone,
recording, reading the recordings, putting markers in, looking at the
investigation, writing down the answer (only while it closes the
investigation), or, with none of those, reading the code and deciding. A page
in another language says each in its own words, and so does the start page
while the agent works. When nothing
has moved for about ten minutes (no round, no build, no recording), the page
says so beside **Stop**. A build can take that long, and the page names it
when one is still running.

**Stop** sends Ctrl-C to Claude Code and to everything under it, as a
terminal does to a whole job: a recording unwinds and puts the phone back. What
is still there after 30 seconds is ended, then killed. The page then counts
what `hunt` counts in the code: the temporary markers still there, how many
`echolot mark --remove` takes out, and the files with markers added by hand.
A line tagged `// echolot:mark` that holds more than a marker, such as an
agent's one-line `try { work() } finally { android.os.Trace.endSection() }`,
is one `--remove` leaves; the page names each by its file and line, to take
out by hand, and does not say the code is clean while one is there.
**Take the markers out** runs `echolot mark --remove`; the app on the phone
keeps the markers until it is built and installed again.

**When it ends**:

- closed with a verdict: the investigation's page is the answer, with one
  quiet line on how long it ran and what Claude Code says it spent, both in
  the page's language, the sum in its number form ("$1.23", «1,23 $»);
- closed with a few words and no verdict: those words head the page;
- stopped: said so, with what it left in the code;
- stopped at the spending cap: "It reached the spending cap of $10", with
  what Claude Code reports it spent, which its own estimate can put past the
  cap;
- failed: "Claude Code stopped with an error", with what it said (a sign-in
  that ran out, a limit of your plan) and where all it printed is;
- cut short, when `echolot ui` stopped or the computer slept: said so;
- finished with no answer written down: said so, with its last words.

Each of these lines is in the page's language.

Unless the agent closed it, the investigation stays open, and **Check the
app** waits while it is open: **Close the investigation** closes it with what
came of it (`echolot hunt --done "Stopped from echolot ui, after 2 rounds, with
no answer. …"`). Those words head the page from then on, and the line on how
the agent ended says the page closed it after that, as in "It ended before it
had an answer, and the investigation was closed from this page after that". It
says the agent closed the investigation only when the agent did, while it ran;
one closed by hand after it ended is said to be closed after that. What it
tried and was refused is listed under the end, each command as its first line,
with whether it mattered: each refusal cost a turn, and a run with no answer
may have been refused a step it needed.

### With Codex

Codex is started the same way, from the same screen, and four things about it
differ: where its grant is, what it may edit, what it does when nobody
answers, and what it says at the end.

**Which one.** Where both can start, the screen before the start shows one,
and **Use Codex instead** (or **Use Claude Code instead**) leads to the
other's screen. Each says what its own client may do, and **Start** starts the
one on the screen. The first shown is the one the last run started from the
page used, and otherwise Claude Code, whose own rules keep its edits to the
allowed folders.

**What the project needs**: a git repository, which Codex asks for so that
what it changes can be told and undone; no mark of `untrusted` for it in your
Codex settings; and `.codex/rules/echolot.rules` as this echolot writes it,
with the rules that let `echolot`, `./gradlew` and `adb` out of Codex's
sandbox ([Codex's rule, from `init`](agent-layer.md#codexs-rule-from-init)).
`echolot init --for …,codex` writes that file. One an older echolot wrote,
with the rule for `echolot` alone, is said to be older, with the `init` that
brings it up to date.

**What its screen says besides Claude Code's**:

- Codex marks the project trusted in your own `~/.codex/config.toml`, as it
  does the first time it works in a project. That is a change outside the
  project, and it stays; where the file trusts the project already, the
  screen says so.
- Its edits cannot be kept to the allowed folders, so the page notes the
  project's files when it starts and lists afterwards the ones changed
  outside them.
- There is no spending cap to set: the page shows the tokens Codex reports
  at the end.
- If nothing moves for 30 minutes, the page stops it.
- Rules files of your own that Codex reads too, in `.codex/rules/` and
  `~/.codex/rules/`, are named: what they allow applies too.

```text
echolot hunt "<the question>" --since unknown
codex exec --json -s workspace-write -C /path/to/the/project "<the request>"
```

Under `exec` Codex asks nothing. A command runs in its sandbox, which has no
network and writes only inside the project, and a command line a rule lets
out runs outside it. No flag bypasses its approvals or its sandbox. The
request is the same, its facts word for word, `--hunt <n>` among them, with
the lines Codex needs in place of Claude Code's: that `/echolot-hunt` is Claude
Code's command and `echolot guide hunt` prints the same steps, and that a rule
lets a command out only when it is that command alone, with no pipe or `&&`.

**Nobody there.** Asked a question with nobody to answer, Codex takes it and
then waits, for hours. The request says that nobody can answer. After ten
minutes with nothing moving, the page says so, as for Claude Code, and that it
will stop Codex at half an hour. After 30 minutes with no event printed, no
round filed and nothing running under it, the page ends it as **Stop** does,
says why, and shows the question it was waiting on as its last words.
Programs your own Codex settings start with it, such as MCP servers, count as
its own too: they run the whole time and say nothing. A build or a recording
that runs long is something running, and is never ended this way; nor is
anything where the processes cannot be listed (Windows), since a long build
there could not be told from a wait.

**Stop** sends Ctrl-C to everything under Codex, then to Codex, as for Claude
Code. Codex starts each command in a process group of its own, which a signal
to Codex's own group would not reach; the page finds each one by the process
it was started from.

**When it ends**, the page reads Codex's events: its last message, the tokens
it used, and what its sandbox refused or Codex declined, which shows only as a
failed command, since its exit code is 0 even then. Whichever way it ended,
the page lists the files it changed outside the allowed folders, written, new
or gone, or says that it changed none. `.echolot/` and the folders a build or
the IDE writes (`build/`, `.gradle/`, `.idea/`) are not looked at. A file you
change yourself while it works is listed too; one changed after it ended is
not.

One thing runs at a time: a check and an agent do not run together, in either
order. While an agent works, the start page says so above the button, and the
button says why it waits; while a check runs, **Dig deeper** says that it
does. With script switched off every step is a form: the report lists the
checks as boxes to flag, and the agent's page loads itself again every five
seconds.

## What the server answers, and what it refuses

It is a server from Python's standard library, and it is built to be asked by
the page it opened and by nothing else:

- It listens on `127.0.0.1` only. A request that names the machine any other
  way, in its `Host`, is refused.
- A token is made at every start. It is the first part of the address
  echolot prints and opens, and of every link on its pages; a request without
  it is refused. The token is in the address and in no cookie: a browser sends
  a cookie along with any request to the address, whichever page asks, and
  shares it among all ports of `127.0.0.1`. An address has to be known. When
  the server stops, the token means nothing. The one cookie is the language
  the switch chose, `echolot-lang`: it is no secret, it is read only as the
  name of a language there is a catalog for, and that it is shared among the
  ports is what lets a server started again keep it.
- Anything other than reading a page also has to come from the server's own
  pages: the browser says where a request comes from, and one from anywhere
  else is refused. Such requests are each a form of the start page, the
  report's page or the answer's page: the switch of the language, the press of the button, Stop,
  **Set it up**, **Set the limit**, **Measure the build on the phone**,
  **Look in this folder** and **Read them**, and those of **Dig deeper**: the screen
  before it starts, for either client, Start, its Stop, **Take the markers
  out** and **Close the investigation**.
- Such a request may carry a form of at most 4096 bytes. One that carries
  more, or does not say how much, is refused unread, and so is one that ends
  before the length it stated. One thing in a form is a path: the folder
  **Trace files from elsewhere** looks in (below). Nothing else in a form is
  used as a path or as a command: a scenario has to be one the config names,
  a number of launches a whole number from 1 to 20, an investigation one the
  project has, what to set up one of the names the page offered, and a time
  limit a number of seconds from 0.1 to 60, a flagged check one the report on
  disk has and that found something. The one file a setup creates is
  `echolot.yml` in the project's folder, whatever a form says, and the one
  file **Set the limit** changes is that same file, one line of it, and the
  scenario it names is one the config has. What the
  page saw of it travels as two fingerprints, which are compared and never
  opened. The switch to the build on the phone rewrites that same file too,
  its scenario and its runner, and keeps it as it was under `.echolot/`
  first; what its screen showed travels as one fingerprint. A client named in an address is one the page starts, Claude Code
  or Codex. An agent's command line is built from the config and the report
  alone.
- It serves the pages it draws and one kind of file: a recording a report
  of the project names, to the page that opens a moment of that report in
  Perfetto UI. The address names the report and the moment's place among the
  report's, and no file: no address is turned into a path on disk. The path
  is the report's, taken from the project's folder, and a file that does not
  begin the way a Perfetto trace begins is not sent.
- The folder **Trace files from elsewhere** names is the one path a request carries,
  and what it can give a page is no file. The server lists that folder one
  level deep and takes in only the names, sizes and times of files whose
  names end in `.perfetto-trace`, `.pftrace` or `.trace`, and how many such
  files each folder inside it holds. Of each recording it reads the head, for
  the wall clock the tracing service wrote there, and no more: the recordings
  chosen go to `analyze` by their paths, and its report is written under the
  project's `.echolot/out/elsewhere`, never into the folder named. The path
  is text of at most 512 characters with no control character in it; `~` is
  your home folder, and a relative path is taken from the project's folder.
  A page of another site cannot name one: it has neither the token nor the
  origin, as for every other press.
- An address a form is sent to is no page. Read, by a reload of what a press
  drew or by a step back to it in the history, it starts nothing and sends
  the browser where that press is made: the screen before an agent starts
  goes back to its report, where **Dig deeper** is pressed again; the
  switch of the language to the page it was pressed on, which the browser
  names and which has to be one of this server's; **Stop**,
  **Take the markers out** and **Close the investigation** to the agent's
  answer; **Measure the build on the phone** to its screen; the rest to the
  start page.
- A page fetches nothing from anywhere else: no font, no script, no image.
  The browser is told to hold it to that. A page the server serves may do two
  things a report written to disk may not: send a form to the server it came
  from, and ask it how far a run is. A page on disk keeps the strict policy.
  The page that opens a moment may do one thing more: hold Perfetto UI
  (`ui.perfetto.dev`) in a frame, and only that. It reads the recording from
  this server and posts it into the frame, in the browser; Perfetto UI reads
  a trace handed to it that way in the page and sends it nowhere. The frame
  learns the server's origin and nothing of its addresses, so not the token.

Two at once are fine: each has its own port and its own token.

## What it writes

Reading a page writes nothing, and looking in a folder neither. A press of
the button does, and **Read them**, all of it under `.echolot/`:

| file | what it is |
|---|---|
| `.echolot/log/check.json` | the last check: its process, each command with its state and exit code, how it ended |
| `.echolot/log/check.collect.log`, `check.analyze.log`, `check.compare.log` | what each command printed, as it printed it |
| `.echolot/log/gradle.log` | with a macrobenchmark, everything its task printed, written by `collect` |
| `.echolot/log/check.stop` | a request to stop, while one is pending |
| `before.json` beside the report | the report before a **Check again**, for `compare` |
| `comparison.html` beside the report | the comparison as a page, the one **Comparison** shows; `compare --html` writes it with the comparison |
| `.echolot/out/elsewhere/` | the report of recordings read from a folder elsewhere, `report.json`, `report.md` and `report.html`, as `analyze -o` writes them; the next folder read writes over it |

**Dig deeper** writes what its two commands write: `echolot hunt` opens the
investigation (`.echolot/hunt.json`, the recordings set aside under
`.echolot/traces/`), and the agent changes the code, Claude Code only under
the allowed folders, and writes `.echolot/verdict.json`. Codex also marks the
project trusted in your own `~/.codex/config.toml`, by itself. The page's own
files are its run:

| file | what it is |
|---|---|
| `.echolot/log/dig.json` | the last agent the page started: its process, its command line, the investigation it works in, how it ended |
| `.echolot/log/dig.agent.log` | what the agent printed: Claude Code's one JSON object at the end, or Codex's events, one JSON object a line, as they come |
| `.echolot/log/dig.files.json` | with Codex: the project's files when it started, a size and a time each, for the list of what it changed |
| `.echolot/log/dig.stop` | a request to stop, while one is pending |

**Set it up** writes into the project itself, once, and the page lists every
file before the press:

| file | what it is |
|---|---|
| `echolot.yml` | the config `echolot scan` drafts for the answer chosen, created and never written over |
| what `echolot init` writes | the files for an agent, lines in `.gitignore`, `.echolot/hosts.json`: only where echolot was never set up here |
| `.echolot/log/setup.json`, `setup.init.log` | that run of `init`: its state, and what it printed |
| `.echolot/out/app-icon.png` or `app-icon.svg` | the app's icon, read from the app module's sources for the variant the config measures: the densest PNG, or an SVG of an adaptive icon, cut to the 72 of its 108 that a launcher shows, with rounded corners. Where none can be drawn there, a library's icon or a gradient, no file is written, and why is the `app_icon` fact of the `echolot ui` run in `.echolot/log/runs.jsonl` |

**Set the limit** writes one file, `echolot.yml`, and one line of it: the
scenario's `budget_ms` line, or that line added where there was none. Nothing
else is written, not even a file beside it that stays.

**Measure the build on the phone** writes two files: `echolot.yml`, its
scenario and its runner given way to the ones **Set it up** writes for the
build on the phone, and `.echolot/echolot.macrobenchmark.yml`, the file as it
was.

**Check computer** writes one line in `.echolot/log/runs.jsonl`, the one
`echolot doctor -q` writes, with `via: ui` among its facts.

The commands themselves write what they always write: the recordings, the
report, the comparison, their own lines in `.echolot/log/runs.jsonl`. They
run without the agent session's names the page may have been started with
(`CLAUDE_CODE_SESSION_ID`, `CODEX_THREAD_ID`, `ECHOLOT_SESSION`,
`CLAUDECODE`), so their lines name no session and no agent: a press is a
person's. The server leaves its own line there when it stops, the line every
command leaves. `ECHOLOT_NO_RECORD=1` switches those lines off.
