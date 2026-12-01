"""
billing/gateways.py
===================
Payment gateway adapters for Paystack, Flutterwave, Stripe, and DEBUG local simulation.
Uses `requests` and Python stdlib (`hmac`, `hashlib`, `json`, `time`) with zero extra SDKs.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import time
from urllib.parse import quote, urlencode

from django.conf import settings
from django.core.signing import BadSignature, SignatureExpired, TimestampSigner
import requests

PAYSTACK_BASE_URL = 'https://api.paystack.co'
FLUTTERWAVE_BASE_URL = 'https://api.flutterwave.com/v3'
STRIPE_BASE_URL = 'https://api.stripe.com/v1'

_PROVIDER_KEY_SETTINGS: dict[str, str] = {
    'paystack': 'PAYSTACK_SECRET_KEY',
    'flutterwave': 'FLUTTERWAVE_SECRET_KEY',
    'stripe': 'STRIPE_SECRET_KEY',
}
_SIM_SIGNER_SALT = 'billing-sim'
_SIM_TOKEN_MAX_AGE_SECONDS = 3600
_STRIPE_WEBHOOK_TOLERANCE_SECONDS = 300
_REQUEST_TIMEOUT_SECONDS = 15


class GatewayConfigError(Exception):
    """Raised when live gateway credentials are missing or upstream checkout fails."""


class GatewayVerificationError(Exception):
    """Raised on invalid webhook signatures, unpaid status, ownership mismatch, or bad totals."""


def _normalize_provider(provider: str) -> str:
    return (provider or '').strip().lower()


def _secret_key_for(provider: str) -> str:
    setting_name = _PROVIDER_KEY_SETTINGS.get(_normalize_provider(provider))
    if not setting_name:
        return ''
    return (getattr(settings, setting_name, '') or '').strip()


def is_simulated_mode(provider: str) -> bool:
    """Return True only when DEBUG simulation is enabled and the provider key is empty."""
    normalized = _normalize_provider(provider)
    if normalized not in _PROVIDER_KEY_SETTINGS:
        return False
    return bool(
        getattr(settings, 'DEBUG', False)
        and getattr(settings, 'BILLING_ALLOW_SIMULATED_CHECKOUT', False)
        and not _secret_key_for(normalized)
    )


def _require_secret_key(provider: str) -> str:
    normalized = _normalize_provider(provider)
    if normalized not in _PROVIDER_KEY_SETTINGS:
        raise GatewayConfigError(f'Unsupported payment provider: {provider}')
    key = _secret_key_for(normalized)
    if not key:
        raise GatewayConfigError(f'{normalized.title()} secret key is not configured.')
    return key


def _routing_value(routing: object, key: str) -> str:
    if isinstance(routing, Mapping):
        value = routing.get(key, '')
    else:
        value = getattr(routing, key, '')
    return str(value or '').strip()


def _to_decimal(value: object, error_cls: type[Exception] = GatewayVerificationError) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise error_cls('Invalid monetary amount.')
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise error_cls('Invalid monetary amount.') from exc
    if not dec.is_finite():
        raise error_cls('Invalid monetary amount.')
    return dec


def _minor_units_to_decimal(raw_minor: object) -> Decimal:
    return (_to_decimal(raw_minor) / Decimal('100')).quantize(Decimal('0.01'))


def _decimal_to_minor_units(amount: Decimal) -> int:
    return int((amount * Decimal('100')).to_integral_value())


def _timestamp_to_datetime(raw_ts: object) -> datetime | None:
    if isinstance(raw_ts, bool) or raw_ts is None:
        return None
    try:
        return datetime.fromtimestamp(int(raw_ts), tz=dt_timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _parse_json_dict(raw: object) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _request_json(
    method: str,
    url: str,
    *,
    error_cls: type[Exception],
    **kwargs,
) -> dict:
    http_call = requests.post if method == 'POST' else requests.get
    try:
        resp = http_call(url, timeout=_REQUEST_TIMEOUT_SECONDS, **kwargs)
    except requests.RequestException as exc:
        raise error_cls(f'Payment gateway request failed: {exc}') from exc

    status_code = getattr(resp, 'status_code', None)
    if not isinstance(status_code, int) or status_code >= 400:
        raise error_cls(f'Payment gateway returned HTTP {status_code}.')

    try:
        payload = resp.json()
    except (ValueError, TypeError) as exc:
        raise error_cls('Invalid JSON response from payment gateway.') from exc

    if not isinstance(payload, dict):
        raise error_cls('Unexpected response format from payment gateway.')
    return payload


def _build_pricing_callback_url(frontend_url: str, params: dict[str, str]) -> str:
    base_url = (frontend_url or getattr(settings, 'FRONTEND_URL', 'http://localhost:3000')).rstrip('/')
    return f'{base_url}/pricing?{urlencode(params)}'


def _validate_ownership_and_totals(
    user,
    paid_user_id: object,
    paid_currency: object,
    paid_amount: Decimal,
    expected_currency: str,
    expected_amount: Decimal,
) -> str:
    uid = str(paid_user_id or '').strip()
    if not uid or uid != str(user.id):
        raise GatewayVerificationError('Payment ownership mismatch.')

    normalized_currency = str(paid_currency or '').strip().upper()
    if normalized_currency != expected_currency:
        raise GatewayVerificationError(
            f'Currency mismatch: expected {expected_currency}, got {normalized_currency or "unknown"}.'
        )

    if paid_amount < expected_amount:
        raise GatewayVerificationError(
            f'Paid amount {paid_amount} is below expected {expected_amount}.'
        )

    return normalized_currency


def _extract_stripe_subscription_details(sub_obj: object) -> tuple[str | None, datetime | None]:
    if isinstance(sub_obj, dict):
        sub_id = str(sub_obj.get('id') or '') or None
        raw_end = sub_obj.get('current_period_end')
        if raw_end is None:
            items = (sub_obj.get('items') or {}).get('data') or []
            if items and isinstance(items[0], dict):
                raw_end = items[0].get('current_period_end')
        return sub_id, _timestamp_to_datetime(raw_end)
    if sub_obj:
        return str(sub_obj), None
    return None, None


def create_checkout(user, plan, routing, reference: str, frontend_url: str) -> dict:
    """Initialize a checkout session (or DEBUG signed simulation URL) for the routed provider."""
    provider = _normalize_provider(_routing_value(routing, 'provider'))
    if provider not in _PROVIDER_KEY_SETTINGS:
        raise GatewayConfigError(f'Unsupported payment provider: {provider}')

    currency = _routing_value(routing, 'currency').upper()
    if not currency:
        currency = 'NGN' if provider == 'paystack' else 'USD'

    amount = _to_decimal(
        plan.price_ngn if currency == 'NGN' else plan.price_usd,
        error_cls=GatewayConfigError,
    )
    if amount <= Decimal('0'):
        raise GatewayConfigError('Cannot initiate paid checkout for a zero-amount plan.')

    if is_simulated_mode(provider):
        signer = TimestampSigner(salt=_SIM_SIGNER_SALT)
        sim_token = signer.sign_object({
            'user_id': str(user.id),
            'plan_id': str(plan.id),
            'billing_cycle': plan.billing_cycle,
            'provider': provider,
            'amount': str(amount),
            'currency': currency,
            'reference': reference,
        })
        checkout_url = _build_pricing_callback_url(
            frontend_url,
            {
                'billing_verify': '1',
                'provider': provider,
                'reference': reference,
                'sim_token': sim_token,
            },
        )
        return {
            'checkout_url': checkout_url,
            'reference': reference,
            'simulated': True,
        }

    secret_key = _require_secret_key(provider)
    if provider == 'paystack':
        return _create_paystack_checkout(secret_key, user, plan, amount, currency, reference, frontend_url)
    if provider == 'flutterwave':
        return _create_flutterwave_checkout(secret_key, user, plan, amount, currency, reference, frontend_url)
    return _create_stripe_checkout(secret_key, user, plan, amount, currency, reference, frontend_url)


def _create_paystack_checkout(
    secret_key: str,
    user,
    plan,
    amount: Decimal,
    currency: str,
    reference: str,
    frontend_url: str,
) -> dict:
    payload = _request_json(
        'POST',
        f'{PAYSTACK_BASE_URL}/transaction/initialize',
        error_cls=GatewayConfigError,
        headers={
            'Authorization': f'Bearer {secret_key}',
            'Content-Type': 'application/json',
        },
        json={
            'email': user.email,
            'amount': _decimal_to_minor_units(amount),
            'currency': currency,
            'reference': reference,
            'callback_url': _build_pricing_callback_url(
                frontend_url,
                {'billing_verify': '1', 'provider': 'paystack'},
            ),
            'metadata': {
                'user_id': str(user.id),
                'plan_id': str(plan.id),
                'billing_cycle': plan.billing_cycle,
                'reference': reference,
            },
        },
    )
    data = payload.get('data') or {}
    checkout_url = data.get('authorization_url')
    if payload.get('status') is not True or not checkout_url:
        raise GatewayConfigError('Paystack checkout initialization failed.')
    return {
        'checkout_url': checkout_url,
        'reference': str(data.get('reference') or reference),
        'simulated': False,
    }


def _create_flutterwave_checkout(
    secret_key: str,
    user,
    plan,
    amount: Decimal,
    currency: str,
    reference: str,
    frontend_url: str,
) -> dict:
    full_name = f"{getattr(user, 'first_name', '')} {getattr(user, 'last_name', '')}".strip() or user.email
    payload = _request_json(
        'POST',
        f'{FLUTTERWAVE_BASE_URL}/payments',
        error_cls=GatewayConfigError,
        headers={
            'Authorization': f'Bearer {secret_key}',
            'Content-Type': 'application/json',
        },
        json={
            'tx_ref': reference,
            'amount': float(amount),
            'currency': currency,
            'redirect_url': _build_pricing_callback_url(
                frontend_url,
                {'billing_verify': '1', 'provider': 'flutterwave'},
            ),
            'customer': {
                'email': user.email,
                'name': full_name,
            },
            'meta': {
                'user_id': str(user.id),
                'plan_id': str(plan.id),
                'billing_cycle': plan.billing_cycle,
                'reference': reference,
            },
        },
    )
    data = payload.get('data') or {}
    checkout_url = data.get('link')
    if payload.get('status') != 'success' or not checkout_url:
        raise GatewayConfigError('Flutterwave checkout initialization failed.')
    return {
        'checkout_url': checkout_url,
        'reference': reference,
        'simulated': False,
    }


def _create_stripe_checkout(
    secret_key: str,
    user,
    plan,
    amount: Decimal,
    currency: str,
    reference: str,
    frontend_url: str,
) -> dict:
    base_url = (frontend_url or getattr(settings, 'FRONTEND_URL', 'http://localhost:3000')).rstrip('/')
    interval = 'month' if plan.billing_cycle == 'monthly' else 'year'
    payload = _request_json(
        'POST',
        f'{STRIPE_BASE_URL}/checkout/sessions',
        error_cls=GatewayConfigError,
        auth=(secret_key, ''),
        data={
            'mode': 'subscription',
            'customer_email': user.email,
            'client_reference_id': reference,
            'line_items[0][price_data][currency]': currency.lower(),
            'line_items[0][price_data][product_data][name]': (
                f'ClipMide {plan.name.title()} ({plan.billing_cycle.title()})'
            ),
            'line_items[0][price_data][unit_amount]': _decimal_to_minor_units(amount),
            'line_items[0][price_data][recurring][interval]': interval,
            'line_items[0][quantity]': 1,
            'success_url': (
                f'{base_url}/pricing?billing_verify=1&provider=stripe'
                '&session_id={CHECKOUT_SESSION_ID}'
            ),
            'cancel_url': f'{base_url}/pricing?status=cancelled',
            'metadata[user_id]': str(user.id),
            'metadata[plan_id]': str(plan.id),
            'metadata[billing_cycle]': plan.billing_cycle,
            'metadata[reference]': reference,
            'subscription_data[metadata][user_id]': str(user.id),
            'subscription_data[metadata][plan_id]': str(plan.id),
            'subscription_data[metadata][billing_cycle]': plan.billing_cycle,
        },
    )
    checkout_url = payload.get('url')
    if not checkout_url:
        raise GatewayConfigError('Stripe checkout initialization failed.')
    return {
        'checkout_url': checkout_url,
        'reference': reference,
        'simulated': False,
    }


def verify_payment(
    provider: str,
    user,
    params: dict,
    expected_amount: Decimal,
    expected_currency: str,
) -> dict:
    """Verify a callback redirect payment (or DEBUG sim_token) and validate ownership and totals."""
    normalized = _normalize_provider(provider)
    if normalized not in _PROVIDER_KEY_SETTINGS:
        raise GatewayVerificationError(f'Unsupported payment provider: {provider}')
    if not user or getattr(user, 'id', None) is None:
        raise GatewayVerificationError('Authenticated user is required for payment verification.')

    safe_params = params or {}
    expected_amount_dec = _to_decimal(expected_amount)
    expected_curr = (expected_currency or '').strip().upper()

    if is_simulated_mode(normalized):
        return _verify_simulated_payment(
            normalized,
            user,
            safe_params,
            expected_amount_dec,
            expected_curr,
        )

    secret_key = _require_secret_key(normalized)
    if normalized == 'paystack':
        return _verify_paystack_payment(secret_key, user, safe_params, expected_amount_dec, expected_curr)
    if normalized == 'flutterwave':
        return _verify_flutterwave_payment(secret_key, user, safe_params, expected_amount_dec, expected_curr)
    return _verify_stripe_payment(secret_key, user, safe_params, expected_amount_dec, expected_curr)


def _verify_simulated_payment(
    provider: str,
    user,
    params: dict,
    expected_amount: Decimal,
    expected_currency: str,
) -> dict:
    sim_token = str(params.get('sim_token') or '').strip()
    if not sim_token:
        raise GatewayVerificationError('Missing simulation token.')

    signer = TimestampSigner(salt=_SIM_SIGNER_SALT)
    try:
        payload = signer.unsign_object(sim_token, max_age=_SIM_TOKEN_MAX_AGE_SECONDS)
    except (BadSignature, SignatureExpired) as exc:
        raise GatewayVerificationError('Invalid or expired simulation token.') from exc

    if not isinstance(payload, dict):
        raise GatewayVerificationError('Malformed simulation token payload.')
    if _normalize_provider(str(payload.get('provider', ''))) != provider:
        raise GatewayVerificationError('Simulation token provider mismatch.')

    reference = str(payload.get('reference') or '').strip()
    if not reference:
        raise GatewayVerificationError('Missing reference in simulation token.')
    param_ref = str(params.get('reference') or '').strip()
    if param_ref and param_ref != reference:
        raise GatewayVerificationError('Simulation reference mismatch.')

    paid_amount = _to_decimal(payload.get('amount'))
    currency = _validate_ownership_and_totals(
        user,
        payload.get('user_id'),
        payload.get('currency'),
        paid_amount,
        expected_currency,
        expected_amount,
    )

    is_stripe = provider == 'stripe'
    return {
        'provider_payment_id': reference,
        'plan_id': str(payload.get('plan_id') or ''),
        'billing_cycle': str(payload.get('billing_cycle') or ''),
        'amount': paid_amount,
        'currency': currency,
        'provider_subscription_id': f'sim_sub_{reference}' if is_stripe else None,
        'provider_customer_id': f'sim_cus_{user.id}' if is_stripe else None,
        'period_end': None,
        'raw_metadata': payload,
    }


def _verify_paystack_payment(
    secret_key: str,
    user,
    params: dict,
    expected_amount: Decimal,
    expected_currency: str,
) -> dict:
    reference = str(params.get('reference') or params.get('trxref') or '').strip()
    if not reference:
        raise GatewayVerificationError('Missing Paystack payment reference.')

    payload = _request_json(
        'GET',
        f'{PAYSTACK_BASE_URL}/transaction/verify/{quote(reference, safe="")}',
        error_cls=GatewayVerificationError,
        headers={'Authorization': f'Bearer {secret_key}'},
    )
    data = payload.get('data') or {}
    if payload.get('status') is not True or data.get('status') != 'success':
        raise GatewayVerificationError('Paystack payment is not successful.')

    metadata = _parse_json_dict(data.get('metadata'))
    paid_amount = _minor_units_to_decimal(data.get('amount'))
    currency = _validate_ownership_and_totals(
        user,
        metadata.get('user_id'),
        data.get('currency'),
        paid_amount,
        expected_currency,
        expected_amount,
    )
    provider_payment_id = str(data.get('reference') or reference).strip()
    if not provider_payment_id:
        raise GatewayVerificationError('Missing Paystack payment reference.')
    customer = data.get('customer') or {}
    return {
        'provider_payment_id': provider_payment_id,
        'plan_id': str(metadata.get('plan_id') or ''),
        'billing_cycle': str(metadata.get('billing_cycle') or ''),
        'amount': paid_amount,
        'currency': currency,
        'provider_subscription_id': None,
        'provider_customer_id': str(customer.get('customer_code') or '') or None,
        'period_end': None,
        'raw_metadata': data,
    }


def _verify_flutterwave_payment(
    secret_key: str,
    user,
    params: dict,
    expected_amount: Decimal,
    expected_currency: str,
) -> dict:
    transaction_id = str(params.get('transaction_id') or '').strip()
    tx_ref = str(params.get('tx_ref') or params.get('reference') or '').strip()
    headers = {'Authorization': f'Bearer {secret_key}'}

    if transaction_id:
        payload = _request_json(
            'GET',
            f'{FLUTTERWAVE_BASE_URL}/transactions/{quote(transaction_id, safe="")}/verify',
            error_cls=GatewayVerificationError,
            headers=headers,
        )
    elif tx_ref:
        payload = _request_json(
            'GET',
            f'{FLUTTERWAVE_BASE_URL}/transactions/verify_by_reference',
            error_cls=GatewayVerificationError,
            params={'tx_ref': tx_ref},
            headers=headers,
        )
    else:
        raise GatewayVerificationError('Missing Flutterwave transaction_id or tx_ref.')

    data = payload.get('data') or {}
    if payload.get('status') != 'success' or data.get('status') != 'successful':
        raise GatewayVerificationError('Flutterwave payment is not successful.')
    if tx_ref and data.get('tx_ref') != tx_ref:
        raise GatewayVerificationError('Flutterwave transaction reference mismatch.')

    meta = _parse_json_dict(data.get('meta'))
    paid_amount = _to_decimal(data.get('amount'))
    currency = _validate_ownership_and_totals(
        user,
        meta.get('user_id'),
        data.get('currency'),
        paid_amount,
        expected_currency,
        expected_amount,
    )
    customer = data.get('customer') or {}
    return {
        'provider_payment_id': str(data.get('tx_ref') or tx_ref or data.get('id')),
        'plan_id': str(meta.get('plan_id') or ''),
        'billing_cycle': str(meta.get('billing_cycle') or ''),
        'amount': paid_amount,
        'currency': currency,
        'provider_subscription_id': None,
        'provider_customer_id': str(customer.get('id') or '') or None,
        'period_end': None,
        'raw_metadata': data,
    }


def _verify_stripe_payment(
    secret_key: str,
    user,
    params: dict,
    expected_amount: Decimal,
    expected_currency: str,
) -> dict:
    session_id = str(params.get('session_id') or '').strip()
    if not session_id:
        raise GatewayVerificationError('Missing Stripe session_id.')

    session = _request_json(
        'GET',
        f'{STRIPE_BASE_URL}/checkout/sessions/{quote(session_id, safe="")}?expand[]=subscription',
        error_cls=GatewayVerificationError,
        auth=(secret_key, ''),
    )
    if session.get('payment_status') != 'paid':
        raise GatewayVerificationError('Stripe checkout session is not paid.')

    metadata = _parse_json_dict(session.get('metadata'))
    paid_amount = _minor_units_to_decimal(session.get('amount_total'))
    currency = _validate_ownership_and_totals(
        user,
        metadata.get('user_id'),
        session.get('currency'),
        paid_amount,
        expected_currency,
        expected_amount,
    )
    provider_sub_id, period_end = _extract_stripe_subscription_details(session.get('subscription'))
    cust = session.get('customer')
    provider_customer_id = (
        str(cust.get('id') or '') if isinstance(cust, dict) else (str(cust) if cust else '')
    ) or None
    provider_payment_id = str(
        session.get('client_reference_id') or metadata.get('reference') or session.get('id') or ''
    ).strip()
    if not provider_payment_id:
        raise GatewayVerificationError('Missing Stripe payment reference.')
    return {
        'provider_payment_id': provider_payment_id,
        'plan_id': str(metadata.get('plan_id') or ''),
        'billing_cycle': str(metadata.get('billing_cycle') or ''),
        'amount': paid_amount,
        'currency': currency,
        'provider_subscription_id': provider_sub_id,
        'provider_customer_id': provider_customer_id,
        'period_end': period_end,
        'raw_metadata': session,
    }


def _constant_time_equals(a: str, b: str) -> bool:
    """Compare two strings in constant time over UTF-8 bytes so non-ASCII never raises TypeError."""
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    try:
        return hmac.compare_digest(a.encode('utf-8'), b.encode('utf-8'))
    except UnicodeEncodeError:
        return False


def _get_request_header(request, meta_key: str, header_name: str) -> str:
    meta = getattr(request, 'META', None) or {}
    val = meta.get(meta_key)
    if val:
        return str(val).strip()
    headers = getattr(request, 'headers', None)
    if headers:
        return str(headers.get(header_name, '')).strip()
    return ''


def _get_raw_body(request) -> bytes:
    body = getattr(request, 'body', b'')
    if isinstance(body, str):
        return body.encode('utf-8')
    return bytes(body or b'')


def _parse_json_body(raw_body: bytes, provider_label: str) -> dict:
    try:
        payload = json.loads(raw_body.decode('utf-8'))
    except (UnicodeDecodeError, ValueError, TypeError) as exc:
        raise GatewayVerificationError(f'Invalid {provider_label} webhook JSON payload.') from exc
    if not isinstance(payload, dict):
        raise GatewayVerificationError(f'Invalid {provider_label} webhook payload type.')
    return payload


def parse_webhook(provider: str, request) -> dict | None:
    """Validate webhook signature, cross-verify when required, and normalize actionable events."""
    normalized = _normalize_provider(provider)
    if normalized == 'paystack':
        return _parse_paystack_webhook(request)
    if normalized == 'flutterwave':
        return _parse_flutterwave_webhook(request)
    if normalized == 'stripe':
        return _parse_stripe_webhook(request)
    raise GatewayVerificationError(f'Unsupported payment provider: {provider}')


def _parse_paystack_webhook(request) -> dict | None:
    secret_key = (getattr(settings, 'PAYSTACK_SECRET_KEY', '') or '').strip()
    if not secret_key:
        raise GatewayVerificationError('Paystack secret key is not configured.')

    raw_body = _get_raw_body(request)
    signature = _get_request_header(request, 'HTTP_X_PAYSTACK_SIGNATURE', 'X-Paystack-Signature')
    expected_sig = hmac.new(secret_key.encode('utf-8'), raw_body, hashlib.sha512).hexdigest()
    if not signature or not _constant_time_equals(expected_sig.lower(), signature.lower()):
        raise GatewayVerificationError('Invalid Paystack webhook signature.')

    payload = _parse_json_body(raw_body, 'Paystack')
    if payload.get('event') != 'charge.success':
        return None

    data = payload.get('data') or {}
    if data.get('status') != 'success':
        return None

    metadata = _parse_json_dict(data.get('metadata'))
    provider_payment_id = str(data.get('reference') or '').strip()
    if not provider_payment_id:
        raise GatewayVerificationError('Missing Paystack webhook payment reference.')
    customer = data.get('customer') or {}
    return {
        'event_type': 'payment_succeeded',
        'provider_payment_id': provider_payment_id,
        'user_id': str(metadata.get('user_id') or '') or None,
        'plan_id': str(metadata.get('plan_id') or '') or None,
        'amount': _minor_units_to_decimal(data.get('amount')),
        'currency': str(data.get('currency') or 'NGN').upper(),
        'provider_subscription_id': None,
        'provider_customer_id': str(customer.get('customer_code') or '') or None,
        'period_end': None,
        'raw': payload,
    }


def _parse_flutterwave_webhook(request) -> dict | None:
    webhook_hash = (getattr(settings, 'FLUTTERWAVE_WEBHOOK_HASH', '') or '').strip()
    secret_key = (getattr(settings, 'FLUTTERWAVE_SECRET_KEY', '') or '').strip()
    if not webhook_hash or not secret_key:
        raise GatewayVerificationError('Flutterwave webhook configuration is incomplete.')

    verif_hash = _get_request_header(request, 'HTTP_VERIF_HASH', 'verif-hash')
    if not verif_hash or not _constant_time_equals(verif_hash, webhook_hash):
        raise GatewayVerificationError('Invalid Flutterwave webhook signature.')

    raw_body = _get_raw_body(request)
    payload = _parse_json_body(raw_body, 'Flutterwave')
    if payload.get('event') != 'charge.completed':
        return None

    data = payload.get('data') or {}
    if data.get('status') != 'successful':
        return None

    tx_id = data.get('id')
    if not tx_id:
        raise GatewayVerificationError('Missing transaction id in Flutterwave webhook.')

    verify_payload = _request_json(
        'GET',
        f'{FLUTTERWAVE_BASE_URL}/transactions/{quote(str(tx_id), safe="")}/verify',
        error_cls=GatewayVerificationError,
        headers={'Authorization': f'Bearer {secret_key}'},
    )
    verified_data = verify_payload.get('data') or {}
    if verify_payload.get('status') != 'success' or verified_data.get('status') != 'successful':
        raise GatewayVerificationError('Flutterwave transaction cross-verification failed.')
    if data.get('tx_ref') and verified_data.get('tx_ref') != data.get('tx_ref'):
        raise GatewayVerificationError('Flutterwave transaction reference mismatch.')

    meta = (
        _parse_json_dict(verified_data.get('meta'))
        or _parse_json_dict(data.get('meta'))
        or _parse_json_dict(payload.get('meta_data'))
    )
    customer = verified_data.get('customer') or {}
    return {
        'event_type': 'payment_succeeded',
        'provider_payment_id': str(verified_data.get('tx_ref') or data.get('tx_ref') or tx_id),
        'user_id': str(meta.get('user_id') or '') or None,
        'plan_id': str(meta.get('plan_id') or '') or None,
        'amount': _to_decimal(verified_data.get('amount')),
        'currency': str(verified_data.get('currency') or 'USD').upper(),
        'provider_subscription_id': None,
        'provider_customer_id': str(customer.get('id') or '') or None,
        'period_end': None,
        'raw': payload,
    }


def _parse_stripe_signature(header: str) -> tuple[int, list[str]]:
    timestamp: int | None = None
    v1_signatures: list[str] = []
    for part in (header or '').split(','):
        part = part.strip()
        if '=' not in part:
            continue
        key, val = part.split('=', 1)
        key = key.strip()
        val = val.strip()
        if key == 't' and timestamp is None:
            try:
                timestamp = int(val)
            except ValueError as exc:
                raise GatewayVerificationError('Invalid Stripe-Signature timestamp.') from exc
        elif key == 'v1' and val:
            v1_signatures.append(val)

    if timestamp is None or not v1_signatures:
        raise GatewayVerificationError('Malformed Stripe-Signature header.')
    return timestamp, v1_signatures


def _extract_stripe_invoice_subscription_id(invoice: dict) -> str | None:
    sub = invoice.get('subscription')
    if not sub:
        sub = ((invoice.get('parent') or {}).get('subscription_details') or {}).get('subscription')
    return str(sub) if sub else None


def _extract_stripe_invoice_metadata(invoice: dict) -> dict:
    sub_details = invoice.get('subscription_details') or (
        (invoice.get('parent') or {}).get('subscription_details') or {}
    )
    meta = _parse_json_dict(sub_details.get('metadata')) or _parse_json_dict(invoice.get('metadata'))
    if not meta:
        lines = (invoice.get('lines') or {}).get('data') or []
        if lines and isinstance(lines[0], dict):
            meta = _parse_json_dict(lines[0].get('metadata'))
    return meta


def _parse_stripe_webhook(request) -> dict | None:
    webhook_secret = (getattr(settings, 'STRIPE_WEBHOOK_SECRET', '') or '').strip()
    if not webhook_secret:
        raise GatewayVerificationError('Stripe webhook secret is not configured.')

    raw_body = _get_raw_body(request)
    sig_header = _get_request_header(request, 'HTTP_STRIPE_SIGNATURE', 'Stripe-Signature')
    timestamp, v1_signatures = _parse_stripe_signature(sig_header)

    if abs(int(time.time()) - timestamp) > _STRIPE_WEBHOOK_TOLERANCE_SECONDS:
        raise GatewayVerificationError('Expired Stripe webhook timestamp.')

    signed_payload = f'{timestamp}.'.encode('utf-8') + raw_body
    expected_sig = hmac.new(
        webhook_secret.encode('utf-8'),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()

    matched = False
    for sig in v1_signatures:
        if _constant_time_equals(expected_sig.lower(), sig.lower()):
            matched = True
    if not matched:
        raise GatewayVerificationError('Invalid Stripe webhook signature.')

    event = _parse_json_body(raw_body, 'Stripe')
    stripe_event_type = event.get('type')
    obj = (event.get('data') or {}).get('object') or {}

    if stripe_event_type == 'checkout.session.completed':
        if obj.get('payment_status') != 'paid':
            return None
        metadata = _parse_json_dict(obj.get('metadata'))
        sub_id, period_end = _extract_stripe_subscription_details(obj.get('subscription'))
        cust = obj.get('customer')
        provider_customer_id = (
            str(cust.get('id') or '') if isinstance(cust, dict) else (str(cust) if cust else '')
        ) or None
        provider_payment_id = str(
            obj.get('client_reference_id') or metadata.get('reference') or obj.get('id') or ''
        ).strip()
        if not provider_payment_id:
            raise GatewayVerificationError('Missing Stripe checkout payment reference.')
        return {
            'event_type': 'payment_succeeded',
            'provider_payment_id': provider_payment_id,
            'user_id': str(metadata.get('user_id') or '') or None,
            'plan_id': str(metadata.get('plan_id') or '') or None,
            'amount': _minor_units_to_decimal(obj.get('amount_total')),
            'currency': str(obj.get('currency') or 'usd').upper(),
            'provider_subscription_id': sub_id,
            'provider_customer_id': provider_customer_id,
            'period_end': period_end,
            'raw': event,
        }

    if stripe_event_type == 'invoice.payment_succeeded':
        if obj.get('billing_reason') != 'subscription_cycle':
            return None
        metadata = _extract_stripe_invoice_metadata(obj)
        lines = (obj.get('lines') or {}).get('data') or []
        raw_end = (lines[0].get('period') or {}).get('end') if lines and isinstance(lines[0], dict) else None
        if raw_end is None:
            raw_end = obj.get('period_end')
        amount_cents = obj.get('amount_paid') if obj.get('amount_paid') is not None else obj.get('total')
        provider_payment_id = str(obj.get('id') or '').strip()
        if not provider_payment_id:
            raise GatewayVerificationError('Missing Stripe invoice id.')
        return {
            'event_type': 'subscription_renewed',
            'provider_payment_id': provider_payment_id,
            'user_id': str(metadata.get('user_id') or '') or None,
            'plan_id': str(metadata.get('plan_id') or '') or None,
            'amount': _minor_units_to_decimal(amount_cents),
            'currency': str(obj.get('currency') or 'usd').upper(),
            'provider_subscription_id': _extract_stripe_invoice_subscription_id(obj),
            'provider_customer_id': str(obj.get('customer') or '') or None,
            'period_end': _timestamp_to_datetime(raw_end),
            'raw': event,
        }

    if stripe_event_type == 'invoice.payment_failed':
        metadata = _extract_stripe_invoice_metadata(obj)
        amount_cents = obj.get('amount_due') if obj.get('amount_due') is not None else obj.get('total')
        raw_currency = obj.get('currency')
        return {
            'event_type': 'payment_failed',
            'provider_payment_id': str(obj.get('id') or '') or None,
            'user_id': str(metadata.get('user_id') or '') or None,
            'plan_id': str(metadata.get('plan_id') or '') or None,
            'amount': _minor_units_to_decimal(amount_cents) if amount_cents is not None else None,
            'currency': str(raw_currency).upper() if raw_currency else None,
            'provider_subscription_id': _extract_stripe_invoice_subscription_id(obj),
            'provider_customer_id': str(obj.get('customer') or '') or None,
            'period_end': None,
            'raw': event,
        }

    if stripe_event_type == 'customer.subscription.deleted':
        metadata = _parse_json_dict(obj.get('metadata'))
        return {
            'event_type': 'subscription_cancelled',
            'provider_payment_id': None,
            'user_id': str(metadata.get('user_id') or '') or None,
            'plan_id': str(metadata.get('plan_id') or '') or None,
            'amount': None,
            'currency': None,
            'provider_subscription_id': str(obj.get('id') or '') or None,
            'provider_customer_id': str(obj.get('customer') or '') or None,
            'period_end': _timestamp_to_datetime(obj.get('current_period_end')),
            'raw': event,
        }

    return None


def cancel_stripe_subscription(provider_subscription_id: str) -> dict:
    """Schedule a Stripe subscription to cancel at the end of its current billing period."""
    sub_id = (provider_subscription_id or '').strip()
    if not sub_id:
        raise GatewayVerificationError('Missing Stripe subscription id.')

    if is_simulated_mode('stripe') and sub_id.startswith('sim_sub_'):
        return {
            'id': sub_id,
            'cancel_at_period_end': True,
            'status': 'active',
            'simulated': True,
        }

    secret_key = _require_secret_key('stripe')
    return _request_json(
        'POST',
        f'{STRIPE_BASE_URL}/subscriptions/{quote(sub_id, safe="")}',
        error_cls=GatewayConfigError,
        auth=(secret_key, ''),
        data={'cancel_at_period_end': 'true'},
    )
