# comma-telemetry

Vehicle and openpilot telemetry from a comma device to Home Assistant, read passively from the CAN bus. No OBD polling and no openpilot fork.

It has two parts:

- **Agent** (`agent/`): a small process on the comma. It listens to the CAN stream and state messages openpilot already publishes, decodes them, and posts JSON to Home Assistant.
- **Integration** (`custom_components/comma_telemetry/`): a Home Assistant custom integration. It registers the webhook, creates the entities, keeps drive statistics, and can forward live data to A Better Routeplanner (ABRP).

Data flows one way, from the device to Home Assistant. Nothing here can send commands to the comma or the car.

## Status

This is a first scaffold. Know what has and has not been run:

| Part | State |
|---|---|
| Agent logic (decode, profiles, drive stats, transport) | Unit tested off the device, including a cross-check of the CAN decoder against `cantools` |
| Agent on a real comma | **Not run yet** |
| Install, update and uninstall on the comma | Tested end to end in a sandbox, with stand-ins for openpilot and Home Assistant. **Not run on a device yet** |
| Integration (config flow, webhook, entities, ABRP export) | Tested with Home Assistant's test harness (2026.2.3), not in a live instance |
| Discovery tool on a real comma | Run three times on a comma four with StarPilot: truck off and charging, truck on, and the start of a drive |
| F-150 Lightning signals | All 27 messages seen on a 2023 Standard Range truck. **Six signals compared with a second source**: speed, gear, pack voltage, outside temperature and both motor temperatures. The rest have believable values and are unchecked. See `docs/signals.md` |

The first job is to confirm the signals on the truck. Do that before relying on any value.

## Check the signals on your truck first

1. Copy the agent to the comma. This starts nothing and adds no boot hook.

   ```sh
   scripts/deploy.sh comma@<comma-ip> --copy-only
   ```

2. With the truck on, run the discovery tool on the comma.

   ```sh
   ssh comma@<comma-ip>
   /data/comma-telemetry/tools/discover.sh --seconds 120 \
     --report /data/captures/on.json --raw /data/captures/on.csv.gz
   ```

   It lists each message the profile needs, whether it is on the bus, and the decoded values. The tool creates the output folder if it is missing. `--raw` also logs the frames themselves, thinned to changes, so signals the profile does not list can be found afterwards.

   If another tool is polling the car, such as an AutoPi, the output ends with the diagnostic replies it saw. Those are a second source for the same values.

3. Compare the values with a second source, such as the AutoPi readings. `docs/signals.md` explains how and where to record the result.

4. Repeat with the truck off and plugged in. This shows whether the bus stays awake while charging.

5. Log a drive. Start the tool so that it keeps running when the SSH session drops, then drive:

   ```sh
   nohup /data/comma-telemetry/tools/discover.sh --seconds 900 \
     --report /data/captures/drive.json --raw /data/captures/drive.csv.gz \
     > /data/captures/drive.txt 2>&1 &
   ```

   The tool only listens, and it runs at the lowest CPU priority. It used about 20 % of one core while driving, before it learned to skip the panda's forwarded copies of each frame.

The report and raw files hold everything the car broadcast, including its GPS position. Keep them private.

## Install

Do the Home Assistant half first. The agent needs the webhook URL it creates.

### 1. Home Assistant

1. Install the integration in one of two ways.

   **With HACS.** In HACS, open the menu in the top right corner and choose **Custom repositories**. Add `https://github.com/JBassett/comma-telemetry` with the type **Integration**. Then search HACS for **Comma Telemetry** and download it.

   **By hand.** Copy the integration into your Home Assistant configuration folder, the one that holds `configuration.yaml`:

   ```sh
   scripts/install-ha.sh /path/to/homeassistant/config        # a folder on this computer
   scripts/install-ha.sh root@homeassistant.local:/config     # or over SSH
   ```

   Copying `custom_components/comma_telemetry` there by hand does the same.

2. Restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration** and choose **Comma Telemetry**. The name you give it becomes the device name.
4. Copy the webhook URL from the confirmation dialog. You can see it again under **Configure**.

The car posts to this URL from the road, so its host must be your external Home Assistant address. If the dialog shows an internal address, keep the `/api/webhook/...` part and swap in the external host. Treat the URL like a password.

If the integration does not appear or fails to load, look under **Settings > System > Logs** for `comma_telemetry`. It has been tested against Home Assistant 2026.2.3 only.

### 2. Agent on the comma

Run this from the repository on your computer, with the comma on a network that can reach Home Assistant:

```sh
scripts/deploy.sh comma@<comma-ip> 'https://<home-assistant>/api/webhook/<id>'
```

It copies the agent to `/data/comma-telemetry` and writes `config.json`. Then it runs the agent for 12 seconds as a check and prints what it found: the car, the profile, every field, and its own CPU use. It posts one message to Home Assistant.

- **Check passed:** it adds one line to `/data/continue.sh`, so the agent starts at boot, and starts it now.
- **Check failed:** it stops there. No boot hook, nothing started. The output says why. The common causes are a URL the comma cannot reach from its current network, and a webhook ID that is not the one the integration created.

It never touches `/data/openpilot`, so openpilot updates leave it alone.

You can run the check on its own at any time:

```sh
ssh comma@<comma-ip> /data/comma-telemetry/tools/check.sh
```

If you reinstall openpilot through the setup screen or factory reset the device, the boot hook is gone. Run the deploy command again.

### 3. Look at the result

Open the device under **Settings > Devices & services > Comma Telemetry**. Entities appear as the agent reports each field for the first time, so vehicle values show up once the truck is awake.

Worth watching in the first days:

- **Agent CPU usage**, parked and driving.
- **Online** and **Last seen** during a drive. They show whether the comma's data connection reaches Home Assistant from the road.
- The battery values next to another source, such as an OBD dongle, while you still have one.

### ABRP export

In Home Assistant, open the integration, choose **Configure**, and turn on **Send live data to ABRP**. You need your ABRP user token and an Iternio API key.

The export runs in Home Assistant, so it needs your Home Assistant instance to be reachable while you drive.

If another device already sends live data to ABRP for this vehicle, turn that off first. Two senders on one token would feed ABRP two sets of readings.

## Stop or remove the agent

On the comma:

```sh
touch /data/comma-telemetry/disabled      # stop, and stay stopped across reboots
rm /data/comma-telemetry/disabled         # allow it to start at the next boot
/data/comma-telemetry/uninstall.sh        # remove the boot hook and stop
```

Disable the agent before you report a driving problem to your fork's developers.

## Repository layout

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

## Development

Requires Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run pytest
uv run ruff check .
```

The agent tests need no comma and no openpilot. They run the agent loop against a fake message bus.

## Add a vehicle

1. Create `agent/profiles/<FINGERPRINT>.toml` and a DBC with only the signals you need.
2. Map each signal to a field from `custom_components/comma_telemetry/catalog.py`. Add new fields to the catalog first.
3. Run `uv run pytest`. The tests reject fields that are not in the catalog.

Cars without a profile still report speed, gear, doors, cruise state, engagement, location and device health, because those come from openpilot's own messages.

## Secrets

Keep webhook URLs, ABRP tokens and API keys out of the repository. `config.json` is in `.gitignore`. Treat the webhook URL like a password: anyone who has it can post data to the integration.

## Credits

The Lightning signal definitions come from [opendbc](https://github.com/commaai/opendbc) and from opendbc pull request 4108. opendbc's MIT licence is in `agent/profiles/dbc/LICENSE.opendbc`.

## Licence

MIT. See `LICENSE`.

Not affiliated with comma.ai, Ford, Home Assistant or Iternio.
