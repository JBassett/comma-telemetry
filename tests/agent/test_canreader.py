"""The CAN reader samples the bus instead of parsing every frame."""
from types import SimpleNamespace as NS

from comma_telemetry_agent.canreader import SWEEP_EVERY_S, CanReader
from comma_telemetry_agent.profile import load_profile
from comma_telemetry_agent.signals import SignalStore

from .helpers import LIGHTNING, FakeMessaging, pack

PACKET_S = 0.01      # pandad publishes one can packet every 10 ms
POLL_S = 0.5         # the agent loop


class Bus:
    """Feeds a CanReader the traffic a real bus would produce, 10 ms at a time."""

    def __init__(self):
        self.profile = load_profile(LIGHTNING)
        self.store = SignalStore(self.profile)
        self.messaging = FakeMessaging()
        self.reader = CanReader(self.messaging, self.store, bus=0)
        self.now = 0.0
        self.tick = 0
        self.awake = True
        dbc = self.profile.dbc
        self.current = dbc.by_name["Battery_Traction_Current_FD1"]    # 100 Hz
        self.soc = dbc.by_name["Battery_Traction_4_FD1"]              # 10 Hz
        self.energy = dbc.by_name["Battery_Traction_6_FD1"]           # 1 Hz
        self.energy_value = 50.0

    def run(self, seconds: float) -> None:
        polls = round(seconds / POLL_S)
        for _ in range(polls):
            for _ in range(round(POLL_S / PACKET_S)):
                frames = []
                if self.awake:
                    frames.append(NS(address=self.current.address, src=0,
                                     dat=pack(self.current, {"BattTrac2_I_Actl": -29.5})))
                    frames.append(NS(address=0x123, src=0, dat=bytes(8)))              # traffic nobody wants
                    if self.tick % 10 == 0:
                        frames.append(NS(address=self.soc.address, src=0,
                                         dat=pack(self.soc, {"BattTracSoc_Pc_Dsply": 57.0})))
                    if self.tick % 100 == 50:
                        frames.append(NS(address=self.energy.address, src=0,
                                         dat=pack(self.energy, {"BattTrac_E_Remain": self.energy_value})))
                self.messaging.push("can", frames)     # pandad sends a packet even when the bus is silent
                self.tick += 1
            self.now += POLL_S
            self.reader.poll(self.now)


def test_fast_and_slow_signals_are_all_captured():
    bus = Bus()
    bus.run(3.0)
    fresh = bus.store.fresh(bus.now)
    assert fresh["hv_battery.current"] == -29.5           # 100 Hz
    assert fresh["hv_battery.soc_displayed"] == 57.0      # 10 Hz
    assert fresh["hv_battery.energy_remaining"] == 50.0   # 1 Hz, caught by the first sweep


def test_only_a_fraction_of_packets_is_parsed():
    bus = Bus()
    bus.run(120.0)
    reader = bus.reader
    assert reader.packets_seen == 12_000
    assert reader.packets_parsed / reader.packets_seen < 0.25


def test_fast_signals_stay_fresh_between_sweeps():
    bus = Bus()
    bus.run(5.0)
    for _ in range(40):                                   # the next 20 s, checked at every poll
        bus.run(POLL_S)
        fresh = bus.store.fresh(bus.now)
        assert "hv_battery.current" in fresh and "hv_battery.soc_displayed" in fresh


def test_slow_signals_refresh_at_every_sweep():
    bus = Bus()
    bus.run(5.0)
    bus.energy_value = 51.0
    bus.run(SWEEP_EVERY_S + 2.0)
    assert bus.store.fresh(bus.now)["hv_battery.energy_remaining"] == 51.0


def test_a_sleeping_bus_is_reported_and_costs_nothing_to_watch():
    bus = Bus()
    bus.run(3.0)
    assert bus.reader.bus_active(bus.now)
    bus.awake = False
    bus.run(30.0)
    assert not bus.reader.bus_active(bus.now)
    assert "hv_battery.current" not in bus.store.fresh(bus.now)


def test_waking_the_bus_triggers_a_sweep_at_once():
    bus = Bus()
    bus.run(3.0)
    bus.awake = False
    bus.run(27.0)                                         # a scheduled sweep has just come and gone
    bus.awake = True
    bus.energy_value = 52.0
    bus.run(3.5)                                          # well short of the next scheduled sweep
    assert bus.reader.bus_active(bus.now)
    assert bus.store.fresh(bus.now)["hv_battery.energy_remaining"] == 52.0


def test_frames_on_other_buses_are_ignored():
    profile = load_profile(LIGHTNING)
    store = SignalStore(profile)
    messaging = FakeMessaging()
    reader = CanReader(messaging, store, bus=0)
    soc = profile.dbc.by_name["Battery_Traction_4_FD1"]
    messaging.push("can", [NS(address=soc.address, src=2, dat=pack(soc, {"BattTracSoc_Pc_Dsply": 57.0}))])
    reader.poll(1.0)
    assert store.fresh(1.0) == {}
    assert not reader.bus_active(1.0)
