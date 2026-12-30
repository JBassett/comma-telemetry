<p align="center">
  <img src="docs/images/logo.jpg" alt="comma-telemetry logo: a comma drawn as a glowing gauge" width="280">
</p>

<p align="center">
  <a href="https://github.com/JBassett/comma-telemetry/actions/workflows/validate.yml"><img src="https://github.com/JBassett/comma-telemetry/actions/workflows/validate.yml/badge.svg" alt="Validate workflow status"></a>
  <a href="https://github.com/JBassett/comma-telemetry/releases/latest"><img src="https://img.shields.io/github/v/release/JBassett/comma-telemetry" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/JBassett/comma-telemetry" alt="MIT licence"></a>
</p>

# comma-telemetry

comma-telemetry sends vehicle and openpilot data from a [comma](https://comma.ai) device to [Home Assistant](https://www.home-assistant.io). It reads what the car already broadcasts on the CAN bus, so you don't need an OBD dongle, PID polling or an openpilot fork.

You get your car's battery, charging state, temperatures and tire pressures as Home Assistant sensors, along with its location, openpilot's state, drive statistics and the comma's own health. Home Assistant can also forward live data to [A Better Routeplanner](https://abetterrouteplanner.com) (ABRP) for route planning.

Vehicle-specific data needs a profile for your car. The Ford F-150 Lightning has one. Other cars openpilot supports get the fields openpilot itself provides. See [Supported vehicles](#supported-vehicles).

## Contents

- [What you get](#what-you-get)
- [How it works](#how-it-works)
- [Safety and privacy](#safety-and-privacy)
- [Status](#status)
- [Requirements](#requirements)
- [Supported vehicles](#supported-vehicles)
- [Install](#install)
- [Update](#update)
- [ABRP export](#abrp-export)
- [Place names](#place-names)
- [Stop or remove](#stop-or-remove)
- [Troubleshooting](#troubleshooting)
- [Contributing](#contributing)

## What you get

The integration creates two devices in Home Assistant.

**The vehicle**

- Speed, gear, doors, seatbelt and cruise control
- Location, as a device tracker
- With a vehicle profile, such as the F-150 Lightning's:
  - High-voltage battery: charge level, energy remaining, power, voltage, current and temperatures
  - Charging: plugged in, charging, DC fast charging, charge status, charge target, time to full and charger power
  - Ignition, odometer, estimated range, outside and cabin temperature, motor temperatures, 12 V battery and tire pressures

**The comma**

- openpilot state: onroad, engaged, lateral and longitudinal control, and experimental mode
- Device health: CPU, temperature, memory, storage, fan, power draw, input voltage and network
- **Online** and **Last seen**, which show whether the agent is reporting
- The agent's own CPU use
- **Agent**, an update entity that shows when a newer agent is available and installs it
- With StarPilot, the fork's lifetime counters for drives, distance and control time

**Drive statistics**

For each drive you get distance, duration, energy used, efficiency, engaged share, disengagements and steering overrides. Home Assistant also keeps lifetime totals, so resetting the comma doesn't lose them.

**Drives calendar**

Open **Calendar** in the Home Assistant sidebar to browse your drives by day. Each drive is an event with its distance, duration, speed, energy, battery and openpilot statistics. The title names the [zones](https://www.home-assistant.io/integrations/zone/) where the drive started and ended, such as "Home → Work". If you add a zone later, earlier drives show it too. For places outside your zones, you can turn on [place names](#place-names) to see the road and town.

- The description ends with Google Maps URLs for the start, the end and driving directions between them. Home Assistant shows them as plain text, so copy a URL into your browser to open it. Google picks the route, so it can differ from the one you drove.
- The integration saves every drive in its own storage, so the recorder's purge doesn't remove them.
- The calendar starts with the last drive the integration had saved and grows from there.
- Places need agent 0.3.0 or later. Drives from older agents show their statistics without places or map URLs.
- A drive appears after it ends. To trigger an automation, use the last drive's sensors instead of the calendar.

**Latest drives card**

The integration includes a dashboard card that lists your drives by day, newest first. To add it, edit a dashboard, select **Add card**, and search for **Comma Telemetry**. You don't need to add a dashboard resource.

- Scroll down to load older drives.
- Select a drive to see its statistics and links to the start, the end and driving directions in Google Maps.
- A new drive appears by itself. Home Assistant tells the card when a drive arrives, so the card doesn't poll.
- In a sections view, the card fills the height you give it. In other views, or with the height set to automatic, the list is up to 400 pixels high.

In YAML:

```yaml
type: custom:comma-telemetry-drives
entity: calendar.truck_drives   # your drives calendar
title: Latest drives            # optional
```

If the card doesn't appear right after you install or update the integration, reload the page in your browser.

Entities appear the first time the agent reports each field. Values arrive in metric units, and Home Assistant converts them to your unit system. The full field list is in [`catalog.py`](custom_components/comma_telemetry/catalog.py).

## How it works

comma-telemetry has two parts:

- **Agent** ([`agent/`](agent)): a small Python process on the comma. It listens to the CAN data and state messages that openpilot already publishes, decodes them, and posts JSON to Home Assistant over HTTPS.
- **Integration** ([`custom_components/comma_telemetry/`](custom_components/comma_telemetry)): a Home Assistant custom integration. It registers a webhook for the agent, creates the entities, keeps drive statistics, and can forward live data to ABRP.

```
comma (in the car)                      Home Assistant                  ABRP
+-------------------------+             +------------------------+
| openpilot (unchanged)   |             | Comma Telemetry        |
|          |              |   HTTPS     |   webhook              |
| comma-telemetry agent   | ----------> |   entities, statistics | ---> (optional)
+-------------------------+   push      +------------------------+
```

The agent sends only values that are current. Each drive summary is saved on the comma and retried until Home Assistant accepts it. See [`docs/design.md`](docs/design.md) for the design and its trade-offs, and [`schema/`](schema) for the wire format.

## Safety and privacy

- **Read-only.** The agent only subscribes to messages openpilot already publishes. It sends nothing on the CAN bus, publishes no openpilot messages, writes no openpilot settings and never opens the panda.
- **One request from Home Assistant, and only when you make it.** Data flows from the comma to Home Assistant. The one thing Home Assistant can ask of the comma is to update the agent. It sends a version number, never code. The agent downloads that release from this repository on GitHub, and only if it's newer than the one running. To turn this off, see [Update](#update). Nothing in this project can send commands to the car.
- **Separate from openpilot.** The agent lives in `/data/comma-telemetry`, outside `/data/openpilot`, so openpilot updates leave it alone. It runs at the lowest CPU and disk priority and reports its own CPU use, so you can watch its cost.
- **Your data goes only to you.** The agent posts only to your Home Assistant webhook. Its only other connection is to GitHub, to download an update you asked for. The data includes the car's GPS position. Home Assistant sends data on only if you turn that on: live data to ABRP, or where drives started and ended to OpenStreetMap for [place names](#place-names). Home Assistant keeps where each drive started and ended until you delete the integration.
- **The webhook URL is a secret.** Anyone who has it can post data to the integration. Treat it like a password.

If you have a driving problem, [stop the agent](#stop-or-remove) and check whether the problem persists before you report it to your fork's developers.

## Status

comma-telemetry is early software (version 0.4). It runs on the maintainer's setup: a 2023 F-150 Lightning (Standard Range) with a comma four running StarPilot.

| Part | State |
|---|---|
| Agent on a comma | Starts at boot on one comma four with StarPilot and posts to a live Home Assistant |
| Integration | Runs in Home Assistant 2026.12.3. The automated tests use Home Assistant 2026.2.3 |
| ABRP export | Sends live data from that Home Assistant instance |
| Agent updates from Home Assistant | Tested on a comma four and covered by automated tests |
| Other openpilot versions | The agent supports both StarPilot's and upstream openpilot's package layouts |
| F-150 Lightning signals | All 27 messages in the profile were seen on a 2023 Standard Range truck. [`docs/signals.md`](docs/signals.md) lists the evidence for each signal |

## Requirements

- **A comma device with SSH access.** It's been tested on a comma four. See [comma's documentation](https://docs.comma.ai) for setting up SSH.
- **openpilot or a fork.** It's been tested with StarPilot.
- **Home Assistant 2026.2 or later.** The integration's icon needs 2026.3 or later.
- **Home Assistant reachable from the internet over HTTPS**, for live data on the road. The agent posts from the comma's own data connection.
- **A computer with `git`, `bash`, `ssh` and `tar`**, to install the agent.
- **For ABRP:** your ABRP user token and an Iternio API key.

The agent uses the Python and openpilot libraries already on the comma, so it installs no packages.

## Supported vehicles

| Vehicle | openpilot fingerprint | Checked on |
|---|---|---|
| Ford F-150 Lightning | `FORD_F_150_LIGHTNING_MK1` | A 2023 Standard Range truck. See [Status](#status) |

Cars without a profile still report speed, gear, doors, seatbelt, cruise control, openpilot state, location and device health, because those values come from openpilot's own messages.

To add your car, see [Add a vehicle](#add-a-vehicle).

## Install

Set up Home Assistant first. The agent needs the webhook URL that the integration creates.

### 1. Install the integration

Choose the method that matches your Home Assistant version.

**Marketplace (Home Assistant 2026.11 and later)**

1. Go to **Settings > Marketplace**.
2. In the upper-right corner, select **Add from link**.
3. Enter `JBassett/comma-telemetry`, and then select **Add**. Adding a repository by link needs a GitHub connection.
4. Open **Comma Telemetry** in the list. Select **Install**, and then select **Install** again to confirm.
5. If Marketplace says a restart is needed, restart Home Assistant.

This button opens the repository in your Home Assistant. It works with both Marketplace and HACS:

[![Open your Home Assistant instance and open this repository.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=JBassett&repository=comma-telemetry&category=integration)

**HACS (before Home Assistant 2026.11)**

1. In HACS, open the menu in the upper-right corner and choose **Custom repositories**.
2. Add `https://github.com/JBassett/comma-telemetry` with the type **Integration**.
3. Search HACS for **Comma Telemetry** and download it.
4. Restart Home Assistant.

**By hand**

Copy `custom_components/comma_telemetry` into the `custom_components` folder of your Home Assistant configuration folder, the one that holds `configuration.yaml`. From a clone of this repository, the install script does this for you:

```sh
scripts/install-ha.sh /path/to/homeassistant/config        # a folder on this computer
scripts/install-ha.sh root@homeassistant.local:/config     # or over SSH
```

Then restart Home Assistant.

### 2. Add the integration

1. Go to **Settings > Devices & services > Add integration** and choose **Comma Telemetry**. Marketplace may open this page for you after the install. The name you enter becomes the device name.
2. Copy the webhook URL from the confirmation dialog. You can see it again under **Configure**.

The agent posts to this URL from the car, so the URL must use your external Home Assistant address. If the dialog shows an internal address, keep the `/api/webhook/...` part and replace the host with your external one.

### 3. Install the agent on the comma

1. On your computer, clone this repository:

   ```sh
   git clone https://github.com/JBassett/comma-telemetry.git
   cd comma-telemetry
   ```

2. Connect the comma to a network that can reach Home Assistant. Then run the deploy script with your comma's address and the webhook URL:

   ```sh
   scripts/deploy.sh comma@<comma-ip> 'https://<home-assistant>/api/webhook/<id>'
   ```

The script copies the agent to `/data/comma-telemetry` and writes its `config.json`. It then runs the agent for 12 seconds as a check, posts one message to Home Assistant, and prints what it found: the car, the profile, every field and the agent's CPU use.

- **If the check passes,** the script adds one line to `/data/continue.sh` so the agent starts at boot, and then starts the agent.
- **If the check fails,** the script stops. It adds no boot hook and starts nothing. The output explains why. The common causes are a URL that the comma can't reach from its current network, and a webhook ID that doesn't match the one the integration created.

The script never touches `/data/openpilot`.

### 4. Check the result

Open the device under **Settings > Devices & services > Comma Telemetry**. Entities appear as the agent reports each field for the first time, so vehicle values show up once the car is awake.

In the first few days, watch:

- **Agent CPU usage**, while parked and while driving.
- **Online** and **Last seen** during a drive. They show whether the comma's data connection reaches Home Assistant from the road.
- The battery values next to another source, such as an OBD dongle, if you have one.

## Update

**Integration:** Marketplace or HACS shows when an update is available. After you update, restart Home Assistant.

**Agent:** The integration and the agent are released together. After you update the integration, the **Agent** update entity on the comma's device page offers the matching agent version. Select **Install**.

The agent then does the following:

1. It picks up the request the next time it reports. That takes up to two minutes while the car is parked. If the comma is off, the request waits until the comma is on again.
2. It waits until openpilot is offroad.
3. It downloads the release from GitHub and runs the same check as the deploy script.
4. If the check passes, it switches to the new version and restarts.

If the check fails, the agent keeps running the version it has. If the new version stops before it reaches Home Assistant, the comma goes back to the previous version. In both cases, the update entity shows the reason.

**Agent, from a computer:** Agents up to version 0.1.2 can't update themselves, so update those once with the deploy script. You can also use it at any time to install the code you have checked out. Run it without a URL. It keeps your `config.json`, runs the check, and restarts the agent.

```sh
git pull
scripts/deploy.sh comma@<comma-ip>
```

An update from Home Assistant uses only the profiles in that release. If you added your own profile on the comma, update with the deploy script instead.

To stop Home Assistant from updating the agent, add `"allow_updates": false` to `/data/comma-telemetry/config.json` on the comma, and then restart the comma. If you later run the deploy script with a URL, it writes a new `config.json`, so add the setting again.

If you reinstall openpilot through the setup screen or factory reset the comma, the boot hook is removed. Run the full deploy command from [step 3](#3-install-the-agent-on-the-comma) again.

## ABRP export

1. In Home Assistant, open the integration and choose **Configure**.
2. Turn on **Send live data to ABRP**.
3. Enter your ABRP user token and your Iternio API key.

The export runs in Home Assistant, so Home Assistant must be reachable while you drive.

If another device already sends live data to ABRP for this vehicle, turn that off first. Two senders on one token would feed ABRP two sets of readings.

## Place names

The drives calendar and the latest drives card name the zones where a drive started and ended. For other places, Home Assistant can look up the road and town with [OpenStreetMap](https://www.openstreetmap.org), for example "Home → Lincoln Square, Gettysburg". This is off by default, because it sends positions to an outside service.

1. Read the [usage policy](https://operations.osmfoundation.org/policies/nominatim/) of OpenStreetMap's lookup service, Nominatim. It runs on donated servers, limits how much you can use it, and asks you not to send personal or confidential data. Decide whether your positions are fine to send.
2. In Home Assistant, open the integration and choose **Configure**.
3. Turn on **Look up place names with OpenStreetMap**.

What to expect:

- **What is sent:** the start and end positions of drives, rounded to about 10 m, and your Home Assistant's language. The server also sees your IP address. Positions inside your zones aren't sent.
- **Earlier drives** get names too, newest first. Home Assistant sends at most one request every 15 seconds, so a long list takes a while.
- **Each place is looked up once.** Home Assistant saves the name and uses it again for places within 50 m. The names stay if you turn the lookup off.
- **Names are approximate.** The position can be up to 0.5 km from where the drive really started or ended, and the nearest road on the map isn't always the one you used. Some places have only a county, or no name.
- **If a lookup fails,** Home Assistant tries again after the next drive or restart.

To use another Nominatim server, such as [your own](https://nominatim.org/release-docs/latest/admin/Installation/), enter its address under **Place lookup server**.

The names are © OpenStreetMap contributors, available under the [Open Database License](https://www.openstreetmap.org/copyright).

## Stop or remove

On the comma:

```sh
touch /data/comma-telemetry/disabled      # stop, and stay stopped across reboots
rm /data/comma-telemetry/disabled         # allow it to start at the next boot
/data/comma-telemetry/uninstall.sh        # remove the boot hook and stop the agent
```

`uninstall.sh` leaves `/data/comma-telemetry` in place, so the config and logs survive. To remove everything, delete that folder after you run it.

To remove the integration, delete it under **Settings > Devices & services > Comma Telemetry**. This also deletes the lifetime totals, every saved drive and the saved place names.

## Troubleshooting

- **The integration doesn't appear or fails to load.** Look under **Settings > System > Logs** for `comma_telemetry`.
- **No entities appear.** Run the check on the comma. It shows what the agent sees and whether Home Assistant accepts its message:

  ```sh
  ssh comma@<comma-ip> /data/comma-telemetry/tools/check.sh
  ```

- **The agent stopped starting at boot.** A reinstall of openpilot or a factory reset removes the boot hook. Run the deploy command again.
- **An agent update doesn't finish.** Open the **Agent** update entity. It shows what the update is waiting for, or why the last attempt failed. The agent's log has the details.
- **The agent's log** is at `/data/comma-telemetry/log/agent.log` on the comma.

To share details in a bug report, open the integration's menu and select **Download diagnostics**. The file leaves out the webhook ID, the ABRP credentials, the GPS position and the place names. Read it before you post it.

## Contributing

Contributions are welcome, especially profiles for more cars and checks of the F-150 Lightning signals against a second source.

### Report a problem

[Open an issue](https://github.com/JBassett/comma-telemetry/issues) and include:

- Your car and model year
- Your comma device, and your openpilot fork and version
- Your Home Assistant version and the agent version
- The diagnostics file, if the problem is in Home Assistant

Don't post your webhook URL, ABRP token or API key. Don't post discovery reports or raw logs publicly, because they include the car's GPS position.

### Check signals on your car

The discovery tool shows which messages a profile needs, whether your car broadcasts them, and their decoded values. It only listens and runs at the lowest CPU priority.

1. Copy the agent to the comma. This starts nothing and adds no boot hook.

   ```sh
   scripts/deploy.sh comma@<comma-ip> --copy-only
   ```

2. With the car on, run the discovery tool on the comma:

   ```sh
   ssh comma@<comma-ip>
   /data/comma-telemetry/tools/discover.sh --seconds 120 \
     --report /data/captures/on.json --raw /data/captures/on.csv.gz
   ```

   The tool creates the output folder if it's missing. `--raw` also logs the frames themselves, thinned to changes, so you can look for signals that the profile doesn't list.

   If another tool is polling the car, such as an AutoPi, the output ends with the diagnostic replies it saw. Those are a second source for the same values.

3. Compare the values with a second source. [`docs/signals.md`](docs/signals.md) explains how to do this and where to record the result.
4. Repeat with the car off and plugged in. This shows whether the bus stays awake while charging.
5. Log a drive. Start the tool so that it keeps running when the SSH session drops, and then drive:

   ```sh
   nohup /data/comma-telemetry/tools/discover.sh --seconds 900 \
     --report /data/captures/drive.json --raw /data/captures/drive.csv.gz \
     > /data/captures/drive.txt 2>&1 &
   ```

The report and raw files hold everything the car broadcast, including its GPS position. Keep them private.

### Add a vehicle

1. Run the discovery tool on your car, as described in [Check signals on your car](#check-signals-on-your-car).
2. Create `agent/profiles/<FINGERPRINT>.toml` and a DBC file with only the signals you need. `<FINGERPRINT>` is your car's openpilot fingerprint. Use the Lightning profile as an example.
3. Map each signal to a field in [`catalog.py`](custom_components/comma_telemetry/catalog.py). If a field doesn't exist yet, add it to the catalog first.
4. Run `uv run pytest`. The tests reject fields that aren't in the catalog.
5. Open a pull request. Say how you checked each signal, the way `docs/signals.md` does for the Lightning.

### Development

You need Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run pytest
uv run ruff check .
```

The agent tests need no comma and no openpilot. They run the agent loop against a fake message bus. On the comma, the agent runs on the device's own Python 3.12, so keep agent code compatible with it.

### Release

The integration offers the agent release that has its own version number, so both need the same version and a matching tag.

1. Set the new version in `manifest.json`, `pyproject.toml` and `agent/comma_telemetry_agent/__init__.py`. A test checks that they match.
2. Publish a GitHub release with the tag `v<version>`, for example `v1.2.3`. The agent downloads the source archive of that tag.

An update from Home Assistant doesn't replace `run.sh` in `/data/comma-telemetry`. If a release needs a change to that script, say in the release notes that the agent has to be updated with the deploy script.

### Repository layout

```
agent/
  comma_telemetry_agent/    the agent package
  profiles/                 one TOML file and DBC per vehicle
  tools/discover.sh         bus census and signal check
  tools/check.sh            short foreground run of the agent, with a test post
  install.sh, run.sh        run on the comma
custom_components/
  comma_telemetry/          the Home Assistant integration
schema/                     the wire format (JSON Schema) and examples
scripts/deploy.sh           copy the agent to a comma over SSH and install it
scripts/install-ha.sh       copy the integration into Home Assistant
docs/                       design notes and the signal map
tests/                      agent tests and integration tests
```

## Credits

The Lightning signal definitions come from [opendbc](https://github.com/commaai/opendbc) and from [opendbc pull request 4108](https://github.com/commaai/opendbc/pull/4108). opendbc's MIT licence is in [`agent/profiles/dbc/LICENSE.opendbc`](agent/profiles/dbc/LICENSE.opendbc).

## Licence

MIT. See [`LICENSE`](LICENSE).

Not affiliated with comma.ai, Ford, Home Assistant, Iternio or OpenStreetMap.
