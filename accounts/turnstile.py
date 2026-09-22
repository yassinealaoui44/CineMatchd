from dataclasses import dataclass

import requests
from django.conf import settings


SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


@dataclass(frozen=True)
class TurnstileResult:
    success: bool
    unavailable: bool = False
    reason: str = "invalid"


def verify_turnstile(token, *, remote_ip, expected_hostname):
    if not token:
        return TurnstileResult(False, reason="missing_token")
    if len(token) > 2048:
        return TurnstileResult(False, reason="invalid_token")

    payload = {
        "secret": settings.TURNSTILE_SECRET_KEY,
        "response": token,
        "remoteip": remote_ip,
    }
    try:
        response = requests.post(
            SITEVERIFY_URL,
            data=payload,
            timeout=settings.TURNSTILE_VERIFY_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        result = response.json()
    except (requests.RequestException, ValueError, TypeError):
        return TurnstileResult(False, unavailable=True, reason="upstream_unavailable")

    if not isinstance(result, dict) or not result.get("success"):
        return TurnstileResult(False, reason="invalid_token")
    if result.get("action") != "register":
        return TurnstileResult(False, reason="action_mismatch")
    if result.get("hostname", "").rstrip(".").lower() != expected_hostname.rstrip(".").lower():
        return TurnstileResult(False, reason="hostname_mismatch")
    return TurnstileResult(True, reason="verified")
