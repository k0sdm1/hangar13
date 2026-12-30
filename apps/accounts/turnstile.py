"""Server-side verification of Cloudflare Turnstile responses.

The widget on the page (see the auth templates) fills a hidden
``cf-turnstile-response`` input; the forms hand that token to
``verify()`` below, which checks it against Cloudflare's siteverify API.
Verification is fail-closed: anything other than an explicit Cloudflare
"success" — missing token, network failure, misconfigured secret — rejects
the submission, so nothing passes without a solved captcha.
"""

import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

# Errors that mean the server-side configuration is broken — no visitor
# can fix those by retrying, so they are logged loudly instead of being
# disguised as a plain captcha failure.
_SERVER_SIDE_ERRORS = {"missing-input-secret", "invalid-input-secret"}


def verify(response_token, remote_ip=""):
    """Return True only when Cloudflare accepts the Turnstile token.

    ``remote_ip`` is the visitor's address (see hangar13.middleware.client_ip);
    it is an optional extra anti-bot signal for Cloudflare."""
    if not settings.TURNSTILE_ENABLED:
        return True
    if not response_token:
        logger.warning("Turnstile: submission arrived without a captcha token")
        return False

    payload = {"secret": settings.TURNSTILE_SECRET_KEY, "response": response_token}
    if remote_ip and remote_ip != "-":
        payload["remoteip"] = remote_ip

    try:
        result = requests.post(
            settings.TURNSTILE_VERIFY_URL, data=payload, timeout=10
        ).json()
    except (requests.RequestException, ValueError):
        # Fail closed: a siteverify outage must not become an open door.
        logger.exception("Turnstile siteverify request failed — rejecting")
        return False

    error_codes = set(result.get("error-codes", ()))
    if error_codes & _SERVER_SIDE_ERRORS:
        logger.error("Turnstile secret key is misconfigured: %s", sorted(error_codes))
    elif not result.get("success"):
        logger.warning("Turnstile rejected the token: %s", sorted(error_codes))
    return bool(result.get("success"))
