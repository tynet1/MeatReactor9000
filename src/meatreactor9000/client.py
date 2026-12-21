"""HTTP client for the Nucleares webserver.

This client can only send GET requests. It has no way to change the game, and
none should be added here.
"""

import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable
from datetime import datetime, timezone

from .errors import RequestFailed, ResponseInvalid, VariableNotFound
from .observation import Observation
from .variables import VARIABLES, Kind, Value, parse

# "localhost" rather than 127.0.0.1 because the game was found listening on
# IPv6 only under Wine/Proton.
DEFAULT_URL = "http://localhost:8785"
DEFAULT_TIMEOUT = 5.0
MAX_RESPONSE_BYTES = 4 * 1024 * 1024

_NAME = re.compile(r"[A-Z0-9_]+")
_PATTERN = re.compile(r"[A-Z0-9_*]+")


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class NuclearesClient:
    def __init__(self, base_url: str = DEFAULT_URL, timeout: float = DEFAULT_TIMEOUT):
        parts = urllib.parse.urlsplit(base_url)
        if parts.scheme != "http" or not parts.hostname or parts.query or parts.fragment:
            raise ValueError(f"expected a URL such as {DEFAULT_URL}, got {base_url!r}")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        # The game is on the local network, so ignore any proxy settings.
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirects()
        )

    def read_one(self, name: str) -> str:
        """Return the raw text of one variable."""
        name = _checked(name, _NAME)
        text = self._get({"variable": name}).strip()
        if text == "NOT FOUND":
            raise VariableNotFound(name)
        return text

    def read_batch(self, patterns: Iterable[str]) -> dict[str, str]:
        """Return the raw text of every variable matching the patterns, in one request.

        `*` is a wildcard. Variables the game does not return are left out.
        """
        checked = [_checked(pattern, _PATTERN) for pattern in patterns]
        if not checked:
            raise ValueError("no variables requested")
        body = self._get({"variable": "WEBSERVER_BATCH_GET", "value": ",".join(checked)})
        values = _decode_json(body)
        values = values.get("values") if isinstance(values, dict) else None
        if isinstance(values, str):
            values = _decode_json(values)
        if not isinstance(values, dict):
            raise ResponseInvalid("batch response has no 'values' object")
        return {name.upper(): _as_text(value) for name, value in values.items()}

    def list_variables(self) -> list[str]:
        """Return the names the game says can be read."""
        names: dict[str, None] = {}
        for line in self._get({"variable": "WEBSERVER_LIST_VARIABLES"}).splitlines():
            method, separator, rest = line.partition(":")
            if separator and method.strip().upper() != "GET":
                continue
            for name in (rest if separator else line).split(","):
                if name.strip():
                    names[name.strip().upper()] = None
        if not names:
            raise ResponseInvalid("variable list is empty")
        return list(names)

    def observe(self) -> Observation:
        """Read every variable in `VARIABLES` and return them as one observation.

        NuCon found that batch reads return text variables as numeric codes, so
        those are read one at a time after the batch. The readings can therefore
        be a few requests apart, not one instant.
        """
        batched = [name for name, kind in VARIABLES.items() if kind is not Kind.TEXT]
        found = self.read_batch(batched)
        raw = {name: found[name] for name in batched if name in found}
        for name, kind in VARIABLES.items():
            if kind is Kind.TEXT:
                try:
                    raw[name] = self.read_one(name)
                except VariableNotFound:
                    pass
        captured_at = datetime.now(timezone.utc)

        values: dict[str, Value] = {}
        problems: dict[str, str] = {}
        for name, kind in VARIABLES.items():
            values[name] = None
            if name not in raw:
                problems[name] = "not returned by the game"
                continue
            try:
                values[name] = parse(raw[name], kind)
            except ValueError as error:
                problems[name] = str(error)

        version = values["GAME_VERSION"]
        if not isinstance(version, str):
            raise ResponseInvalid("the game did not report GAME_VERSION")
        return Observation(captured_at, version, values, raw, problems)

    def _get(self, query: dict[str, str]) -> str:
        url = f"{self.base_url}/?{urllib.parse.urlencode(query)}"
        request = urllib.request.Request(url, method="GET")
        what = f"reading {query['variable']} from {self.base_url}"
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                if response.status != 200:
                    raise RequestFailed(f"{what} returned HTTP {response.status}")
                body = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as error:
            error.close()
            raise RequestFailed(f"{what} returned HTTP {error.code}") from error
        except (OSError, http.client.HTTPException) as error:
            raise RequestFailed(f"{what} failed: {error}") from error
        if len(body) > MAX_RESPONSE_BYTES:
            raise ResponseInvalid(f"response is larger than {MAX_RESPONSE_BYTES} bytes")
        try:
            return body.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ResponseInvalid("response is not UTF-8 text") from error


def _checked(name: str, allowed: re.Pattern[str]) -> str:
    name = name.strip().upper()
    if not allowed.fullmatch(name):
        raise ValueError(f"not a variable name: {name!r}")
    if name.startswith("FUN_"):
        # These trigger game events. Nothing says a GET is safe, so never ask.
        raise ValueError(f"{name} triggers a game event and cannot be read")
    return name


def _decode_json(text: str) -> object:
    # Keep numbers as the text the game sent, so `raw` is exact.
    try:
        return json.loads(text, parse_float=str, parse_int=str, parse_constant=str)
    except (ValueError, RecursionError) as error:
        raise ResponseInvalid(f"response is not valid JSON: {error}") from error


def _as_text(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return str(value)
    return json.dumps(value)
