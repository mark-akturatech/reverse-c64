"""The sound proof's VICE side without an emulator: the driver, and
the SID stores and frames `sound.vice.record` folds from a canned CPU history (the driver and a
tune run beforehand on rc64's own machine), which must equal what `sound.machine.run` keeps."""

from __future__ import annotations

import fake_monitor as fm
import pytest
from emulator_trap import no_emulator  # noqa: F401
from fake_monitor import Canned, FakeMonitor
from test_vice_capture import kernal

from conftest import needs_kickass
from rc64.cpu.decode import decode
from rc64.sound import machine, psid, tune, vice
from rc64.trace.vice import capture, monitor

STUB = bytes.fromhex("01080b080a009e32303631000000")  # 10 SYS2061: code from $080D


def test_driver_shape() -> None:
    t = tune.Tune([(0x1000, b"\x60")], [tune.Call(0x1000, 2)], [tune.Call(0x1003)], 1,
                     port=0x35)  # fmt: skip
    code, mark = vice.driver(t, 0x0334)
    mem = bytearray(0x10000)
    mem[0x0334 : 0x0334 + len(code)] = code
    ops, at = [], 0x0334
    while at < 0x0334 + len(code):
        ins = decode(mem.__getitem__, at)
        ops.append((at, ins.info.mnemonic, ins.operand))
        at += ins.length
    assert ops[0][1] == "sei" and ("sta", 0x01) in [(m, o) for _a, m, o in ops]
    assert [(m, o) for _a, m, o in ops if m == "jsr"] == [("jsr", 0x1000), ("jsr", 0x1003)]
    assert mem[mark] == 0xA9 and ops[-1][1] == "jmp"


@needs_kickass
def test_record_folds_the_sid_stores_per_frame() -> None:
    from programs import assemble  # noqa: PLC0415

    prg = assemble("tune_small")
    load = prg[0] | prg[1] << 8
    data = psid.write(load, load, load + 3, prg[2:], songs=2)
    t = tune.export_tune(data, 2, 6)
    t.harness = 0x080D
    code, mark = vice.driver(t, 0x080D)
    image = bytearray(STUB + code)
    image += bytes(load - 0x0801 + 2 - len(image)) + prg[2:]
    canned = bytes(image)
    want = machine.run(tune.Tune(t.segments, t.init, t.play, 6, harness=0x0334), kernal())
    can = Canned(canned, kernal(), 12)
    with FakeMonitor(handler=can) as fake:
        got = vice.record(fake.connect(), t, mark, fm.CYCLES)
    assert got.stop == "" and got.frames == 6
    assert got.writes == want.writes
    assert [f for f, _r, _v in got.writes] == [0, 1, 2, 3, 4, 5, 6]


@pytest.mark.parametrize(("port", "flags", "good"), [(0x37, 0x22, True), (0x17, 0x7A, False)])
def test_every_run_starts_from_power_on(port: int, flags: int, good: bool) -> None:
    # a plain reset keeps the last image in RAM; one that starts itself is no READY. prompt
    names = {**fm.REG_IDS, "01": 56}
    regs = {0: 0, 1: 0, 2: 0, 3: capture.READY_WAIT, 4: 0xF3, 5: flags, 56: port}

    def answer(ctype: int, body: bytes) -> list[fm.Reply]:
        if ctype == monitor.REGISTERS_AVAILABLE:
            return [fm.reply(ctype, fm.names_body(names))]
        if ctype == monitor.BANKS_AVAILABLE:
            return [fm.reply(ctype, fm.banks_body(fm.BANKS))]
        if ctype in (monitor.REGISTERS_GET, monitor.REGISTERS_SET):
            return [fm.reply(monitor.REGISTERS_GET, fm.regs_body(regs))]
        if ctype == monitor.EXIT:
            stop = fm.event(monitor.STOPPED, fm.pc_body(capture.READY_WAIT))
            return [fm.reply(ctype), fm.event(monitor.RESUMED, bytes(2)), stop]
        return [fm.reply(monitor.CHECKPOINT_INFO if ctype == monitor.CHECKPOINT_SET else ctype,
                         bytes(23))]  # fmt: skip

    t = tune.Tune([(0x1000, b"\x60")], [], [tune.Call(0x1000)], 1)
    with fm.FakeMonitor(handler=answer) as fake:
        if good:
            vice.prepare(fake.connect(), t)
        else:
            with pytest.raises(vice.ViceError, match="READY"):
                vice.prepare(fake.connect(), t)
    assert [b for c, b in fake.received if c == monitor.RESET] == [b"\x01"]
    kinds = [c for c, _b in fake.received]
    clear = fake.received[kinds.index(monitor.MEM_SET)][1]
    assert kinds.index(monitor.MEM_SET) < kinds.index(monitor.RESET)
    assert clear[1:5] == bytes.fromhex("04800880") and clear[-5:] == bytes(5)  # `CBM80` gone
