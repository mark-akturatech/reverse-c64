"""What a run saw a layout store give, where the state does not know it.

A run's value is a sample: it says that the store gave it, not that the store gives nothing
else. So it is used only at a store the run executed, as layouts beside the static ones (the
unknown layout stays), at the run's authority: `inferred` from the machine recorder.
"""

from __future__ import annotations

from collections.abc import Callable

from rc64.analyze import hwfields as hw
from rc64.analyze import trace_use
from rc64.analyze.base import StoreView
from rc64.analyze.util import decoder
from rc64.cpu.domain_abstract import AV
from rc64.cpu.state import AState
from rc64.store.records import weakest

# the register a plain store gives (`trace_value` names them)
STORES = {"sta": "a", "stx": "x", "sty": "y"}


def seen(
    view: StoreView,
    values: dict[tuple[int, int], list[hw.Pair]],
    stores: dict[int, list[tuple[AV, AV, AState]]],
    texts: dict[tuple[int, int], tuple[str, str]],
    trim: Callable[[int, list[hw.Pair]], list[hw.Pair]],
) -> dict[tuple[int, int], tuple[str, list[hw.Pair]]]:
    """(store site, register) -> (authority, the values a run saw the store give) for a plain
    absolute `STA`/`STX`/`STY` whose static values (`values`) have unknown bits the layout
    reads (`trim`); `texts` gets
    the values seen, as text, and their authority. A run's value the static value excludes is
    a contradiction (`state_propagation` reports it) and gives nothing."""
    ran = trace_use.values(view)
    if not ran:
        return {}
    more = trace_use.values_simulated(view)
    dec = decoder(view)
    out: dict[tuple[int, int], tuple[str, list[hw.Pair]]] = {}
    for (site, r), ps in sorted(values.items()):
        if not any(m for _v, m in trim(r, ps)) or site not in ran:
            continue
        ins = dec.at(site)
        reg = STORES.get(ins.mnemonic)
        if reg is None or ins.mode != "abs" or int(ins.operand or 0) != r:
            continue
        got: list[hw.Pair] = []
        said: list[str] = []
        auth = ""
        for src, by in ((ran.get(site), None), (more.get(site), "inferred")):
            if src is None or reg not in src[0]:
                continue
            obs = src[0][reg]
            if any(trace_use.check(v, obs) for _a, v, _p in stores.get(site, [])):
                break
            got += hw.pairs(trace_use.seen_value(obs), 16)
            said.append(str(trace_use.seen_value(obs)))
            auth = weakest(by or src[1].authority, *([auth] if auth else []))
        else:
            if got:
                out[site, r] = (auth, got)
                texts[site, r] = (", ".join(said), auth)
    return out
