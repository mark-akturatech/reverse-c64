"""A RAM vector the KERNAL jumps through (`$0314-$0333`) holding a KERNAL address names the
ROM, not the RAM under it, even where the program banks the KERNAL out elsewhere:
the walk does not start there, so the bytes the RAM copy would reach stay data."""

from __future__ import annotations

from conftest import needs_kickass
from programs import run_snapshot

pytestmark = needs_kickass


def test_a_kernal_vector_into_the_kernal_is_not_walked_in_ram() -> None:
    r = run_snapshot("vector_into_kernal", port=0x37)
    assert r.gate == "PASS"
    assert r.get("entry:$EA7E") is None
    chars = r.sym("chars")
    assert not [o for o in r.objects_at(chars) if o.data["class"] == "code"]
    assert any(v.data["target"] == "$EA7E" for v in r.of("vector_value"))
