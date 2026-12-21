from comma_telemetry_agent.rawlog import HEADER, RawLog


def make():
    lines: list[str] = []
    return RawLog(lines.append, min_interval_s=0.2), lines


def test_first_frame_of_each_address_is_written():
    log, lines = make()
    assert log.add(0, 0x24C, bytes.fromhex("4ba07a159e007203"), now=100.0)
    assert log.add(0, 0x7A, bytes.fromhex("000002a7bc700000"), now=100.004)
    assert lines == [HEADER, "0.000,0,24C,4ba07a159e007203\n", "0.004,0,7A,000002a7bc700000\n"]
    assert log.lines == 2


def test_repeats_are_dropped_and_changes_are_kept():
    log, lines = make()
    log.add(0, 0x100, b"\x01", now=0.0)
    assert not log.add(0, 0x100, b"\x01", now=1.0)      # same payload, however much later
    assert log.add(0, 0x100, b"\x02", now=2.0)
    assert log.add(0, 0x100, b"\x01", now=3.0)          # back to an old value is still a change
    assert [line.split(",")[3].strip() for line in lines[1:]] == ["01", "02", "01"]


def test_a_fast_changing_address_is_thinned():
    log, lines = make()
    # A 100 Hz message whose payload changes every frame, for one second.
    for i in range(100):
        log.add(0, 0x200, bytes([i]), now=i * 0.01)
    assert log.lines == 5


def test_the_same_address_on_another_bus_is_tracked_separately():
    log, _lines = make()
    assert log.add(0, 0x100, b"\x01", now=0.0)
    assert log.add(1, 0x100, b"\x01", now=0.0)


def test_diagnostic_frames_are_always_written():
    log, lines = make()
    reply = bytes.fromhex("0462dd052b000000")
    for i in range(3):
        assert log.add(0, 0x768, reply, now=i * 0.01)
    assert log.lines == 3
    assert lines[-1] == "0.020,0,768,0462dd052b000000\n"
