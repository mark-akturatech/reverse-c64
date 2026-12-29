"""The binary monitor client against the fake monitor: every command's bytes as the
manual lays them out and its response parsed, events kept apart from responses, an error code,
a timeout, a dropped connection, and commands from two threads each getting their own answer.
"""

from __future__ import annotations

import struct
import threading

import fake_monitor as fm
import pytest
from emulator_trap import no_emulator  # noqa: F401
from fake_monitor import CLOSE, SILENT, FakeMonitor, event, reply

from rc64.trace.vice import monitor as m
from rc64.trace.vice.monitor import Monitor, MonitorClosed, MonitorError, MonitorTimeout


def one(ctype: int, replies: list[fm.Reply]) -> tuple[FakeMonitor, Monitor]:
    fake = FakeMonitor([(ctype, replies)])
    return fake, fake.connect(timeout=2.0)


def sent(fake: FakeMonitor) -> bytes:
    """The body of the one command the fake received (and nothing went wrong on the way)."""
    fake.close()
    assert fake.errors == []
    ((_ctype, body),) = fake.received
    return body


def test_the_frame_is_the_manuals() -> None:
    # the manual's example: a temporary exec checkpoint on $FCE2-$FCE3, request id $1234DEAD
    body = bytes.fromhex("e2fce3fc01010401")
    assert m.frame(0x12, 0x1234DEAD, body).hex() == "020208000000adde341212e2fce3fc01010401"


def test_ping() -> None:
    fake, mon = one(m.PING, [reply(m.PING)])
    mon.ping()
    assert sent(fake) == b""


def test_vice_info() -> None:
    fake, mon = one(m.VICE_INFO, [reply(m.VICE_INFO, bytes([4, 3, 10, 0, 0, 4, 0x39, 0x30, 0, 0]))])
    assert mon.info() == ("3.10.0.0", 0x3039)
    assert sent(fake) == b""


def test_memory_set() -> None:
    fake, mon = one(m.MEM_SET, [reply(m.MEM_SET)])
    mon.memory_set(0xD022, b"\x01\x02\x03", bank=3, as_cpu=True)
    assert sent(fake) == bytes.fromhex("01 22d0 24d0 00 0300 010203".replace(" ", ""))


def test_registers_available_and_get() -> None:
    names = {"A": 0, "X": 1, "Y": 2, "PC": 3, "SP": 4}
    fake = FakeMonitor(
        [
            (m.REGISTERS_AVAILABLE, [reply(m.REGISTERS_AVAILABLE, fm.names_body(names))]),
            (m.REGISTERS_GET, [reply(m.REGISTERS_GET, fm.regs_body({3: 0xE5CF, 0: 0x12}))]),
        ]
    )
    mon = fake.connect()
    assert mon.registers_available() == names
    assert mon.registers() == {3: 0xE5CF, 0: 0x12}
    fake.close()
    assert fake.errors == []
    assert [b for _c, b in fake.received] == [b"\x00", b"\x00"]  # the main CPU's memspace


def test_registers_set() -> None:
    fake, mon = one(m.REGISTERS_SET, [reply(m.REGISTERS_GET, fm.regs_body({3: 0xC000}))])
    assert mon.registers_set({3: 0xC000}) == {3: 0xC000}
    assert sent(fake) == bytes.fromhex("000100030300c0")


def test_memory_get() -> None:
    fake, mon = one(m.MEM_GET, [reply(m.MEM_GET, b"\x03\x00abc")])
    assert mon.memory_get(0x0314, 0x0316) == b"abc"
    # no side effects, start, end (inclusive), main memory, bank 0
    assert sent(fake) == bytes.fromhex("0014031603000000")


def test_memory_get_refuses_a_short_answer_and_all_64k() -> None:
    fake, mon = one(m.MEM_GET, [reply(m.MEM_GET, b"\x02\x00ab")])
    with pytest.raises(MonitorError, match="asked for 3 bytes, got 2"):
        mon.memory_get(0, 2)
    with pytest.raises(MonitorError, match="65,535"):
        mon.memory_get(0, 0xFFFF)
    fake.close()


def test_cpu_history() -> None:
    items = [
        ({3: 0x0810, 0: 1, 1: 2, 2: 3, 4: 0xF6, 5: 0x20}, 0x1_0000_0005, b"\xa9\x07\xea\x00"),
        ({3: 0x0812, 0: 7, 1: 2, 2: 3, 4: 0xF6, 5: 0x20}, 0x1_0000_0007, b"\xea\x00\x00\x00"),
    ]
    fake, mon = one(m.CPU_HISTORY, [reply(m.CPU_HISTORY, fm.history_body(items))])
    ids = {"PC": 3, "A": 0, "X": 1, "Y": 2, "SP": 4}
    assert mon.history(500, ids) == [
        (0x1_0000_0005, 0x0810, 1, 2, 3, 0xF6, b"\xa9\x07\xea\x00"),
        (0x1_0000_0007, 0x0812, 7, 2, 3, 0xF6, b"\xea\x00\x00\x00"),
    ]
    assert sent(fake) == bytes.fromhex("00f4010000")  # main CPU, 500 items


def test_cpu_history_cut_short_is_refused() -> None:
    body = fm.history_body([({3: 0x0810, 0: 1, 1: 2, 2: 3, 4: 0xF6}, 5, b"\xea")])
    with pytest.raises(MonitorError, match="ends inside an item"):
        m.parse_history(body[:-4], {"PC": 3, "A": 0, "X": 1, "Y": 2, "SP": 4})
    with pytest.raises(MonitorError, match="no register with id 9"):
        m.parse_history(body, {"PC": 3, "A": 0, "X": 1, "Y": 2, "SP": 9})


def test_display_get_as_vice_3_10_sends_it() -> None:
    # the header of a live VICE 3.10 response (load-faults): FL counts the 13 bytes from the
    # width to the bits a pixel, the buffer length follows them, then the pixels; the response
    # is 157,265 bytes, sized without the buffer length, so the last 4 pixels are not sent
    head = bytes.fromhex("0d000000f8013801880033004001c8000840660200")
    pixels = bytes(i % 16 for i in range(504 * 312))
    fake, mon = one(m.DISPLAY_GET, [reply(m.DISPLAY_GET, head + pixels[:-4])])
    d = mon.display()
    assert (d.width, d.height, d.inner) == (504, 312, (136, 51, 320, 200))
    assert d.pixels == pixels[:-4] + pixels[-5:-4] * 4
    assert sent(fake) == b"\x01\x00"


def test_display_get_with_a_short_buffer_is_refused() -> None:
    head = bytes.fromhex("0d000000f8013801880033004001c8000840660200")
    fake, mon = one(m.DISPLAY_GET, [reply(m.DISPLAY_GET, head + bytes(100))])
    with pytest.raises(MonitorError, match="fields 13, buffer 157248, 100 bytes sent"):
        mon.display()
    fake.close()


def test_resource_get_and_set() -> None:
    fake = FakeMonitor(
        [
            (m.RESOURCE_GET, [reply(m.RESOURCE_GET, b"\x01\x04" + struct.pack("<i", 4096))]),
            (m.RESOURCE_GET, [reply(m.RESOURCE_GET, b"\x00\x03abc")]),
            (m.RESOURCE_SET, [reply(m.RESOURCE_SET)]),
            (m.RESOURCE_SET, [reply(m.RESOURCE_SET)]),
        ]
    )
    mon = fake.connect()
    assert mon.resource_get("MonitorChisLines") == 4096
    assert mon.resource_get("Name") == "abc"
    mon.resource_set("JoyPort1Device", 37)
    mon.resource_set("Name", "x")
    fake.close()
    assert fake.errors == []
    assert [b for _c, b in fake.received] == [
        b"\x10MonitorChisLines",
        b"\x04Name",
        b"\x01\x0eJoyPort1Device\x04" + struct.pack("<i", 37),
        b"\x00\x04Name\x01x",
    ]


def test_keyboard_feed_and_joyport_set() -> None:
    fake = FakeMonitor(
        [(m.KEYBOARD_FEED, [reply(m.KEYBOARD_FEED)]), (m.JOYPORT_SET, [reply(m.JOYPORT_SET)])]
    )
    mon = fake.connect()
    mon.keyboard_feed(b"RUN\r")
    mon.joyport_set(2, 0x11)
    fake.close()
    assert fake.errors == []
    assert [b for _c, b in fake.received] == [b"\x04RUN\r", bytes.fromhex("02001100")]


def test_advance_then_the_stopped_event() -> None:
    fake, mon = one(
        m.ADVANCE,
        [
            reply(m.ADVANCE),
            event(m.RESUMED, fm.pc_body(0x0810)),
            event(m.REGISTERS_GET, fm.regs_body({3: 0x0900})),
            event(m.STOPPED, fm.pc_body(0x0900)),
        ],
    )
    mon.advance(1000)
    ev = mon.wait_event((m.STOPPED, m.JAM))
    assert (ev.type, ev.pc, ev.request) == (m.STOPPED, 0x0900, m.EVENT_ID)
    assert sent(fake) == bytes.fromhex("00e803")  # do not step over, 1000 instructions
    with pytest.raises(MonitorError, match="65,535"):
        mon.advance(0x10000)


def test_events_before_a_response_are_kept_for_wait_event() -> None:
    # a command sent while the emulator runs: registers and the stopped event come first
    fake, mon = one(
        m.PING,
        [
            event(m.REGISTERS_GET, fm.regs_body({3: 0xE5CF})),
            event(m.STOPPED, fm.pc_body(0xE5CF)),
            reply(m.PING),
        ],
    )
    mon.ping()
    assert [e.type for e in mon.events] == [m.REGISTERS_GET, m.STOPPED]
    assert mon.wait_event((m.STOPPED,)).pc == 0xE5CF
    fake.close()


def test_checkpoint_reset_autostart_undump_exit_quit() -> None:
    info = struct.pack("<IBHHBBBBIIBB", 2, 0, 0x080D, 0x080D, 1, 1, 4, 1, 0, 0, 0, 0)
    fake = FakeMonitor(
        [
            (m.CHECKPOINT_SET, [reply(m.CHECKPOINT_INFO, info)]),
            (m.RESET, [reply(m.RESET)]),
            (m.AUTOSTART, [reply(m.AUTOSTART)]),
            (m.UNDUMP, [reply(m.UNDUMP, fm.pc_body(0x1234))]),
            (m.EXIT, [reply(m.EXIT), event(m.RESUMED, fm.pc_body(0x1234))]),
            (m.BANKS_AVAILABLE, [reply(m.BANKS_AVAILABLE, b"\x01\x00\x06\x01\x00\x03ram")]),
            (m.QUIT, [reply(m.QUIT), CLOSE]),
        ]
    )
    mon = fake.connect()
    assert mon.checkpoint_exec(0x080D) == 2
    mon.reset()
    mon.autostart("/tmp/a.prg")
    assert mon.undump("/tmp/a.vsf") == 0x1234
    mon.exit()
    assert mon.banks_available() == {"ram": 1}
    mon.quit()
    fake.close()
    assert fake.errors == []
    assert [b for _c, b in fake.received] == [
        bytes.fromhex("0d080d0801010401"),  # stop, enabled, exec, temporary
        b"\x00",
        b"\x01\x00\x00\x0a/tmp/a.prg",  # run after loading, file index 0
        b"\x0a/tmp/a.vsf",
        b"",
        b"",
        b"",
    ]


def test_an_error_code_is_named() -> None:
    fake, mon = one(m.RESOURCE_GET, [reply(m.RESOURCE_GET, b"", 0x01)])
    with pytest.raises(MonitorError, match=r"\$51: error \$01 \(the object does not exist\)"):
        mon.resource_get("NoSuchResource")
    fake.close()


def test_a_timeout() -> None:
    fake = FakeMonitor([(m.PING, [SILENT]), (m.PING, [reply(m.PING)])])
    mon = fake.connect()
    with pytest.raises(MonitorTimeout):
        mon.command(m.PING, timeout=0.2)
    with pytest.raises(MonitorTimeout):
        mon.wait_event((m.STOPPED,), timeout=0.1)
    mon.ping()  # the connection is still good
    fake.close()


def test_a_dropped_connection() -> None:
    fake = FakeMonitor([(m.PING, [reply(m.PING)]), (m.CPU_HISTORY, [CLOSE])])
    mon = fake.connect()
    mon.ping()
    with pytest.raises(MonitorClosed):
        mon.history(10, {"PC": 3, "A": 0, "X": 1, "Y": 2, "SP": 4})
    with pytest.raises(MonitorClosed):
        mon.ping()
    fake.close()


def test_a_response_cut_off_mid_frame_is_a_dropped_connection() -> None:
    fake = FakeMonitor(handler=lambda _c, _b: [(m.MEM_GET, 0, False, b"\x10\x00ab"), CLOSE])
    mon = fake.connect()
    # (the fake sends a whole frame; cut it by asking for more than the body holds)
    with pytest.raises(MonitorError):
        mon.memory_get(0, 15)
    with pytest.raises(MonitorClosed):
        mon.ping()
    fake.close()


def test_no_monitor_listening() -> None:
    fake = FakeMonitor()
    port = fake.port
    fake.close()
    with pytest.raises(MonitorTimeout, match="no binary monitor"):
        Monitor.connect(port, wait=0.3)


def test_commands_from_two_threads_each_get_their_answer() -> None:
    def handler(ctype: int, body: bytes) -> list[fm.Reply]:
        assert ctype == m.RESOURCE_GET
        # an event before every answer, and the name echoed as the value
        return [event(m.STOPPED, fm.pc_body(0)), reply(ctype, b"\x00" + body)]

    fake = FakeMonitor(handler=handler)
    mon = fake.connect()
    wrong: list[str] = []

    def ask(tag: str) -> None:
        for i in range(200):
            name = f"{tag}{i}"
            if mon.resource_get(name) != name:
                wrong.append(name)

    threads = [threading.Thread(target=ask, args=(t,)) for t in ("a", "b", "c")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    fake.close()
    assert wrong == [] and len(fake.received) == 600 and fake.errors == []
