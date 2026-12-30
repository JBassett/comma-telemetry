"""Constants for the Comma Telemetry integration."""
from __future__ import annotations

DOMAIN = "comma_telemetry"

# Version of the wire format this integration accepts.
SCHEMA_VERSION = 1
MAX_PAYLOAD_BYTES = 64 * 1024

# The agent sends a heartbeat every 120 s while the car is asleep.
ONLINE_TIMEOUT_S = 300

RELEASE_URL = "https://github.com/JBassett/comma-telemetry/releases/tag/v{version}"

CONF_ABRP_ENABLED = "abrp_enabled"
CONF_ABRP_TOKEN = "abrp_token"
CONF_ABRP_API_KEY = "abrp_api_key"
CONF_ABRP_CAR_MODEL = "abrp_car_model"
CONF_ABRP_INTERVAL = "abrp_interval"
DEFAULT_ABRP_INTERVAL = 5

CONF_PLACES_ENABLED = "places_enabled"
CONF_PLACES_SERVER = "places_server"
DEFAULT_PLACES_SERVER = "https://nominatim.openstreetmap.org"
PLACES_POLICY_URL = "https://operations.osmfoundation.org/policies/nominatim/"

DEVICE_MODELS = {
    "mici": "comma four",
    "tizi": "comma 3X",
    "tici": "comma three",
}
