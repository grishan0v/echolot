"""The Russian docs call a marker in code «метка», as the pages do (#1665).

They said «маркер» while the pages said «метка», and «временная метка» reads
as a timestamp in Russian: the agent's own are «метки агента».
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.support import check

RU = Path(__file__).resolve().parent.parent / "docs" / "ru"
WORDS = re.compile(r"(?i)маркер\w*|временн\w*\s+метк\w*")


def test_the_russian_docs_say_metka_never_marker():
    found = [f"{page.relative_to(RU)}:{text[:m.start()].count(chr(10)) + 1}: {m.group(0)}"
             for page in sorted(RU.rglob("*.md")) for text in [page.read_text(encoding="utf-8")]
             for m in WORDS.finditer(text)]
    check("no «маркер» and no «временная метка» under docs/ru", not found, found)
