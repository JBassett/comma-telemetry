"""Runs the agent loop against a fake openpilot."""
import json
from types import SimpleNamespace as NS

import jsonschema
from comma_telemetry_agent.agent import Agent, fork_name
from comma_telemetry_agent.config import Config
from comma_telemetry_agent.profile import load_profile

from .helpers import LIGHTNING, PROFILES, ROOT, FakeMessaging, FakeSender, load_catalog, pack

SCHEMA = json.loads((ROOT / "schema" / "telemetry-v1.schema.json").read_text())
SERVICES = {"can", "carState", "selfdriveState", "carControl", "deviceState", "peripheralState",
            "gpsLocationExternal", "carParams"}
PARAMS = {"DongleId": "abc123", "GitRemote": "https://github.com/firestar5683/StarPilot.git",
          "GitBranch": "stable", "GitCommit": "ca8a590f00dcafe1234", "Version": "7.0",
          "UsageStatsState": {"counters": {"drives": 4, "meters": 12000}}}


class Clock:
    def __init__(self):
        self.mono = 1000.0

    def monotonic(self):
        return self.mono

    def wall(self):
        return 1_800_000_000.0 + self.mono

    def process_time(self):
        # Pretend the agent burns 2% of one core.
        return self.mono * 0.02


def make(config=None, fingerprint="FORD_F_150_LIGHTNING_MK1", state_path=None):
    messaging, sender, clock = FakeMessaging(), FakeSender(), Clock()
    agent = Agent(
        config=config or Config(webhook_url="https://ha.example/api/webhook/x"),
        profiles_dir=PROFILES,
        messaging=messaging,
        available_services=SERVICES,
        sender=sender,
        params=PARAMS,
        read_param=lambda params, key: params.get(key),
        read_car_identity=lambda params: (fingerprint, "ford" if fingerprint else None),
        state_path=state_path,
        monotonic=clock.monotonic,
        wall=clock.wall,
        process_time=clock.process_time,
    )
    return agent, messaging, sender, clock


def device_state(started, metered=False):
    return NS(started=started, cpuTempC=[55.0], cpuUsagePercent=[20], maxTempC=56.0, memoryUsagePercent=40,
              freeSpacePercent=80.0, powerDrawW=5.0, fanSpeedPercentDesired=20, thermalStatus="ok",
              networkType="wifi", networkStrength="good", networkMetered=metered, deviceType="mici")


def battery_frames(dbc, soc=71.5, current=50.0, voltage=350.0, gear=3):
    soc_msg = dbc.by_name["Battery_Traction_4_FD1"]
    cur_msg = dbc.by_name["Battery_Traction_Current_FD1"]
    volt_msg = dbc.by_name["Battery_Traction_1_FD1"]
    gear_msg = dbc.by_name["Gear_Shift_by_Wire_FD1"]
    return [
        (soc_msg.address, pack(soc_msg, {"BattTracSoc_Pc_Dsply": soc}), 0),
        (cur_msg.address, pack(cur_msg, {"BattTrac2_I_Actl": current}), 0),
        (volt_msg.address, pack(volt_msg, {"BattTrac_U_Actl": voltage}), 0),
        (gear_msg.address, pack(gear_msg, {"TrnRng_D_RqGsm": gear}), 0),
        (soc_msg.address, bytes(8), 1),          # same address on another bus must be ignored
    ]


def test_first_step_sends_profile_and_generic_fields():
    agent, messaging, sender, _clock = make()
    dbc = load_profile(LIGHTNING).dbc
    messaging.push("deviceState", device_state(started=True))
    messaging.push("peripheralState", NS(voltage=13400))
    messaging.push("carState", NS(vEgo=20.0, gearShifter="drive", doorOpen=False, seatbeltUnlatched=False,
                                  cruiseState=NS(enabled=False, speed=0.0), steeringPressed=False))
    messaging.push("selfdriveState", NS(enabled=True, state="enabled", experimentalMode=False))
    messaging.push("carControl", NS(latActive=True, longActive=False))
    messaging.push("gpsLocationExternal", NS(hasFix=True, latitude=40.0, longitude=-75.0, altitude=10.0,
                                             bearingDeg=45.0, speed=20.0, horizontalAccuracy=2.0))
    messaging.push_can(battery_frames(dbc))

    agent.step()

    (message,) = sender.latest
    jsonschema.validate(json.loads(json.dumps(message)), SCHEMA)
    assert message["device"] == {"id": "abc123", "fork": "firestar5683/StarPilot", "branch": "stable",
                                 "commit": "ca8a590f00", "version": "7.0", "type": "mici"}
    assert message["vehicle"] == {"fingerprint": "FORD_F_150_LIGHTNING_MK1", "brand": "ford",
                                  "profile": "FORD_F_150_LIGHTNING_MK1", "name": "Ford F-150 Lightning"}
    fields = message["fields"]
    assert fields["hv_battery.soc_displayed"] == 71.5
    assert fields["hv_battery.power"] == 17.5
    assert fields["vehicle.speed"] == 72.0            # from carState, not the CAN decode
    assert fields["vehicle.gear"] == "drive"
    assert fields["charging.active"] is False
    assert fields["openpilot.engaged"] is True and fields["openpilot.lat_active"] is True
    assert fields["device.input_voltage"] == 13.4
    assert fields["location.latitude"] == 40.0
    assert fields["fork.drives"] == 4 and fields["fork.distance"] == 12.0
    assert set(fields) <= set(load_catalog().FIELDS)


def test_send_interval_depends_on_state():
    agent, messaging, sender, clock = make()
    messaging.push("deviceState", device_state(started=True))
    agent.step()
    assert len(sender.latest) == 1

    clock.mono += 1.0                                  # active interval is 2 s
    agent.step()
    assert len(sender.latest) == 1
    clock.mono += 1.5
    agent.step()
    assert len(sender.latest) == 2

    messaging.push("deviceState", device_state(started=True, metered=True))
    clock.mono += 3.0                                  # metered interval is 5 s
    agent.step()
    assert len(sender.latest) == 2
    clock.mono += 2.5
    agent.step()
    assert len(sender.latest) == 3


def test_state_changes_are_sent_at_once():
    agent, messaging, sender, clock = make()
    messaging.push("deviceState", device_state(started=False))
    agent.step()
    clock.mono += 1.0
    agent.step()
    assert len(sender.latest) == 1                     # parked and quiet: nothing due

    messaging.push("deviceState", device_state(started=True))
    clock.mono += 1.0
    agent.step()
    assert len(sender.latest) == 2
    assert sender.latest[-1]["fields"]["openpilot.onroad"] is True


def test_parked_charging_is_detected_from_can_alone():
    agent, messaging, sender, clock = make()
    dbc = load_profile(LIGHTNING).dbc
    messaging.push("deviceState", device_state(started=False))
    messaging.push_can(battery_frames(dbc, current=-30.0, gear=0))
    agent.step()
    fields = sender.latest[-1]["fields"]
    assert fields["vehicle.gear"] == "park"
    assert fields["charging.active"] is True
    assert fields["hv_battery.power"] == -10.5
    assert "vehicle.speed" not in fields              # no carState and no speed frame


def test_stale_messages_are_left_out():
    agent, messaging, sender, clock = make()
    messaging.push("deviceState", device_state(started=True))
    messaging.push("carState", NS(vEgo=20.0, gearShifter="drive"))
    agent.step()
    assert "vehicle.speed" in sender.latest[-1]["fields"]

    clock.mono += 30.0                                 # carState and deviceState both aged out
    agent.step()
    fields = sender.latest[-1]["fields"]
    assert "vehicle.speed" not in fields and "openpilot.onroad" not in fields


def gps_fix(latitude, longitude, speed=0.0):
    return NS(hasFix=True, latitude=latitude, longitude=longitude, altitude=100.0, bearingDeg=90.0, speed=speed,
              horizontalAccuracy=1.5)


def test_last_fix_is_sent_while_parked():
    # GPS stops when the drive ends. If the connection was down until then, this is
    # the only way Home Assistant learns where the car was parked.
    agent, messaging, sender, clock = make()
    messaging.push("deviceState", device_state(started=True))
    messaging.push("gpsLocationExternal", gps_fix(40.0, -75.0, speed=20.0))
    agent.step()
    messaging.push("gpsLocationExternal", gps_fix(41.0, -76.0))
    clock.mono += 3.0
    agent.step()

    clock.mono += 600.0
    messaging.push("deviceState", device_state(started=False))
    agent.step()
    fields = sender.latest[-1]["fields"]
    assert fields["openpilot.onroad"] is False
    assert (fields["location.latitude"], fields["location.longitude"]) == (41.0, -76.0)
    assert fields["location.speed"] == 0.0


def test_last_fix_is_not_sent_while_driving():
    agent, messaging, sender, clock = make()
    messaging.push("deviceState", device_state(started=True))
    messaging.push("gpsLocationExternal", gps_fix(40.0, -75.0, speed=20.0))
    agent.step()

    clock.mono += 30.0                                 # a tunnel: still driving, no fix
    messaging.push("deviceState", device_state(started=True))
    messaging.push("gpsLocationExternal", NS(hasFix=False, flags=0, latitude=40.0, longitude=-75.0))
    agent.step()
    fields = sender.latest[-1]["fields"]
    assert fields["openpilot.onroad"] is True
    assert not any(key.startswith("location.") for key in fields)


def test_drive_summary_is_queued_when_the_drive_ends():
    agent, messaging, sender, clock = make()
    for _ in range(240):
        messaging.push("deviceState", device_state(started=True))
        messaging.push("carState", NS(vEgo=20.0, gearShifter="drive", steeringPressed=False))
        messaging.push("selfdriveState", NS(enabled=True, state="enabled", experimentalMode=False))
        agent.step()
        clock.mono += 0.5
    messaging.push("deviceState", device_state(started=False))
    agent.step()

    (message,) = sender.durable
    jsonschema.validate(json.loads(json.dumps(message)), SCHEMA)
    drive = message["drive"]
    assert abs(drive["duration_s"] - 120) < 1.5
    assert abs(drive["distance_km"] - 2.4) < 0.05
    assert abs(drive["engaged_s"] - drive["duration_s"]) < 0.01


def test_unknown_car_sends_generic_fields_only():
    agent, messaging, sender, _clock = make(fingerprint="TOYOTA_COROLLA_TSS2")
    messaging.push("deviceState", device_state(started=True))
    messaging.push_can([(0x24C, bytes(8), 0)])
    agent.step()
    message = sender.latest[-1]
    assert agent.can is None
    assert message["vehicle"] == {"fingerprint": "TOYOTA_COROLLA_TSS2", "brand": "ford"}
    assert not any(key.startswith("hv_battery.") for key in message["fields"])


def test_fingerprint_can_arrive_later_through_car_params():
    agent, messaging, sender, _clock = make(fingerprint=None)
    agent.step()
    assert agent.profile is None
    messaging.push("carParams", NS(carFingerprint="FORD_F_150_LIGHTNING_MK1", brand="ford"))
    agent.step()
    assert agent.profile is not None and agent.can is not None


def test_forced_profile_works_before_the_car_is_known():
    config = Config(webhook_url="https://ha.example/api/webhook/x", profile="FORD_F_150_LIGHTNING_MK1")
    agent, _messaging, _sender, _clock = make(config=config, fingerprint=None)
    assert agent.profile is not None


def test_fork_name():
    assert fork_name("https://github.com/firestar5683/StarPilot.git") == "firestar5683/StarPilot"
    assert fork_name("git@github.com:commaai/openpilot.git") == "commaai/openpilot"
    assert fork_name(None) is None


def test_the_car_is_remembered_across_restarts(tmp_path):
    state = tmp_path / "state.json"
    agent, messaging, _sender, _clock = make(fingerprint=None, state_path=state)
    assert agent.profile is None
    messaging.push("carParams", NS(carFingerprint="FORD_F_150_LIGHTNING_MK1", brand="ford"))
    agent.step()
    assert json.loads(state.read_text()) == {"fingerprint": "FORD_F_150_LIGHTNING_MK1", "brand": "ford"}

    # A fresh agent, with openpilot saying nothing about the car yet.
    restarted, _messaging, _sender, _clock = make(fingerprint=None, state_path=state)
    assert restarted.profile is not None
    assert restarted.vehicle["brand"] == "ford"


def test_a_corrupt_state_file_is_ignored(tmp_path):
    state = tmp_path / "state.json"
    state.write_text("{nope")
    agent, _messaging, _sender, _clock = make(fingerprint=None, state_path=state)
    assert agent.profile is None


def test_moving_the_device_to_another_car_drops_the_old_profile():
    agent, messaging, sender, clock = make()
    agent.step()
    assert agent.profile is not None
    messaging.push("carParams", NS(carFingerprint="TOYOTA_COROLLA_TSS2", brand="toyota"))
    messaging.push_can([(0x24C, bytes(8), 0)])
    clock.mono += 200.0            # long enough for a heartbeat and an identity refresh
    agent.step()
    assert agent.profile is None and agent.can is None
    message = sender.latest[-1]
    assert message["vehicle"] == {"fingerprint": "TOYOTA_COROLLA_TSS2", "brand": "toyota"}
    assert not any(key.startswith("hv_battery.") for key in message["fields"])


def test_agent_reports_its_own_cpu_use():
    agent, messaging, sender, clock = make()
    messaging.push("deviceState", device_state(started=True))
    agent.step()
    assert "agent.cpu_usage" not in sender.latest[-1]["fields"]     # no full measuring window yet

    for _ in range(70):                                              # 35 s at the loop rate
        clock.mono += 0.5
        messaging.push("deviceState", device_state(started=True))
        agent.step()
    assert abs(sender.latest[-1]["fields"]["agent.cpu_usage"] - 2.0) < 0.01
