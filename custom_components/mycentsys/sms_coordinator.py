"""Polls one GSM device's texts page and announces each new text once."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import MyCentsysAuthError, MyCentsysError
from .const import DOMAIN, EVENT_SMS_RECEIVED, GWEB_URL
from .gweb_portal import GwebPortal
from .sms_parse import SmsMessage, SmsPage

_LOGGER = logging.getLogger(__name__)

# Remember enough ids to cover the page's whole list, and a little more.
_SEEN_LIMIT = 500
_STORE_VERSION = 1


@dataclass(slots=True)
class SmsData:
    messages: list[SmsMessage] = field(default_factory=list)

    @property
    def latest(self) -> SmsMessage | None:
        return self.messages[0] if self.messages else None


class SmsCoordinator(DataUpdateCoordinator[SmsData]):
    """One per account; reads the texts of the device the options name."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        region: str,
        page: SmsPage,
        email: str,
        password: str,
        interval: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_sms",
            update_interval=timedelta(seconds=interval),
            config_entry=entry,
        )
        self.page = page
        session = async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
        self._portal = GwebPortal(session, GWEB_URL[region], email, password)
        self._store: Store[dict] = Store(
            hass, _STORE_VERSION, f"{DOMAIN}.sms_seen.{entry.entry_id}"
        )
        self._seen: list[str] | None = None

    async def _async_update_data(self) -> SmsData:
        try:
            messages = await self._portal.async_get_messages(self.page)
        except MyCentsysAuthError as err:
            # Wrong portal password: say so, but leave the gates working.
            raise UpdateFailed(f"G-Web portal sign-in failed: {err}") from err
        except MyCentsysError as err:
            raise UpdateFailed(str(err)) from err

        if self._seen is None:
            stored = await self._store.async_load()
            if stored is None:
                # First run ever: treat what is already there as old news.
                self._seen = [m.uid for m in messages]
                await self._async_save()
                return SmsData(messages)
            self._seen = list(stored.get("seen", []))

        known = set(self._seen)
        new = [m for m in reversed(messages) if m.uid not in known]  # oldest first
        for message in new:
            self.hass.bus.async_fire(
                EVENT_SMS_RECEIVED,
                {
                    "gweb_device_id": self.page.device_id,
                    "text": message.text,
                    "received": message.received,
                    "code": message.code,
                },
            )
            self._seen.append(message.uid)
        if new:
            await self._async_save()
        return SmsData(messages)

    async def _async_save(self) -> None:
        assert self._seen is not None
        self._seen = self._seen[-_SEEN_LIMIT:]
        await self._store.async_save({"seen": self._seen})
