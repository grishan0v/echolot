"""The Russian pages call the agent's markers in code «метки», one word (#1661).

The catalog said «маркер» and «метка» about equally, and the measurement's
anchors are «метка начала/конца измерения». «Временная метка» reads as a
timestamp in Russian: the agent's are «метки агента».
"""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot.pages import dig_page, i18n  # noqa: E402
from tests.support import check  # noqa: E402

RU = Path(__file__).resolve().parent.parent / "echolot" / "pages" / "locales" / "ru.json"


def test_the_russian_catalog_says_metka_never_marker():
    catalog = json.loads(RU.read_text(encoding="utf-8"))
    said = {k: json.dumps(v, ensure_ascii=False) for k, v in catalog.items()}
    check("no «маркер»", not [k for k, v in said.items() if re.search(r"(?i)маркер", v)],
          [k for k, v in said.items() if re.search(r"(?i)маркер", v)])
    check("and no «временная метка», which reads as a timestamp",
          not [k for k, v in said.items() if re.search(r"(?i)временн\w*\s+метк", v)],
          [k for k, v in said.items() if re.search(r"(?i)временн\w*\s+метк", v)])


def _left(code: str, **left) -> str:
    seen = {"left": {"markers": 0, "removable": 0, "files": [], "lines": 0, "kept": [], **left}}
    with i18n.use(code):
        shown = dig_page._left(seen, lambda *a, **k: None)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", shown)).split())


@pytest.mark.parametrize("n, said", [
    (1, "В коде осталась 1 метка агента, в 1 файле."),
    (2, "В коде остались 2 метки агента, в 1 файле."),
    (5, "В коде осталось 5 меток агента, в 1 файле.")])
def test_the_agent_card_with_markers_left_says_metki_agenta(n: int, said: str):
    shown = _left("ru", markers=n, removable=n, files=["app/src/main/StoreRepository.kt"])
    check("said", shown.startswith(said.split(",")[0]), shown)


def test_with_none_left_it_says_whose_they_were():
    shown = _left("ru")
    check("said", shown == "Меток, которые ставил агент, в коде не осталось.", shown)
