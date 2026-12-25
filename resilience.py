"""Transport failures only. Never replay a tool or a write."""
from urllib.error import HTTPError, URLError
from http.client import IncompleteRead
import json


def failure(exc):
    if isinstance(exc, HTTPError):
        return "MODEL_BUSY" if exc.code in (429, 502, 503, 504) else "MODEL_HTTP"
    if isinstance(getattr(exc, "reason", exc), TimeoutError):
        return "MODEL_TIMEOUT"
    if isinstance(exc, (URLError, ConnectionError, IncompleteRead)):
        return "MODEL_NETWORK"
    return "MODEL_RESPONSE"


MODEL_ERRORS = (OSError, IncompleteRead, json.JSONDecodeError, KeyError,
                TypeError, IndexError, AttributeError, ValueError)
