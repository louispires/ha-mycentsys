"""Reads a GSM device's received texts from the G-Web web portal.

The app API that gweb.py uses has no call for texts, so this signs in to the
portal itself with the account's email and password and reads the texts page,
the same page a person opens in a browser. It needs a session with its own
cookie jar, because the portal keeps the sign-in in a cookie.
"""

from __future__ import annotations

import logging
from urllib.parse import urljoin, urlsplit

import aiohttp

from .api import MyCentsysAuthError, MyCentsysError
from .sms_parse import (
    SMS_PAGE_PATH,
    SmsMessage,
    SmsPage,
    build_login_form,
    looks_like_login_page,
    parse_sms_table,
)

_LOGGER = logging.getLogger(__name__)

_TIMEOUT = aiohttp.ClientTimeout(total=30)
_LOGIN_PATH = "/Login"


class GwebPortal:
    """Email-and-password access to the G-Web portal's texts page."""

    def __init__(
        self, session: aiohttp.ClientSession, base_url: str, email: str, password: str
    ) -> None:
        self._session = session
        self._base = base_url.rstrip("/")
        self._host = urlsplit(self._base).hostname
        self._email = email
        self._password = password
        self._signed_in = False

    async def async_login(self) -> None:
        html, url = await self._get(_LOGIN_PATH)
        try:
            action, data = build_login_form(html, self._email, self._password)
        except ValueError as err:
            raise MyCentsysError(f"G-Web sign-in page changed: {err}") from err
        target = urljoin(url, action or url)
        if urlsplit(target).hostname != self._host:
            # Never post the password to anywhere but the portal itself.
            raise MyCentsysError("G-Web sign-in form points off the portal")
        html, _ = await self._post(target, data)
        if looks_like_login_page(html):
            raise MyCentsysAuthError("G-Web did not accept the email and password")
        self._signed_in = True

    async def async_get_messages(self, page: SmsPage) -> list[SmsMessage]:
        """Texts on one device's page, signing in again once if needed."""
        for attempt in range(2):
            if not self._signed_in:
                await self.async_login()
            html, _ = await self._get(SMS_PAGE_PATH, params=page.query())
            if looks_like_login_page(html):
                self._signed_in = False
                if attempt == 0:
                    continue
                raise MyCentsysAuthError("G-Web keeps asking to sign in")
            messages = parse_sms_table(html)
            _LOGGER.debug(
                "G-Web texts page for %s: %d messages", page.device, len(messages)
            )
            return messages
        return []

    async def _get(self, path: str, **kwargs) -> tuple[str, str]:
        return await self._request("GET", f"{self._base}{path}", **kwargs)

    async def _post(self, url: str, data: dict) -> tuple[str, str]:
        return await self._request("POST", url, data=data)

    async def _request(self, method: str, url: str, **kwargs) -> tuple[str, str]:
        try:
            async with self._session.request(
                method, url, timeout=_TIMEOUT, allow_redirects=True, **kwargs
            ) as resp:
                text = await resp.text()
                if resp.status >= 400:
                    raise MyCentsysError(f"G-Web portal HTTP {resp.status}")
                if resp.url.host != self._host:
                    raise MyCentsysError("G-Web portal redirected off the portal")
                return text, str(resp.url)
        except aiohttp.ClientError as err:
            raise MyCentsysError(f"G-Web portal unreachable: {err}") from err
        except TimeoutError as err:
            raise MyCentsysError("G-Web portal timed out") from err
