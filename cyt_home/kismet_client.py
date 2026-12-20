"""Connection to Kismet's web API: address, login and error messages in one place.

Settings ("kismet" in the config file): url, auth, username, password, api_key.
auth "auto" reads the login from Kismet's own config file and is only ever used for a Kismet on this computer.
"""
import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

KISMET_CONF = os.environ.get("CYT_KISMET_CONF", "/etc/kismet/kismet_site.conf")
DEFAULTS = {"url": "http://127.0.0.1:2501", "auth": "auto", "username": "", "read_from": "files"}


class KismetError(Exception):
    """A problem to show to the person using the page."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):  # a redirect would carry the login to another server
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def clean_url(v):
    """The address without a trailing slash, or None when it isn't a plain http(s) address."""
    if not isinstance(v, str) or len(v) > 300 or re.search(r"[\s\x00-\x1f]", v):
        return None
    v = v.rstrip("/")
    try:
        u = urllib.parse.urlsplit(v)
        u.port
    except ValueError:
        return None
    return v if u.scheme in ("http", "https") and u.hostname and not u.username and not u.password and not u.query and not u.fragment else None


class KismetClient:
    def __init__(self, settings, conf=None):
        self.settings = settings  # function returning the current "kismet" settings
        self.conf = conf or KISMET_CONF

    def option(self, name):
        return (self.settings() or {}).get(name) or DEFAULTS.get(name, "")

    @property
    def url(self):
        return self.option("url")

    def is_local(self):
        return urllib.parse.urlsplit(self.url).hostname in ("127.0.0.1", "localhost", "::1")

    def _login(self):
        auth = self.option("auth")
        if auth == "token":
            return {"Cookie": "KISMET=" + self.option("api_key")}
        user, pw = self.option("username"), self.option("password")
        if auth == "auto":
            if not self.is_local():
                raise KismetError("Enter a Kismet login in Settings. The automatic login only works for a Kismet on this computer")
            user = pw = ""
            try:
                with open(self.conf) as f:
                    for line in f:
                        if line.startswith("httpd_username="):
                            user = line.split("=", 1)[1].strip()
                        elif line.startswith("httpd_password="):
                            pw = line.split("=", 1)[1].strip()
            except OSError:
                raise KismetError(f"Could not read Kismet's login from {self.conf}. Enter it in Settings")
        return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}

    def request(self, path, body=None, timeout=20):
        req = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **self._login()})
        try:
            with _opener.open(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise KismetError("Kismet refused the login")
            raise KismetError(f"Kismet answered with error {e.code}")
        except ValueError:
            raise KismetError("That address answers, but not like Kismet")
        except OSError as e:
            raise KismetError(f"No answer from Kismet at {self.url} ({getattr(e, 'reason', None) or e})")

    def test(self):
        sources = self.request("/datasource/all_sources.json", timeout=10)
        if not isinstance(sources, list) or not all(isinstance(s, dict) for s in sources):
            raise KismetError("That address answers, but not like Kismet")
        names = [str(s.get("kismet.datasource.name") or "unnamed") for s in sources if s.get("kismet.datasource.running")]
        return "Connected. " + (f"Radios running: {', '.join(names)[:200]}" if names else "No radio is running")
