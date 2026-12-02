<p align="center">
  <img alt="echolot cli, инструмент профилирования Android" src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/echolot-light.png" width="420" height="330">
</p>
<p align="center">
  Превращает огромный Android-трейс в 20 строк фактов, с которыми реально может работать AI-агент.
</p>
<p align="center">
  <a href="https://github.com/grishan0v/echolot/actions/workflows/checks.yml"><img alt="checks" src="https://img.shields.io/github/actions/workflow/status/grishan0v/echolot/checks.yml?branch=main&label=checks&logo=githubactions&logoColor=white"></a>
  <a href="https://pypi.org/project/echolot/"><img alt="PyPI" src="https://img.shields.io/pypi/v/echolot?logo=pypi&logoColor=white"></a>
  <a href="https://pypi.org/project/echolot/"><img alt="Python versions" src="https://img.shields.io/badge/3.10--3.14-blue?logo=python&logoColor=white&label=python"></a>
  <a href="https://github.com/grishan0v/echolot/blob/main/LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-blue"></a>
  <br>
  <a href="https://grishan0v.github.io/echolot/ru/agent-layer/#установка-плагина"><img alt="Claude Code: плагин" src="https://img.shields.io/badge/Claude_Code-plugin-brightgreen?logo=claude&logoColor=white"></a>
  <a href="https://grishan0v.github.io/echolot/ru/agent-layer/#установка-плагина"><img alt="Codex: плагин" src="https://img.shields.io/badge/Codex-plugin-brightgreen"></a>
  <a href="https://grishan0v.github.io/echolot/ru/agent-layer/#установка-плагина"><img alt="Cursor: плагин" src="https://img.shields.io/badge/Cursor-plugin-brightgreen?logo=cursor&logoColor=white"></a>
</p>
<p align="center">
  <a href="https://grishan0v.github.io/echolot/ru/">Документация</a> ·
  <a href="https://github.com/grishan0v/echolot/releases">Релизы</a> ·
  <a href="https://github.com/grishan0v/echolot/blob/main/CONTRIBUTING.md">Участие в разработке</a>
  <br>
  <a href="https://github.com/grishan0v/echolot/blob/main/README.md">English</a> · <b>Русский</b>
</p>
<br>

- **Находит конкретную строку для исправления.** От медленного экрана до файла и строки с цифрами, которые это подтверждают.
- **Один и тот же ответ при каждом запуске.** Зафиксированная версия `trace_processor`: один и тот же трейс всегда даёт одинаковый отчёт.
- **Не требует кода трассировки.** Работает с приложениями вообще без вызовов `trace {}`; при необходимости сам расставляет временные маркеры.
- **Работает с вашим агентом.** Плагин для Claude Code, Codex и Cursor; любой другой агент — через `echolot guide`.

Холодный старт большого Kotlin-приложения, пять повторов с порогами по умолчанию: сработали двенадцать детекторов с 255 строками. `report.json` хранит их все, около 240 КБ, а обзор, который агент читает первым, — около 3,5 КБ. Пятнадцать холодных стартов читаются примерно за девять секунд.

## Быстрый старт

```bash
pipx install echolot
```

Впервые занимаетесь производительностью? Запустите `echolot ui` в своём
проекте: [страница в браузере](https://grishan0v.github.io/echolot/ru/ui/)
настроит его, проверит приложение на телефоне и простыми словами скажет, что
работает медленно.

Затем установите плагин для агента, которым пользуетесь:

```bash
# Claude Code
claude plugin marketplace add grishan0v/echolot
claude plugin install echolot@echolot

# Codex
codex plugin marketplace add grishan0v/echolot
codex plugin add echolot@echolot

# Cursor: копирует плагин в локальную папку, затем перезапустите Cursor
echolot plugin cursor
```

Cursor также подхватывает плагины, установленные и включённые в Claude Code, поэтому если плагин уже установлен в Claude Code, копировать ничего не нужно.

Откройте агента в вашем Android-проекте и опишите проблему:

<p>
  <picture>
    <source media="(max-width: 767px)" srcset="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ru/ask-narrow.svg">
    <img alt="Что написать агенту в зависимости от задачи." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ru/ask-wide.svg" width="880">
  </picture>
</p>

<details>
<summary>Таблица текстом</summary>

- Первый раз в проекте: `/echolot` (настраивает проект: echolot.yml из кода и пробный трейс)
- Холодный старт замедлился: `/echolot почему холодный старт медленный`
- Подтормаживает прокрутка: `/echolot лента дёргается при прокрутке` (нужен сценарий прокрутки в echolot.yml и Android 12+)
- «Приложение не отвечает»: `/echolot приложение зависло, см. anr.txt` (отчёт из Crashlytics, Play Console или dumpsys dropbox)

</details>

С плагином команда вызывается как `/echolot:echolot` в Claude Code, `$echolot` в Codex и `/echolot` в Cursor. Без плагина `echolot init` добавляет `/echolot` в `.claude/` проекта и направляет остальных агентов в `echolot guide`; подробнее см. [Слой агента](https://grishan0v.github.io/echolot/ru/agent-layer/).

## Без агента

```bash
# записать сценарий пять раз и построить отчёт по этим трейсам
echolot collect -c echolot.yml -n 5
echolot analyze .echolot/traces -c echolot.yml

# что изменилось по сравнению с предыдущим отчётом
echolot compare before.json .echolot/out/report.json
```

В CI один шаг после бенчмарка анализирует его трейсы и сравнивает их с отчётом последнего успешного прогона:

```yaml
- uses: grishan0v/echolot@v0.21.0
  with:
    traces: app/benchmark/build/outputs/**/StartupBenchmark_startup_iter*.perfetto-trace
```

## Что он находит

echolot запускает 16 SQL-детекторов по Perfetto-трейсу. Каждый сработавший детектор формирует раздел отчёта:

<p>
  <picture>
    <source media="(max-width: 767px)" srcset="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ru/detectors-narrow.svg">
    <img alt="Детекторы и что находит каждый из них." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ru/detectors-wide.svg" width="880">
  </picture>
</p>

<details>
<summary>Таблица текстом</summary>

- `main_thread_block`: На что главный поток потратил время
- `main_thread_outlier`: Единичные срабатывания намного дольше обычного
- `app_init`: Что запускалось после Application и до первой Activity
- `anr_risk`: Отрезки, где главный поток не возвращался в очередь
- `anr`: ANR, которые система зафиксировала в этом трейсе
- `monitor_contention`: Конкуренция за мониторы (блокировки)
- `binder_txn`: Долгие binder-транзакции
- `io_wait`: Потоки, усыплённые ядром в ожидании диска
- `runnable_starvation`: Вытеснение CPU (готов к работе, но не выполняется)
- `main_thread_waits`: Ожидания главного потока на потоках приложения
- `main_thread_kernel_waits`: Главный поток, удержанный в ядре потоками приложения
- `gc_pressure`: Нагрузка от сборщика мусора (GC)
- `frame_jank`: Кадры, не уложившиеся в дедлайн
- `composables`: Composable-функции приложения по времени композиции
- `uninstrumented_cpu`: Слепые зоны: потоки грузят CPU без инструментирования
- `repeated_work`: Одна и та же работа, вызываемая из разных мест

</details>

## Что вы получаете

`report.md` для человека и `report.json` для агента в каталоге `.echolot/out/`.
Агент читает его через `echolot report`: обзор по строке на детектор, а строки каждого детектора — одной командой, по медиане, умноженной на долю повторов, которые их нашли. Повторы набора читаются параллельно, каждый в своём trace_processor. `echolot analyze --html` создаёт `report.html`: тот же отчёт простым языком в виде одного автономного файла, который открывается прямо с диска. `echolot hunt --show --html` аналогично оформляет расследование: что агент нашёл, где и что поменять.
`echolot compare --html` строит страницу сравнения двух отчётов: стало ли быстрее и какие проверки сдвинулись.
`echolot ui` открывает локальную веб-страницу со статусом готовности окружения, кнопкой для записи и анализа приложения, отчётами и ответами агента.
В проекте без конфигурации он сам создаст начальную конфигурацию для запуска приложения.
Со страницы отчёта он запускает ваш собственный Claude Code или Codex на отмеченных проверках и показывает его раунды по мере появления.

<details>
<summary><b>Пример отчёта</b></summary>

```markdown
# Marker Report

Runs: **5**, numbers are medians across them
Traces: `coldStart_iter000`, `coldStart_iter001`, `coldStart_iter002`, `coldStart_iter003`, `coldStart_iter004`
Scenario: `coldStart`
Process: `com.example.app` (pid 12903 in `coldStart_iter000`, the first of 5)
Scenario window: **1136.05 ms** (from 1084.25 to 1214.18 across repeats)
Timeline: [the scenario window, 1084.2 ms, in `coldStart_iter000`](https://ui.perfetto.dev/#!/?visStart=10100000000&visEnd=11184250000&startupCommands=%5B%7B%22id%22%3A%22dev.perfetto.PinTracksByRegex%22%2C%22args%22%3A%5B%22%5Ecom%5C%5C.example%5C%5C.app%2012903%24%22%5D%7D%5D). Each link opens Perfetto UI on the moment: open the trace it names there (Open trace file, or drop it on the page) and the view goes to it. On the report's page in `echolot ui` one click opens it with its trace.
Main thread: 40% on a CPU · 1% waiting for a CPU · 9% blocked in the kernel · 5% asleep inside a message · 43% idle at the message queue
Idle at the message queue: **450.0 ms**, from 541.5 ms into the window, after `Choreographer#doFrame #`, until `Choreographer#doFrame #` — the trace does not say what woke it (5/5 runs)
Covered by the findings below: **42%** of the main thread's window, each moment counted once
Startup: cold, **1174 ms** from the launch to the first frame: 42% sleeping · 17% `choreographer_do_frame` · 17% `inflate` · 6% blocked in the kernel · 5% `monitor_contention` · 3% `launch_delay` · 2% `bind_application` · 2% `activity_start`
That is the platform's measure rather than the window: the startup began 38 ms before the window opened, and ended with it.
Device: clock **1478 MHz** (from 1325 to 1574 across repeats), peak 54 °C, 1514 MB free at the low point
Detectors fired: **5 of 16**
> 1 detector(s) did not look, because what they read is not in this window. Their silence says nothing about the app. `composables` — Nothing in the app was composed while this recorded: its process wrote none of the sections the Compose runtime writes, so there are no composables for this check to name. An app that draws with Views has none, and the check does not apply to it.
Config: `/home/you/my-app/echolot.yml` (sha ce502af692b8) · thresholds: built-in defaults

## Markers
_the names `domains` lists and the `AGENTTMP_` ones; medians per run, self time with children subtracted_

| Marker | Runs | N | Self, ms | Total, ms | Max, ms | Threads |
|---|---|---|---|---|---|---|
| collection_load | 5/5 | 1 | 923.8 | 923.8 | 971.63 | (async) |
| collection_mapping | 5/5 | 1 | 96.0 | 118.3 | 132.5 | arch_disk_io_1 |

## Frames that missed their deadline
_the platform classifies every frame itself, and says whose fault it was. The only detector that answers "which frames stuttered" rather than "where did the total go" — and it needs no instrumentation in the app at all._

| Where | Runs | N | Total, ms | Max of any run, ms | Evidence |
|---|---|---|---|---|---|
| App Deadline Missed | 5/5 | 4 | 427.51 | 172.0 | Self Jank · 4 of 19 frames · longest 188.7 ms |

On the timeline: [the longest of `App Deadline Missed`, 188.7 ms, in `coldStart_iter003`](https://ui.perfetto.dev/#!/?visStart=10312249999&visEnd=10500949999)

<sub>detector `frame_jank`, params: {'min_frames': 3, 'min_overrun_ms': 4}</sub>

## Where the main thread spent its time
_measured as SELF time, children subtracted — otherwise one event lands in the report several times at different depths and the agent counts it twice_

| Where | Runs | N | Self, ms | Total, ms | Max of any run, ms | Evidence |
|---|---|---|---|---|---|---|
| inflate | 5/5 | 15 | 222.68 | 241.38 | 86.2 | com.example.app |
| draw | 5/5 | 7 | 120.8 | 120.8 | 38.08 | com.example.app |
| TextLayout:initLayout | 5/5 | 51 | 73.95 | 73.95 | 1.62 | com.example.app |
| Lock contention on a monitor lock (owner tid: #) | 5/5 | 9 | 61.6 | 61.6 | 25.09 | com.example.app |

On the timeline: [the longest of `inflate`, 86.2 ms, in `coldStart_iter001`](https://ui.perfetto.dev/#!/?visStart=10329310000&visEnd=10415510000&startupCommands=%5B%7B%22id%22%3A%22dev.perfetto.PinTracksByRegex%22%2C%22args%22%3A%5B%22%5Ecom%5C%5C.example%5C%5C.app%2012903%24%22%5D%7D%5D) · [the longest of `draw`, 38.1 ms, in `coldStart_iter004`](https://ui.perfetto.dev/#!/?visStart=10299990000&visEnd=10338070000&startupCommands=%5B%7B%22id%22%3A%22dev.perfetto.PinTracksByRegex%22%2C%22args%22%3A%5B%22%5Ecom%5C%5C.example%5C%5C.app%2012903%24%22%5D%7D%5D) · [the longest of `TextLayout:initLayout`, 1.6 ms, in `coldStart_iter004`](https://ui.perfetto.dev/#!/?visStart=10207630000&visEnd=10209250000&startupCommands=%5B%7B%22id%22%3A%22dev.perfetto.PinTracksByRegex%22%2C%22args%22%3A%5B%22%5Ecom%5C%5C.example%5C%5C.app%2012903%24%22%5D%7D%5D)

<sub>detector `main_thread_block`, params: {'min_slice_ms': 16}</sub>

## Single occurrences far longer than the same work usually takes
_the pair to main_thread_block. That one asks where the main thread's time went in total; this one asks which single occurrence was out of line with its own history. A heavy tail hides from every sum._

| Where | Runs | N | Total, ms | Max of any run, ms | Evidence |
|---|---|---|---|---|---|
| inflate | 2/5 | 1 | 86.2 | 86.2 | median 12.1 ms of 15 · worst 7.1× |

On the timeline: [the longest of `inflate`, 86.2 ms, in `coldStart_iter001`](https://ui.perfetto.dev/#!/?visStart=10329310000&visEnd=10415510000&startupCommands=%5B%7B%22id%22%3A%22dev.perfetto.PinTracksByRegex%22%2C%22args%22%3A%5B%22%5Ecom%5C%5C.example%5C%5C.app%2012903%24%22%5D%7D%5D)

<sub>detector `main_thread_outlier`, params: {'factor': 4, 'min_abs_ms': 40, 'min_occurrences': 5}</sub>

## Monitor contention
_ART writes a "Lock contention on ..." slice with the owner's tid — ready-made evidence_

| Where | Threads | Runs | N | Total, ms | Max of any run, ms | In the code | Evidence |
|---|---|---|---|---|---|---|---|
| main | 1 | 5/5 | 9 | 61.6 | 25.09 | owner at StoreRepository.kt:30 · blocked at StoreRepository.kt:61 | monitor contention with owner DefaultDispatcher-worker-3 (12931) at void com.example.app.data.StoreRepository.update(com.example.app.data.Item)(StoreRepository.kt:30) waiters=0 blocking from com.example.app.data.Item com.example.app.data.StoreRepository.find(long)(StoreRepository.kt:61) · owner: running 100% |

On the timeline: [the longest of `main`, 25.1 ms, in `coldStart_iter004`](https://ui.perfetto.dev/#!/?visStart=10272660000&visEnd=10297750000&startupCommands=%5B%7B%22id%22%3A%22dev.perfetto.PinTracksByRegex%22%2C%22args%22%3A%5B%22%5Ecom%5C%5C.example%5C%5C.app%2012903%24%22%5D%7D%5D)

<sub>detector `monitor_contention`, params: {'min_block_ms': 8, 'max_total_ms': 50, 'name_glob': 'Lock contention on a monitor lock*', 'name_glob_alt': 'monitor contention with owner*'}</sub>

## Blind spots: threads burning CPU with no instrumentation
_names a thread that burns CPU with no slice around it. The agent does not guess — it is handed the fact "thread T ran for 340 ms, zero slices". That is exactly where adding trace{} pays off._

| Where | Threads | Runs | N | Total, ms | Instrumented, ms | Evidence |
|---|---|---|---|---|---|---|
| DefaultDispatch | 1 | 5/5 | 0 | 522.09 | 0.0 | 100.0% of CPU outside slices |

<sub>detector `uninstrumented_cpu`, params: {'min_running_ms': 50, 'max_covered_pct': 50}</sub>

**Silent:** anr, anr_risk, app_init, binder_txn, gc_pressure, io_wait, main_thread_kernel_waits, main_thread_waits, repeated_work, runnable_starvation

<sub>trace_processor v59.1</sub>
```

То, что `analyze` выводит в терминал для встроенного демо-приложения: пять холодных стартов несуществующего приложения, сгенерированных кодом.

</details>

## Требования

- Python 3.10 или новее, с `adb` и `curl` в `PATH`
- телефон или эмулятор с включённой отладкой по USB; Android 12+ для `frame_jank`
- git 2.36 или новее для установки плагина в Claude Code

Первая команда, которой нужен `trace_processor`, скачает его один раз: 11–16 МБ с проверкой SHA-256. Для работы офлайн или за прокси см. [Детерминизм](https://grishan0v.github.io/echolot/ru/determinism/).

## Документация

[grishan0v.github.io/echolot/ru/](https://grishan0v.github.io/echolot/ru/), с поиском, или те же страницы [на GitHub](https://github.com/grishan0v/echolot/tree/main/docs/ru):
[Сбор трейсов](https://grishan0v.github.io/echolot/ru/collecting/) ·
[ANR](https://grishan0v.github.io/echolot/ru/anr/) ·
[Маркировка](https://grishan0v.github.io/echolot/ru/mark/) ·
[Страница в браузере](https://grishan0v.github.io/echolot/ru/ui/) ·
[Анализ](https://grishan0v.github.io/echolot/ru/analysing/) ·
[Сравнение](https://grishan0v.github.io/echolot/ru/compare/) ·
[Калибровка](https://grishan0v.github.io/echolot/ru/calibrate/) ·
[Детерминизм](https://grishan0v.github.io/echolot/ru/determinism/) ·
[Слой агента](https://grishan0v.github.io/echolot/ru/agent-layer/) ·
[Приватность](https://grishan0v.github.io/echolot/ru/privacy/) ·
[Условия использования](https://grishan0v.github.io/echolot/ru/terms/) ·
[Детекторы](https://grishan0v.github.io/echolot/ru/detectors/) ·
[Рефлексия](https://grishan0v.github.io/echolot/ru/reflect/)

## Помощь и участие

echolot — альфа-версия, как и указано в его классификаторе на PyPI (`Development Status :: 3 - Alpha`), и он меняется от релиза к релизу: что изменилось в каждом, написано в [Releases](https://github.com/grishan0v/echolot/releases).

- **Вопрос или идея, которая ещё не готова стать issue:** [Обсуждения](https://github.com/grishan0v/echolot/discussions).
- **Ошибка или улучшение:** [issue](https://github.com/grishan0v/echolot/issues) по шаблону. Каждый открытый issue — карточка на [Echolot Roadmap](https://github.com/users/grishan0v/projects/1).
- **Собственное изменение:** [CONTRIBUTING](https://github.com/grishan0v/echolot/blob/main/CONTRIBUTING.md) описывает, как запустить проверки и открыть pull request. Все участники следуют [Кодексу поведения](https://github.com/grishan0v/echolot/blob/main/CODE_OF_CONDUCT.md).
- **Уязвимость:** приватно, как описано в [SECURITY](https://github.com/grishan0v/echolot/blob/main/SECURITY.md), а не в issue.

## Лицензия

[MIT](https://github.com/grishan0v/echolot/blob/main/LICENSE)
