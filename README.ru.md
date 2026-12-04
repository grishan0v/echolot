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

echolot объясняет, почему Android-приложение работает медленно. Он записывает
приложение на вашем телефоне, читает запись так, как её читал бы инженер по
производительности, и простыми словами говорит, что заняло время и где это в
коде. Опыт работы с профайлерами для начала не нужен.

- **Находит конкретную строку для исправления.** От медленного экрана до файла и строки с цифрами, которые это подтверждают.
- **Один и тот же ответ при каждом запуске.** Зафиксированная версия `trace_processor`: один и тот же трейс всегда даёт одинаковый отчёт.
- **Не требует кода трассировки.** Работает с приложениями вообще без вызовов `trace {}`; при необходимости сам расставляет временные маркеры.
- **Работает с вашим агентом.** Плагин для Claude Code, Codex и Cursor; любой другой агент — через `echolot guide`.

## Установка и страница

```bash
pipx install echolot
cd path/to/your/android/app
echolot ui
```

`echolot ui` запускает небольшой сервер на вашем компьютере и открывает его
страницу в браузере. Нужны Python 3.10 или новее, `adb` в `PATH` и телефон с
включённой отладкой по USB. Полный список, вместе с тем, что скачивает первый
запуск, — в [Сборе трейсов](https://grishan0v.github.io/echolot/ru/collecting/).

## Страница шаг за шагом

Снимки экрана сделаны на [AntennaPod](https://github.com/AntennaPod/AntennaPod),
подкаст-приложении с открытым кодом, на Samsung Galaxy A51.

### 1. Всё ли готово

<p>
  <img alt="Стартовая страница: компьютер, телефон и приложение, каждый своей строкой." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ru/ui-ready.png" width="880">
</p>

Стартовая страница начинается с трёх строк: этот компьютер, телефон и
приложение. Зелёная строка — готово. Красная говорит, что мешает и что с этим
сделать, например разрешить отладку по USB на телефоне. Серая — то, что
echolot ещё не проверил: при первом заходе это компьютер, его проверит
настройка. Если подключено несколько устройств, строка телефона показывает
каждое по модели и отмечает то, на котором echolot записывает; нажмите на
другое, чтобы записывать на нём. **Обновить** читает их заново.

### 2. Настройка проекта

<p>
  <img alt="Настройка проекта: приложение и сборка, которую страница будет измерять." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ru/ui-setup.png" width="880">
</p>

В проекте, который echolot ещё не видел, страница спрашивает **Что
проверить?** и предлагает **How the app opens**, как открывается приложение:
от нажатия на иконку до первого экрана. Она называет приложение и сборку, которую будет измерять:
проверьте, что это ваши. **Что записывает «Настроить»** перечисляет все
файлы, а лимит времени необязателен. **Настроить** записывает `echolot.yml` и
запускает самопроверку этого компьютера, она занимает около минуты.

### 3. Проверка приложения на телефоне

<p>
  <img alt="Проверка идёт: третий запуск из пяти записывается, два готовы, два впереди." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ru/ui-check.png" width="880">
</p>

**Проверить приложение** несколько раз запускает приложение на телефоне,
записывает каждый запуск и читает записи. Ещё до нажатия строка рядом с
кнопкой говорит, сколько будет запусков и примерно сколько это займёт. Пока
проверка идёт, страница показывает, какой идёт запуск, и этапы этого
запуска: от закрытия приложения до сохранения трейса. Ваш код не меняется.

### 4. Отчёт

<p>
  <img alt="Отчёт: сколько длится запуск и на что ушло время." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ru/ui-report.png" width="880">
</p>

Отчёт открывается страницей. Его первая строка — ответ: сколько длится
запуск и укладывается ли он в ваш лимит. Под ней каждая проверка, которая
что-то нашла, простыми словами говорит, что она нашла и сколько времени это
заняло. **Подробнее** раскрывает проверку. **Открыть в Perfetto UI** открывает
сам этот момент, с уже загруженной записью.

### 5. Сравнение с прошлым запуском

<p>
  <img alt="Сравнение: стало ли приложение быстрее или медленнее и какие проверки сдвинулись." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ru/ui-compare.png" width="880">
</p>

Измените код, установите новую сборку и нажмите **Проверить снова**. Новый
отчёт сравнивается с предыдущим, и **Сравнение** говорит, стало ли приложение
быстрее или медленнее, на сколько, насколько это надёжно по всем запускам
и какие проверки сдвинулись.

### 6. Агент, когда ответа мало

<p>
  <img alt="Копнуть глубже: три отмеченные проверки и кнопка, которая запускает на них агента." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ru/ui-dig.png" width="880">
</p>

Отчёт говорит, что медленно; агент находит, где это в коде и что изменить.
**Отметьте** проверки, с которых начать, и нажмите **Копнуть глубже**. Страница
запускает ваш собственный Claude Code или Codex на этом компьютере и
показывает его раунды по мере появления. Его ответ тоже открывается
страницей.

Каждая строка и кнопка страницы описана в
[Странице в браузере](https://grishan0v.github.io/echolot/ru/ui/).

## Что он находит

echolot запускает 17 SQL-детекторов по Perfetto-трейсу. Каждый сработавший детектор формирует раздел отчёта. Один из них, `recomposition_causes`, читает только запись с трассировкой рекомпозиций, сделанную для отладки, и в отчёте о любой другой его нет:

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
- `recomposition_causes`: Что заставило приложение перекомпоноваться
- `uninstrumented_cpu`: Слепые зоны: потоки грузят CPU без инструментирования
- `repeated_work`: Одна и та же работа, вызываемая из разных мест

</details>

## Что дальше

- **Командная строка.** `collect`, `analyze` и `compare` без страницы, и в
  каком порядке читать документацию: [первая страница документации](https://grishan0v.github.io/echolot/ru/).
- **Агент.** Плагин для Claude Code, Codex и Cursor и что в нём написать:
  [установка плагина](https://grishan0v.github.io/echolot/ru/agent-layer/#установка-плагина).
- **CI.** Один шаг после бенчмарка сравнивает каждый прогон с последним
  успешным: [В CI](https://grishan0v.github.io/echolot/ru/compare/#в-ci).
- **Отчёт.** Что содержат `report.md` и `report.json`, с целым примером:
  [Анализ](https://grishan0v.github.io/echolot/ru/analysing/).
- **Детекторы.** Что читает каждый и как написать свой:
  [Детекторы](https://grishan0v.github.io/echolot/ru/detectors/).
- **Конфигурация.** `echolot.yml` поле за полем:
  [справочник по конфигу](https://github.com/grishan0v/echolot/blob/main/echolot/claude/skills/echolot/references/config.md);
  три способа записать сценарий: [Сбор трейсов](https://grishan0v.github.io/echolot/ru/collecting/).
- **Детерминизм.** Почему один и тот же трейс всегда даёт один и тот же отчёт
  и как работать офлайн или за прокси: [Детерминизм](https://grishan0v.github.io/echolot/ru/determinism/).

Всё это — на [grishan0v.github.io/echolot/ru/](https://grishan0v.github.io/echolot/ru/), с поиском, или те же
страницы [на GitHub](https://github.com/grishan0v/echolot/tree/main/docs/ru):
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
