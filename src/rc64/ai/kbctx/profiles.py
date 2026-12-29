"""The context profiles: what each kind of AI work item is sent (KB-ENRICHMENT section 8).

One row per profile. Changing a row changes the golden packets, never the builder.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    name: str
    addresses: str  # which address entries are sent: all | written | none
    full_when: str  # use | written_chip | vic_layout | base | never
    rom: bool = True  # ROM entry points
    vectors: bool = True  # the routine a written vector points to
    opcodes: bool = True
    topics: str | None = "summary"  # summary | how_it_works | None
    banking: bool = False  # the banking configurations in use
    both_tables: bool = False  # claim_verifier: both direction bit tables


def _scan(name: str) -> Profile:
    return Profile(name, "written", "never", opcodes=False, topics=None)


def _data(name: str) -> Profile:
    return Profile(name, "all", "vic_layout", rom=False, vectors=False, opcodes=False)


def _concept(name: str, topics: str = "summary") -> Profile:
    return Profile(
        name, "none", "never", rom=False, vectors=False, opcodes=False, topics=topics, banking=True
    )


PROFILES: dict[str, Profile] = {
    p.name: p
    for p in (
        _scan("scan_indirect"),
        _scan("scan_islands"),
        _data("scan_data"),
        _data("scan_formats"),
        Profile("claim_verifier", "all", "use", banking=True, both_tables=True),
        Profile("routine_purpose", "all", "written_chip"),
        Profile("routine_comments", "all", "use"),
        _data("data_labels"),
        _concept("architect"),
        _concept("module_split"),
        _concept("terminology"),
        _concept("tidy"),
        _concept("doc_writer", "how_it_works"),
        Profile("debug", "all", "base", banking=True),
    )
}
VIC_LAYOUT = ("c64:D011", "c64:D016", "c64:D018", "c64:DD00")


def get(name: str) -> Profile:
    if name not in PROFILES:
        raise ValueError(f"unknown profile {name!r}; profiles: {', '.join(PROFILES)}")
    return PROFILES[name]
