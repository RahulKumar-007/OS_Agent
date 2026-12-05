"""
Session bearer-token authentication for AEGIS REST and WebSocket endpoints.
"""
import hmac
import os
import secrets
from typing import Optional

from fastapi import Request, WebSocket

_ENV_TOKEN = os.environ.get("AEGIS_API_TOKEN", "").strip()
_api_token: str = _ENV_TOKEN or secrets.token_urlsafe(32)
_auth_enabled: bool = False


def configure_auth(enabled: bool = True, token: Optional[str] = None) -> str:
    """Configure whether API/WS bearer-token auth is enforced and set the active token."""
    global _auth_enabled, _api_token
    if os.environ.get("AEGIS_DISABLE_AUTH", "").strip().lower() in ("1", "true", "yes"):
        _auth_enabled = False
    else:
        _auth_enabled = bool(enabled)

    env_tok = os.environ.get("AEGIS_API_TOKEN", "").strip()
    if token:
        _api_token = token
    elif env_tok:
        _api_token = env_tok
    elif not _api_token:
        _api_token = secrets.token_urlsafe(32)
    return _api_token


def is_auth_enabled() -> bool:
    """Return True if bearer-token authentication is currently enforced."""
    return _auth_enabled


def get_api_token() -> str:
    """Return the active session API token."""
    return _api_token


def verify_token(candidate: Optional[str]) -> bool:
    """Constant-time verification of a candidate API token."""
    if not candidate or not _api_token:
        return False
    return hmac.compare_digest(candidate.strip(), _api_token)


def extract_token_from_request(request: Request) -> Optional[str]:
    """Extract bearer token from Authorization header, X-AEGIS-Token header, or query param."""
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    x_token = request.headers.get("x-aegis-token")
    if x_token:
        return x_token.strip()
    q_token = request.query_params.get("token")
    if q_token:
        return q_token.strip()
    return None


def extract_token_from_websocket(websocket: WebSocket) -> Optional[str]:
    """Extract bearer token from WebSocket query string or headers."""
    q_token = websocket.query_params.get("token")
    if q_token:
        return q_token.strip()
    auth_header = websocket.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    x_token = websocket.headers.get("x-aegis-token")
    if x_token:
        return x_token.strip()
    return None
