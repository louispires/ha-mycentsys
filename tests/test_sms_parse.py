"""G-Web texts page parsing. Needs no Home Assistant and no network.

The fixtures are made up to the shapes an ASP.NET grid usually takes; replace
or add one saved from the real page once it has been seen.
"""

from __future__ import annotations

import base64
import importlib.util
import sys
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "mycentsys_sms_parse",
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "mycentsys"
    / "sms_parse.py",
)
sms_parse = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = sms_parse
_SPEC.loader.exec_module(sms_parse)

HOST = "www.gweb.co.za"


def _b64(value: str) -> str:
    return base64.b64encode(value.encode()).decode().replace("=", "%3d")


def _url(un="111", ind="0", sv="222", host=HOST, path="/UltraSendSMSM") -> str:
    return f"https://{host}{path}?un={_b64(un)}&ind={_b64(ind)}&sv={_b64(sv)}"


def test_page_url_round_trip():
    page = sms_parse.parse_sms_page_url(_url(), HOST)
    assert (page.user, page.index, page.device) == ("111", "0", "222")
    assert page.device_id == 222
    assert page.query() == {"un": "MTEx", "ind": "MA==", "sv": "MjIy"}


def test_page_url_rejects_other_hosts_and_pages():
    for bad in (
        _url(host="evil.example"),
        _url(path="/Login"),
        _url().replace("https://", "http://"),
        _url(sv="abc"),
        f"https://{HOST}/UltraSendSMSM?un=MTEx",
    ):
        try:
            sms_parse.parse_sms_page_url(bad, HOST)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


LOGIN_HTML = """
<html><body><form method="post" action="./Login" id="form1">
<input type="hidden" name="__VIEWSTATE" value="abc" />
<input type="hidden" name="__EVENTVALIDATION" value="def" />
<input type="hidden" name="__EVENTTARGET" value="" />
<input name="ctl00$Main$txtEmail" type="text" id="txtEmail" />
<input name="ctl00$Main$txtPassword" type="password" id="txtPassword" />
<input name="ctl00$Main$chkRemember" type="checkbox" />
<input name="ctl00$Main$cbRememberMe" type="hidden" value="C" />
<input type="submit" name="ctl00$Main$btnLogin" value="Login" />
</form></body></html>
"""


def test_login_form_keeps_state_and_fills_fields():
    action, data = sms_parse.build_login_form(LOGIN_HTML, "a@example.com", "pw")
    assert action == "./Login"
    assert data["__VIEWSTATE"] == "abc"
    assert data["__EVENTVALIDATION"] == "def"
    assert data["ctl00$Main$txtEmail"] == "a@example.com"
    assert data["ctl00$Main$txtPassword"] == "pw"
    assert data["ctl00$Main$btnLogin"] == "Login"
    assert "ctl00$Main$chkRemember" not in data
    assert data["ctl00$Main$cbRememberMe"] == "U"
    assert sms_parse.looks_like_login_page(LOGIN_HTML)


def test_login_form_missing():
    try:
        sms_parse.build_login_form("<form><input name='q'></form>", "a", "b")
    except ValueError:
        return
    raise AssertionError("found a sign-in form that is not there")


# Shaped like the "SMS Messages" grid on a G-Web SMS Commands page (DevExpress):
# headers in tables nested inside cells, rows in a table of their own.
GRID = """
<table id="grid"><tr><td>
<table><tr><td></td><td></td><td></td></tr>
<tr>
 <td><table><tr><td>Time</td><td></td></tr></table></td>
 <td><table><tr><td>Text</td><td></td></tr></table></td>
 <td><table><tr><td>Status</td><td></td></tr></table></td>
</tr></table>
<table><tr><td></td><td></td><td></td></tr>
<tr><td>2026-12-11 17:23:40</td>
 <td>MSG:0 IMEI:000000000000000 GATE 26/12/11 17:24 13.78V NET:3/5, 2 FW:3.2.0
 OUT1: OFF</td><td>Incoming SMS</td></tr>
<tr><td>2026-12-11 17:23:29</td><td>P.XXXX.STATUS</td>
 <td>SMS Delivered Successfully</td></tr>
<tr><td>2026-12-11 18:05:02</td><td>Kaya 959: your entry code is 482913. Good luck!</td>
 <td>Incoming SMS</td></tr>
<tr><td>2026-12-11 18:05:02</td><td>Kaya 959: your entry code is 482913. Good luck!</td>
 <td>Incoming SMS</td></tr>
</table>
</td></tr></table>
<script>var x = "<tr><td>2026-01-01 00:00</td><td>nope</td><td>Incoming SMS</td></tr>";</script>
"""


def test_grid_keeps_incoming_only_newest_first():
    messages = sms_parse.parse_sms_table(GRID)
    assert len(messages) == 2  # the repeated row counts once; the command is out
    newest, older = messages
    assert newest.text.startswith("Kaya 959")
    assert newest.code == "482913"
    assert newest.received_at.hour == 18
    assert older.text.startswith("MSG:0 IMEI:")
    assert older.incoming


def test_grid_can_include_sent_commands():
    messages = sms_parse.parse_sms_table(GRID, incoming_only=False)
    assert [m.status for m in messages][-1] == "SMS Delivered Successfully"
    assert messages[-1].text == "P.XXXX.STATUS"


def test_code_ignores_phone_numbers_and_amounts():
    assert sms_parse.SmsMessage("x", "Call 0110000000 to claim").code is None
    assert sms_parse.SmsMessage("x", "You have R5.00 airtime").code is None
    assert sms_parse.SmsMessage("x", "PIN 7731").code == "7731"


def test_empty_grid():
    assert sms_parse.parse_sms_table("<table><tr><td></td></tr></table>") == []


def test_uid_is_stable():
    a = sms_parse.SmsMessage("2026-12-11 14:02:00", "y", "Incoming SMS")
    b = sms_parse.SmsMessage("2026-12-11 14:02:00", "y", "Incoming SMS")
    assert a.uid == b.uid
    assert a.uid != sms_parse.SmsMessage("2026-12-11 14:03:00", "y").uid
