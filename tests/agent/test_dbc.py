import random
from pathlib import Path

import pytest
from comma_telemetry_agent.dbc import Signal, load_dbc, parse_dbc

LIGHTNING_DBC = Path(__file__).resolve().parents[2] / "agent/profiles/dbc/ford_f150_lightning.dbc"

SAMPLE = """
BO_ 588 Battery_Traction_4_FD1: 8 XXX
 SG_ BattTracSoc_Pc_Dsply : 55|8@0+ (0.5,0) [0|127.5] "%" XXX
 SG_ HvChrgr_D_Stat : 58|3@0+ (1,0) [0|7] "" XXX

BO_ 123 Battery_Traction_Current_FD1: 8 XXX
 SG_ BattTrac2_I_Actl : 4|14@0- (0.1,0) [-819.2|819.1] "A" XXX

VAL_ 588 HvChrgr_D_Stat 1 "One" 0 "Zero";
"""


def test_parse_messages_signals_and_labels():
    dbc = parse_dbc(SAMPLE)
    assert set(dbc.by_name) == {"Battery_Traction_4_FD1", "Battery_Traction_Current_FD1"}
    assert dbc.by_address[588].signals["BattTracSoc_Pc_Dsply"].factor == 0.5
    assert dbc.value_labels[(588, "HvChrgr_D_Stat")] == {1: "One", 0: "Zero"}


def test_big_endian_whole_byte():
    signal = parse_dbc(SAMPLE).by_address[588].signals["BattTracSoc_Pc_Dsply"]
    data = bytes([0, 0, 0, 0, 0, 0, 143, 0])
    assert signal.decode(data) == 71.5


def test_big_endian_signed_across_bytes():
    # -10.0 A is raw -100, which is 0x3F9C in 14 bits: 11111 11001110 0
    signal = parse_dbc(SAMPLE).by_address[123].signals["BattTrac2_I_Actl"]
    assert signal.decode(bytes([0x1F, 0xCE, 0x00, 0, 0, 0, 0, 0])) == pytest.approx(-10.0)
    assert signal.decode(bytes([0x00, 0x32, 0x00, 0, 0, 0, 0, 0])) == pytest.approx(10.0)


def test_little_endian():
    signal = Signal("x", start_bit=8, size=16, little_endian=True, signed=False, factor=1, offset=0)
    assert signal.decode(bytes([0, 0x34, 0x12, 0])) == 0x1234


def test_short_frame_returns_none():
    signal = parse_dbc(SAMPLE).by_address[588].signals["BattTracSoc_Pc_Dsply"]
    assert signal.decode(bytes(4)) is None


def test_duplicate_message_is_an_error():
    with pytest.raises(ValueError):
        parse_dbc("BO_ 1 A: 8 X\nBO_ 1 B: 8 X\n")


def test_lightning_dbc_loads():
    dbc = load_dbc(LIGHTNING_DBC)
    assert dbc.by_name["Battery_Traction_4_FD1"].address == 0x24C
    assert dbc.by_name["Battery_Traction_Current_FD1"].address == 0x7B
    assert all(message.signals for message in dbc.by_name.values())


def test_decoder_matches_cantools_on_every_lightning_signal():
    """Cross-check against an independent DBC implementation."""
    cantools = pytest.importorskip("cantools")
    reference = cantools.database.load_file(str(LIGHTNING_DBC))
    ours = load_dbc(LIGHTNING_DBC)
    rng = random.Random(4108)
    checked = 0
    for message in reference.messages:
        mine = ours.by_address[message.frame_id]
        assert set(mine.signals) == {s.name for s in message.signals}
        for _ in range(200):
            data = bytes(rng.getrandbits(8) for _ in range(message.length))
            expected = message.decode(data, decode_choices=False, scaling=True)
            for name, value in expected.items():
                assert mine.signals[name].decode(data) == pytest.approx(value, abs=1e-6), (message.name, name)
                checked += 1
    assert checked > 5000
