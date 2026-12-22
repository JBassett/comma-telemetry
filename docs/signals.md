# F-150 Lightning signal map

Every signal below is broadcast on the CAN bus openpilot listens to (bus 0). The agent reads them passively.

**Six signals have been compared with a second source on a 2023 Standard Range truck: speed, gear, pack voltage, outside temperature and the two motor temperatures.** Three captures on that truck show which of the others are present and whether their values are believable. See "Validation log". Update the `evidence` value in `agent/profiles/FORD_F_150_LIGHTNING_MK1.toml` as you confirm each one.

## Evidence levels

| Level | Meaning |
|---|---|
| `validated` | Confirmed on a real truck against a second source. Record which truck and source in this file. |
| `observed` | Present on a 2023 Standard Range truck with plausible values. Not yet compared with a second source. |
| `openpilot` | openpilot itself reads this signal on this platform. |
| `pr4108` | Matched against OBD PIDs on a 2022 Extended Range truck in opendbc pull request 4108. It was open and unreviewed as of early December 2026. |
| `dbc` | Defined in opendbc's `ford_lincoln_base_pt.dbc`. Not yet confirmed on a Lightning. |

## Signals

The AutoPi column shows the key and PID the earlier AutoPi script used, for comparison. The two "Seen" columns are from 2026-12-18: truck off and AC charging at 57 %, then truck on, unplugged and parked at 76 %.

| Field | Message | Signal | Evidence | Seen, off and charging | Seen, on and parked | AutoPi key (PID) |
|---|---|---|---|---|---|---|
| `hv_battery.soc_displayed` | 0x24C `Battery_Traction_4_FD1` | `BattTracSoc_Pc_Dsply` | observed | 57.0 % | 76.5 % | `socd` (7E4 4845) |
| `hv_battery.soc` | 0x24C `Battery_Traction_4_FD1` | `BattTracSoc2_Pc_Actl` | observed | 55.34 % | 71.48 % | `soc` (7E4 4801) |
| `hv_battery.energy_remaining` | 0x458 `Battery_Traction_6_FD1` | `BattTrac_E_Remain` | observed | 51.7 kWh | 70.7 kWh | none (7E4 4848) |
| `hv_battery.current` | 0x07B `Battery_Traction_Current_FD1` | `BattTrac2_I_Actl` | observed | -29.5 A | 1 to 33 A | `current` (7E4 48F9) |
| `hv_battery.voltage` | 0x07A `Battery_Traction_1_FD1` | `BattTrac_U_Actl` | validated | 339.5 V | 354.0 V | `voltage` (7E4 480D) |
| `hv_battery.temp` | 0x24C `Battery_Traction_4_FD1` | `BattTrac_Te_Actl` | observed | 11 °C | 16.5 °C | `battery_temp` (7E4 4800) |
| `hv_battery.cell_temp_min` / `_max` | 0x444 `Battery_Traction_Cells_FD1` | `BattTracCellMin_Te_Actl` / `Max` | observed | 11 / 12 °C | 16 / 17 °C | none (7E4 4808) |
| `hv_battery.coolant_temp` | 0x24B `Battery_Traction_3_FD1` | `BattTracClnt_Te_Actl` | observed | 13.5 °C | 16.0 °C | none |
| `charging.status_code` | 0x24C `Battery_Traction_4_FD1` | `HvChrgr_D_Stat` | observed | 3 | 0 | `charger_type` (7E2 4851), not the same value |
| `charging.display_status` | 0x440 `PreCond_Hev_Data1_FD1` | `ChrgStat_D2_Dsply` | observed | 7, "ChargingAC" | 0, "NotReady" | none |
| `charging.plugged_in` | 0x167 `VehicleOperatingModes` | `PlgActvArb_B_Actl` | observed | 1, plugged in | 0, unplugged | none |
| `charging.target_soc` | 0x478 `MHT_EV_Wakeup_FD1` | `BattChrgTrgtSoC_D_Rq` | observed | 3, meaning 85 % | 3, then 0 (100 %) away from home | none |
| `charging.time_to_full` | 0x367 `Cluster_HEV_Data4_FD1` | `BattChrgCmpltPt_T_Est` | observed | 148 min | 46 min, not reported when unplugged | none |
| `charging.power_available` | 0x2EC `Charger_Data_FD1` | `ChrgrPwAvail_Pw_Actl` | observed | 10.35 kW | 0 kW | none (7E2 484E) |
| `charging.dc_current_limit` | 0x449 `DC_Charge_Limits_FD1` | `DcChrgMax_I_Rq` | pr4108 | message absent | 1638.3 A placeholder, dropped | none |
| `vehicle.speed` | 0x415 `BrakeSysFeatures` | `Veh_V_ActlBrk` | validated | 0 | 0, then up to 88 km/h | `speed_pid` (7E0 1505) |
| `vehicle.gear` | 0x05A `Gear_Shift_by_Wire_FD1` | `TrnRng_D_RqGsm` | validated | 0, park | 0, then 3 (drive) | `shifter` (7E6 1E12) |
| `vehicle.ignition` | 0x3B3 `BodyInfo_3_FD1` | `Ignition_Status` | observed | 1, off | 4, run | none |
| `vehicle.odometer` | 0x430 `Cluster_Info1_FD1` | `OdometerMasterValue` | observed | 70,775 km | 70,775 km | none |
| `vehicle.range_estimated` | 0x442 `MtrTrac_Data2_FD1` | `VehElRnge_L_Dsply` | observed | 157.1 km | 240.8 km | none |
| `vehicle.outside_temp` | 0x178 `EngineClimateData` | `AirAmb_Te_Actl` | validated | 4.0 °C | 8.75 °C | `external_temp` (DD05) |
| `vehicle.cabin_temp` | 0x35E `Climate_Cntrl_Data_2_FD1` | `CabnAmb_Te_Actl` | observed | 0.0 °C placeholder, dropped | 17 rising to 25 °C | `internal_temp` (7E2 DD04) |
| `motor.coil_temp` | 0x441 `MtrTracData_1_FD1` | `MtrTrac2Coil_Te_Actl` | validated | 25 °C | 18 °C | `pri_mo_ct` (481F) |
| `motor.inverter_temp` | 0x441 `MtrTracData_1_FD1` | `MtrTrac2Inv_Te_Actl` | validated | 20 °C | 34 °C | `pri_mo_it` (4824) |
| `lv_battery.soc` | 0x43C `Battery_Mgmt_3_FD1` | `BSBattSOC` | observed | 91 % | 93 % | `lvbsoc` (726 4028) |
| `lv_battery.voltage` | 0x242 `Body_Info_4_FD1` | `BattULo_U_Actl` | observed | 15.0 V | 13.44 V | `lvbv` |
| `grille.shutter_position` | 0x42D `PowertrainData_2` | `GrllShtrPos_D_Cmd` | dbc | 0 | 0 | `grillsp` (7E0 0580) |
| `tires.fl_pressure` and the other three | 0x3B5 `Tire_Pressure_Data_FD1` | `Tire_Press_*_Data` | observed | 303 to 305 kPa | 290 to 300 kPa | `tire_lf` and so on (726 2813 to 2816) |

The DBC also carries signals that no field uses, so the discovery tool reports them: `BattTrac_I_Actl` (0x07A), `ChrgStat_D_Dsply` (0x312), `NxtUsgSocEst_Pc_Dsply` and `VehElRngeNut_L_Dsply` (0x352), `Outside_Air_Temp_Stat` (0x41A), `ChrgStat_D_ActlMntr` (0x442) and `BattTracModMin_U_Actl` (0x444).

### Known traps

- **Current.** `BattTrac_I_Actl` in 0x07A is stuck at -750 A on the 2023 Standard Range truck, as pull request 4108 found on its 2022 Extended Range truck. The live current is in 0x07B.
- **Outside temperature.** `Outside_Air_Temp_Stat` (0x41A) read 87 °C with the truck off. That is the raw value 0xFE, a "no data" marker. With the truck on it is valid, and it is the slow, filtered value: it fell from 8.5 to 6.5 °C over the first 90 seconds of a drive out of the garage while `AirAmb_Te_Actl` (0x178) fell from 8.75 to 4.25 °C. The profile uses `AirAmb_Te_Actl` because it works in both states. Expect it to move faster than the dash.
- **Estimated range.** `VehElRnge_L_Dsply` (0x442) read 157.1 km (98 miles) at 57 % and 240.8 km at 76.5 %. The owner recalled about 98 miles on the dash at 57 %, so the profile uses it. That is a recollection, not a side-by-side reading, so it stays `observed`. `VehElRngeNut_L_Dsply` (0x352) is the range the truck expects at the charge target: it read 303 km with an 85 % target and 356 km once the target became 100 %, the same ratio as the targets.
- **Cabin temperature.** `CabnAmb_Te_Actl` reads exactly 0.0 °C with the truck off. That is a placeholder, so the profile reports the field only while `vehicle.ignition` is "run" or "start". With the truck on it rose from 17 to 25 °C as the heater warmed the cabin. It has not been compared with a second source, because the AutoPi's cabin reading does not cross this bus.
- **DC current limit.** 0x449 is absent with the truck off and present with the truck on, where `DcChrgMax_I_Rq` reads 1638.3 A. That is a placeholder, and the profile drops anything above 1000 A. A real limit has not been seen. Pull request 4108 saw the message only during DC fast charging, so that truck or its capture setup differed.
- **Charge display status.** `ChrgStat_D_Dsply` (0x312) read 7 ("NotUsed") while the truck was charging, so the profile does not use it. `ChrgStat_D2_Dsply` (0x440) read "ChargingAC" during an AC charge and "NotReady" when unplugged. Its other values come from the DBC and have not been seen: two faults, charger not compatible, charger not detected, paused, scheduled, DC fast charging, inductive charging, maintaining, cabin preconditioning, drive conditioning and target reached.
- **Time to charge complete.** The truck keeps an estimate when it is not plugged in: 46 minutes parked at home, then 283 minutes during the drive. The agent drops the field unless the truck is plugged in (`derive.py`). `BattChrgCmpltPt_T_Est` can also read a "no data" value above 2045, which the profile drops.
- **Charge target.** It follows the truck's location-based charge settings. It read 85 % at home and changed to 100 % about a minute into the drive.
- **Tire pressures.** With the truck off they read 303 to 305 kPa. Two hours later, with the truck on, they read 290 to 300 kPa and changed during the drive. The truck-off values look like the last readings from the drive before, so treat pressures as stale until the truck has moved.
- **12 V voltage.** 15.0 V while charging is high for a 12 V system, but the truck was commanding 14.975 V from its DC-DC converter at that moment (`BattULoChrg_U_Cmd`, 0x43E) with the 12 V battery at 9 °C. It read 13.44 V with the truck on. The signal tops out at 15.875 V. Compare it with the comma's own input voltage once the agent runs.
- **Charger status.** `HvChrgr_D_Stat` read 3 during AC charging. The meanings of 0, 1 and 2 are still unknown. Note the value when unplugged, when driving, during DC charging and after a charge completes.
- **Units.** The AutoPi script reported mph, °F and psi. The agent reports km/h, °C and kPa, and Home Assistant converts for display.

## Fields that are not CAN signals

| Field | Source |
|---|---|
| `hv_battery.power` | Pack voltage times pack current. Positive is discharge. |
| `charging.active` | Parked, with current flowing into the pack. See `derive.py`. |
| `charging.dc_fast` | Charging above 20 kW, or the truck is sending a DC current limit. |
| `location.*` | The comma's GPS. It only runs while driving. While parked, the agent keeps sending the last fix of the drive, so the position is right even if the connection was down on arrival. The agent forgets the fix when it restarts. Home Assistant keeps the last one it received. |
| `device.input_voltage` | 12 V at the comma harness, from `peripheralState`. Stands in for the AutoPi's `pi_voltage` and `lvbv`. |
| `openpilot.*`, `device.*` | openpilot's own messages. |
| `agent.cpu_usage` | The agent's own CPU use, as a percentage of one core. |
| `fork.*` | Lifetime counters StarPilot keeps in its `UsageStatsState` param. |

## No passive source found yet

These AutoPi values have no broadcast signal in the messages decoded so far:

- State of health (`soh`, 7E4 490C)
- Coolant heater power (`battery_heater_power`, 7E6 48DE). `PtcHtr_D_Stat` (0x478) gives the heater as on or off, and `ElCmpr_Pw_Actl` (0x411) gives the air conditioning compressor's power in watts. Neither is the heater's power. Two leads, neither good enough to map:
  - Parked with the truck on, pack power is the heater plus about 0.4 kW. It read 8.0 kW when the AutoPi's poll returned 7392 W, and 0.39 kW when the poll returned 0.
  - Bytes 0 and 1 of 0x368 (`Cluster_HEV_Data5`) hold a value from 0 to 1000 that rises and falls with the heater. It read 0 when the poll returned 0, 628 when the poll returned 3588 W, and sat at its ceiling of 1000 when the poll returned 7392 W. It looks like a climate gauge for the cluster. Three points do not fix its scale.
- Charger output voltage and current (`chgov`, `chgoa`). Pack voltage and current cover charging power.
- 12 V battery current (`lvba`, 726 402B). `PwSrcULo_I_Actl` (0x43D) is the DC-DC converter's output current, which read 16 A. That is the load on the 12 V system, not the current into the battery.
- Cabin temperature with the truck off. `CabnAmb_Te_Actl` only carries a value while the truck is on.

Polling through the comma is not an option without firmware changes: the panda's Ford safety mode only transmits a fixed list of control messages.

## What else is on bus 0

With the truck on, bus 0 carries 232 message IDs at about 3,000 frames a second, bus 1 carries 54 and bus 2 carries 47. pandad also reports a copy of every frame the panda forwards between the car and the camera, as bus 128 and up. The agent reads bus 0 only. The discovery tool counts the real buses and skips the copies.

The truck-off capture held 218 message IDs on bus 0 at about 2,600 frames a second, and nothing on the other buses. Decoding that report against opendbc's full `ford_lincoln_base_pt.dbc` gave this split:

| Group | IDs | Notes |
|---|---|---|
| In this profile's DBC | 25 | 0x449 was the one absent. It appears when the truck is on |
| Named in the full Ford DBC, not used here | 131 | Decoded once from the last payload of each. See the list below |
| Diagnostic requests and replies | 6 | The AutoPi's polling, not broadcasts. See "Another tool's polling is visible" |
| In neither DBC | 56 | 10 of them had changing payloads: 0x182, 0x218, 0x24F, 0x286, 0x297, 0x2A7, 0x302, 0x369, 0x3A4 and 0x4CC |

Pull request 4108 supplied the definitions for three of the 25 (0x07B, 0x2EC and 0x444). The full DBC does not have them.

A report holds one payload per ID, which is not enough to work out an unknown message. Use `--raw` for that: it logs the frames over time so a value can be matched against something known.

### Signals seen with believable values, not mapped to a field

Each of these decoded to something sensible in the capture. None has a field in the catalog yet. Add one when it is wanted.

| What | Message | Signal | Seen |
|---|---|---|---|
| Doors, hood, tailgate | 0x3B3 `BodyInfo_3_FD1` | `DrStat*_B_Actl` | All closed |
| Lock state | 0x331 `Locking_Systems_2_FD1` | `Veh_Lock_Status` | Unlocked, then locked as the truck passed about 20 km/h |
| Charge start and end time | 0x473, 0x472 `GWM_HPCM_i_FrP11/10_FD1` | `ActChrgStrt*`, `ActChrgEnd*` | Started 20:18, ends 23:02 |
| Average consumption | 0x36D `HEV_Powertrain_Data7_FD1` | `VehElEffAvg_No_Dsply` | 270 Wh/km |
| Range lost to climate and to driving style | 0x36D `HEV_Powertrain_Data7_FD1` | `RngImpctClim_L_Dsply`, `RngImpctDrv_L_Dsply` | -27 km, -16 km |
| Preconditioning | 0x474 `Cluster_HEV_Data7_FD1` | `PreCondStat_D_Dsply` | Scheduled |
| Air conditioning compressor power | 0x411 `AC_Compressor_Data_FD1` | `ElCmpr_Pw_Actl` | 0 W |
| Pro Power Onboard output | 0x39C `DCACA_Data3_FD1` | `DcacOut1_Pw_Actl`, `DcacOut2_Pw_Actl` | 0 W |
| DC-DC converter output current | 0x43D `Low_Voltage_Power_Data_FD1` | `PwSrcULo_I_Actl` | 16 A |
| 12 V battery temperature | 0x43C `Battery_Mgmt_3_FD1` | `BattULo2_Te_Actl` | 9 °C |
| The truck's own GPS | 0x462 to 0x464 `APIMGPS_Data_Nav_*_FD1` | position, heading, altitude, speed, time | Live with a 3D fix when the truck is on. With the truck off: present, flagged "no fix" and "inferred position" |

The truck's GPS matters because the comma's GPS only runs while driving. With the truck on it had a 3D fix and its speed followed the drive. With the truck off it still reported a position but marked it as inferred, so treat that as the last known position.

### Another tool's polling is visible

The AutoPi was still plugged in, and part of its polling crossed bus 0: requests to 0x7E0, 0x7E6 and 0x7DF, and replies from 0x7E8, 0x7EE and 0x768. The Ford DBC names those three repliers as the powertrain controller (PCM), the SOBDMC and the ABS module. The AutoPi's requests to 0x7E4, 0x7E2 and 0x726 were not on this bus, so the battery, charger and body replies cannot be seen here.

Each reply is a reading the AutoPi asked for at that moment, which makes it a second source. The discovery tool lists every reply by module and identifier ("Diagnostic replies seen"), and `--raw` logs all of them with a time. While the AutoPi is still installed, every capture checks these values for free:

| AutoPi key | Reply from | Identifier | How to read the reply | Passive signal | Result so far |
|---|---|---|---|---|---|
| `speed_pid` | 0x7E8 | 0x1505 | Two bytes, 1/128 km/h | `vehicle.speed` | Within 0.7 km/h at eleven speeds from 0 to 72 km/h |
| `grillsp` | 0x7E8 | 0x0580 | One byte | `grille.shutter_position` | Both 0. Nothing else seen |
| `shifter` | 0x7EE | 0x1E12 | 0x46 park, 0x28 drive | `vehicle.gear` | Park and drive agree |
| `pri_mo_ct` | 0x7EE | 0x481F | Two bytes, °C | `motor.coil_temp` | Equal at 18 °C, three times |
| `pri_mo_it` | 0x7EE | 0x4824 | Two bytes, °C | `motor.inverter_temp` | Equal at 34, 35 and 43 °C |
| `battery_heater_power` | 0x7EE | 0x48DE | Two bytes, taken to be watts | none | 0, 3588 and 7392. See "No passive source found yet" |
| `external_temp` | 0x768 | 0xDD05 | One byte, minus 40 | `vehicle.outside_temp` | 3, 7 and 8 °C against 3.5 to 4.0, 7.25 and 8.75 °C |

The readings in the "How to read" column were worked out from these captures, not taken from Ford documentation. The speed scale is the one that fits all eleven points.

The AutoPi sends the outside temperature request to every module at once, and several answer. 0x768 and 0x738 agreed with each other and with the passive signal. 0x7EE and 0x70E answered about 8 °C lower, and three modules on buses 1 and 2 answered 0x7F, which looks like "no data".

## How to validate

1. Run `tools/discover.sh --seconds 120 --report <file>.json --raw <file>.csv.gz` and note which messages are `MISSING`.
2. For a signal that is present, compare its value with a second source at the same moment: a diagnostic reply the tool lists, the AutoPi's reading in Home Assistant, the instrument cluster, FordPass, or an OBD app.
3. For signals that move (current, power, speed, state of charge), log a drive with `--raw` and compare the series with the AutoPi history. The raw log can be decoded against the full Ford DBC afterwards, so it also covers signals this profile does not list.
4. When a signal matches, set its `evidence` to `validated` in the profile and add a line under "Validation log".

Still to capture: a longer drive, a DC fast charge and a finished charge.

The `--report` and `--raw` files hold everything the truck broadcast, including its GPS position. Keep them out of the repository and out of public issues.

## Validation log

Add one entry per check: date, truck, conditions, what was compared, result.

### 2026-12-18, 2023 Standard Range, truck off, AC charging at about 10 kW

Source: `discover.sh --seconds 120` on a comma four running StarPilot. Nothing was compared with a second source, so no signal moved to `validated`.

- Bus 0 stays awake while the truck charges with the ignition off. 218 message IDs were on it. Only bus 0 carried traffic.
- 19 of the 20 DBC messages were present. 0x449 (`DC_Charge_Limits_FD1`) was absent, as expected on AC.
- Internal checks that passed:
  - Pack voltage times current was 10.0 kW into the pack. The truck reported 10.35 kW available from the charger.
  - Gear read park and current read negative, so the agent's charging rule gives the right answer.
  - Battery temperature (11 °C) equalled the minimum cell temperature.
  - 51.7 kWh at 57 % displayed implies about 91 kWh for a full pack, which fits a Standard Range pack.
- Problems found: see "Known traps" for outside temperature, estimated range, cabin temperature and charge display status.
- Cost: the discovery tool used 11.7 % of one core. It decodes every frame. The agent now samples the bus and parses about a fifth of the packets. Its real cost on the device has not been measured.

### 2026-12-18, same capture, full report decoded against the complete Ford DBC

Source: the `--report` file from the run above, decoded with `cantools` and opendbc's `ford_lincoln_base_pt.dbc`. The profile's own decoder gave the same value as `cantools` for all 29 signals that the full DBC defines.

Compared with a second source:

- **Pack voltage, now `validated`.** 339.5 V from the battery (0x07A). Three other modules measured the same bus: 340.5 V at the powertrain controller (`HtrnAin_UHi_Actl`, 0x185), 340 V at the compressor (`ElCmprUHi_U_Actl`, 0x411) and 340 V at the inverter (`MtrTrac2_U_Actl`, 0x441).
- **Outside temperature, now `validated`.** 3.5 to 4.0 °C passively. The AutoPi's poll of identifier 0xDD05, answered by 0x768, returned 0x2B, which is 3 °C. One temperature only, and the polled value has 1 °C steps.
- **Gear.** Park passively. The AutoPi's poll of 0x1E12 returned 0x46, the value its script treats as park. Stays `openpilot`, because only park was seen.
- **Speed.** Zero both ways, which proves little. Stays `openpilot`.

Checked against each other, with no outside source:

- **Charge state.** `ChrgStat_D2_Dsply` read "ChargingAC" and the truck was on an AC charger. `ChrgStat_D_ActlMntr` (0x442) read "ChargingInParkingState", and both plug signals (0x167, 0x368) read on.
- **Charge target.** 85 % from three signals: `BattChrgTrgtSoC_D_Rq` (0x478), `ChrgToPcWkdySav_D_Stat` (0x3F5) and `NxtUsgSocEst_Pc_Dsply` (0x352).
- **Time to charge complete.** 148 minutes. `ChargeNowDuration_St` (0x352) read 2.5 hours, and the end time in 0x472 was 150 minutes after the truck's clock. Adding 28 % to a pack of about 91 kWh at 10 kW also takes about 2.5 hours.
- **12 V voltage.** 15.0 V against a commanded 14.975 V.

Not possible from this report: the motor temperature, heater power and grille replies. The AutoPi asked for them, but the report kept one frame per address and they were overwritten. The tool now keeps every reply.

### 2026-12-18, truck on, unplugged and parked, cabin heater running

Source: `discover.sh --seconds 120` with `--report` and `--raw`, about two hours after the first capture. 76.5 % displayed. Raw log decoded with `cantools` and the full Ford DBC.

- All 27 profile messages were on bus 0, including 0x449. Buses 1 and 2 were live.
- Compared with the AutoPi's replies on the bus: motor coil temperature (18 °C both), inverter temperature (34 and 35 °C both), outside temperature (8 °C polled, 8.75 °C passive), grille (0 both).
- Unplugged states: plug 0, charge status "NotReady", charger status 0, power available 0.
- Ignition read "Run". Cabin temperature rose from 17.0 to 20.0 °C in two minutes with the heater on.
- Pack power followed the heater: 0.7 kW rising to 8.1 kW, then 0.39 kW after the heater switched off.
- The discovery tool used 19.9 % of one core. About 43 % of the frames it walked were the panda's forwarded copies, which it now skips.

### 2026-12-18, first 90 seconds of a drive

Source: `discover.sh --seconds 600` under `nohup`, with `--report` and `--raw`. The run ended after 90 seconds because the tool mishandled the SSH session closing. That is fixed, and a longer drive is still to capture. The 90 seconds cover pulling out and accelerating to 88 km/h.

- **Speed, now `validated`.** Eleven AutoPi replies between 0 and 72 km/h, each within 0.7 km/h of `Veh_V_ActlBrk` at that moment.
- **Gear, now `validated` for park and drive.** The AutoPi's value changed from 0x46 to 0x28 as the passive signal went from 0 to 3.
- **Motor temperatures, now `validated`.** Coil 18 °C both ways, inverter 43 °C both ways.
- **Outside temperature.** 7 °C polled against 7.25 °C passive.
- Pack current ran from -282 A under regeneration to 434 A under acceleration. One sample read 417 A at 342 V, which is 143 kW. Charging stayed false throughout, because the gear was not park.
- The charge target changed from 85 % to 100 % and the lock state changed to locked, both on their own, as the truck left.
- The truck's own GPS speed followed the drive.
- The discovery tool used 19.7 % of one core while driving. The agent's own cost is still unmeasured.

Confirmed by the owner from memory for the first capture: about 98 miles of range at 57 %, an 85 % charge limit at home, and plugging in at about 20:18.
