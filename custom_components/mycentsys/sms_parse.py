"""Pure helpers for the G-Web texts page: no Home Assistant, no network.

G-Web's portal is a classic ASP.NET site. Its sign-in page is a form full of
hidden state fields, and the texts page shows what the device's SIM received as
an HTML table. Both are parsed with the standard library only, so the tests can
run anywhere.

The texts sit in the "SMS Messages" grid on a device's SMS Commands page. Each
row has three cells: when, the text, and a status. "Incoming SMS" marks a text
the SIM received; "SMS Delivered Successfully" and the like mark commands G-Web
sent to the device. The grid shows no sender.
"""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

SMS_PAGE_PATH = "/UltraSendSMSM"

_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%d %b %Y %H:%M",
    "%d %B %Y %H:%M",
    "%m/%d/%Y %I:%M:%S %p",
    "%m/%d/%Y %I:%M %p",
)
_CODE = re.compile(r"(?<![\d.,])(\d{4,8})(?!\d|[.,]\d)")

INCOMING_STATUS = "incoming"


@dataclass(frozen=True, slots=True)
class SmsPage:
    """Where one device's texts live: the three query values G-Web uses."""

    user: str
    index: str
    device: str

    @property
    def device_id(self) -> int:
        return int(self.device)

    def query(self) -> dict[str, str]:
        def enc(value: str) -> str:
            return base64.b64encode(value.encode()).decode()

        return {"un": enc(self.user), "ind": enc(self.index), "sv": enc(self.device)}


@dataclass(frozen=True, slots=True)
class SmsMessage:
    received: str
    text: str
    status: str = ""

    @property
    def incoming(self) -> bool:
        return INCOMING_STATUS in self.status.lower()

    @property
    def uid(self) -> str:
        """Stable id, so the same text is never announced twice."""
        raw = f"{self.received}\x1f{self.text}".encode()
        return hashlib.sha1(raw).hexdigest()[:16]

    @property
    def received_at(self) -> datetime | None:
        return parse_datetime(self.received)

    @property
    def code(self) -> str | None:
        """The first 4 to 8 digit number in the text, as most PINs are."""
        match = _CODE.search(self.text)
        return match.group(1) if match else None


def parse_sms_page_url(url: str, expected_host: str) -> SmsPage:
    """Read un, ind and sv from the link G-Web shows for a device's texts.

    Raises ValueError when the link is not a G-Web texts page on the expected
    host, so a portal password is never sent anywhere else.
    """
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or parts.hostname != expected_host:
        raise ValueError("not a G-Web address for this region")
    if parts.path.rstrip("/").lower() != SMS_PAGE_PATH.lower():
        raise ValueError("not the G-Web texts page")
    query = parse_qs(parts.query)

    def dec(key: str) -> str:
        values = query.get(key)
        if not values:
            raise ValueError(f"missing {key}")
        try:
            return base64.b64decode(values[0], validate=True).decode()
        except ValueError as err:
            raise ValueError(f"unreadable {key}") from err

    page = SmsPage(user=dec("un"), index=dec("ind"), device=dec("sv"))
    if not page.device.isdigit():
        raise ValueError("sv is not a device id")
    return page


def parse_datetime(value: str) -> datetime | None:
    value = " ".join(value.split())
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


# -- forms -----------------------------------------------------------------


@dataclass(slots=True)
class FormField:
    name: str
    type: str
    value: str
    id: str


class _FormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[dict] = []
        self._current: dict | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "form":
            self._current = {"action": a.get("action", ""), "fields": []}
            self.forms.append(self._current)
        elif tag == "input" and self._current is not None and a.get("name"):
            self._current["fields"].append(
                FormField(
                    name=a["name"],
                    type=a.get("type", "text").lower(),
                    value=a.get("value", ""),
                    id=a.get("id", ""),
                )
            )

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._current = None


def build_login_form(html: str, email: str, password: str) -> tuple[str, dict]:
    """Fill G-Web's sign-in form, keeping every hidden ASP.NET state field.

    Returns the form's action and the fields to post. Raises ValueError when no
    form with a password box is found.
    """
    parser = _FormParser()
    parser.feed(html)
    for form in parser.forms:
        fields: list[FormField] = form["fields"]
        if not any(f.type == "password" for f in fields):
            continue
        data: dict[str, str] = {}
        email_set = False
        submit: FormField | None = None
        for f in fields:
            label = f"{f.name} {f.id}".lower()
            if f.type == "password":
                data[f.name] = password
            elif (
                f.type in ("text", "email")
                and not email_set
                and ("email" in label or "user" in label or "login" in label)
            ):
                data[f.name] = email
                email_set = True
            elif f.type in ("submit", "image"):
                if submit is None and "login" in label:
                    submit = f
            elif f.type == "checkbox":
                continue  # leave "remember me" off
            elif "remember" in label:
                # A styled checkbox keeps its state in a hidden field: C or U.
                data[f.name] = "U"
            else:
                data[f.name] = f.value
        if not email_set:
            # First visible text box, if nothing was labelled as the email.
            for f in fields:
                if f.type in ("text", "email"):
                    data[f.name] = email
                    email_set = True
                    break
        if not email_set:
            continue
        if submit is not None:
            data[submit.name] = submit.value or "Login"
        elif "__EVENTTARGET" in data:
            # A script-driven button posts back with its own name as the target.
            button = next(
                (
                    f.name
                    for f in fields
                    if "login" in f.name.lower() and f.type == "hidden"
                ),
                None,
            )
            if button:
                data["__EVENTTARGET"] = button
        return form["action"], data
    raise ValueError("no sign-in form on the page")


def looks_like_login_page(html: str) -> bool:
    parser = _FormParser()
    parser.feed(html)
    return any(f.type == "password" for form in parser.forms for f in form["fields"])


# -- the texts table -------------------------------------------------------


class _TableParser(HTMLParser):
    """Every table row as a list of its own cells' text.

    The grid nests tables inside cells, so rows and cells are kept on stacks
    and text goes only to the innermost open cell.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._rows: list[list[str]] = []
        self._cells: list[list[str] | None] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "tr":
            self._rows.append([])
            self._cells.append(None)
        elif tag in ("td", "th") and self._rows:
            self._cells[-1] = []
        elif tag == "br" and self._cells and self._cells[-1] is not None:
            self._cells[-1].append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in ("td", "th") and self._cells and self._cells[-1] is not None:
            self._rows[-1].append(" ".join("".join(self._cells[-1]).split()))
            self._cells[-1] = None
        elif tag == "tr" and self._rows:
            row = self._rows.pop()
            self._cells.pop()
            if any(row):
                self.rows.append(row)

    def handle_data(self, data: str) -> None:
        if self._skip or not self._cells:
            return
        cell = self._cells[-1]
        if cell is not None:
            cell.append(data)


def parse_sms_table(html: str, *, incoming_only: bool = True) -> list[SmsMessage]:
    """Texts in the grid, newest first. By default only ones the SIM received."""
    parser = _TableParser()
    parser.feed(html)

    messages: list[SmsMessage] = []
    for cells in parser.rows:
        if len(cells) < 2 or parse_datetime(cells[0]) is None:
            continue
        message = SmsMessage(
            received=cells[0],
            text=cells[1],
            status=cells[2] if len(cells) > 2 else "",
        )
        if not message.text or (incoming_only and not message.incoming):
            continue
        messages.append(message)

    seen: set[str] = set()
    unique = [m for m in messages if not (m.uid in seen or seen.add(m.uid))]
    unique.sort(key=lambda m: m.received_at or datetime.min, reverse=True)
    return unique
