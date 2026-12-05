# `mark`: the first markers, from the platform's vocabulary

[← Docs index](README.md) · [README](../README.md) · **English** · [Русский](ru/mark.md)

```bash
echolot mark                     # where the first markers go, and why there
echolot mark --apply             # put the applicable ones in
./gradlew :app:installBenchmark  # launch and command modes: the task --apply names
echolot collect -c echolot.yml -n 3 && echolot analyze .echolot/traces/coldStart_iter*.perfetto-trace -c echolot.yml
echolot mark --remove            # take every one of them out, byte for byte
```

## The gap it closes

A project with no instrumentation gives the detectors nothing of the
application's to name. `main_thread_block` says `bindApplication`,
`activityStart`, `Compose:recompose`; `uninstrumented_cpu` says
`arch_disk_io_0..3` burned 900 ms. Those are facts, and none of them is a
file. `domains` has nothing to map them to, and the agent's next move — add
`AGENTTMP_` markers, re-record — needs a place to put them. In two hunts out
of two the agent found that place by reading the application: twenty-odd
`cat` and `sed -n` calls, forty to sixty percent of everything that entered
its window, before a single marker was placed.

`mark` does that step. It answers "where do five to seven markers go so that
the next report names this application's code" — and it answers the same
way on any project, which is the only form in which it belongs in a tool
that promises stable results.

## What it binds to, and what it refuses to

Everything `mark` looks at is fixed by the platform or a library, never by
the project. Each row it prints carries one of these tags:

| tag | what it is | example |
|---|---|---|
| `manifest+lifecycle` | the manifest names the class — the launcher Activity is the one whose `<intent-filter>` has `MAIN` and `LAUNCHER`, the Application class is `android:name` on `<application>` — and `onCreate`, the SDK's method name, is the place in it, whatever the class is called | `override fun onCreate(`, `protected void onCreate(` |
| `api` | exact strings from someone else's library | `setContent {`, `setContentView(`, `Room.databaseBuilder(`, `startKoin {` |
| `call-from-setContent` | the composables invoked inside `setContent { }`, kept only when `@Composable fun Name(` is in this project's sources | `AppTheme { AppNavHost() }` → both, if defined here |
| `anr` | a frame of a stack from a freeze, with `--from-anr`: the function around the line the compiler wrote into it | see `--from-anr` below |
| `jdk` | a thread or a pool the JDK's default factory will name, with `--pools` | `Executors.newSingleThreadExecutor()`, `Thread(task)` |
| `jni` | a native thread C or C++ attaches to the VM with no name, with `--pools` | `vm->AttachCurrentThread(&env, nullptr)` |

There is no rule about `*ViewModel`, `*Repository`, `*Screen`, `*Fragment`
or any other convention. A project where the ViewModel is called `Presenter`
and the screen is called `Page` gets the same skeleton as one that follows
the Google samples — the self-check builds one tree with sensible names and
the same tree with nonsense names and requires the same proposals, source
for source.

It reads the sources under each module's `src/`, and in the folders a
module's build script names for its `main` sources with `java.srcDirs` or
`kotlin.srcDirs` (`java.srcDirs("java")` beside the script, the folders
`scan` writes into `instrumentation.allowed`), or that a script it applies
with `apply from:` names, nested ones included: Gradle runs such a script
against the module, so its paths are from the module's folder too. It
leaves the test source sets out: `test`, `androidTest` and their per-variant forms (`testDebug`),
`testFixtures`, and Kotlin Multiplatform's `commonTest` and the like. Code
there does not run in the app being measured, so a `Room.databaseBuilder`
in a test is not where the app opens its database.

## What it says when it cannot see

- no manifest with a launcher — "none of the 3 manifests read here declares
  a launcher Activity: app/src/main/AndroidManifest.xml, … — this tree has no
  app entry point to mark", nothing proposed, and `--root` is how to point it
  at the app. A module's manifest is the file its build script names with
  `manifest.srcFile` in `sourceSets.main`, Groovy or Kotlin, where it names
  one: an older Android Studio project keeps it beside the build script.
  Else it is `src/main/AndroidManifest.xml`, and for a Kotlin Multiplatform
  module that applies `com.android.kotlin.multiplatform.library`, in its
  script or through a convention plugin, `src/androidMain/AndroidManifest.xml`,
  where that plugin reads it
- two modules with a launcher (an app and a wear app) — an ambiguity that
  stops the command until `--module` or `project.package` settles it. Where
  `project.package` is the id of both, as a Wear OS app that sets the phone
  app's `applicationId`, the module `scan` reads is read, by `scan`'s rule,
  and a note says that both install as the package, why that one is read,
  and the `--module` that reads the other. Two copies of one module, known
  by the same ids, still stop for `--module`. A module is named as `scan`
  names it: by its path in its own Gradle build, the one `./gradlew` takes
  where that build is, with its folder beside it where that build is not
  the root's. `--module` takes that path or the one from the root
- the launcher declared by a library — the modules are the ones `scan` reads
  as the app: an application module, with the launcher of a library it
  depends on, where the library's manifest declares it and the application's
  does not. `--module` names the application, `project.package` matches the
  application's ids, and the ambiguity lists the applications, each with the
  library its launcher comes from. The Application class is read from the
  merged manifest: the application's own first, then the library's. A
  `--module` that names the library says so and lists the applications.
  A module is an application or a library by the Android plugin its script
  applies: by id, by version catalog alias, by a constant of the build code
  (`id(SomePlugins.Library.android)`, the constant read by the objects it is
  nested in), or through a convention plugin of the build
- two launcher activities in one manifest — the same stop, since `--module`
  chooses between modules and not between the entry points of one; the
  proposals are for the first, to mark by hand. An `<activity-alias>` is its
  `targetActivity`, not a second activity, and an `<activity … />` that
  closes itself has no intent-filter to be the launcher with
- the launcher Activity does not override `onCreate` — said, with the base
  class it inherits from, because the override may live there
- a launcher that only forwards — a splash or a trampoline that starts
  another Activity with an `Intent` naming its class and calls `finish()`,
  or a gate that does so on a condition (the sign-in screen when signed
  out). The Activity it starts, one a manifest declares, is proposed beside
  the launcher: its `onCreate` and its `setContent` or `setContentView`,
  with markers that carry its name (`AGENTTMP_activity_oncreate_MainActivity`),
  and a note says the launcher forwards to it; its rows come after the
  launcher's, in the order the launcher starts the Activities, and its
  rows to mark by hand, such as `setContentView`, come after every other
  row, so they do not push the app's own rows past the cap. The Intent may
  name the class by a class literal or by a
  string — `setClassName(this, "com.example.app.MainActivity")`,
  `ComponentName(this, MAIN)` — written in place or kept in a constant of
  the launcher's file or one it imports. At most the first three places
  that start an Activity are proposed, where one call that picks between
  two (`if (tv) TV_MAIN else MAIN`) is one place; the note names the rest.
  A place in a branch that tests the Intent's action for a value other
  than `ACTION_MAIN` (`if (Intent.ACTION_SEARCH == intent.action)`, a
  `when (intent.action)` branch) is left out, and a note names the test: a
  launch from the icon comes with `ACTION_MAIN` and does not take that
  branch. A branch on anything else — a build flag, `if (tv)`, an extra —
  stays. A launcher that opens another
  screen on a click and stays has no `finish()`, and is read as before
- the Application class is not in the manifest, or neither it nor a base
  class of this project's own overrides `onCreate` — said, with what runs at
  `bindApplication` all the same: the Application's constructor, the
  ContentProviders and the libraries' initializers, which `app_init` lists.
  When a base class in the project overrides it (`class App : BaseApp()`,
  and `BaseApp` declares `final override fun onCreate()`), that override is
  the row
- an Application class with `@HiltAndroidApp` — a note, no row: the graph is
  generated, its cost sits inside `Application.onCreate`, and there is nothing
  separate to mark
- a block that cannot take a begin/end pair of whole lines — proposed but not
  applicable, with the reason; the cases are under `--apply` below
- a composable, a Room builder, a Koin block — proposed with the reason it
  is not applied mechanically (a call site, a builder chain), and where to
  wrap by hand

The base class is read from the whole declaration. In Kotlin it is the
supertype written with a constructor call, wherever it stands in the list:
in `class App : Injectable, BaseApp()` the base is `BaseApp`, and
`Injectable`, written without a call, is an interface. A class with no
primary constructor writes its base without a call, the same as its
interfaces; then the base is the first of them that the project declares as
a class, and the Activity's note names them all as "one of". In Java the
base comes after `extends`. Type parameters' bounds (`<T : Bound>`,
`<T extends Bound>`), constructor parameters, delegations (`by`),
annotations and comments are skipped. A base declared without a body
(`abstract class Middle : BaseApp()`) has no `onCreate` of its own, so the
walk goes on to `BaseApp`.

Each row carries its source, so the reader sees how firm the ground is. The
output is sorted by kind, then path, then line, and is byte-identical for
the same tree; the rows of an Activity the launcher forwards to are placed
as the item on the forwarding launcher above says. The cap is seven proposals — a skeleton, not a survey — and
the count beyond it is printed.

## `--apply` and `--remove`

`--apply` inserts, at each applicable site, a begin line under the line that
holds the block's `{` and an end line over the line that holds its `}`,
indented like the body. In a function body the end goes in a `finally`, so the
section closes however the body is left — a `return`, a `throw`, an exception
from a callee, or no end at all after a `while (true)`, which in Java would
make a bare end line unreachable and the file stop compiling. A lambda's and a
composable's end go in bare: the Compose compiler refuses a `try` around
composable calls.

```kotlin
override fun onCreate(savedInstanceState: Bundle?) {
    android.os.Trace.beginSection("AGENTTMP_activity_oncreate") // echolot:mark
    try { // echolot:mark
    super.onCreate(savedInstanceState)
    setContent {
        android.os.Trace.beginSection("AGENTTMP_set_content") // echolot:mark
        AppTheme { AppNavHost() }
        android.os.Trace.endSection() // echolot:mark
    }
    } finally { android.os.Trace.endSection() } // echolot:mark
}
```

`android.os.Trace` is the framework's, so no dependency is added; every
inserted line ends with `// echolot:mark`; Java gets a semicolon. Each one is
a whole line put in between two of the file's own, ending the way the line
above it ends, and nothing else in the file changes — a CRLF file stays CRLF.
`--remove` deletes exactly those lines under `--root`, the ones carrying the
tag in the shape `--apply` writes, and gives every file back byte for byte:
the self-check applies, removes and compares, and `tests/test_mark_edits.py`
does the same over generated Kotlin and Java sources, CRLF files among them.
Without `--root`, the root is the project's checkout, as for `analyze`:
`project.root`, else the folder of the project's config — the one `-c` names,
else the nearest `echolot.yml` from here up to the top of the git checkout, so
`mark --remove` from `app/` or a sibling module takes out what `hunt` there
counts — else the current directory.
A line that carries the tag in any other shape has more on it than a marker,
so it stays where it is and `--remove` lists it with its file and line, to be
cleaned by hand; `echolot hunt`, its cleanup check and the page in
`echolot ui` name it the same way until it is gone. Applying twice adds
nothing: a block whose begin and end are
already there is named as marked, and a block around one that is marked still
gets its own pair. `--remove` walks every source file under `--root`, the ones
outside a `src/` too, since `--from-anr` marks wherever a frame was placed. A
file that will not take the write is named and the run goes on. Braces are matched on a view of
the file with strings and comments blanked out, so a `}` inside a literal
does not count.

**Markers in C and C++.** Every reader of the markers reads one walk: every
Kotlin, Java, C and C++ file under the root (`.c`, `.cc`, `.cpp`, `.cxx`,
`.h`, `.hh`, `.hpp`, `.hxx`), with `build/` and the like left out —
`--remove`, `echolot hunt` and its cleanup check, the page in `echolot ui`,
`reflect`, and `analyze` holding the traces' names against the code. In an
app whose work sits behind a JNI call, a hunt follows the time into the
native body and puts its last marker there, `ATrace_beginSection("AGENTTMP_…")`
or the project's own tracing wrapper; it is in the library and in the trace
like any other, and a walk of Kotlin and Java alone called it "nowhere in the
code" and the sources clean (#1009). `--apply` writes nothing in C or C++, so
`--remove` deletes nothing there: a native marker has no one shape — a begin
with its end and an `#include`, a wrapper object in a block opened for its
scope — and deleting the line with the name would leave the rest behind.
`--remove` names it with its file and line instead, as it names every marker
added by hand without the tag, in any of the four languages, and `echolot
hunt`, its cleanup check and the verdict's record name them the same way until
they are gone. In C and C++ a literal the compiler joins to more — the next
literal, a macro's argument made a string (`"AGENTTMP_" #x`), a macro — is
read as the fixed start of the names it makes.

That promise decides what is refused. A block is proposed but not applied,
with the reason on its row, when a pair of whole lines cannot go in without
changing a line of the project's:

- **a `return` in a lambda or a composable's body** — its end goes in bare
  and would be skipped on that path;
- **a file in shared Kotlin source**, `src/commonMain` and the other source
  sets but `androidMain` — `android.os.Trace` does not resolve there;
- **a marker longer than 127 characters**, which `Trace.beginSection` throws
  on while recording — a name from a generated class is cut to fit, and a
  prefix that leaves no room is refused;
- **the whole body on one line**, `setContent { AppRoot() }` — there is no
  line between the braces to put anything on;
- **code after the `{`, or before the `}`, on the brace's own line** —
  `setContent { AppTheme {`, `} }` — the new line could only go in by
  splitting that line, and `--remove` deletes lines; it cannot join one back
  together. A comment after the `{` is not code: the begin line goes in under
  it, and the comment stays where it was.

Put the code on a line of its own and run `mark` again, or mark by hand.

### What comes next: the build

`--apply` changes the code and nothing else, and its last line says what
comes next. In launch and command modes `collect` records the build that is
on the phone and builds nothing, so the markers reach a trace only once the
app is built and installed again. The line names the gradle task that does
it, `./gradlew :app:installBenchmark`, where the app module's build script
shows which variant installs as `project.package`. Two or three that do are
named together, since which of them is on the phone is not written anywhere.
The first is the build the config measures, the same task the setup page of
[`echolot ui`](ui.md) names: the build type to measure on first, and of the
flavours, the one a benchmark module runs against
(`missingDimensionStrategy`), then one marked `isDefault`, then the rest by
name. A build that none of the benchmark module's tasks runs against, where
its script turns some of them off, comes after those they do. With more than
three, those of the build type to measure on are named if they are three at
most, and if they are still more, the ones the benchmark module runs against.
With more still, the line names the first of them alone and says it is a
guess: how many builds install as the package, why this one (the flavour
marked `isDefault`, or the first by name), and that `./gradlew :app:tasks
--group install` lists the others. The setup page names the same build in
the same words, unless it knows more: it has a phone, and where the APK there
is one this computer built of one of those builds, it names that one, as no
guess. `mark --apply` asks no phone, and guesses. With none, the line names
the package instead. A
debuggable variant is never named: a debug install would put a build that
runs slower and differently in place of the one measured. A build type that
starts from another with `initWith` installs and is debuggable as that one
is, since AGP copies both along with the rest. Where the app module applies
`androidx.baselineprofile`, in its script or through a convention plugin
the script applies, the plugin's `benchmarkRelease` comes first, and
its `nonMinifiedRelease`, built without R8 to generate profiles, is never
named. A build `scan` reads as unsigned on this computer, whose build type
sets `signingConfig = null`, outright or in one branch of an `if`, or sets
one only inside an `if` with no `else`, or is given none by anything, or
signs with a keystore, a password or an alias
that is not on this computer, is named
with the four `-Pandroid.injected.signing.*` arguments that sign it with
this computer's debug key, and the line says what they are for and what
they assume. They sign with the debug key in place of any key the build
script signs with on this computer, such as an upload key the other branch
of the `if` names: a phone that has the app signed with
another key refuses the build (`INSTALL_FAILED_UPDATE_INCOMPATIBLE`) until
the app is uninstalled, which deletes its data. And they name
`~/.android/debug.keystore` (or the one in `ANDROID_USER_HOME`), which the
first debug build on a computer makes: where it is not there yet, the line
says to build any debug variant once first. AGP makes
no install task for a build that is not signed, so where it comes out
unsigned the task alone is one `./gradlew` does not have, and a phone
installs no APK that is not signed. A build that signs gets no arguments:
they would sign it with another key. The command is the one the setup page
gives, word for word, and `collect` and the report give it the same way.
Where the config names its own, `project.install`, the line and `collect`
name that one instead: it is the command the agent `echolot ui` starts is
told, and `scan` drafts it from the task above.
Where a device is named to record on (`--device` on `collect`,
`runner.device`, which the start page's device tiles write to `local.yml`,
or `ANDROID_SERIAL` in the environment), the command starts with
`ANDROID_SERIAL=<serial>` and says why: Gradle's install task installs on
every connected device unless that names one. With none named, it is as
above.
In gradle mode the
macrobenchmark builds and installs the app, and the line says to record.
`--json` carries the same line as `next`.

A round recorded without that build holds none of the new markers: a hunt
that recorded one found its markers missing, put that down to the trace, and
concluded without the breakdown they were placed for. So `collect` reads the
build on the phone for the code's markers before it records, and stops at one
that lacks any — see
[Collecting](collecting.md#the-build-on-the-phone) — and `analyze` says so at
the top of the report — see
[Analysing](analysing.md#your-own-names-measured-every-time). After
`--remove` it is the other way round: the build on the phone keeps the
markers until it is built again, and `analyze` names those the traces hold
and the code no longer has.

`instrumentation.allowed` from `echolot.yml` is honoured, globs included: each
entry is matched path segment by path segment, so `feature/*/src/main` — the
form `scan` writes — covers every module directly under `feature/`. An entry
is read without a leading `./`, a trailing `/` or a doubled one, so
`./app/src/main` is `app/src/main`, and `.` is the whole project. An empty
list allows every place, for `mark` and for every command that reads it. A site
outside it is still shown (the joint is where it is) but not applied, with the
note to mark the nearest allowed caller instead. A frame from `--from-anr` is
shown the same way rather than left out, and a place to name from `--pools`
says it is outside.

The list `scan` drafts holds the app module and the modules its build puts
into it, read from the build scripts: a project dependency in a
configuration that builds into the app (`implementation`, `api`,
`runtimeOnly`, a flavour's or a build type's form such as
`debugImplementation`, not a test's, not `compileOnly` or an annotation
processor's), by `project(":core")`, by accessor (`projects.core`) or by a
constant of the build code (`project(Modules.CORE)`); one a convention
plugin the module applies adds (`add("implementation", project(":core:ui"))`);
the app's `dynamicFeatures`; and the dependencies of each of those in turn.
A dependency by coordinates, `implementation("com.example:ui")` or a version
catalog's alias, counts where a build the settings include with
`includeBuild` has a module of that group and name, as Gradle substitutes
it; the group is the one its scripts set, else Gradle's default. Other
application modules, programs of the JVM (the `application` plugin), test
modules and modules the app does not depend on are left out, and a note of
`scan`'s names them by why. A glob stands only where every module with
sources it covers is in; otherwise each module that is in has its line.
Of a Kotlin Multiplatform module, the lines are its `src/commonMain` and
`src/androidMain`, the source sets built into the Android app
(`shared/src/commonMain`, `feature/*/src/androidMain`): another target's,
`iosMain` or `desktopMain`, is not in the list, and a site there is shown as
outside it.
A module the app depends on whose sources lie outside its `src/`, in a
folder no build script read here names, has no line: a note of its own
names it, with each `apply from:` of its script that was not read (a path
built from a variable, a URL, a file outside the repository), so that its
folders can be added by hand.
Where the app's dependencies cannot be read, a project named by a path
built in code (`project(":core:$name")`), or no app was found, the draft
holds every module with sources but test modules and build logic, and the
note says why. A dependency on a build outside the repository, or on a
module through a substitution rule of its own, is not read.

The config is the project's: the one `-c` names, else the nearest
`echolot.yml` from the working directory up to the top of the git checkout,
else the one under `--root`. A `-c` that names no file stops `mark` with exit 2, and so
does a config that does not load, except for `--remove`: an empty
`instrumentation.allowed` allows every place, so a mistake elsewhere in the
file must not lift the guard. With no config at all, `mark` says on stderr that
nothing is guarded.

## `--from-anr`: targets from a stack instead of the manifest

```bash
echolot mark --from-anr report.txt
```

Everything above proposes where instrumentation *usually* belongs on a project
that has none. A stack from a freeze is not a guess: it names the methods that
were on the thread when the system gave up, with the file and the line the
compiler wrote into each frame. Everything after the plan is the same code and
the same tag, so `--apply` and `--remove` are unchanged.

A report from a minified build names its frames as R8 did,
`a.b.c(SourceFile:12)`, and none of them is a file of the checkout until the
build's mapping names them back: `--mapping app/build/outputs/mapping/release/mapping.txt`,
or `project.mapping` of the config, as `anr` takes it. Without either, an
empty plan says how many frames read as R8 named them and what names them
back (`--json`: `empty`).

Expect most proposals to be refused, and read the reasons rather than working
around them:

- **the line falls inside another function than the frame names** — another
  build, an inlined function, or the compiler moved it, and bracketing where
  the line landed would name one function and measure another;
- **an expression body** — `fun save(v: String) = …` has no block to
  bracket: rewrite it as a block, or mark the caller;
- **a `return` in the body**, **a body on one line**, and **code sharing a
  line with the `{` or the `}`** — the refusals of `--apply` above;
- **a frame entered through a lambda** — `onCreate$lambda$0`,
  `Repo$refresh$1.invokeSuspend`, javac's `lambda$flush$0`. The lambda often
  runs later than the function that made it, a click listener or a `launch`,
  so a pair around that function would time making it; mark inside the
  lambda by hand;
- **a `suspend fun`** — `beginSection` and `endSection` act on the calling
  thread, and the function can resume on another after a `withContext` or a
  `delay`; mark a stretch with no suspension point by hand;
- **a frame outside `instrumentation.allowed`** — shown and not applied,
  like any site outside; the frame under it may be the allowed caller;
- **most frames landing nowhere** — on a line in no function, inside another
  function (unless the build's mapping named the frames back), or in a file
  that is not here: one sentence naming the build the report came from. The working tree is not that build, and no line number in the
  report means anything until it is.

A minified build's frames are named back first with `project.mapping` from
the config `mark` reads, as `anr` names them
([A minified build](anr.md#a-minified-build)); without it they land nowhere.

See [ANRs](anr.md) for the rest of that path.

## `--pools`: naming the threads instead of marking the work

The other two ways in start from a place in the code — the manifest, or a
stack from a freeze. This one starts from the report:

```
uninstrumented_cpu   pool-7-thread-1   3184 ms   98% of CPU outside slices
```

Nothing in the repository is called `pool-7-thread-1`. The JDK named it, from
the default factory that `Executors.new*`, the pool constructors
(`ThreadPoolExecutor(`) and a bare `Thread(` — or Kotlin's `Thread { … }`,
whose trailing lambda is the Runnable — hand their threads to. A
`ForkJoinPool` and `Executors.newWorkStealingPool()` name theirs
`ForkJoinPool-N-worker-M`, and the row says so. Grepping for the name finds
nothing, and that is where a hunt stalls.

Marking the work is the wrong first move there — you do not know what the work
is, which is the complaint. Naming the pool is cheaper and does not need to
know: one edit where the pool is made covers everything that will ever run on
it, and **every detector already groups by thread name**, so one round turns
the whole report from `pool-7-thread-1` into `cart-queue`. Only then are
markers worth placing, and by then you know where.

```bash
echolot mark --pools --root .
```

```
· app/src/main/java/…/di/RepositoryModule.kt:355   (name it)  [jdk]  Executors.newSingleThreadExecutor
· app/src/main/java/…/di/SchedulerModule.kt:24     (name it)  [jdk]  ThreadPoolExecutor
```

Nothing here is applicable, and the placeholder says so. The tool can find the
site — `Executors.new*` is an exact string like `Room.databaseBuilder(` — and
it cannot write the name: on two real projects a name taken from the
surrounding code came out as `provideproductr`, `onauthenticatio` and
`capacity`, because the enclosing symbol is a Dagger provider or a local
variable while what the pool is *for* is in the call it is passed to.

**At most 15 characters.** Linux truncates a thread's `comm` and the trace
carries what is left — `pool-12-thread-1` arrives as `pool-12-thread-`, and
the main thread of `com.example.myapp` as `m.example.myapp`. `cart-queue`,
not `CartQueueProcessorExecutor`.

A thread that is given a name is not a finding, and neither is a pool whose
factory names its threads. What counts as given:

- a string among `Thread(`'s own arguments — `Thread(r, "io")`,
  `new Thread(r, "io-" + n)`, `Thread("sync")`, `object : Thread("sync")`;
- a second argument of any kind — `Thread(r, name)` in a factory that was
  handed the name — since every constructor of the JDK's that takes two or
  more arguments takes a name, except `(ThreadGroup, Runnable)`;
- a factory built with `ThreadFactoryBuilder().setNameFormat(…)`, or one with
  a `newThread(` of its own;
- a factory that makes its threads with `Thread(` — Kotlin's
  `Executors.newFixedThreadPool(2) { r -> Thread(r, "io") }` passes it
  outside the parentheses. That `Thread(` decides: named, there is no row;
  not, it is the row, since it is where the name goes;
- a `ThreadFactory` handed to `Executors.new*` where it takes one — the
  second argument of `newFixedThreadPool` and `newScheduledThreadPool`, any
  argument of the others — whatever it is: a variable, the project's own
  class. The JDK's default name is then not what the threads get;
- `HandlerThread`, which takes a name as its first argument.

Counting those found fifteen sites on a codebase where four were real.

### `Thread-N` that the JDK did not name

ART names one more kind of thread `Thread-N`: a native thread that C or C++
attaches to the VM without a name. `AttachCurrentThread(&env, nullptr)` gives
the thread a Java peer, the peer gets a made-up name, and ART writes that name
over whatever `pthread_setname_np` set. On an app with a C++ core the hot row
of a map pan was such a row — a Vulkan renderer and the core's workers, eight
threads, 93% of their CPU outside slices — and no Java pool had anything to do
with it:

```
uninstrumented_cpu   Thread-#   8 threads   7803 ms   93.0% of CPU outside slices
```

So `--pools` reads the C and C++ sources too — under any folder, since native
code lives wherever the build says (`src/main/cpp`, `jni/`, a core at the
repository's root) — and lists each attach whose last argument, the
`JavaVMAttachArgs`, is `nullptr`, `NULL` or `0`:

```
· core/src/main/cpp/…/thread_attach.cpp:8        (name it)  [jni]  AttachCurrentThread(…, 0) — a native thread attached with no name reaches the trace as `Thread-N`, …
· core/src/main/java/…/io/Workers.java:18         (name it)  [jdk]  ThreadPoolExecutor — its threads reach the trace as `pool-N-thread-M`, …
```

The name goes into the arguments:

```cpp
JavaVMAttachArgs args{JNI_VERSION_1_6, "render", nullptr};
vm->AttachCurrentThread(&env, &args);
```

Where one function attaches every native thread, it does not know which
thread it is attaching; the name can then be the thread's own, read with
`pthread_getname_np(pthread_self(), …)`, once the code that starts the thread
gives it one. A `Thread-N` row whose slices are native — `queueBuffer`,
`QueuePresentKHR`, a C++ library's own sections — is a thread of this kind,
and `mark` says so in a note: naming the Java threads beside it does not
touch it. When there is no such attach in the C and C++ under the root, the
note says that too — the thread is then attached by a prebuilt library.

The attach rows come first: there are one or two of them, and each names
every thread that attaches through it. After them come the JDK's places, and
after everything the project can write a name into, the places outside
`instrumentation.allowed`.

A place inside a git submodule — a path `.gitmodules` lists, read from the
repository the root is in — is not listed; one note counts them by submodule.
A submodule is another repository checked out at a commit the project pins,
and on one project its perf-test harness and its notifier thread came first
in the list, ahead of the project's own, only because the folder it was
checked out into sorted before the app's.

## The loop it fits into

```
analyze          → the report names system slices and threads; domains is empty
mark --apply     → up to 3 markers at the entry points (Application.onCreate,
                   the launcher's onCreate, setContent), one command, ~1 KB
build, install   → launch and command modes record the build on the phone;
                   the last line of --apply names the task
collect, analyze → the report now says AGENTTMP_set_content 1200 ms self
                   and domains points at MainActivity.kt:69
read one place   → the file the report named — and, if needed, a second,
                   pointed layer of markers inside it by hand
mark --remove    → cleanup, and grep -rn -e AGENTTMP_ -e 'echolot:mark' to confirm
```

The command finds the entry and the first hop; the trace says where the
weight is; the agent opens the one file the trace named. That order is what
`perf-hunter.md` asks for.

## Two things that need no markers at all

- **`androidx.compose.runtime:runtime-tracing`** in the app module puts
  composable names into the trace with no code touched. `mark` says when a
  Compose app is missing it — one whose app module calls `setContent {` or
  declares a `@Composable` in Kotlin — and for such an app it is the first
  thing to add. An app without Compose is not told about it. Java does not
  count: the Compose compiler is a Kotlin plugin, so a Java file never calls
  Compose's `setContent`, and a Views widget's own
  `public void setContent(int title)` with its brace on the next line is a
  method, not a Compose tree. Nor does a Kotlin `fun setContent(…) {`: a
  `fun` or a return type before the name declares it.
- **Callstack sampling** (`runner.sampling`, Perfetto's `linux.perf`) names
  the Java and Kotlin frames on a hot thread from symbols, no instrumentation,
  no naming. The build has to be profileable, and a minified one needs its R8
  mapping as `project.mapping`.
  `uninstrumented_cpu` reads it: a sampled row names what ran in the blind
  spot and the project's method under it, which is where markers go. See
  [Collecting](collecting.md#callstack-sampling).

## Where it will be wrong

Regexes over Kotlin and Java see structure, not semantics. A `BaseActivity`
in a library that owns the real `onCreate`, everything created through a DI
graph with no direct call, generated code, a Flutter or React Native shell —
`mark` will find the entry, say what it cannot follow, and stop. That is the
intended failure: three markers and an honest note beat seven guesses. From
there the trace leads, one hop at a time.

`--pools` reads the call and nothing after it. A name set once the thread
exists — `Thread(r).apply { name = "io" }`, `t.setName("io")` — is not seen,
and that thread is listed anyway; a `Thread(group, runnable)` has two
arguments and is taken for named when it is not. A factory handed to a pool
constructor (`ThreadPoolExecutor(…)`) is not looked for, and that pool is
listed as `pool-N-thread-M`.

The JNI rows read the attach call and nothing before it: a
`JavaVMAttachArgs` passed by name is taken for named, even when its `name`
is null, and a library that attaches its threads from a prebuilt `.so` has
no source here to list. A Kotlin call to a Views method of the project's own
named `setContent`, with a trailing lambda — `dialog.setContent(layout) { … }`
— still reads as Compose's.
