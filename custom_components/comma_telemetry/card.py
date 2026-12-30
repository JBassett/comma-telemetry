"""Serves the script of the latest drives card to the dashboards.

The card gets its drives from the websocket command in calendar.py.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import DOMAIN

CARD_FILE = Path(__file__).parent / "frontend" / "drives-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILE.name}"


async def async_setup_card(hass: HomeAssistant) -> None:
    if frontend.DOMAIN not in hass.config.components:
        return
    # Browsers keep the script for a month, so its URL has to change when it does.
    content = await hass.async_add_executor_job(CARD_FILE.read_bytes)
    version = hashlib.sha256(content).hexdigest()[:12]
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(CARD_FILE))])
    # Every dashboard loads it this way, so there is no dashboard resource to add.
    frontend.add_extra_js_url(hass, f"{CARD_URL}?v={version}")
