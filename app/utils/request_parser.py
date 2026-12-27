"""
Utilities for extracting analytics metadata from HTTP requests.

Extracts: IP address, User-Agent (browser/OS/device), referrer.
Country detection requires MaxMind GeoIP2 — we provide a stub here
that can be replaced with a real implementation.

PRIVACY CONSIDERATIONS:
- IP addresses are PII in GDPR regions
- We store a hashed IP (visitor_hash) for unique visitor counting
  without storing the raw IP persistently
- Store raw IP only if legally required and only with user consent

PRODUCTION ALTERNATIVE:
- CloudFlare sets CF-IPCountry header → free country detection
- AWS CloudFront sets CloudFront-Viewer-Country
- X-Vercel-IP-Country for Vercel deployments
"""

import hashlib
from functools import lru_cache
from ipaddress import IPv6Address, ip_address, ip_network

from fastapi import Request

from app.core.config import settings

try:
    from user_agents import parse as ua_parse
    UA_AVAILABLE = True
except ImportError:
    UA_AVAILABLE = False


@lru_cache(maxsize=4096)
def _is_trusted_proxy(ip: str, trusted: tuple[str, ...]) -> bool:
    try:
        address = ip_address(ip)
    except ValueError:
        return False
    return any(address in ip_network(network, strict=False) for network in trusted)


def get_client_ip(request: Request) -> str:
    """
    Extract the real client IP.

    Forwarding headers are ignored unless the direct peer is in TRUSTED_PROXIES;
    otherwise any client could pick its own IP. X-Forwarded-For is read from
    right to left because proxies append to it: the first address that is not
    one of our proxies is the client, and anything left of it is unverified.
    """
    client_ip = request.client.host if request.client else "unknown"
    trusted = tuple(settings.TRUSTED_PROXIES_LIST)
    if not _is_trusted_proxy(client_ip, trusted):
        return client_ip

    forwarded_for = ",".join(request.headers.getlist("X-Forwarded-For"))
    hops = [hop.strip() for hop in forwarded_for.split(",") if hop.strip()]
    if not hops and (real_ip := request.headers.get("X-Real-IP")):
        hops = [real_ip.strip()]

    for hop in reversed(hops):
        try:
            ip_address(hop)
        except ValueError:
            break  # Malformed: keep the last address we could verify
        client_ip = hop
        if not _is_trusted_proxy(hop, trusted):
            break
    return client_ip


def rate_limit_ip(ip: str) -> str:
    """
    Canonical form of an IP for rate limit keys.

    IPv6 clients usually control a whole /64, so they are limited by prefix;
    otherwise rotating addresses would bypass the limit.
    """
    try:
        address = ip_address(ip)
    except ValueError:
        return ip
    if isinstance(address, IPv6Address):
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ip_network((int(address), 64), strict=False).network_address) + "/64"
    return str(address)


def hash_ip(ip: str) -> str:
    """
    One-way hash of IP for unique visitor tracking without storing raw IPs.
    Salt prevents rainbow table attacks on the hash.
    """
    salt = "urlshortener-v1"  # Rotate this periodically for privacy
    return hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()


def parse_user_agent(user_agent_string: str | None) -> dict:
    """Parse browser, OS, and device type from User-Agent string."""
    if not user_agent_string or not UA_AVAILABLE:
        return {"browser": None, "os": None, "device": None}

    try:
        ua = ua_parse(user_agent_string)
        device = "mobile" if ua.is_mobile else "tablet" if ua.is_tablet else "desktop"
        return {
            "browser": ua.browser.family,
            "os": ua.os.family,
            "device": device,
        }
    except Exception:
        return {"browser": None, "os": None, "device": None}


def extract_request_meta(request: Request) -> dict:
    """
    Extract all analytics-relevant metadata from an HTTP request.
    Returns a dict passed to the analytics background task.
    """
    ip = get_client_ip(request)
    ua_string = request.headers.get("User-Agent")
    ua_data = parse_user_agent(ua_string)

    return {
        "ip": ip,
        "visitor_hash": hash_ip(ip),
        # Country detection: in production, use CF-IPCountry or MaxMind
        "country": request.headers.get("CF-IPCountry"),
        "city": None,
        "browser": ua_data["browser"],
        "os": ua_data["os"],
        "device": ua_data["device"],
        "referrer": request.headers.get("Referer"),
        "user_agent": ua_string,
    }
