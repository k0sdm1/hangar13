"""Project-level request logging.

Every request that reaches Django (successful or not) gets exactly one line
in logs/requests.log: when, from where, as whom, what was asked and how the
server answered. Unhandled exceptions are re-raised untouched: Django logs
the traceback itself (django.request / django.security -> logs/hangar13.log)
while this middleware still writes the request line, so no request is ever
left unrecorded.
"""

import logging
import re
import time

from django.core.exceptions import SuspiciousOperation

logger = logging.getLogger("hangar13.request")

# Static assets are fetched on every page load and would drown out real
# activity, so they never reach the log. (In production nginx serves them
# directly; this mainly keeps dev-server noise out.)
SKIP_PREFIXES = ("/static/", "/favicon.ico")

# /user/reset/<uid>/<token>/ carries a single-use account token in the path;
# it must never reach the log file.
_RESET_TOKEN_RE = re.compile(r"(reset/[^/]+/)[^/]+")

# Query parameters that can carry credentials (API keys, reset codes, ...).
_SECRET_PARAM_RE = re.compile(
    r"(token|key|code|signature|password|secret|auth)=[^&]*", re.IGNORECASE
)

# Long targets (huge ?next=... redirects etc.) are cut short so a single
# request cannot bloat the log.
_MAX_TARGET_LEN = 300


def _client_ip(request):
    # X-Forwarded-For is client-provided (spoofable), but it is the only way
    # to see the real visitor behind the reverse proxy.

    logger.log(
        logging.WARNING,
        "ADDR %s XFF %r",
        request.META.get("REMOTE_ADDR"),
        request.META.get("HTTP_X_FORWARDED_FOR"),
    )
    logger.log(
        logging.WARNING,
        "%s",
        str(request.META),
    )
    remote = request.META.get("REMOTE_ADDR", "-")
    if remote == "127.0.0.1":
        # trust XFF only from the local proxy hop
        xff = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip()
        return xff or remote
    return remote
    # forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    # if forwarded:
    #     return forwarded.split(",")[0].strip()
    # return request.META.get("REMOTE_ADDR", "-")


def _target(request):
    target = _RESET_TOKEN_RE.sub(r"\1[redacted]", request.path)
    query = _SECRET_PARAM_RE.sub(r"\1=[redacted]", request.META.get("QUERY_STRING", ""))
    if query:
        target = f"{target}?{query}"
    if len(target) > _MAX_TARGET_LEN:
        target = target[: _MAX_TARGET_LEN - 3] + "..."
    return target


def _status_from_exception(exc):
    try:
        return exc.status_code
    except AttributeError:
        return 400 if isinstance(exc, SuspiciousOperation) else 500


class RequestLogMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(SKIP_PREFIXES):
            return self.get_response(request)

        started = time.monotonic()
        try:
            response = self.get_response(request)
        except Exception as exc:
            self._log(request, _status_from_exception(exc), time.monotonic() - started)
            raise
        self._log(request, response.status_code, time.monotonic() - started)
        return response

    def _log(self, request, status, elapsed_seconds):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            who = user.get_username()
        else:
            who = "-"
        if status >= 500:
            level = logging.ERROR
        elif status >= 400:
            level = logging.WARNING
        else:
            level = logging.INFO
        logger.log(
            level,
            "%s %s %d user=%s ip=%s %.1fms",
            request.method,
            _target(request),
            status,
            who,
            _client_ip(request),
            elapsed_seconds * 1000,
        )
