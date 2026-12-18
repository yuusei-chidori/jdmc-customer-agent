"""Blank out phone numbers and email addresses before anything is saved or sent to the agent.

Numbers published in the store's own data (for example the main switchboard) are kept, so a
reviewer can still check them. Everything else that looks like a phone number is replaced.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

PHONE_MASK = "[電話番号]"
EMAIL_MASK = "[メール]"

# 全角の英数字・記号を同じ長さの半角に置き換えて照合する（元の文字の位置を保つ）
_FULL_WIDTH = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}
_FULL_WIDTH.update({ord("ー"): ord("-"), ord("‐"): ord("-"), ord("−"): ord("-")})
_FULL_WIDTH[0x3000] = ord(" ")

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_PHONE = re.compile(r"(?<![0-9])(?:\+81[- ]?|0)[0-9][0-9() -]{6,14}[0-9](?![0-9])")


def _digits(value: str) -> str:
    digits = re.sub(r"[^0-9]", "", value)
    return "0" + digits[2:] if value.startswith("+81") else digits


def published_numbers(data_dir: Path) -> set[str]:
    """Phone numbers that appear in the store's published data, as digits only."""
    numbers: set[str] = set()
    for path in sorted(data_dir.glob("*.json")):
        text = path.read_text(encoding="utf-8").translate(_FULL_WIDTH)
        numbers.update(_digits(match.group()) for match in _PHONE.finditer(text))
    return numbers


class Redactor:
    def __init__(self, allowed_numbers: Iterable[str] = ()) -> None:
        self.allowed = set(allowed_numbers)

    def __call__(self, text: str) -> str:
        normalized = text.translate(_FULL_WIDTH)
        emails = [(match.start(), match.end()) for match in _EMAIL.finditer(normalized)]
        spans = [(start, end, EMAIL_MASK) for start, end in emails]
        for match in _PHONE.finditer(normalized):
            digits = _digits(match.group())
            inside_email = any(s < match.end() and match.start() < e for s, e in emails)
            if 10 <= len(digits) <= 11 and digits not in self.allowed and not inside_email:
                spans.append((match.start(), match.end(), PHONE_MASK))
        result = text
        for start, end, mask in sorted(spans, reverse=True):
            result = result[:start] + mask + result[end:]
        return result
