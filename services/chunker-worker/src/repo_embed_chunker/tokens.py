"""Token estimation for chunk-size policy (spec §7.2).

``chunking.max_tokens`` is unset by default; when set, chunk boundaries are
measured with a ``TokenCounter``. The default heuristic (≈4 characters per
token) is deliberately simple and replaceable — swap in a model-aligned
tokenizer if measurements show it matters for retrieval quality.
"""
from __future__ import annotations

import math
from typing import Protocol


class TokenCounter(Protocol):
    def count(self, text: str) -> int: ...


class HeuristicTokenCounter:
    def __init__(self, chars_per_token: float = 4.0):
        self._chars_per_token = chars_per_token

    def count(self, text: str) -> int:
        if not text:
            return 0
        return max(1, math.ceil(len(text) / self._chars_per_token))
