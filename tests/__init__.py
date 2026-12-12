"""Default suite is offline. Live platform checks must use a separate opt-in runner."""
import os
import requests

os.environ["PYTHON_DOTENV_DISABLED"] = "1"
# Mocked requests must not spend the real scanner's daily call allowance.
os.environ["DISABLE_DISK_SCAN_CACHE"] = "1"


def _deny_live_http(self, method, url, *args, **kwargs):
    raise AssertionError(f"Offline tests attempted unmocked HTTP: {method} {url}")


requests.sessions.Session.request = _deny_live_http
