"""The words of a live answer: what speaks of the reverse itself, or
spells a name the other way, is a finding before the answer is recorded, so the source never has
it. A replay takes the stored answers as they are."""

from __future__ import annotations

from typing import Any

from rc64.ai import answers
from rc64.ai.overview import Finding
from rc64.style import wording


def live(answer: Any) -> list[Finding]:
    if answers.mode() == "replay":
        return []
    return [Finding("wording", at, what) for at, what in wording.in_answer(answer)]
