"""The ordered pass registry per stage (PLAN 2.4a). No directory scanning, no priorities.

`needs` must be produced by an earlier pass; `uses` may point anywhere (feedback). Stub passes
are registered with their final contract and produce nothing yet.
"""

from __future__ import annotations

from rc64.analyze.base import Pass, StubPass
from rc64.analyze.code.address_tables import AddressTables
from rc64.analyze.code.basic import Basic
from rc64.analyze.code.entries import Entries
from rc64.analyze.code.idioms import Idioms
from rc64.analyze.code.routines import Routines
from rc64.analyze.code.signatures import Signatures
from rc64.analyze.code.stack_entries import StackEntries
from rc64.analyze.code.walk import Walk
from rc64.analyze.data.counters import CounterRanges
from rc64.analyze.data.record_arrays import RecordArrays
from rc64.analyze.data.streams import StreamWalk
from rc64.analyze.data.vic_layout import VicLayout
from rc64.analyze.finish.address_bytes import AddressBytes
from rc64.analyze.finish.call_args import CallArgs
from rc64.analyze.finish.cell_profiles import CellProfiles
from rc64.analyze.finish.earlier_stage import EarlierStage
from rc64.analyze.finish.index_sets import IndexSets
from rc64.analyze.finish.integrity import Integrity
from rc64.analyze.finish.known_algorithms import KnownAlgorithms
from rc64.analyze.finish.labels import Labels
from rc64.analyze.finish.layouts import Layouts
from rc64.analyze.finish.migration import SemanticsMigration
from rc64.analyze.finish.notes import Notes
from rc64.analyze.finish.part_loads import PartLoads
from rc64.analyze.finish.placement import Placement
from rc64.analyze.finish.program_digest import ProgramDigest
from rc64.analyze.finish.routine_context import RoutineContext
from rc64.analyze.finish.routine_shapes import RoutineShapes
from rc64.analyze.finish.run_profile import RunProfile
from rc64.analyze.finish.stream_languages import StreamLanguages
from rc64.analyze.finish.table_formulas import TableFormulas
from rc64.analyze.finish.text_values import TextValues
from rc64.analyze.load.passes import PASSES as LOAD_PASSES
from rc64.analyze.proposals import Proposals
from rc64.analyze.resolve import Resolve
from rc64.analyze.split.bitmap import SplitBitmap
from rc64.analyze.split.charset import SplitCharset
from rc64.analyze.split.music import SplitMusic
from rc64.analyze.split.packed import SplitPacked
from rc64.analyze.split.screen import SplitScreen
from rc64.analyze.split.sprites import SplitSprites
from rc64.analyze.split.tables import SplitTables
from rc64.analyze.split.text import SplitText
from rc64.analyze.state.irq_model import IrqModel


def _stub(
    name: str,
    needs: set[str],
    produces: set[str],
    stage: str = "analysis",
    uses: set[str] | None = None,
) -> Pass:
    cls = type(
        f"Stub_{name}",
        (StubPass,),
        {
            "name": name,
            "stage": stage,
            "needs": frozenset(needs),
            "uses": frozenset(uses or set()),
            "produces": frozenset(produces),
        },
    )
    return cls()  # type: ignore[no-any-return]


def _optional(module: str, cls: str) -> Pass | None:
    """A pass whose module may not exist yet in this build."""
    import importlib

    try:
        mod = importlib.import_module(module)
    except ModuleNotFoundError:
        return None
    return getattr(mod, cls)()  # type: ignore[no-any-return]


def stages() -> dict[str, list[Pass]]:
    def real_or_stub(
        module: str,
        cls: str,
        name: str,
        needs: set[str],
        produces: set[str],
        uses: set[str] | None = None,
        stage: str = "analysis",
    ) -> Pass:
        p = _optional(module, cls)
        return p if p is not None else _stub(name, needs, produces, stage, uses)

    analysis: list[Pass] = [
        Basic(),
        StackEntries(),
        Entries(),
        Walk(),
        Routines(),
        real_or_stub(
            "rc64.analyze.state.propagation",
            "StatePropagation",
            "state_propagation",
            {"block", "edge", "routine", "scc", "seed_state"},
            {
                "state",
                "entry_state",
                "summary",
                "infeasible",
                "state_port",
                "rts_target",
                "call_return",
            },
        ),
        real_or_stub(
            "rc64.analyze.state.windows",
            "RamWindows",
            "ram_windows",
            {"state_port", "seed_state", "region_class"},
            {"ram_window"},
        ),
        real_or_stub(
            "rc64.analyze.data.xrefs",
            "Xrefs",
            "xrefs",
            {"ins", "state", "block", "routine"},
            {"xref", "compare"},
        ),
        CounterRanges(),
        real_or_stub(
            "rc64.analyze.data.loops",
            "Loops",
            "loops",
            {"block", "edge", "xref"},
            {"loop", "index_range"},
        ),
        real_or_stub(
            "rc64.analyze.data.pointers",
            "Pointers",
            "pointers",
            {"xref", "state"},
            {"pointer", "imm_link"},
        ),
        real_or_stub(
            "rc64.analyze.data.accessors",
            "Accessors",
            "accessors",
            {"xref", "pointer", "loop"},
            {"accessor", "pointer_store", "pointer_read"},
        ),
        RecordArrays(),
        real_or_stub(
            "rc64.analyze.data.copy_fill",
            "CopyFill",
            "copy_fill",
            {"loop", "pointer", "xref"},
            {"copy", "fill", "address_region"},
        ),
        real_or_stub(
            "rc64.analyze.vectors",
            "VectorTracking",
            "vector_tracking",
            {"xref", "pointer", "accessor", "state"},
            {"vector_cell", "vector_value", "dispatch_table", "handler_root"},
        ),
        IrqModel(),
        real_or_stub(
            "rc64.analyze.code.smc",
            "Smc",
            "smc",
            {"xref", "ins"},
            {"patched_ins", "generated_region"},
        ),
        real_or_stub(
            "rc64.analyze.code.branch_patch",
            "BranchPatch",
            "branch_patch",
            {"patched_ins", "state", "ins"},
            {"branch_value", "opcode_value"},
        ),
        VicLayout(),
        real_or_stub(
            "rc64.analyze.data.memory_roles",
            "MemoryRoles",
            "memory_roles",
            {"xref", "state"},
            {"role"},
        ),
        real_or_stub(
            "rc64.analyze.data.sinks", "Sinks", "sinks", {"xref", "role", "state"}, {"sink"}
        ),
        Signatures(),
        Idioms(),
        StreamWalk(),
        real_or_stub(
            "rc64.analyze.code.islands",
            "Islands",
            "islands",
            {"ins", "block", "xref"},
            {"island"},
            uses={"object"},
        ),
        AddressTables(),
        real_or_stub(
            "rc64.analyze.code.island_refs",
            "IslandRefs",
            "island_refs",
            {"island", "image", "seed_state"},
            {"island_ref", "dead_code_class", "island_promotion"},
        ),
        real_or_stub(
            "rc64.analyze.data.detectors",
            "Detectors",
            "detectors",
            {"image", "accessor", "sink"},
            {"cand"},
            uses={"object"},
        ),
        # the splitters (PLUGINS 2.D), in value order; each reads evidence, never `object`
        SplitSprites(),
        SplitText(),
        SplitCharset(),
        SplitTables(),
        SplitMusic(),
        SplitScreen(),
        SplitBitmap(),
        SplitPacked(),
        proposals := Proposals(),
        Resolve(),
    ]
    # `proposals` re-checks when anything it may cite changes: it uses every record type of the
    # load and analysis stages that it does not already need
    Proposals.uses = frozenset(
        t
        for p in [*LOAD_PASSES, *analysis]
        for t in p.all_produces()
        if t not in proposals.needs and t not in proposals.all_produces()
    )
    finish: list[Pass] = [
        real_or_stub(
            "rc64.analyze.finish.cell_classes",
            "CellClasses",
            "cell_classes",
            {"object"},
            {"cell_class"},
            stage="finish",
        ),
        SemanticsMigration(),
        AddressBytes(),
        Placement(),
        Labels(),
        Layouts(),
        TableFormulas(),
        TextValues(),
        RoutineContext(),
        RoutineShapes(),
        RunProfile(),
        CellProfiles(),
        KnownAlgorithms(),
        CallArgs(),
        IndexSets(),
        StreamLanguages(),
        real_or_stub(
            "rc64.analyze.finish.annotate",
            "Annotate",
            "annotate",
            {"object", "label", "role"},
            {"annotation", "reg_write"},
            stage="finish",
        ),
        Notes(),
        PartLoads(),
        EarlierStage(),
        real_or_stub(
            "rc64.analyze.finish.extent",
            "Extent",
            "extent",
            {"object", "region_class", "seed_state"},
            {"extent", "keep_set"},
            stage="finish",
        ),
        ProgramDigest(),
        Integrity(),
    ]
    return {"load": list(LOAD_PASSES), "analysis": analysis, "finish": finish}
