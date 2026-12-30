# Design

## Goal

Replace an AutoPi that polled OBD PIDs with passive collection on a comma device, and deliver the data to Home Assistant and ABRP. Start with one truck (2023 F-150 Lightning, Standard Range, comma four, StarPilot). Grow to other vehicles and forks.

Constraints:

- No openpilot fork to maintain.
- Passive only. No PID polling and no CAN transmission.
- Live data while the truck is off is not required.

## Architecture

```
comma (in the car)                         Home Assistant                     ABRP
+---------------------------+              +--------------------------+
| openpilot (unchanged)     |              | comma_telemetry          |
|   can, carState, GPS ...  |              |   webhook                |
|          |                |   HTTPS      |   entities, statistics   |
|   telemetry agent         | -----------> |   ABRP export            | ---> api.iternio.com
|   decode, aggregate       |   push       +--------------------------+
+---------------------------+
```

### Agent

- Lives in `/data/comma-telemetry`, outside `/data/openpilot`. StarPilot's updater replaces `/data/openpilot` as a whole, so anything inside it would be a fork.
- Starts from one line in `/data/continue.sh`, the script AGNOS runs at boot. The root filesystem is read-only, so a systemd unit would not survive.
- Subscribes to openpilot's messages. It publishes nothing, writes no params and never opens the panda.
- Imports openpilot in one file, `compat.py`, which tries both package layouts (`openpilot.cereal` for StarPilot, `cereal` upstream).
- Carries its own DBC decoder, checked against `cantools` in the tests, so it does not depend on opendbc's parser API.
- Samples the CAN stream instead of parsing every frame, because walking every frame in Python costs too much CPU. See `canreader.py`.
- Runs at nice 19 and never blocks on the network: a sender thread posts, and the main loop only hands it the newest snapshot.
- Updates itself when Home Assistant asks for a newer release. See [Agent updates](#agent-updates).

### Wire format

One JSON object per POST. See `schema/telemetry-v1.schema.json`.

- `telemetry`: the fields that are current right now. A field that is not current is left out. Stale values are never sent.
- `drive_summary`: one per drive, written to disk on the device and retried until Home Assistant accepts it. Home Assistant ignores repeats by drive ID. It carries the first and last GPS fix of the drive. A fix more than 0.5 km from the start or the end is left out, because it doesn't say where the drive started or ended.

Field names and units are defined once, in `custom_components/comma_telemetry/catalog.py`.

Home Assistant answers an accepted message with `{"ok": true}`. While an update of the agent is requested, the reply also names the version. See `schema/reply-v1.schema.json`.

### Agent updates

The integration and the agent share a version number, so the integration offers the agent release that matches itself. Nothing polls GitHub for new versions.

1. The user selects **Install**. The integration stores a request with an ID and puts it in every reply until it's settled.
2. The agent accepts only a version number that is higher than its own. It waits until openpilot reports that it's offroad. By then the last drive summary is in the outbox.
3. The agent downloads the source archive of that tag from this repository and unpacks its `agent/` folder into `releases/<version>`. It then runs the new version's `--check` with the device's own config. The check posts one message, so it also proves that the new version can reach Home Assistant.
4. The agent writes the `trial` file, points the `current` link at the new version and exits. `run.sh` starts what `current` points to.
5. The first post that Home Assistant accepts ends the trial. The agent deletes the `trial` file and the older releases.
6. If the new version exits during the trial, `run.sh` points `current` back. It does the same at boot if the `trial` file is still there, which covers a version that hangs. The version that comes back reports the failure.

The version installed by `deploy.sh` is never changed by an update, so there is always one to fall back to. Running `deploy.sh` again removes `current` and `releases/`.

The integration settles the request when the agent reports the requested version or a failure with the request's ID.

What this trusts: GitHub, and whoever can publish releases in this repository. The integration already comes from there, and so does the agent when it's deployed by hand. Someone who controls Home Assistant, or the connection to it, can make the comma install a newer published release, but not other code and not an older version. Releases aren't signed.

### Integration

- Registers a webhook per config entry. The agent pushes to it.
- Creates two devices: the comma, and the vehicle behind it.
- Creates an entity the first time a field arrives, and remembers the set across restarts.
- Keeps the last value while the car sleeps. A separate **Online** sensor shows whether the agent is reporting.
- Builds lifetime totals from drive summaries, so a device reset does not lose them.
- Saves every drive summary in a storage file of its own and shows them as a calendar. Zone names are looked up when an event is shown, so they aren't saved with the drive.
- Serves the latest drives card and loads it in every dashboard. The calendar has the number of drives as an attribute, so Home Assistant pushes a state change when a drive arrives. The card then asks for the newest drives over the websocket connection.
- Looks up the road and town of drive ends outside every zone when enabled. The names are saved next to the drives, by position, so the drive summaries stay as the agent sent them.
- Forwards to ABRP when enabled, using only the fields in the current message.

## Decisions

| Decision | Choice | Why |
|---|---|---|
| Where code runs on the device | Sidecar outside `/data/openpilot` | Survives openpilot updates with no fork |
| Transport | HTTPS push to a Home Assistant webhook | Works from LTE through the existing external URL. No broker to expose |
| Direction | Device to Home Assistant, with one exception: a request to update the agent to a newer published release | A driving-assist device should not take commands from a home automation system. Updating over SSH needs a computer on the comma's network, so agents would fall behind the integration |
| Where an update comes from | The agent downloads it from GitHub. Home Assistant only names the version | Home Assistant never gets to supply code that runs on the comma |
| Where CAN is decoded | On the device | Raw CAN is far too much data to ship |
| Where ABRP is sent from | Home Assistant | One outbound connection from the car, and tokens stay in Home Assistant |
| Charging detection | Inferred: parked with current into the pack | The charger status codes are not understood yet |
| Where drives are kept | The integration's own storage, not the recorder | The recorder has one retention time for every entity, and its long-term statistics hold one numeric row per hour |
| Where place names come from | OpenStreetMap's Nominatim, opt-in | It has road names worldwide and needs no account or download. Its [usage policy](https://operations.osmfoundation.org/policies/nominatim/) limits use across everyone who runs this integration and restricts apps that are mainly about geocoding, such as vehicle tracking. So lookups are off by default, saved, limited to four a minute, and the server is a setting |
| How the drives card learns of a new drive | It watches the calendar's state | Home Assistant already pushes states to every open dashboard and sends them again after a reconnect or restart, so the card needs no timer and no subscription of its own |
| Units on the wire | Metric (km/h, °C, kPa, kWh) | Home Assistant converts for display |

Trade-off to revisit: with ABRP sent from Home Assistant, live ABRP data stops if the home connection or Home Assistant is down during a trip. Sending from the agent would remove that dependency.

## What "passive" costs

- Signals the truck does not broadcast are unavailable. See "No passive source found" in `signals.md`.
- The comma powers down after a parked time and energy budget, and nothing wakes it without ignition. The bus stays awake during a charge, so a charging session is seen until the comma powers down.
- GPS runs only while driving.

## Phases

1. **Signal discovery and validation on the truck.** Do this while the AutoPi is still installed, because its readings are the reference. Output: an updated profile and validation log.
2. **Agent on the device.** Run it by hand first, then with the boot hook. Check CPU use and that openpilot shows no new alerts.
3. **Integration in a live Home Assistant.** Install, pair, check entities and units.
4. **ABRP and cutover.** Run next to the AutoPi for a week, compare, then retire the AutoPi.
5. **Statistics.** Review drive summaries and totals against real drives.
6. **Generalize.** Second vehicle, other forks, HACS, CI with hassfest.

The code for phases 2 to 5 exists as a first version. The agent starts at boot on the truck's comma and posts to a live Home Assistant (2026.12.3), which sends live data to ABRP. For phase 6, the repository has the `hacs.json` and brand icons that HACS and Marketplace look for, and CI runs hassfest and the HACS checks.

## Answered so far

From the first capture on the truck (2026-12-18, truck off, AC charging). Details are in `signals.md`.

- **Bus 0 stays awake while the truck charges with the ignition off.** Charging data is available for as long as the comma itself stays powered.
- **All 27 messages in the profile are on a 2023 Standard Range truck.** One of them, 0x449, is only there while the truck is on.
- **The comma has its own data connection while driving** (confirmed by the owner). The agent can post to Home Assistant on the road, so live ABRP data through Home Assistant is possible. Home Assistant has to be reachable from the internet for that.
- **With the truck on, buses 1 and 2 are live too,** and pandad reports the panda's forwarded frames as extra buses. The agent only reads bus 0.
- **The truck broadcasts its own charge state.** Plugged in, charging on AC or DC, the charge target and the minutes left are all on bus 0, so the agent does not have to infer them from current alone.
- **The AutoPi's polling crosses bus 0.** Replies from three modules are visible. They confirmed the passive values for speed, gear, outside temperature and both motor temperatures. The discovery tool lists them.
- **The comma's clock starts at the same wall time on every boot** (found on 2026-12-19, comma four). It has no battery-backed clock, so it boots at 2026-10-15 15:58 UTC and corrects itself only once it reaches the network, usually after a drive has started. Agent 0.1.0 named each drive by its start time, so two drives got the same ID and Home Assistant dropped the second as a repeat. Agent 0.1.1 gives each drive a random ID and works out the start time from the end time and the elapsed time.
- **A full parse of the bus is too expensive to run all the time.** The discovery tool used 11.7 % of one core with only bus 0 awake. The agent's CAN reader now samples: it parses about a fifth of the packets and still sees every message.

## Open questions

- Does the comma's data connection allow posting to an arbitrary HTTPS host? The first run of the agent on the road answers this.
- Do the battery values match a second source? State of charge, current, energy and battery temperature are unchecked, because the AutoPi's battery replies do not cross bus 0. Compare them with the AutoPi's history in Home Assistant once both report side by side.
- How much CPU does the agent use on the device, parked and while driving? It reports this itself as `agent.cpu_usage`.
- How long does the comma stay powered after the truck is switched off? That sets how much of a charging session is seen.
- What do the `HvChrgr_D_Stat` values other than 3 (AC charging) mean?
- Do the 56 message IDs that no DBC names carry the values that are still missing (state of health, heater power, cabin temperature)? Ten of them had changing payloads. A raw log of a drive is needed to tell.
- Is there a passive signal for the cabin heater's power? Two leads are in `signals.md`.

- Should drives with a short stop between them count as one? On the truck, a stop of 19 s split one trip into two drives. The summaries are saved as they arrive, so they can still be joined later.
- What time should a drive get if the comma never reaches the network before the drive ends? Its clock is still wrong then, so the drive shows up on the wrong day in the calendar.

## Ideas not built yet

- The route of each drive. The agent would have to record it, because the live positions are lost when the connection is down.
- Energy added since the last drive, from the state of charge at the next start.
- Sending ABRP directly from the agent as an option.
- Nabu Casa cloud webhooks in the config flow.
- A rate setting returned in the webhook response, so Home Assistant can slow the agent down.
- Location from the car's own GPS (0x462 to 0x464 on Ford). It has a live fix with the truck on and holds the last position with the truck off.
- Fields for the signals listed under "Signals seen with believable values, not mapped to a field" in `signals.md`: doors and locks, Pro Power Onboard output, average consumption.
