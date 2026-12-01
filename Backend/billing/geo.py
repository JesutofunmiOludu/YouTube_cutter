"""
billing/geo.py
==============
Cloudflare-first visitor geo-detection and strict country-to-gateway routing.
"""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import logging
import re

from django.conf import settings
from django.core.cache import cache
import requests

logger = logging.getLogger(__name__)

_COUNTRY_CODE_RE = re.compile(r'^[A-Z]{2}$')
_IGNORED_COUNTRY_CODES: frozenset[str] = frozenset({'XX', 'T1', 'A1', 'A2'})
_IP_GEO_CACHE_TTL = 60 * 60 * 24  # 24 hours
_IP_GEO_TIMEOUT_SECONDS = 1.5

AFRICAN_NON_NG_COUNTRIES: frozenset[str] = frozenset({
    'GH', 'KE', 'ZA', 'UG', 'TZ', 'RW', 'CI', 'CM', 'SN', 'ZM',
    'MW', 'ET', 'EG', 'MA', 'DZ', 'TN', 'BJ', 'TG', 'BF', 'ML',
    'NE', 'GM', 'SL', 'LR', 'NA', 'BW', 'SZ', 'LS', 'MZ', 'AO',
    'CD', 'CG', 'GA', 'MU', 'SC',
})


@dataclass(frozen=True)
class RoutingConfig:
    """Strict payment provider and currency routing configuration for a country."""

    country_code: str
    provider: str
    currency: str
    price_field: str
    is_recurring: bool


def _normalize_country_code(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    code = value.strip().upper()
    if not _COUNTRY_CODE_RE.fullmatch(code) or code in _IGNORED_COUNTRY_CODES:
        return None
    return code


def _resolve_client_ip(request, trust_cloudflare: bool) -> str | None:
    if request is None:
        return None
    meta = getattr(request, 'META', None) or {}
    raw_candidates = (
        (meta.get('HTTP_CF_CONNECTING_IP'), meta.get('REMOTE_ADDR'))
        if trust_cloudflare
        else (meta.get('REMOTE_ADDR'),)
    )
    for raw in raw_candidates:
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            ip_obj = ipaddress.ip_address(raw.strip())
        except ValueError:
            continue
        return str(ip_obj) if ip_obj.is_global else None
    return None


def _lookup_ip_country(ip: str) -> str | None:
    cache_key = f'billing_geo:{ip}'
    cached_code = _normalize_country_code(cache.get(cache_key))
    if cached_code:
        return cached_code

    try:
        resp = requests.get(
            f'https://ipapi.co/{ip}/country/',
            timeout=_IP_GEO_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        logger.debug('Geo IP lookup failed for %s: %s', ip, exc)
        return None

    if getattr(resp, 'status_code', None) != 200:
        return None

    code = _normalize_country_code(getattr(resp, 'text', None))
    if not code:
        return None

    cache.set(cache_key, code, timeout=_IP_GEO_CACHE_TTL)
    return code


def resolve_visitor_country(
    request,
    user=None,
    override_country: str | None = None,
) -> tuple[str, bool]:
    """
    Resolve the visitor's ISO-3166-1 alpha-2 country code and whether it came
    from a trusted network source.

    Precedence:
      1. settings.DEBUG override_country (never persisted)
      2. HTTP_CF_IPCOUNTRY when BILLING_TRUST_CLOUDFLARE_HEADERS is True
      3. Cached public IP lookup via HTTP_CF_CONNECTING_IP (when trusted) or REMOTE_ADDR
      4. Authenticated user.country_code
      5. BILLING_DEFAULT_COUNTRY fallback ('US')
    """
    if getattr(settings, 'DEBUG', False):
        override_code = _normalize_country_code(override_country)
        if override_code:
            return (override_code, False)

    trust_cloudflare = bool(getattr(settings, 'BILLING_TRUST_CLOUDFLARE_HEADERS', False))
    if trust_cloudflare and request is not None:
        meta = getattr(request, 'META', None) or {}
        cf_country = _normalize_country_code(meta.get('HTTP_CF_IPCOUNTRY'))
        if cf_country:
            return (cf_country, True)

    client_ip = _resolve_client_ip(request, trust_cloudflare=trust_cloudflare)
    if client_ip:
        ip_country = _lookup_ip_country(client_ip)
        if ip_country:
            return (ip_country, True)

    if user is not None and getattr(user, 'is_authenticated', False):
        user_country = _normalize_country_code(getattr(user, 'country_code', None))
        if user_country:
            return (user_country, False)

    default_country = (
        _normalize_country_code(getattr(settings, 'BILLING_DEFAULT_COUNTRY', 'US'))
        or 'US'
    )
    return (default_country, False)


def maybe_persist_user_country(
    user,
    country_code: str,
    from_trusted_network: bool,
) -> None:
    """Persist user.country_code only when detected from a trusted network and currently blank."""
    if not from_trusted_network:
        return
    if user is None or not getattr(user, 'is_authenticated', False):
        return
    if (getattr(user, 'country_code', None) or '').strip():
        return

    normalized = _normalize_country_code(country_code)
    if not normalized:
        return

    user.country_code = normalized
    user.save(update_fields=['country_code'])


def get_routing_for_country(country_code: str) -> RoutingConfig:
    """Return strict payment provider and currency routing for the given country code."""
    normalized = (
        _normalize_country_code(country_code)
        or _normalize_country_code(getattr(settings, 'BILLING_DEFAULT_COUNTRY', 'US'))
        or 'US'
    )

    if normalized == 'NG':
        return RoutingConfig(
            country_code='NG',
            provider='paystack',
            currency='NGN',
            price_field='price_ngn',
            is_recurring=False,
        )

    if normalized in AFRICAN_NON_NG_COUNTRIES:
        return RoutingConfig(
            country_code=normalized,
            provider='flutterwave',
            currency='USD',
            price_field='price_usd',
            is_recurring=False,
        )

    return RoutingConfig(
        country_code=normalized,
        provider='stripe',
        currency='USD',
        price_field='price_usd',
        is_recurring=True,
    )
