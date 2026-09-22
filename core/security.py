from dataclasses import dataclass
from datetime import datetime, timezone as datetime_timezone
import hashlib
import hmac
import ipaddress
import logging

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.shortcuts import render
from django.utils import timezone

from .models import RateLimitBucket


logger = logging.getLogger("cinematchd.security")


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after: int
    bucket_key: str


def _normalized_ip(value):
    try:
        address = ipaddress.ip_address((value or "").strip())
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        return address.compressed
    except ValueError:
        return None


def get_client_ip(request):
    """Return a validated client address without trusting X-Forwarded-For."""
    if settings.TRUST_PROXY_HEADERS:
        railway_ip = _normalized_ip(request.META.get("HTTP_X_REAL_IP"))
        if railway_ip:
            return railway_ip
    return _normalized_ip(request.META.get("REMOTE_ADDR")) or "unknown"


def anonymous_identifier(value, *, namespace="client", length=16):
    digest = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        f"{namespace}:{value}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return digest[:length]


def _bucket_details(scope, identity, window_seconds, now):
    timestamp = int(now.timestamp())
    window_number = timestamp // window_seconds
    window_end_timestamp = (window_number + 1) * window_seconds
    expires_at = datetime.fromtimestamp(window_end_timestamp, tz=datetime_timezone.utc)
    material = f"{scope}:{identity}:{window_seconds}:{window_number}"
    key = anonymous_identifier(material, namespace="rate-limit", length=64)
    retry_after = max(1, window_end_timestamp - timestamp)
    return key, expires_at, retry_after


def consume_rate_limit(*, scope, identity, limit, window_seconds):
    """Atomically reserve one request in a shared fixed-window counter."""
    now = timezone.now()
    key, expires_at, retry_after = _bucket_details(
        scope, identity, window_seconds, now,
    )

    with transaction.atomic():
        updated = RateLimitBucket.objects.filter(
            key=key,
            count__lt=limit,
        ).update(count=F("count") + 1)
        if updated:
            allowed = True
        elif RateLimitBucket.objects.filter(key=key).exists():
            allowed = False
        else:
            try:
                with transaction.atomic():
                    RateLimitBucket.objects.create(
                        key=key,
                        scope=scope,
                        count=1,
                        expires_at=expires_at,
                    )
                allowed = True
            except IntegrityError:
                allowed = bool(RateLimitBucket.objects.filter(
                    key=key,
                    count__lt=limit,
                ).update(count=F("count") + 1))

    # Opportunistic cleanup keeps expired windows bounded without making every
    # protected request scan the table.
    if int(key[-2:], 16) == 0:
        RateLimitBucket.objects.filter(expires_at__lt=now).delete()

    return RateLimitDecision(allowed, retry_after, key)


def release_rate_limit(decision):
    """Remove the current request's reservation after a successful login."""
    if not decision.allowed:
        return
    with transaction.atomic():
        reduced = RateLimitBucket.objects.filter(
            key=decision.bucket_key,
            count__gt=1,
        ).update(count=F("count") - 1)
        if not reduced:
            RateLimitBucket.objects.filter(
                key=decision.bucket_key,
                count=1,
            ).delete()


def log_security_event(request, *, endpoint, event_type, status, reason):
    user_id = request.user.pk if request.user.is_authenticated else None
    client_id = anonymous_identifier(get_client_ip(request))
    logger.warning(
        "security_event endpoint=%s event=%s client_id=%s user_id=%s status=%s reason=%s",
        endpoint,
        event_type,
        client_id,
        user_id,
        status,
        reason,
    )


def rate_limit_response(request, *, endpoint, message, retry_after, reason):
    log_security_event(
        request,
        endpoint=endpoint,
        event_type="rate_limited",
        status=429,
        reason=reason,
    )
    response = render(
        request,
        "429.html",
        {"rate_limit_message": message},
        status=429,
    )
    response["Retry-After"] = str(retry_after)
    response["Cache-Control"] = "no-store"
    return response
