"""
app/services/webhook_service.py

SSRF-safe outbound webhook dispatcher for storefront events (new orders,
custom enquiries) configured via Site Builder -> Plugins.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import BackgroundTasks
from sqlalchemy.orm import Session

from app.services import site_builder

logger = logging.getLogger(__name__)

_WEBHOOK_TIMEOUT_SECONDS = 5


def _is_public_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_webhook_url(url: str) -> str:
    """Validate that url is a public HTTPS endpoint (blocks SSRF targets)."""
    cleaned = (url or "").strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("Webhook URL must use https:// with a valid hostname")
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(
        (".local", ".internal", ".localhost")
    ):
        raise ValueError("Webhook URL cannot target local or internal hosts")

    port = parsed.port or 443
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"Could not resolve webhook host {host}: {exc}") from exc
    if not infos:
        raise ValueError(f"No addresses resolved for webhook host {host}")
    for info in infos:
        sockaddr = info[4]
        ip_str = sockaddr[0].split("%")[0]
        if not _is_public_ip(ip_str):
            raise ValueError("Webhook URL resolves to a non-public IP address")
    return cleaned


def dispatch_event(url: str, event: str, payload: Dict[str, Any]) -> bool:
    """Send a JSON webhook POST to a validated public HTTPS URL."""
    try:
        target = validate_webhook_url(url)
    except ValueError as exc:
        logger.warning("Blocked unsafe webhook URL (%s): %s", event, exc)
        return False

    body = json.dumps(
        {
            "event": event,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": payload,
        },
        default=str,
    ).encode("utf-8")

    req = urllib.request.Request(
        target,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "NakamaDesk-Webhook/1.0",
            "X-Nakama-Event": event,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=_WEBHOOK_TIMEOUT_SECONDS) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        logger.warning("Webhook delivery failed for %s: %s", event, exc)
        return False


def notify_public_event(
    db: Session,
    event: str,
    payload: Dict[str, Any],
    background: Optional[BackgroundTasks] = None,
) -> bool:
    """Queue or send a webhook if Site Builder plugins have it enabled."""
    plugins = site_builder.get_plugins(db, public=False)
    webhook_url = str(plugins.get("webhook_url") or "").strip()
    if not webhook_url:
        return False
    if event == "order.created" and not bool(plugins.get("notify_on_order", True)):
        return False
    if event == "enquiry.created" and not bool(plugins.get("notify_on_enquiry", True)):
        return False

    try:
        validated = validate_webhook_url(webhook_url)
    except ValueError as exc:
        logger.warning("Skipping invalid webhook_url for %s: %s", event, exc)
        return False

    if background is not None:
        background.add_task(dispatch_event, validated, event, payload)
        return True
    return dispatch_event(validated, event, payload)
