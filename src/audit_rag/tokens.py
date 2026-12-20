"""Подсчёт токенов ответа. Оценка сверху, чтобы потолок 8000 не превышался."""

from __future__ import annotations

import re

_TOKEN_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)


def count_tokens(text: str) -> int:
    if not text:
        return 0
    pieces = _TOKEN_RE.findall(text)
    # Русский текст часто режется мельче слов, поэтому берём большую из двух оценок.
    by_chars = (len(text) + 3) // 4
    return max(len(pieces), by_chars)


def fit_text(text: str, budget: int) -> tuple[str, bool]:
    """Обрезает текст по бюджету токенов. Возвращает текст и признак обрезки."""
    if count_tokens(text) <= budget:
        return text, False
    if budget <= 0:
        return "", True
    lo, hi = 0, len(text)
    best = ""
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = text[:mid].rstrip()
        if count_tokens(candidate) <= budget:
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    return best, True
