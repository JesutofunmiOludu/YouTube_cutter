"""
billing/tests.py
================
Unit tests for credit deductions, freemium limits, cached queries, and billing endpoints.
"""
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
import hashlib
import hmac
import json
import time
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
import requests
from rest_framework.test import APIClient

from billing.models import Payment, SubscriptionPlan, Subscription, UsageSummary
from billing.serializers import SubscriptionPlanSerializer, SubscriptionSerializer
from billing.services import UsageService, FREE_LIMITS

User = get_user_model()


class CreditSystemTests(TestCase):

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            email='test@vidmind.ai',
            password='password123',
            first_name='Test',
            last_name='User',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_default_credit_balance(self):
        """New users should receive default 10 credits."""
        self.assertEqual(self.user.credits_balance, 10)
        self.assertEqual(UsageService.get_user_credits(self.user), 10)

    def test_deduct_credits_success(self):
        """Deducting credits should decrement balance and record log."""
        remaining = UsageService.check_and_deduct_credits(self.user, 2, 'deep_research')
        self.assertEqual(remaining, 8)
        self.user.refresh_from_db()
        self.assertEqual(self.user.credits_balance, 8)

    def test_deduct_credits_insufficient_raises_permission_denied(self):
        """Deducting more credits than available should raise PermissionDenied."""
        self.user.credits_balance = 0
        self.user.save(update_fields=['credits_balance'])

        with self.assertRaises(PermissionDenied):
            UsageService.check_and_deduct_credits(self.user, 1, 'extended_transcription')

    def test_credits_balance_endpoint(self):
        """GET /api/billing/credits/ returns user credits and tier."""
        url = reverse('billing-credits')
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['credits_balance'], 10)
        self.assertEqual(resp.data['subscription_tier'], 'free')
        self.assertEqual(resp.data['monthly_allowance'], 10)

    def test_cached_is_premium(self):
        """UsageService.is_premium should cache results."""
        self.assertFalse(UsageService.is_premium(self.user))
        cache_key = f"user_is_premium:{self.user.pk}"
        self.assertIsNotNone(cache.get(cache_key))

    def test_free_search_limit_10(self):
        """Free tier should allow 10 searches per day."""
        self.assertEqual(FREE_LIMITS['search'], 10)
        for _ in range(10):
            UsageService.check_and_increment(self.user, 'search')

        # 11th search should be blocked
        with self.assertRaises(PermissionDenied):
            UsageService.check_and_increment(self.user, 'search')


class SubscriptionModelAndCreditsTests(TestCase):

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            email='prem@vidmind.ai',
            password='password123',
            first_name='Prem',
            last_name='User',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_seeded_plans_and_unique_constraints(self):
        """Migration should seed free/monthly, premium/monthly, and premium/yearly plans."""
        free = SubscriptionPlan.objects.get(name='free', billing_cycle='monthly')
        self.assertEqual(free.price_usd, Decimal('0.00'))
        self.assertEqual(free.price_ngn, Decimal('0.00'))
        self.assertEqual(free.max_searches_per_day, 10)
        self.assertEqual(free.max_cuts_per_month, 5)
        self.assertEqual(free.max_transcriptions_per_month, 5)
        self.assertEqual(free.monthly_credits_allowance, 10)

        monthly = SubscriptionPlan.objects.get(name='premium', billing_cycle='monthly')
        self.assertEqual(monthly.price_usd, Decimal('12.00'))
        self.assertEqual(monthly.price_ngn, Decimal('12000.00'))
        self.assertEqual(monthly.monthly_credits_allowance, 100)
        self.assertTrue(monthly.can_deep_research)

        yearly = SubscriptionPlan.objects.get(name='premium', billing_cycle='yearly')
        self.assertEqual(yearly.price_usd, Decimal('96.00'))
        self.assertEqual(yearly.price_ngn, Decimal('96000.00'))
        self.assertEqual(yearly.monthly_credits_allowance, 100)
        self.assertTrue(yearly.can_deep_research)

        # Duplicate (name, billing_cycle) must fail constraint
        with self.assertRaises(IntegrityError):
            SubscriptionPlan.objects.create(
                name='premium',
                billing_cycle='yearly',
                price_usd=Decimal('96.00'),
                price_ngn=Decimal('96000.00'),
            )

        plan_data = SubscriptionPlanSerializer(yearly).data
        self.assertEqual(plan_data['monthly_credits_allowance'], 100)

    def test_is_premium_period_end_and_stale_cache_expiry(self):
        """Cancelled active sub stays premium until current_period_end, then expires even if cached."""
        monthly = SubscriptionPlan.objects.get(name='premium', billing_cycle='monthly')
        now = timezone.now()
        sub = Subscription.objects.create(
            user=self.user,
            plan=monthly,
            status=Subscription.Status.ACTIVE,
            payment_provider=Subscription.PaymentProvider.STRIPE,
            provider_subscription_id='sub_stripe_123',
            current_period_start=now - timedelta(days=25),
            current_period_end=now + timedelta(days=5),
            cancelled_at=now - timedelta(days=1),
        )
        self.assertTrue(sub.is_recurring)

        sub_data = SubscriptionSerializer(sub).data
        self.assertTrue(sub_data['is_recurring'])
        self.assertIn('credits_reset_at', sub_data)

        # Cancelled but still inside active period -> True (and caches with expiry deadline)
        self.assertTrue(UsageService.is_premium(self.user))

        # Advancing past current_period_end invalidates stale cached entry -> False
        with patch('billing.services.timezone.now', return_value=sub.current_period_end + timedelta(seconds=1)):
            self.assertFalse(UsageService.is_premium(self.user))

        # Also test explicit stale boolean True cache with expired DB subscription -> False
        sub.current_period_end = now - timedelta(seconds=1)
        sub.save()
        cache.set(f"user_is_premium:{self.user.pk}", True, timeout=300)
        self.assertFalse(UsageService.is_premium(self.user))

    def test_is_recurring_false_for_fixed_term_providers(self):
        """Non-Stripe or Stripe without provider_subscription_id should report is_recurring=False."""
        yearly = SubscriptionPlan.objects.get(name='premium', billing_cycle='yearly')
        now = timezone.now()
        paystack_sub = Subscription.objects.create(
            user=self.user,
            plan=yearly,
            status=Subscription.Status.ACTIVE,
            payment_provider=Subscription.PaymentProvider.PAYSTACK,
            provider_subscription_id='ps_ref_123',
            current_period_start=now,
            current_period_end=now + timedelta(days=365),
        )
        self.assertFalse(paystack_sub.is_recurring)

        stripe_none_sub = Subscription.objects.create(
            user=self.user,
            plan=yearly,
            status=Subscription.Status.ACTIVE,
            payment_provider=Subscription.PaymentProvider.STRIPE,
            provider_subscription_id=None,
            current_period_start=now,
            current_period_end=now + timedelta(days=365),
        )
        self.assertFalse(stripe_none_sub.is_recurring)

        stripe_empty_sub = Subscription(
            user=self.user,
            plan=yearly,
            status=Subscription.Status.ACTIVE,
            payment_provider=Subscription.PaymentProvider.STRIPE,
            provider_subscription_id='',
            current_period_start=now,
            current_period_end=now + timedelta(days=365),
        )
        self.assertFalse(stripe_empty_sub.is_recurring)

    def test_ensure_monthly_credits_noop_when_reset_none_or_future(self):
        """ensure_monthly_credits must no-op without write locks when credits_reset_at is None or future."""
        yearly = SubscriptionPlan.objects.get(name='premium', billing_cycle='yearly')
        now = timezone.now()
        sub = Subscription.objects.create(
            user=self.user,
            plan=yearly,
            status=Subscription.Status.ACTIVE,
            payment_provider=Subscription.PaymentProvider.STRIPE,
            provider_subscription_id='sub_noop_1',
            current_period_start=now,
            current_period_end=now + timedelta(days=365),
            credits_reset_at=None,
        )
        self.user.credits_balance = 20
        self.user.save(update_fields=['credits_balance'])

        with self.assertNumQueries(1):
            self.assertEqual(UsageService.ensure_monthly_credits(self.user), 20)
        self.user.refresh_from_db()
        self.assertEqual(self.user.credits_balance, 20)

        # Future reset date: deducting credits and re-checking must not prematurely restore credits
        future_reset = now + timedelta(days=15)
        sub.credits_reset_at = future_reset
        sub.save(update_fields=['credits_reset_at'])
        self.user.credits_balance = 100
        self.user.save(update_fields=['credits_balance'])

        remaining = UsageService.check_and_deduct_credits(self.user, 3, 'deep_research')
        self.assertEqual(remaining, 97)

        with self.assertNumQueries(1):
            self.assertEqual(UsageService.ensure_monthly_credits(self.user), 97)
        self.user.refresh_from_db()
        self.assertEqual(self.user.credits_balance, 97)
        sub.refresh_from_db()
        self.assertEqual(sub.credits_reset_at, future_reset)

    def test_ensure_monthly_credits_yearly_catchup_and_no_lowering(self):
        """Yearly sub lazily sets credits_balance=max(balance, 100) and advances credits_reset_at."""
        yearly = SubscriptionPlan.objects.get(name='premium', billing_cycle='yearly')
        now = timezone.now()
        initial_reset = now - timedelta(days=35)
        sub = Subscription.objects.create(
            user=self.user,
            plan=yearly,
            status=Subscription.Status.ACTIVE,
            payment_provider=Subscription.PaymentProvider.PAYSTACK,
            current_period_start=now - timedelta(days=65),
            current_period_end=now + timedelta(days=300),
            credits_reset_at=initial_reset,
        )
        self.user.credits_balance = 20
        self.user.save(update_fields=['credits_balance'])

        balance = UsageService.ensure_monthly_credits(self.user)
        self.assertEqual(balance, 100)
        self.user.refresh_from_db()
        self.assertEqual(self.user.credits_balance, 100)

        sub.refresh_from_db()
        self.assertGreater(sub.credits_reset_at, now)
        self.assertEqual(sub.credits_reset_at, initial_reset + timedelta(days=60))

        # High balance (>100) must not be lowered during replenishment
        self.user.credits_balance = 150
        self.user.save(update_fields=['credits_balance'])
        sub.credits_reset_at = now - timedelta(days=5)
        sub.save(update_fields=['credits_reset_at'])

        balance_after = UsageService.ensure_monthly_credits(self.user)
        self.assertEqual(balance_after, 150)
        self.user.refresh_from_db()
        self.assertEqual(self.user.credits_balance, 150)
        sub.refresh_from_db()
        self.assertGreater(sub.credits_reset_at, now)

    def test_ensure_monthly_credits_skips_expired_subscription(self):
        """Expired subscriptions must not receive lazy monthly credit replenishment."""
        yearly = SubscriptionPlan.objects.get(name='premium', billing_cycle='yearly')
        now = timezone.now()
        Subscription.objects.create(
            user=self.user,
            plan=yearly,
            status=Subscription.Status.ACTIVE,
            payment_provider=Subscription.PaymentProvider.STRIPE,
            provider_subscription_id='sub_exp_1',
            current_period_start=now - timedelta(days=35),
            current_period_end=now - timedelta(seconds=1),
            credits_reset_at=now - timedelta(days=5),
        )
        self.user.credits_balance = 20
        self.user.save(update_fields=['credits_balance'])

        self.assertEqual(UsageService.ensure_monthly_credits(self.user), 20)
        self.user.refresh_from_db()
        self.assertEqual(self.user.credits_balance, 20)

    def test_ensure_monthly_credits_invoked_on_deduct_credits_and_me_views(self):
        """check_and_deduct_credits, GET /api/billing/credits/, and GET /api/auth/me/ replenish credits."""
        yearly = SubscriptionPlan.objects.get(name='premium', billing_cycle='yearly')
        now = timezone.now()
        sub = Subscription.objects.create(
            user=self.user,
            plan=yearly,
            status=Subscription.Status.ACTIVE,
            payment_provider=Subscription.PaymentProvider.FLUTTERWAVE,
            current_period_start=now - timedelta(days=35),
            current_period_end=now + timedelta(days=330),
            credits_reset_at=now - timedelta(days=5),
        )

        # 1. check_and_deduct_credits tops up to 100 before deducting 1 -> 99
        self.user.credits_balance = 0
        self.user.save(update_fields=['credits_balance'])
        remaining = UsageService.check_and_deduct_credits(self.user, 1, 'deep_research')
        self.assertEqual(remaining, 99)

        # 2. GET /api/billing/credits/ lazily tops up to 100
        self.user.credits_balance = 15
        self.user.save(update_fields=['credits_balance'])
        sub.credits_reset_at = now - timedelta(days=2)
        sub.save(update_fields=['credits_reset_at'])
        credits_resp = self.client.get(reverse('billing-credits'))
        self.assertEqual(credits_resp.status_code, 200)
        self.assertEqual(credits_resp.data['credits_balance'], 100)
        self.assertEqual(credits_resp.data['subscription_tier'], 'premium')

        # 3. GET /api/auth/me/ lazily tops up to 100
        self.user.credits_balance = 12
        self.user.save(update_fields=['credits_balance'])
        sub.credits_reset_at = now - timedelta(days=1)
        sub.save(update_fields=['credits_reset_at'])
        me_resp = self.client.get(reverse('auth-me'))
        self.assertEqual(me_resp.status_code, 200)
        self.assertEqual(me_resp.data['credits_balance'], 100)

        # 3b. HEAD /api/auth/me/ also lazily tops up to 100
        self.user.credits_balance = 14
        self.user.save(update_fields=['credits_balance'])
        sub.credits_reset_at = now - timedelta(days=1)
        sub.save(update_fields=['credits_reset_at'])
        head_resp = self.client.head(reverse('auth-me'))
        self.assertEqual(head_resp.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.credits_balance, 100)

        # 4. PATCH /api/auth/me/ does not invoke ensure_monthly_credits
        with patch.object(UsageService, 'ensure_monthly_credits') as mock_ensure:
            patch_resp = self.client.patch(reverse('auth-me'), {'first_name': 'Updated'}, format='json')
            self.assertEqual(patch_resp.status_code, 200)
            mock_ensure.assert_not_called()

    def test_invalidate_premium_cache_registers_on_commit_in_atomic_block(self):
        """invalidate_premium_cache deletes immediately and registers transaction.on_commit inside atomic."""
        cache_key = f"user_is_premium:{self.user.pk}"
        cache.set(cache_key, False, timeout=300)

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            with transaction.atomic():
                UsageService.invalidate_premium_cache(self.user.pk)
                self.assertIsNone(cache.get(cache_key))
                # Simulate a concurrent reader repopulating stale cache before commit completes
                cache.set(cache_key, False, timeout=300)

        self.assertEqual(len(callbacks), 1)
        self.assertIsNone(cache.get(cache_key))

        # Outside an atomic block, delete immediately without registering on_commit
        cache.set(cache_key, False, timeout=300)
        with (
            patch('billing.services.transaction.get_connection', return_value=Mock(in_atomic_block=False)),
            patch('billing.services.transaction.on_commit') as mock_on_commit,
        ):
            UsageService.invalidate_premium_cache(self.user)
        mock_on_commit.assert_not_called()
        self.assertIsNone(cache.get(cache_key))


class GeoRoutingTests(TestCase):

    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()
        self.user = User.objects.create_user(
            email='geo@vidmind.ai',
            password='password123',
            first_name='Geo',
            last_name='User',
        )

    def test_settings_billing_defaults_exist(self):
        for attr in (
            'STRIPE_SECRET_KEY',
            'STRIPE_WEBHOOK_SECRET',
            'PAYSTACK_SECRET_KEY',
            'FLUTTERWAVE_SECRET_KEY',
            'FLUTTERWAVE_WEBHOOK_HASH',
            'BILLING_DEFAULT_COUNTRY',
            'BILLING_TRUST_CLOUDFLARE_HEADERS',
            'BILLING_ALLOW_SIMULATED_CHECKOUT',
        ):
            self.assertTrue(hasattr(settings, attr), f'Missing setting: {attr}')
        self.assertEqual(settings.BILLING_DEFAULT_COUNTRY, 'US')

    def test_get_routing_for_country(self):
        from billing.geo import AFRICAN_NON_NG_COUNTRIES, get_routing_for_country

        self.assertNotIn('NG', AFRICAN_NON_NG_COUNTRIES)

        ng = get_routing_for_country('NG')
        self.assertEqual(ng.country_code, 'NG')
        self.assertEqual(ng.provider, 'paystack')
        self.assertEqual(ng.currency, 'NGN')
        self.assertEqual(ng.price_field, 'price_ngn')
        self.assertFalse(ng.is_recurring)

        for code in ('KE', 'GH', 'ZA'):
            rc = get_routing_for_country(code)
            self.assertEqual(rc.country_code, code)
            self.assertEqual(rc.provider, 'flutterwave')
            self.assertEqual(rc.currency, 'USD')
            self.assertEqual(rc.price_field, 'price_usd')
            self.assertFalse(rc.is_recurring)

        for code in ('US', 'GB'):
            rc = get_routing_for_country(code)
            self.assertEqual(rc.country_code, code)
            self.assertEqual(rc.provider, 'stripe')
            self.assertEqual(rc.currency, 'USD')
            self.assertEqual(rc.price_field, 'price_usd')
            self.assertTrue(rc.is_recurring)

    @override_settings(DEBUG=False, BILLING_TRUST_CLOUDFLARE_HEADERS=True, BILLING_DEFAULT_COUNTRY='US')
    def test_cloudflare_header_trusted_and_ignored_special_codes(self):
        from billing.geo import resolve_visitor_country

        req = self.factory.get('/api/billing/context/', HTTP_CF_IPCOUNTRY='ng', REMOTE_ADDR='127.0.0.1')
        self.assertEqual(resolve_visitor_country(req, user=self.user), ('NG', True))

        for ignored in ('XX', 'T1', 'A1', 'A2'):
            req_ignored = self.factory.get(
                '/api/billing/context/',
                HTTP_CF_IPCOUNTRY=ignored,
                REMOTE_ADDR='127.0.0.1',
            )
            self.assertEqual(resolve_visitor_country(req_ignored, user=self.user), ('US', False))

    @override_settings(DEBUG=False, BILLING_TRUST_CLOUDFLARE_HEADERS=False, BILLING_DEFAULT_COUNTRY='US')
    def test_forged_headers_ignored_when_cloudflare_not_trusted(self):
        from billing.geo import resolve_visitor_country

        req = self.factory.get(
            '/api/billing/context/',
            HTTP_CF_IPCOUNTRY='NG',
            HTTP_CF_CONNECTING_IP='197.210.0.1',
            HTTP_X_VERCEL_IP_COUNTRY='NG',
            HTTP_X_COUNTRY_CODE='NG',
            HTTP_X_FORWARDED_FOR='197.210.0.1',
            REMOTE_ADDR='127.0.0.1',
        )
        self.assertEqual(resolve_visitor_country(req, user=self.user), ('US', False))

    @override_settings(DEBUG=False, BILLING_TRUST_CLOUDFLARE_HEADERS=True, BILLING_DEFAULT_COUNTRY='US')
    @patch('billing.geo.requests.get')
    def test_public_ip_cf_connecting_ip_lookup_and_cache(self, mock_get):
        from billing.geo import resolve_visitor_country

        resp = Mock(status_code=200, text='KE\n')
        mock_get.return_value = resp

        req = self.factory.get(
            '/api/billing/context/',
            HTTP_CF_CONNECTING_IP='197.210.0.1',
            REMOTE_ADDR='127.0.0.1',
        )
        self.assertEqual(resolve_visitor_country(req, user=self.user), ('KE', True))
        mock_get.assert_called_once_with('https://ipapi.co/197.210.0.1/country/', timeout=1.5)
        self.assertEqual(cache.get('billing_geo:197.210.0.1'), 'KE')

        # Second call hits cache
        self.assertEqual(resolve_visitor_country(req, user=self.user), ('KE', True))
        self.assertEqual(mock_get.call_count, 1)

    @override_settings(DEBUG=False, BILLING_TRUST_CLOUDFLARE_HEADERS=False, BILLING_DEFAULT_COUNTRY='US')
    @patch('billing.geo.requests.get')
    def test_public_ip_remote_addr_lookup_and_silent_failure(self, mock_get):
        from billing.geo import resolve_visitor_country

        mock_get.return_value = Mock(status_code=200, text='GB')
        req = self.factory.get('/api/billing/context/', REMOTE_ADDR='8.8.8.8')
        self.assertEqual(resolve_visitor_country(req, user=self.user), ('GB', True))
        mock_get.assert_called_once_with('https://ipapi.co/8.8.8.8/country/', timeout=1.5)
        self.assertEqual(cache.get('billing_geo:8.8.8.8'), 'GB')

        # Network error silently falls back to user/default without caching
        cache.clear()
        mock_get.side_effect = requests.RequestException('timeout')
        self.assertEqual(resolve_visitor_country(req, user=self.user), ('US', False))
        self.assertIsNone(cache.get('billing_geo:8.8.8.8'))

    @override_settings(DEBUG=True, BILLING_TRUST_CLOUDFLARE_HEADERS=True, BILLING_DEFAULT_COUNTRY='US')
    def test_debug_override_country_works_and_is_never_persisted(self):
        from billing.geo import maybe_persist_user_country, resolve_visitor_country

        req = self.factory.get('/api/billing/context/', HTTP_CF_IPCOUNTRY='GB', REMOTE_ADDR='127.0.0.1')
        country, from_trusted = resolve_visitor_country(req, user=self.user, override_country='NG')
        self.assertEqual((country, from_trusted), ('NG', False))

        maybe_persist_user_country(self.user, country, from_trusted)
        self.user.refresh_from_db()
        self.assertEqual(self.user.country_code, '')

        # Invalid override is ignored
        self.assertEqual(
            resolve_visitor_country(req, user=self.user, override_country='USA'),
            ('GB', True),
        )
        self.assertEqual(
            resolve_visitor_country(req, user=self.user, override_country='XX'),
            ('GB', True),
        )

    @override_settings(DEBUG=False, BILLING_TRUST_CLOUDFLARE_HEADERS=False, BILLING_DEFAULT_COUNTRY='US')
    def test_override_country_ignored_when_debug_false(self):
        from billing.geo import resolve_visitor_country

        req = self.factory.get('/api/billing/context/', REMOTE_ADDR='127.0.0.1')
        self.assertEqual(
            resolve_visitor_country(req, user=self.user, override_country='NG'),
            ('US', False),
        )

    @override_settings(DEBUG=False, BILLING_TRUST_CLOUDFLARE_HEADERS=False, BILLING_DEFAULT_COUNTRY='US')
    def test_user_country_fallback_and_maybe_persist_user_country(self):
        from billing.geo import maybe_persist_user_country, resolve_visitor_country

        req = self.factory.get('/api/billing/context/', REMOTE_ADDR='127.0.0.1')

        # Blank user country falls back to default
        self.assertEqual(resolve_visitor_country(req, user=self.user), ('US', False))

        # Anonymous user does not persist
        maybe_persist_user_country(AnonymousUser(), 'NG', True)

        # Trusted network persists once when blank
        maybe_persist_user_country(self.user, 'NG', True)
        self.user.refresh_from_db()
        self.assertEqual(self.user.country_code, 'NG')
        self.assertEqual(resolve_visitor_country(req, user=self.user), ('NG', False))

        # Subsequent trusted network country does not overwrite existing user.country_code
        maybe_persist_user_country(self.user, 'GH', True)
        self.user.refresh_from_db()
        self.assertEqual(self.user.country_code, 'NG')


class GatewayAdapterTests(TestCase):

    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()
        self.user = User.objects.create_user(
            email='buyer@vidmind.ai',
            password='password123',
            first_name='Buyer',
            last_name='One',
        )
        self.other_user = User.objects.create_user(
            email='other@vidmind.ai',
            password='password123',
            first_name='Other',
            last_name='User',
        )
        self.monthly_plan = SubscriptionPlan.objects.get(name='premium', billing_cycle='monthly')
        self.yearly_plan = SubscriptionPlan.objects.get(name='premium', billing_cycle='yearly')

    def test_is_simulated_mode_fail_closed_guard(self):
        from billing.gateways import is_simulated_mode

        with override_settings(
            DEBUG=True,
            BILLING_ALLOW_SIMULATED_CHECKOUT=True,
            PAYSTACK_SECRET_KEY='',
            FLUTTERWAVE_SECRET_KEY='',
            STRIPE_SECRET_KEY='',
        ):
            self.assertTrue(is_simulated_mode('paystack'))
            self.assertTrue(is_simulated_mode('flutterwave'))
            self.assertTrue(is_simulated_mode('stripe'))
            self.assertFalse(is_simulated_mode('unknown'))

        # DEBUG=False must always fail closed even if BILLING_ALLOW_SIMULATED_CHECKOUT=True
        with override_settings(
            DEBUG=False,
            BILLING_ALLOW_SIMULATED_CHECKOUT=True,
            PAYSTACK_SECRET_KEY='',
            FLUTTERWAVE_SECRET_KEY='',
            STRIPE_SECRET_KEY='',
        ):
            self.assertFalse(is_simulated_mode('paystack'))
            self.assertFalse(is_simulated_mode('flutterwave'))
            self.assertFalse(is_simulated_mode('stripe'))

        # BILLING_ALLOW_SIMULATED_CHECKOUT=False disables simulation even in DEBUG=True
        with override_settings(
            DEBUG=True,
            BILLING_ALLOW_SIMULATED_CHECKOUT=False,
            PAYSTACK_SECRET_KEY='',
        ):
            self.assertFalse(is_simulated_mode('paystack'))

        # Configured secret key disables simulation for that provider only
        with override_settings(
            DEBUG=True,
            BILLING_ALLOW_SIMULATED_CHECKOUT=True,
            PAYSTACK_SECRET_KEY='sk_test_paystack',
            STRIPE_SECRET_KEY='',
        ):
            self.assertFalse(is_simulated_mode('paystack'))
            self.assertTrue(is_simulated_mode('stripe'))

    @override_settings(DEBUG=False, PAYSTACK_SECRET_KEY='sk_test_paystack')
    @patch('billing.gateways.requests.post')
    def test_paystack_create_checkout_monthly_and_yearly_kobo_omits_plan(self, mock_post):
        from billing.gateways import create_checkout
        from billing.geo import RoutingConfig

        mock_post.return_value = Mock(
            status_code=200,
            json=lambda: {
                'status': True,
                'data': {
                    'authorization_url': 'https://checkout.paystack.com/abc',
                    'reference': 'ref_ps_1',
                },
            },
        )
        routing = RoutingConfig(
            country_code='NG',
            provider='paystack',
            currency='NGN',
            price_field='price_ngn',
            is_recurring=False,
        )

        res_monthly = create_checkout(
            self.user,
            self.monthly_plan,
            routing,
            'ref_ps_1',
            'http://localhost:3000',
        )
        self.assertEqual(res_monthly['checkout_url'], 'https://checkout.paystack.com/abc')
        self.assertEqual(res_monthly['reference'], 'ref_ps_1')
        self.assertFalse(res_monthly['simulated'])

        call_kwargs = mock_post.call_args.kwargs
        self.assertEqual(mock_post.call_args.args[0], 'https://api.paystack.co/transaction/initialize')
        self.assertEqual(call_kwargs['headers']['Authorization'], 'Bearer sk_test_paystack')
        self.assertEqual(call_kwargs['json']['amount'], 1200000)
        self.assertEqual(call_kwargs['json']['currency'], 'NGN')
        self.assertEqual(call_kwargs['json']['reference'], 'ref_ps_1')
        self.assertIn('billing_verify=1', call_kwargs['json']['callback_url'])
        self.assertIn('provider=paystack', call_kwargs['json']['callback_url'])
        self.assertNotIn('plan', call_kwargs['json'])

        mock_post.reset_mock()
        mock_post.return_value = Mock(
            status_code=200,
            json=lambda: {
                'status': True,
                'data': {
                    'authorization_url': 'https://checkout.paystack.com/yr',
                    'reference': 'ref_ps_2',
                },
            },
        )
        create_checkout(
            self.user,
            self.yearly_plan,
            {'provider': 'paystack', 'currency': 'NGN'},
            'ref_ps_2',
            'http://localhost:3000',
        )
        yearly_json = mock_post.call_args.kwargs['json']
        self.assertEqual(yearly_json['amount'], 9600000)
        self.assertNotIn('plan', yearly_json)

    @override_settings(DEBUG=False, FLUTTERWAVE_SECRET_KEY='FLWSECK_TEST-123')
    @patch('billing.gateways.requests.post')
    def test_flutterwave_create_checkout_monthly_and_yearly_omits_payment_plan(self, mock_post):
        from billing.gateways import create_checkout

        mock_post.return_value = Mock(
            status_code=200,
            json=lambda: {
                'status': 'success',
                'data': {'link': 'https://checkout.flutterwave.com/pay/xyz'},
            },
        )

        res_monthly = create_checkout(
            self.user,
            self.monthly_plan,
            {'provider': 'flutterwave', 'currency': 'USD'},
            'ref_flw_1',
            'http://localhost:3000/',
        )
        self.assertEqual(res_monthly, {
            'checkout_url': 'https://checkout.flutterwave.com/pay/xyz',
            'reference': 'ref_flw_1',
            'simulated': False,
        })
        self.assertEqual(mock_post.call_args.args[0], 'https://api.flutterwave.com/v3/payments')
        self.assertEqual(mock_post.call_args.kwargs['headers']['Authorization'], 'Bearer FLWSECK_TEST-123')
        monthly_json = mock_post.call_args.kwargs['json']
        self.assertEqual(monthly_json['currency'], 'USD')
        self.assertEqual(monthly_json['amount'], 12.0)
        self.assertEqual(monthly_json['tx_ref'], 'ref_flw_1')
        self.assertIn('http://localhost:3000/pricing?', monthly_json['redirect_url'])
        self.assertIn('billing_verify=1', monthly_json['redirect_url'])
        self.assertIn('provider=flutterwave', monthly_json['redirect_url'])
        self.assertNotIn('payment_plan', monthly_json)

        mock_post.reset_mock()
        create_checkout(
            self.user,
            self.yearly_plan,
            {'provider': 'flutterwave', 'currency': 'USD'},
            'ref_flw_2',
            'http://localhost:3000',
        )
        yearly_json = mock_post.call_args.kwargs['json']
        self.assertEqual(yearly_json['amount'], 96.0)
        self.assertNotIn('payment_plan', yearly_json)

    @override_settings(DEBUG=False, STRIPE_SECRET_KEY='sk_test_stripe')
    @patch('billing.gateways.requests.post')
    def test_stripe_create_checkout_monthly_and_yearly_subscription(self, mock_post):
        from billing.gateways import create_checkout

        mock_post.return_value = Mock(
            status_code=200,
            json=lambda: {
                'id': 'cs_test_123',
                'url': 'https://checkout.stripe.com/c/pay/cs_test_123',
            },
        )

        res = create_checkout(
            self.user,
            self.monthly_plan,
            {'provider': 'stripe', 'currency': 'USD'},
            'ref_st_1',
            'http://localhost:3000',
        )
        self.assertEqual(res, {
            'checkout_url': 'https://checkout.stripe.com/c/pay/cs_test_123',
            'reference': 'ref_st_1',
            'simulated': False,
        })
        self.assertEqual(mock_post.call_args.args[0], 'https://api.stripe.com/v1/checkout/sessions')
        self.assertEqual(mock_post.call_args.kwargs['auth'], ('sk_test_stripe', ''))
        data = mock_post.call_args.kwargs['data']
        self.assertEqual(data['mode'], 'subscription')
        self.assertEqual(data['customer_email'], self.user.email)
        self.assertEqual(data['client_reference_id'], 'ref_st_1')
        self.assertEqual(data['line_items[0][price_data][currency]'], 'usd')
        self.assertEqual(data['line_items[0][price_data][unit_amount]'], 1200)
        self.assertEqual(data['line_items[0][price_data][recurring][interval]'], 'month')
        self.assertEqual(
            data['success_url'],
            'http://localhost:3000/pricing?billing_verify=1&provider=stripe&session_id={CHECKOUT_SESSION_ID}',
        )
        self.assertEqual(data['metadata[user_id]'], str(self.user.id))
        self.assertEqual(data['metadata[plan_id]'], str(self.monthly_plan.id))
        self.assertEqual(data['metadata[reference]'], 'ref_st_1')

        mock_post.reset_mock()
        create_checkout(
            self.user,
            self.yearly_plan,
            {'provider': 'stripe', 'currency': 'USD'},
            'ref_st_2',
            'http://localhost:3000',
        )
        yearly_data = mock_post.call_args.kwargs['data']
        self.assertEqual(yearly_data['line_items[0][price_data][unit_amount]'], 9600)
        self.assertEqual(yearly_data['line_items[0][price_data][recurring][interval]'], 'year')

    @override_settings(
        DEBUG=True,
        BILLING_ALLOW_SIMULATED_CHECKOUT=True,
        PAYSTACK_SECRET_KEY='',
        STRIPE_SECRET_KEY='',
    )
    def test_simulated_checkout_and_verify_validation(self):
        from billing.gateways import (
            GatewayVerificationError,
            cancel_stripe_subscription,
            create_checkout,
            verify_payment,
        )

        checkout = create_checkout(
            self.user,
            self.monthly_plan,
            {'provider': 'paystack', 'currency': 'NGN'},
            'sim_ref_1',
            'http://localhost:3000',
        )
        self.assertTrue(checkout['simulated'])
        self.assertEqual(checkout['reference'], 'sim_ref_1')

        parsed = urlparse(checkout['checkout_url'])
        query = parse_qs(parsed.query)
        self.assertEqual(parsed.path, '/pricing')
        self.assertEqual(query['billing_verify'], ['1'])
        self.assertEqual(query['provider'], ['paystack'])
        self.assertEqual(query['reference'], ['sim_ref_1'])
        sim_token = query['sim_token'][0]

        verified = verify_payment(
            'paystack',
            self.user,
            {'reference': 'sim_ref_1', 'sim_token': sim_token},
            expected_amount=Decimal('12000.00'),
            expected_currency='NGN',
        )
        self.assertEqual(verified['provider_payment_id'], 'sim_ref_1')
        self.assertEqual(verified['plan_id'], str(self.monthly_plan.id))
        self.assertEqual(verified['billing_cycle'], 'monthly')
        self.assertEqual(verified['amount'], Decimal('12000.00'))
        self.assertEqual(verified['currency'], 'NGN')
        self.assertIsNone(verified['provider_subscription_id'])

        # Tampered token rejected
        with self.assertRaises(GatewayVerificationError):
            verify_payment(
                'paystack',
                self.user,
                {'sim_token': sim_token + 'tampered'},
                expected_amount=Decimal('12000.00'),
                expected_currency='NGN',
            )

        # Ownership mismatch rejected
        with self.assertRaises(GatewayVerificationError):
            verify_payment(
                'paystack',
                self.other_user,
                {'sim_token': sim_token},
                expected_amount=Decimal('12000.00'),
                expected_currency='NGN',
            )

        # Amount mismatch rejected
        with self.assertRaises(GatewayVerificationError):
            verify_payment(
                'paystack',
                self.user,
                {'sim_token': sim_token},
                expected_amount=Decimal('96000.00'),
                expected_currency='NGN',
            )

        # Simulated Stripe produces recurring subscription ID and cancels cleanly
        stripe_checkout = create_checkout(
            self.user,
            self.monthly_plan,
            {'provider': 'stripe', 'currency': 'USD'},
            'sim_st_1',
            'http://localhost:3000',
        )
        stripe_token = parse_qs(urlparse(stripe_checkout['checkout_url']).query)['sim_token'][0]
        stripe_verified = verify_payment(
            'stripe',
            self.user,
            {'sim_token': stripe_token},
            expected_amount=Decimal('12.00'),
            expected_currency='USD',
        )
        self.assertTrue(stripe_verified['provider_subscription_id'])
        cancel_res = cancel_stripe_subscription(stripe_verified['provider_subscription_id'])
        self.assertTrue(cancel_res['cancel_at_period_end'])

    def test_debug_false_empty_keys_raises_gateway_config_error(self):
        from billing.gateways import (
            GatewayConfigError,
            cancel_stripe_subscription,
            create_checkout,
            verify_payment,
        )

        # Create a sim token in DEBUG=True, then attempt to use it when DEBUG=False
        with override_settings(
            DEBUG=True,
            BILLING_ALLOW_SIMULATED_CHECKOUT=True,
            PAYSTACK_SECRET_KEY='',
        ):
            sim_checkout = create_checkout(
                self.user,
                self.monthly_plan,
                {'provider': 'paystack', 'currency': 'NGN'},
                'sim_ref_blocked',
                'http://localhost:3000',
            )
            sim_token = parse_qs(urlparse(sim_checkout['checkout_url']).query)['sim_token'][0]

        with override_settings(
            DEBUG=False,
            BILLING_ALLOW_SIMULATED_CHECKOUT=True,
            PAYSTACK_SECRET_KEY='',
            FLUTTERWAVE_SECRET_KEY='',
            STRIPE_SECRET_KEY='',
        ):
            for provider, currency in (('paystack', 'NGN'), ('flutterwave', 'USD'), ('stripe', 'USD')):
                with self.assertRaises(GatewayConfigError):
                    create_checkout(
                        self.user,
                        self.monthly_plan,
                        {'provider': provider, 'currency': currency},
                        f'ref_{provider}',
                        'http://localhost:3000',
                    )

            with self.assertRaises(GatewayConfigError):
                verify_payment(
                    'paystack',
                    self.user,
                    {'sim_token': sim_token, 'reference': 'sim_ref_blocked'},
                    expected_amount=Decimal('12000.00'),
                    expected_currency='NGN',
                )

            with self.assertRaises(GatewayConfigError):
                cancel_stripe_subscription('sub_live_123')

    @override_settings(
        DEBUG=False,
        PAYSTACK_SECRET_KEY='sk_test_paystack',
        FLUTTERWAVE_SECRET_KEY='FLWSECK_TEST-123',
        STRIPE_SECRET_KEY='sk_test_stripe',
    )
    @patch('billing.gateways.requests.get')
    def test_live_verify_payment_ownership_amount_and_stripe_reference(self, mock_get):
        from billing.gateways import GatewayVerificationError, verify_payment

        # 1. Paystack live verify & ownership mismatch
        mock_get.return_value = Mock(
            status_code=200,
            json=lambda: {
                'status': True,
                'data': {
                    'status': 'success',
                    'reference': 'ps_ref_1',
                    'amount': 1200000,
                    'currency': 'NGN',
                    'customer': {'customer_code': 'CUS_ps_1'},
                    'metadata': {
                        'user_id': str(self.user.id),
                        'plan_id': str(self.monthly_plan.id),
                        'billing_cycle': 'monthly',
                    },
                },
            },
        )
        ps = verify_payment(
            'paystack',
            self.user,
            {'reference': 'ps_ref_1'},
            expected_amount=Decimal('12000.00'),
            expected_currency='NGN',
        )
        self.assertEqual(ps['provider_payment_id'], 'ps_ref_1')
        self.assertEqual(ps['amount'], Decimal('12000.00'))
        self.assertEqual(ps['provider_customer_id'], 'CUS_ps_1')
        self.assertIsNone(ps['provider_subscription_id'])
        mock_get.assert_called_with(
            'https://api.paystack.co/transaction/verify/ps_ref_1',
            headers={'Authorization': 'Bearer sk_test_paystack'},
            timeout=15,
        )

        with self.assertRaises(GatewayVerificationError):
            verify_payment(
                'paystack',
                self.other_user,
                {'reference': 'ps_ref_1'},
                expected_amount=Decimal('12000.00'),
                expected_currency='NGN',
            )

        # 2. Flutterwave live verify
        mock_get.return_value = Mock(
            status_code=200,
            json=lambda: {
                'status': 'success',
                'data': {
                    'id': 98765,
                    'status': 'successful',
                    'tx_ref': 'flw_ref_1',
                    'amount': 12.0,
                    'currency': 'USD',
                    'customer': {'id': 4455},
                    'meta': {
                        'user_id': str(self.user.id),
                        'plan_id': str(self.monthly_plan.id),
                        'billing_cycle': 'monthly',
                    },
                },
            },
        )
        flw = verify_payment(
            'flutterwave',
            self.user,
            {'transaction_id': '98765', 'tx_ref': 'flw_ref_1'},
            expected_amount=Decimal('12.00'),
            expected_currency='USD',
        )
        self.assertEqual(flw['provider_payment_id'], 'flw_ref_1')
        self.assertEqual(flw['amount'], Decimal('12.0'))
        self.assertEqual(flw['provider_customer_id'], '4455')
        mock_get.assert_called_with(
            'https://api.flutterwave.com/v3/transactions/98765/verify',
            headers={'Authorization': 'Bearer FLWSECK_TEST-123'},
            timeout=15,
        )

        # 3. Stripe live verify normalizes provider_payment_id to client_reference_id
        period_end_ts = int((timezone.now() + timedelta(days=30)).timestamp())
        mock_get.return_value = Mock(
            status_code=200,
            json=lambda: {
                'id': 'cs_live_1',
                'client_reference_id': 'tx_ref_st_1',
                'payment_status': 'paid',
                'amount_total': 1200,
                'currency': 'usd',
                'customer': 'cus_123',
                'subscription': {
                    'id': 'sub_123',
                    'current_period_end': period_end_ts,
                },
                'metadata': {
                    'user_id': str(self.user.id),
                    'plan_id': str(self.monthly_plan.id),
                    'billing_cycle': 'monthly',
                    'reference': 'tx_ref_st_1',
                },
            },
        )
        st = verify_payment(
            'stripe',
            self.user,
            {'session_id': 'cs_live_1'},
            expected_amount=Decimal('12.00'),
            expected_currency='USD',
        )
        self.assertEqual(st['provider_payment_id'], 'tx_ref_st_1')
        self.assertEqual(st['provider_subscription_id'], 'sub_123')
        self.assertEqual(st['provider_customer_id'], 'cus_123')
        self.assertEqual(st['amount'], Decimal('12.00'))
        self.assertEqual(st['currency'], 'USD')
        self.assertEqual(st['period_end'], datetime.fromtimestamp(period_end_ts, tz=dt_timezone.utc))
        mock_get.assert_called_with(
            'https://api.stripe.com/v1/checkout/sessions/cs_live_1?expand[]=subscription',
            auth=('sk_test_stripe', ''),
            timeout=15,
        )

    @override_settings(PAYSTACK_SECRET_KEY='sk_test_paystack')
    def test_paystack_parse_webhook_hmac_sha512(self):
        from billing.gateways import GatewayVerificationError, parse_webhook

        payload = {
            'event': 'charge.success',
            'data': {
                'status': 'success',
                'reference': 'ps_wh_1',
                'amount': 1200000,
                'currency': 'NGN',
                'customer': {'customer_code': 'CUS_wh'},
                'metadata': {
                    'user_id': str(self.user.id),
                    'plan_id': str(self.monthly_plan.id),
                },
            },
        }
        body = json.dumps(payload).encode('utf-8')
        sig = hmac.new(b'sk_test_paystack', body, hashlib.sha512).hexdigest()
        req = self.factory.post(
            '/api/billing/webhooks/paystack/',
            data=body,
            content_type='application/json',
            HTTP_X_PAYSTACK_SIGNATURE=sig,
        )
        event = parse_webhook('paystack', req)
        self.assertEqual(event['event_type'], 'payment_succeeded')
        self.assertEqual(event['provider_payment_id'], 'ps_wh_1')
        self.assertEqual(event['user_id'], str(self.user.id))
        self.assertEqual(event['plan_id'], str(self.monthly_plan.id))
        self.assertEqual(event['amount'], Decimal('12000.00'))
        self.assertEqual(event['currency'], 'NGN')

        # Unrelated event returns None cleanly
        other_body = json.dumps({'event': 'transfer.success', 'data': {}}).encode('utf-8')
        other_sig = hmac.new(b'sk_test_paystack', other_body, hashlib.sha512).hexdigest()
        req_other = self.factory.post(
            '/api/billing/webhooks/paystack/',
            data=other_body,
            content_type='application/json',
            HTTP_X_PAYSTACK_SIGNATURE=other_sig,
        )
        self.assertIsNone(parse_webhook('paystack', req_other))

        # Invalid signature raises GatewayVerificationError
        req_bad = self.factory.post(
            '/api/billing/webhooks/paystack/',
            data=body,
            content_type='application/json',
            HTTP_X_PAYSTACK_SIGNATURE='deadbeef',
        )
        with self.assertRaises(GatewayVerificationError):
            parse_webhook('paystack', req_bad)

        # Missing secret fails closed
        with override_settings(PAYSTACK_SECRET_KEY=''):
            with self.assertRaises(GatewayVerificationError):
                parse_webhook('paystack', req)

    @override_settings(
        FLUTTERWAVE_WEBHOOK_HASH='flw_hash_secret',
        FLUTTERWAVE_SECRET_KEY='FLWSECK_TEST-123',
    )
    @patch('billing.gateways.requests.get')
    def test_flutterwave_parse_webhook_verif_hash_and_crosscheck(self, mock_get):
        from billing.gateways import GatewayVerificationError, parse_webhook

        payload = {
            'event': 'charge.completed',
            'data': {
                'id': 555666,
                'tx_ref': 'flw_wh_1',
                'status': 'successful',
                'amount': 96,
                'currency': 'USD',
            },
        }
        body = json.dumps(payload).encode('utf-8')
        mock_get.return_value = Mock(
            status_code=200,
            json=lambda: {
                'status': 'success',
                'data': {
                    'id': 555666,
                    'tx_ref': 'flw_wh_1',
                    'status': 'successful',
                    'amount': 96,
                    'currency': 'USD',
                    'customer': {'id': 7788},
                    'meta': {
                        'user_id': str(self.user.id),
                        'plan_id': str(self.yearly_plan.id),
                    },
                },
            },
        )

        req = self.factory.post(
            '/api/billing/webhooks/flutterwave/',
            data=body,
            content_type='application/json',
            HTTP_VERIF_HASH='flw_hash_secret',
        )
        event = parse_webhook('flutterwave', req)
        self.assertEqual(event['event_type'], 'payment_succeeded')
        self.assertEqual(event['provider_payment_id'], 'flw_wh_1')
        self.assertEqual(event['user_id'], str(self.user.id))
        self.assertEqual(event['plan_id'], str(self.yearly_plan.id))
        self.assertEqual(event['amount'], Decimal('96'))
        self.assertEqual(event['currency'], 'USD')
        mock_get.assert_called_once_with(
            'https://api.flutterwave.com/v3/transactions/555666/verify',
            headers={'Authorization': 'Bearer FLWSECK_TEST-123'},
            timeout=15,
        )

        # Invalid verif-hash rejected without calling /verify
        mock_get.reset_mock()
        req_bad = self.factory.post(
            '/api/billing/webhooks/flutterwave/',
            data=body,
            content_type='application/json',
            HTTP_VERIF_HASH='wrong_hash',
        )
        with self.assertRaises(GatewayVerificationError):
            parse_webhook('flutterwave', req_bad)
        mock_get.assert_not_called()

        # Cross-verify rejection raises GatewayVerificationError
        mock_get.return_value = Mock(
            status_code=200,
            json=lambda: {'status': 'success', 'data': {'status': 'failed'}},
        )
        with self.assertRaises(GatewayVerificationError):
            parse_webhook('flutterwave', req)

        # Missing FLUTTERWAVE_SECRET_KEY fails closed
        with override_settings(FLUTTERWAVE_SECRET_KEY=''):
            with self.assertRaises(GatewayVerificationError):
                parse_webhook('flutterwave', req)

    @override_settings(STRIPE_WEBHOOK_SECRET='whsec_test_secret')
    def test_stripe_parse_webhook_signature_tolerance_and_events(self):
        from billing.gateways import GatewayVerificationError, parse_webhook

        def sign_stripe(raw_body: bytes, ts: int, secret: str = 'whsec_test_secret', extra_v1: bool = False) -> str:
            signed = f'{ts}.'.encode('utf-8') + raw_body
            digest = hmac.new(secret.encode('utf-8'), signed, hashlib.sha256).hexdigest()
            if extra_v1:
                return f't={ts},v1=0000deadbeef,v1={digest}'
            return f't={ts},v1={digest}'

        now_ts = int(time.time())
        period_end_ts = now_ts + 86400 * 30

        # 1. checkout.session.completed normalizes provider_payment_id to client_reference_id & accepts multiple v1
        checkout_body = json.dumps({
            'type': 'checkout.session.completed',
            'data': {
                'object': {
                    'id': 'cs_wh_1',
                    'client_reference_id': 'tx_ref_st_1',
                    'payment_status': 'paid',
                    'amount_total': 1200,
                    'currency': 'usd',
                    'customer': 'cus_st_1',
                    'subscription': 'sub_st_1',
                    'metadata': {
                        'user_id': str(self.user.id),
                        'plan_id': str(self.monthly_plan.id),
                        'reference': 'tx_ref_st_1',
                    },
                },
            },
        }).encode('utf-8')
        req_checkout = self.factory.post(
            '/api/billing/webhooks/stripe/',
            data=checkout_body,
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=sign_stripe(checkout_body, now_ts, extra_v1=True),
        )
        ev_checkout = parse_webhook('stripe', req_checkout)
        self.assertEqual(ev_checkout['event_type'], 'payment_succeeded')
        self.assertEqual(ev_checkout['provider_payment_id'], 'tx_ref_st_1')
        self.assertEqual(ev_checkout['provider_subscription_id'], 'sub_st_1')
        self.assertEqual(ev_checkout['amount'], Decimal('12.00'))

        # 2. invoice.payment_succeeded (subscription_cycle) uses invoice.id
        renewal_body = json.dumps({
            'type': 'invoice.payment_succeeded',
            'data': {
                'object': {
                    'id': 'in_renew_1',
                    'billing_reason': 'subscription_cycle',
                    'amount_paid': 1200,
                    'currency': 'usd',
                    'customer': 'cus_st_1',
                    'subscription': 'sub_st_1',
                    'lines': {'data': [{'period': {'end': period_end_ts}}]},
                    'subscription_details': {
                        'metadata': {
                            'user_id': str(self.user.id),
                            'plan_id': str(self.monthly_plan.id),
                        },
                    },
                },
            },
        }).encode('utf-8')
        req_renewal = self.factory.post(
            '/api/billing/webhooks/stripe/',
            data=renewal_body,
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=sign_stripe(renewal_body, now_ts),
        )
        ev_renewal = parse_webhook('stripe', req_renewal)
        self.assertEqual(ev_renewal['event_type'], 'subscription_renewed')
        self.assertEqual(ev_renewal['provider_payment_id'], 'in_renew_1')
        self.assertEqual(ev_renewal['provider_subscription_id'], 'sub_st_1')
        self.assertEqual(ev_renewal['period_end'], datetime.fromtimestamp(period_end_ts, tz=dt_timezone.utc))

        # 3. invoice.payment_succeeded (subscription_create) ignored cleanly
        create_inv_body = json.dumps({
            'type': 'invoice.payment_succeeded',
            'data': {'object': {'id': 'in_init_1', 'billing_reason': 'subscription_create'}},
        }).encode('utf-8')
        req_create_inv = self.factory.post(
            '/api/billing/webhooks/stripe/',
            data=create_inv_body,
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=sign_stripe(create_inv_body, now_ts),
        )
        self.assertIsNone(parse_webhook('stripe', req_create_inv))

        # 4. invoice.payment_failed & customer.subscription.deleted
        failed_body = json.dumps({
            'type': 'invoice.payment_failed',
            'data': {
                'object': {
                    'id': 'in_fail_1',
                    'amount_due': 1200,
                    'currency': 'usd',
                    'customer': 'cus_st_1',
                    'subscription': 'sub_st_1',
                },
            },
        }).encode('utf-8')
        ev_failed = parse_webhook(
            'stripe',
            self.factory.post(
                '/api/billing/webhooks/stripe/',
                data=failed_body,
                content_type='application/json',
                HTTP_STRIPE_SIGNATURE=sign_stripe(failed_body, now_ts),
            ),
        )
        self.assertEqual(ev_failed['event_type'], 'payment_failed')
        self.assertEqual(ev_failed['provider_subscription_id'], 'sub_st_1')

        deleted_body = json.dumps({
            'type': 'customer.subscription.deleted',
            'data': {
                'object': {
                    'id': 'sub_st_1',
                    'customer': 'cus_st_1',
                    'current_period_end': period_end_ts,
                },
            },
        }).encode('utf-8')
        ev_deleted = parse_webhook(
            'stripe',
            self.factory.post(
                '/api/billing/webhooks/stripe/',
                data=deleted_body,
                content_type='application/json',
                HTTP_STRIPE_SIGNATURE=sign_stripe(deleted_body, now_ts),
            ),
        )
        self.assertEqual(ev_deleted['event_type'], 'subscription_cancelled')
        self.assertEqual(ev_deleted['provider_subscription_id'], 'sub_st_1')

        # 5. Expired timestamp (> 300s) & invalid signature rejected
        expired_ts = now_ts - 301
        req_expired = self.factory.post(
            '/api/billing/webhooks/stripe/',
            data=checkout_body,
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=sign_stripe(checkout_body, expired_ts),
        )
        with self.assertRaises(GatewayVerificationError):
            parse_webhook('stripe', req_expired)

        req_bad_sig = self.factory.post(
            '/api/billing/webhooks/stripe/',
            data=checkout_body,
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=f't={now_ts},v1=badhex',
        )
        with self.assertRaises(GatewayVerificationError):
            parse_webhook('stripe', req_bad_sig)

    @override_settings(DEBUG=False, STRIPE_SECRET_KEY='sk_test_stripe')
    @patch('billing.gateways.requests.post')
    def test_cancel_stripe_subscription_live(self, mock_post):
        from billing.gateways import cancel_stripe_subscription

        mock_post.return_value = Mock(
            status_code=200,
            json=lambda: {'id': 'sub_live_1', 'cancel_at_period_end': True},
        )
        res = cancel_stripe_subscription('sub_live_1')
        self.assertTrue(res['cancel_at_period_end'])
        mock_post.assert_called_once_with(
            'https://api.stripe.com/v1/subscriptions/sub_live_1',
            auth=('sk_test_stripe', ''),
            data={'cancel_at_period_end': 'true'},
            timeout=15,
        )

    @override_settings(
        DEBUG=False,
        PAYSTACK_SECRET_KEY='sk_test_paystack',
        FLUTTERWAVE_SECRET_KEY='FLWSECK_TEST-123',
        STRIPE_WEBHOOK_SECRET='',
    )
    @patch('billing.gateways.requests.get')
    def test_verify_edge_cases_and_stripe_missing_webhook_secret(self, mock_get):
        from billing.gateways import GatewayVerificationError, parse_webhook, verify_payment

        # Underpaid Paystack response rejected
        mock_get.return_value = Mock(
            status_code=200,
            json=lambda: {
                'status': True,
                'data': {
                    'status': 'success',
                    'reference': 'ps_low',
                    'amount': 50000,
                    'currency': 'NGN',
                    'metadata': {'user_id': str(self.user.id)},
                },
            },
        )
        with self.assertRaises(GatewayVerificationError):
            verify_payment(
                'paystack',
                self.user,
                {'reference': 'ps_low'},
                expected_amount=Decimal('12000.00'),
                expected_currency='NGN',
            )

        # Wrong currency Paystack response rejected
        mock_get.return_value = Mock(
            status_code=200,
            json=lambda: {
                'status': True,
                'data': {
                    'status': 'success',
                    'reference': 'ps_usd',
                    'amount': 1200000,
                    'currency': 'USD',
                    'metadata': {'user_id': str(self.user.id)},
                },
            },
        )
        with self.assertRaises(GatewayVerificationError):
            verify_payment(
                'paystack',
                self.user,
                {'reference': 'ps_usd'},
                expected_amount=Decimal('12000.00'),
                expected_currency='NGN',
            )

        # Flutterwave fallback by tx_ref uses /verify_by_reference
        mock_get.return_value = Mock(
            status_code=200,
            json=lambda: {
                'status': 'success',
                'data': {
                    'id': 1122,
                    'status': 'successful',
                    'tx_ref': 'flw_by_ref',
                    'amount': 12.0,
                    'currency': 'USD',
                    'meta': {'user_id': str(self.user.id), 'plan_id': str(self.monthly_plan.id)},
                },
            },
        )
        flw_res = verify_payment(
            'flutterwave',
            self.user,
            {'tx_ref': 'flw_by_ref'},
            expected_amount=Decimal('12.00'),
            expected_currency='USD',
        )
        self.assertEqual(flw_res['provider_payment_id'], 'flw_by_ref')
        mock_get.assert_called_with(
            'https://api.flutterwave.com/v3/transactions/verify_by_reference',
            params={'tx_ref': 'flw_by_ref'},
            headers={'Authorization': 'Bearer FLWSECK_TEST-123'},
            timeout=15,
        )

        # Stripe webhook with missing STRIPE_WEBHOOK_SECRET fails closed
        req_stripe = self.factory.post(
            '/api/billing/webhooks/stripe/',
            data=b'{}',
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=f't={int(time.time())},v1=abc',
        )
        with self.assertRaises(GatewayVerificationError):
            parse_webhook('stripe', req_stripe)

    @override_settings(
        PAYSTACK_SECRET_KEY='sk_test_paystack',
        FLUTTERWAVE_WEBHOOK_HASH='flw_secret_caf\xe9',
        FLUTTERWAVE_SECRET_KEY='FLWSECK_TEST-123',
        STRIPE_WEBHOOK_SECRET='whsec_test_secret',
    )
    def test_non_ascii_webhook_headers_raise_verification_error_not_type_error(self):
        from billing.gateways import GatewayVerificationError, parse_webhook

        body = json.dumps({'event': 'ping'}).encode('utf-8')
        non_ascii_sig = 'bad\xe9sig\xff'

        req_paystack = self.factory.post(
            '/api/billing/webhooks/paystack/',
            data=body,
            content_type='application/json',
            HTTP_X_PAYSTACK_SIGNATURE=non_ascii_sig,
        )
        with self.assertRaises(GatewayVerificationError):
            parse_webhook('paystack', req_paystack)

        req_flw_bad = self.factory.post(
            '/api/billing/webhooks/flutterwave/',
            data=body,
            content_type='application/json',
            HTTP_VERIF_HASH=non_ascii_sig,
        )
        with self.assertRaises(GatewayVerificationError):
            parse_webhook('flutterwave', req_flw_bad)

        # Non-ASCII FLUTTERWAVE_WEBHOOK_HASH also compares cleanly without TypeError
        req_flw_match = self.factory.post(
            '/api/billing/webhooks/flutterwave/',
            data=body,
            content_type='application/json',
            HTTP_VERIF_HASH='flw_secret_caf\xe9',
        )
        self.assertIsNone(parse_webhook('flutterwave', req_flw_match))

        req_stripe = self.factory.post(
            '/api/billing/webhooks/stripe/',
            data=body,
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=f't={int(time.time())},v1={non_ascii_sig}',
        )
        with self.assertRaises(GatewayVerificationError):
            parse_webhook('stripe', req_stripe)


class BillingEndpointsTests(TestCase):

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            email='verified@vidmind.ai',
            password='password123',
            first_name='Verified',
            last_name='User',
            is_verified=True,
        )
        self.unverified_user = User.objects.create_user(
            email='unverified@vidmind.ai',
            password='password123',
            first_name='Unverified',
            last_name='User',
            is_verified=False,
        )
        self.other_user = User.objects.create_user(
            email='otherbuyer@vidmind.ai',
            password='password123',
            first_name='Other',
            last_name='Buyer',
            is_verified=True,
        )
        self.anon_client = APIClient()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.monthly_plan = SubscriptionPlan.objects.get(name='premium', billing_cycle='monthly')
        self.yearly_plan = SubscriptionPlan.objects.get(name='premium', billing_cycle='yearly')

    @staticmethod
    def _sign_stripe(raw_body: bytes, ts: int, secret: str = 'whsec_test_secret') -> str:
        signed = f'{ts}.'.encode('utf-8') + raw_body
        digest = hmac.new(secret.encode('utf-8'), signed, hashlib.sha256).hexdigest()
        return f't={ts},v1={digest}'

    @override_settings(
        DEBUG=True,
        INTERNAL_IPS=[],
        BILLING_TRUST_CLOUDFLARE_HEADERS=True,
        BILLING_ALLOW_SIMULATED_CHECKOUT=True,
        BILLING_DEFAULT_COUNTRY='US',
        PAYSTACK_SECRET_KEY='',
        FLUTTERWAVE_SECRET_KEY='',
        STRIPE_SECRET_KEY='',
    )
    def test_billing_context_unauthenticated_geo_and_persists_trusted_country(self):
        url = reverse('billing-context')

        # Unauthenticated Nigeria visitor via trusted CF header -> paystack/NGN, simulated_mode=True
        resp_ng = self.anon_client.get(url, HTTP_CF_IPCOUNTRY='NG')
        self.assertEqual(resp_ng.status_code, 200)
        self.assertEqual(set(resp_ng.data.keys()), {
            'country_code', 'provider', 'currency', 'is_recurring', 'simulated_mode', 'plans',
        })
        self.assertEqual(resp_ng.data['country_code'], 'NG')
        self.assertEqual(resp_ng.data['provider'], 'paystack')
        self.assertEqual(resp_ng.data['currency'], 'NGN')
        self.assertFalse(resp_ng.data['is_recurring'])
        self.assertTrue(resp_ng.data['simulated_mode'])
        self.assertEqual(len(resp_ng.data['plans']), 3)
        self.assertEqual(
            [(p['name'], p['billing_cycle']) for p in resp_ng.data['plans']],
            [('free', 'monthly'), ('premium', 'monthly'), ('premium', 'yearly')],
        )
        self.assertEqual(resp_ng.data['plans'][1]['price_ngn'], '12000.00')
        self.assertEqual(resp_ng.data['plans'][2]['price_ngn'], '96000.00')

        # Unauthenticated US visitor -> stripe/USD, is_recurring=True
        resp_us = self.anon_client.get(url, HTTP_CF_IPCOUNTRY='US')
        self.assertEqual(resp_us.status_code, 200)
        self.assertEqual(resp_us.data['country_code'], 'US')
        self.assertEqual(resp_us.data['provider'], 'stripe')
        self.assertEqual(resp_us.data['currency'], 'USD')
        self.assertTrue(resp_us.data['is_recurring'])
        self.assertTrue(resp_us.data['simulated_mode'])
        self.assertEqual(resp_us.data['plans'][1]['price_usd'], '12.00')
        self.assertEqual(resp_us.data['plans'][2]['price_usd'], '96.00')

        # DEBUG ?country=NG override does not persist to authenticated user.country_code
        resp_override = self.client.get(f'{url}?country=NG', HTTP_CF_IPCOUNTRY='US')
        self.assertEqual(resp_override.status_code, 200)
        self.assertEqual(resp_override.data['country_code'], 'NG')
        self.user.refresh_from_db()
        self.assertEqual(self.user.country_code, '')

        # Trusted network country persists when user.country_code is blank
        resp_trusted = self.client.get(url, HTTP_CF_IPCOUNTRY='NG')
        self.assertEqual(resp_trusted.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.country_code, 'NG')

    @override_settings(
        DEBUG=True,
        INTERNAL_IPS=[],
        BILLING_TRUST_CLOUDFLARE_HEADERS=False,
        BILLING_ALLOW_SIMULATED_CHECKOUT=True,
        BILLING_DEFAULT_COUNTRY='US',
        STRIPE_SECRET_KEY='',
        PAYSTACK_SECRET_KEY='',
    )
    def test_checkout_gates_spoofing_and_missing_key_503(self):
        url = reverse('billing-checkout')

        # 1. Unauthenticated rejected (401)
        self.assertEqual(self.anon_client.post(url, {'billing_cycle': 'monthly'}, format='json').status_code, 401)

        # 2. Unverified user rejected with 403
        unverified_client = APIClient()
        unverified_client.force_authenticate(user=self.unverified_user)
        resp_unverified = unverified_client.post(url, {'billing_cycle': 'monthly'}, format='json')
        self.assertEqual(resp_unverified.status_code, 403)
        self.assertIn('verify', resp_unverified.data['detail'].lower())

        # 3. Invalid billing_cycle rejected with 400
        resp_bad_cycle = self.client.post(url, {'billing_cycle': 'weekly'}, format='json')
        self.assertEqual(resp_bad_cycle.status_code, 400)

        # 4. Spoofed provider/currency/amount ignored when resolved country is US -> forces stripe/USD/12.00
        resp_spoof = self.client.post(
            url,
            {
                'billing_cycle': 'monthly',
                'provider': 'paystack',
                'currency': 'NGN',
                'amount': '1.00',
            },
            format='json',
        )
        self.assertEqual(resp_spoof.status_code, 200)
        self.assertEqual(resp_spoof.data['provider'], 'stripe')
        self.assertEqual(resp_spoof.data['currency'], 'USD')
        self.assertEqual(Decimal(str(resp_spoof.data['amount'])), Decimal('12.00'))
        self.assertTrue(resp_spoof.data['reference'].startswith('cm_'))
        self.assertIn('provider=stripe', resp_spoof.data['checkout_url'])
        self.assertIs(resp_spoof.data['simulated'], True)

        # 5. Live gateway returns simulated=False and provider URL
        mock_live_resp = Mock(
            status_code=200,
            json=lambda: {'id': 'cs_live_1', 'url': 'https://checkout.stripe.com/c/pay/cs_live_1'},
        )
        with (
            override_settings(DEBUG=False, BILLING_ALLOW_SIMULATED_CHECKOUT=False, STRIPE_SECRET_KEY='sk_test_stripe'),
            patch('billing.gateways.requests.post', return_value=mock_live_resp),
        ):
            resp_live = self.client.post(url, {'billing_cycle': 'monthly'}, format='json')
            self.assertEqual(resp_live.status_code, 200)
            self.assertIs(resp_live.data['simulated'], False)
            self.assertEqual(resp_live.data['checkout_url'], 'https://checkout.stripe.com/c/pay/cs_live_1')

        # 6. DEBUG=False with missing Stripe key returns 503
        with override_settings(DEBUG=False, STRIPE_SECRET_KEY=''):
            resp_503 = self.client.post(url, {'billing_cycle': 'monthly'}, format='json')
            self.assertEqual(resp_503.status_code, 503)

    @override_settings(
        DEBUG=True,
        INTERNAL_IPS=[],
        BILLING_TRUST_CLOUDFLARE_HEADERS=True,
        BILLING_ALLOW_SIMULATED_CHECKOUT=True,
        BILLING_DEFAULT_COUNTRY='US',
        PAYSTACK_SECRET_KEY='sk_test_paystack',
        FLUTTERWAVE_SECRET_KEY='',
        STRIPE_SECRET_KEY='',
    )
    def test_simulated_checkout_verify_round_trip_and_idempotency_with_webhook(self):
        # Clear PAYSTACK_SECRET_KEY inside test to keep simulated mode for NG
        with override_settings(PAYSTACK_SECRET_KEY=''):
            checkout_resp = self.client.post(
                f"{reverse('billing-checkout')}?country=NG",
                {'billing_cycle': 'monthly'},
                format='json',
            )
        self.assertEqual(checkout_resp.status_code, 200)
        self.assertEqual(checkout_resp.data['provider'], 'paystack')
        self.assertEqual(checkout_resp.data['currency'], 'NGN')
        self.assertEqual(Decimal(str(checkout_resp.data['amount'])), Decimal('12000.00'))

        query = parse_qs(urlparse(checkout_resp.data['checkout_url']).query)
        sim_token = query['sim_token'][0]
        reference = query['reference'][0]

        # Another user attempting to verify this sim_token gets 403
        other_client = APIClient()
        other_client.force_authenticate(user=self.other_user)
        with override_settings(PAYSTACK_SECRET_KEY=''):
            resp_other = other_client.post(
                reverse('billing-verify'),
                {'provider': 'paystack', 'reference': reference, 'sim_token': sim_token},
                format='json',
            )
        self.assertEqual(resp_other.status_code, 403)
        self.assertEqual(Payment.objects.count(), 0)

        # Tampered sim_token returns 400
        with override_settings(PAYSTACK_SECRET_KEY=''):
            resp_tampered = self.client.post(
                reverse('billing-verify'),
                {'provider': 'paystack', 'reference': reference, 'sim_token': sim_token + 'x'},
                format='json',
            )
        self.assertEqual(resp_tampered.status_code, 400)

        # Valid verify activates subscription, creates 1 Payment, sets credits_balance=100, credits_reset_at
        before = timezone.now()
        with override_settings(PAYSTACK_SECRET_KEY=''):
            verify_resp = self.client.post(
                reverse('billing-verify'),
                {'provider': 'paystack', 'reference': reference, 'sim_token': sim_token},
                format='json',
            )
        self.assertEqual(verify_resp.status_code, 200)
        self.assertTrue(verify_resp.data['activated'])
        self.assertEqual(verify_resp.data['credits_balance'], 100)
        self.assertEqual(verify_resp.data['subscription']['status'], 'active')
        self.assertFalse(verify_resp.data['subscription']['is_recurring'])

        self.user.refresh_from_db()
        self.assertEqual(self.user.credits_balance, 100)
        self.assertTrue(UsageService.is_premium(self.user))
        self.assertEqual(Payment.objects.count(), 1)
        sub = Subscription.objects.get(user=self.user, status=Subscription.Status.ACTIVE)
        self.assertIsNotNone(sub.credits_reset_at)
        self.assertGreaterEqual(sub.credits_reset_at, before + timedelta(days=29, hours=23))
        original_period_end = sub.current_period_end

        # Verify SubscriptionView & CreditsBalanceView reflect active sub
        sub_view_resp = self.client.get(reverse('billing-subscription'))
        self.assertEqual(sub_view_resp.status_code, 200)
        self.assertEqual(sub_view_resp.data['id'], str(sub.id))
        credits_view_resp = self.client.get(reverse('billing-credits'))
        self.assertEqual(credits_view_resp.status_code, 200)
        self.assertEqual(credits_view_resp.data['monthly_allowance'], 100)

        # Deduct 1 credit before duplicate verify/webhook to ensure no double top-up
        UsageService.check_and_deduct_credits(self.user, 1, 'deep_research')
        self.user.refresh_from_db()
        self.assertEqual(self.user.credits_balance, 99)

        # Calling verify/ again is idempotent
        with override_settings(PAYSTACK_SECRET_KEY=''):
            verify_again = self.client.post(
                reverse('billing-verify'),
                {'provider': 'paystack', 'reference': reference, 'sim_token': sim_token},
                format='json',
            )
        self.assertEqual(verify_again.status_code, 200)
        self.assertFalse(verify_again.data['activated'])
        self.assertEqual(verify_again.data['credits_balance'], 99)
        self.assertEqual(Payment.objects.count(), 1)
        sub.refresh_from_db()
        self.assertEqual(sub.current_period_end, original_period_end)

        # Firing Paystack webhook with the same provider_payment_id is also idempotent
        wh_body = json.dumps({
            'event': 'charge.success',
            'data': {
                'status': 'success',
                'reference': reference,
                'amount': 1200000,
                'currency': 'NGN',
                'customer': {'customer_code': 'CUS_1'},
                'metadata': {
                    'user_id': str(self.user.id),
                    'plan_id': str(self.monthly_plan.id),
                },
            },
        }).encode('utf-8')
        wh_sig = hmac.new(b'sk_test_paystack', wh_body, hashlib.sha512).hexdigest()
        csrf_client = APIClient(enforce_csrf_checks=True)
        wh_resp = csrf_client.post(
            reverse('billing-webhook', kwargs={'provider': 'paystack'}),
            data=wh_body,
            content_type='application/json',
            HTTP_X_PAYSTACK_SIGNATURE=wh_sig,
        )
        self.assertEqual(wh_resp.status_code, 200)
        self.assertEqual(Payment.objects.count(), 1)
        self.user.refresh_from_db()
        self.assertEqual(self.user.credits_balance, 99)
        sub.refresh_from_db()
        self.assertEqual(sub.current_period_end, original_period_end)

    @override_settings(
        DEBUG=True,
        INTERNAL_IPS=[],
        BILLING_ALLOW_SIMULATED_CHECKOUT=True,
        PAYSTACK_SECRET_KEY='',
        STRIPE_SECRET_KEY='',
    )
    def test_repurchase_paystack_fixed_pass_extends_from_previous_period_end(self):
        # First purchase
        c1 = self.client.post(
            f"{reverse('billing-checkout')}?country=NG",
            {'billing_cycle': 'monthly'},
            format='json',
        )
        q1 = parse_qs(urlparse(c1.data['checkout_url']).query)
        v1 = self.client.post(
            reverse('billing-verify'),
            {'provider': 'paystack', 'reference': q1['reference'][0], 'sim_token': q1['sim_token'][0]},
            format='json',
        )
        self.assertEqual(v1.status_code, 200)
        first_sub = Subscription.objects.get(user=self.user, status=Subscription.Status.ACTIVE)
        first_end = first_sub.current_period_end

        # Second purchase extends from first_end + 30 days and cancels superseded active sub
        c2 = self.client.post(
            f"{reverse('billing-checkout')}?country=NG",
            {'billing_cycle': 'monthly'},
            format='json',
        )
        q2 = parse_qs(urlparse(c2.data['checkout_url']).query)
        v2 = self.client.post(
            reverse('billing-verify'),
            {'provider': 'paystack', 'reference': q2['reference'][0], 'sim_token': q2['sim_token'][0]},
            format='json',
        )
        self.assertEqual(v2.status_code, 200)
        self.assertTrue(v2.data['activated'])

        first_sub.refresh_from_db()
        self.assertEqual(first_sub.status, Subscription.Status.CANCELLED)
        self.assertIsNotNone(first_sub.cancelled_at)

        active_subs = Subscription.objects.filter(user=self.user, status=Subscription.Status.ACTIVE)
        self.assertEqual(active_subs.count(), 1)
        new_sub = active_subs.first()
        self.assertEqual(new_sub.current_period_end, first_end + timedelta(days=30))
        self.assertEqual(Payment.objects.count(), 2)

    @override_settings(
        DEBUG=True,
        INTERNAL_IPS=[],
        BILLING_ALLOW_SIMULATED_CHECKOUT=True,
        PAYSTACK_SECRET_KEY='',
        STRIPE_SECRET_KEY='',
    )
    def test_cancel_paystack_400_and_stripe_recurring_cancel_keeps_access_until_period_end(self):
        # Paystack fixed pass -> cancel returns 400
        c_ps = self.client.post(
            f"{reverse('billing-checkout')}?country=NG",
            {'billing_cycle': 'monthly'},
            format='json',
        )
        q_ps = parse_qs(urlparse(c_ps.data['checkout_url']).query)
        self.client.post(
            reverse('billing-verify'),
            {'provider': 'paystack', 'reference': q_ps['reference'][0], 'sim_token': q_ps['sim_token'][0]},
            format='json',
        )
        cancel_ps = self.client.post(reverse('billing-cancel'), {}, format='json')
        self.assertEqual(cancel_ps.status_code, 400)
        self.assertIn('fixed-term', cancel_ps.data['detail'].lower())

        # Switch to active Stripe recurring subscription
        c_st = self.client.post(
            f"{reverse('billing-checkout')}?country=US",
            {'billing_cycle': 'monthly'},
            format='json',
        )
        q_st = parse_qs(urlparse(c_st.data['checkout_url']).query)
        v_st = self.client.post(
            reverse('billing-verify'),
            {'provider': 'stripe', 'reference': q_st['reference'][0], 'sim_token': q_st['sim_token'][0]},
            format='json',
        )
        self.assertEqual(v_st.status_code, 200)
        stripe_sub = Subscription.objects.get(user=self.user, status=Subscription.Status.ACTIVE)
        self.assertTrue(stripe_sub.is_recurring)

        with patch('billing.services.cancel_stripe_subscription', return_value={'cancel_at_period_end': True}) as mock_cancel:
            cancel_st = self.client.post(reverse('billing-cancel'), {}, format='json')
            self.assertEqual(cancel_st.status_code, 200)
            mock_cancel.assert_called_once_with(stripe_sub.provider_subscription_id)

            # Second cancel call is idempotent without calling Stripe again
            cancel_st_again = self.client.post(reverse('billing-cancel'), {}, format='json')
            self.assertEqual(cancel_st_again.status_code, 200)
            self.assertEqual(mock_cancel.call_count, 1)

        stripe_sub.refresh_from_db()
        self.assertIsNotNone(stripe_sub.cancelled_at)
        self.assertEqual(stripe_sub.status, Subscription.Status.ACTIVE)
        self.assertTrue(UsageService.is_premium(self.user))

    @override_settings(
        DEBUG=False,
        STRIPE_SECRET_KEY='sk_test_stripe',
        STRIPE_WEBHOOK_SECRET='whsec_test_secret',
    )
    def test_stripe_webhooks_renewal_past_due_and_deleted(self):
        wh_url = reverse('billing-webhook', kwargs={'provider': 'stripe'})
        csrf_client = APIClient(enforce_csrf_checks=True)
        now_ts = int(time.time())
        initial_end_ts = now_ts + 86400 * 30
        renewed_end_ts = now_ts + 86400 * 60

        # Invalid signature -> 400
        bad_body = json.dumps({'type': 'checkout.session.completed', 'data': {'object': {}}}).encode('utf-8')
        bad_resp = csrf_client.post(
            wh_url,
            data=bad_body,
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=f't={now_ts},v1=deadbeef',
        )
        self.assertEqual(bad_resp.status_code, 400)

        # 1. checkout.session.completed activates subscription
        checkout_body = json.dumps({
            'type': 'checkout.session.completed',
            'data': {
                'object': {
                    'id': 'cs_wh_live_1',
                    'client_reference_id': 'cm_wh_st_1',
                    'payment_status': 'paid',
                    'amount_total': 1200,
                    'currency': 'usd',
                    'customer': 'cus_wh_1',
                    'subscription': {
                        'id': 'sub_wh_1',
                        'current_period_end': initial_end_ts,
                    },
                    'metadata': {
                        'user_id': str(self.user.id),
                        'plan_id': str(self.monthly_plan.id),
                        'reference': 'cm_wh_st_1',
                    },
                },
            },
        }).encode('utf-8')
        r_chk = csrf_client.post(
            wh_url,
            data=checkout_body,
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=self._sign_stripe(checkout_body, now_ts),
        )
        self.assertEqual(r_chk.status_code, 200)
        sub = Subscription.objects.get(provider_subscription_id='sub_wh_1')
        self.assertEqual(sub.status, Subscription.Status.ACTIVE)
        self.assertTrue(UsageService.is_premium(self.user))
        self.assertEqual(Payment.objects.count(), 1)

        # 2. invoice.payment_succeeded extends period and creates renewal payment (idempotently)
        renewal_body = json.dumps({
            'type': 'invoice.payment_succeeded',
            'data': {
                'object': {
                    'id': 'in_wh_renew_1',
                    'billing_reason': 'subscription_cycle',
                    'amount_paid': 1200,
                    'currency': 'usd',
                    'customer': 'cus_wh_1',
                    'subscription': 'sub_wh_1',
                    'lines': {'data': [{'period': {'end': renewed_end_ts}}]},
                },
            },
        }).encode('utf-8')
        r_ren1 = csrf_client.post(
            wh_url,
            data=renewal_body,
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=self._sign_stripe(renewal_body, now_ts),
        )
        self.assertEqual(r_ren1.status_code, 200)
        r_ren2 = csrf_client.post(
            wh_url,
            data=renewal_body,
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=self._sign_stripe(renewal_body, now_ts),
        )
        self.assertEqual(r_ren2.status_code, 200)
        sub.refresh_from_db()
        self.assertEqual(sub.current_period_end, datetime.fromtimestamp(renewed_end_ts, tz=dt_timezone.utc))
        self.assertEqual(Payment.objects.count(), 2)

        # 3. invoice.payment_failed sets status=past_due & revokes premium access
        failed_body = json.dumps({
            'type': 'invoice.payment_failed',
            'data': {
                'object': {
                    'id': 'in_wh_fail_1',
                    'amount_due': 1200,
                    'currency': 'usd',
                    'customer': 'cus_wh_1',
                    'subscription': 'sub_wh_1',
                },
            },
        }).encode('utf-8')
        r_fail = csrf_client.post(
            wh_url,
            data=failed_body,
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=self._sign_stripe(failed_body, now_ts),
        )
        self.assertEqual(r_fail.status_code, 200)
        sub.refresh_from_db()
        self.assertEqual(sub.status, Subscription.Status.PAST_DUE)
        self.assertFalse(UsageService.is_premium(self.user))

        # 4. customer.subscription.deleted sets status=cancelled
        deleted_body = json.dumps({
            'type': 'customer.subscription.deleted',
            'data': {
                'object': {
                    'id': 'sub_wh_1',
                    'customer': 'cus_wh_1',
                    'current_period_end': renewed_end_ts,
                },
            },
        }).encode('utf-8')
        r_del = csrf_client.post(
            wh_url,
            data=deleted_body,
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=self._sign_stripe(deleted_body, now_ts),
        )
        self.assertEqual(r_del.status_code, 200)
        sub.refresh_from_db()
        self.assertEqual(sub.status, Subscription.Status.CANCELLED)
        self.assertIsNotNone(sub.cancelled_at)
        self.assertFalse(UsageService.is_premium(self.user))

    def test_subscription_view_ignores_expired_and_credits_view_reads_plan_allowance(self):
        now = timezone.now()
        # Expired ACTIVE subscription should not be returned by /subscription/ and should give 10 allowance
        Subscription.objects.create(
            user=self.user,
            plan=self.monthly_plan,
            status=Subscription.Status.ACTIVE,
            payment_provider=Subscription.PaymentProvider.PAYSTACK,
            current_period_start=now - timedelta(days=31),
            current_period_end=now - timedelta(minutes=1),
        )
        sub_resp = self.client.get(reverse('billing-subscription'))
        self.assertEqual(sub_resp.status_code, 200)
        self.assertEqual(sub_resp.data, {'subscription': None, 'plan': 'free'})

        cred_resp = self.client.get(reverse('billing-credits'))
        self.assertEqual(cred_resp.status_code, 200)
        self.assertEqual(cred_resp.data['subscription_tier'], 'free')
        self.assertEqual(cred_resp.data['monthly_allowance'], 10)

        # Active unexpired custom-allowance plan returns its plan's monthly_credits_allowance
        custom_plan = SubscriptionPlan.objects.create(
            name='premium',
            billing_cycle='custom_test',
            price_usd=Decimal('25.00'),
            price_ngn=Decimal('25000.00'),
            monthly_credits_allowance=250,
        )
        Subscription.objects.create(
            user=self.user,
            plan=custom_plan,
            status=Subscription.Status.ACTIVE,
            payment_provider=Subscription.PaymentProvider.PAYSTACK,
            current_period_start=now,
            current_period_end=now + timedelta(days=30),
        )
        cred_custom = self.client.get(reverse('billing-credits'))
        self.assertEqual(cred_custom.status_code, 200)
        self.assertEqual(cred_custom.data['subscription_tier'], 'premium')
        self.assertEqual(cred_custom.data['monthly_allowance'], 250)

        # Staff user without an active subscription falls back to 100 monthly_allowance
        staff_user = User.objects.create_user(
            email='staff@vidmind.ai',
            password='password123',
            first_name='Staff',
            last_name='User',
            is_staff=True,
        )
        staff_client = APIClient()
        staff_client.force_authenticate(user=staff_user)
        staff_cred = staff_client.get(reverse('billing-credits'))
        self.assertEqual(staff_cred.status_code, 200)
        self.assertEqual(staff_cred.data['subscription_tier'], 'premium')
        self.assertEqual(staff_cred.data['monthly_allowance'], 100)

    @override_settings(
        DEBUG=False,
        BILLING_TRUST_CLOUDFLARE_HEADERS=True,
        FLUTTERWAVE_SECRET_KEY='FLWSECK_TEST-123',
        FLUTTERWAVE_WEBHOOK_HASH='flw_hash_secret',
        PAYSTACK_SECRET_KEY='sk_test_paystack',
    )
    @patch('billing.gateways.requests.get')
    def test_flutterwave_context_webhook_before_verify_and_edge_cases(self, mock_get):
        # Context for KE routes to flutterwave / USD / non-recurring
        ctx_ke = self.anon_client.get(reverse('billing-context'), HTTP_CF_IPCOUNTRY='KE')
        self.assertEqual(ctx_ke.status_code, 200)
        self.assertEqual(ctx_ke.data['provider'], 'flutterwave')
        self.assertEqual(ctx_ke.data['currency'], 'USD')
        self.assertFalse(ctx_ke.data['is_recurring'])
        self.assertFalse(ctx_ke.data['simulated_mode'])

        # Unrelated webhook event returns 200 ignored even with bogus Authorization header
        csrf_client = APIClient(enforce_csrf_checks=True)
        ignored_body = json.dumps({'event': 'transfer.success', 'data': {}}).encode('utf-8')
        ignored_sig = hmac.new(b'sk_test_paystack', ignored_body, hashlib.sha512).hexdigest()
        resp_ignored = csrf_client.post(
            reverse('billing-webhook', kwargs={'provider': 'paystack'}),
            data=ignored_body,
            content_type='application/json',
            HTTP_X_PAYSTACK_SIGNATURE=ignored_sig,
            HTTP_AUTHORIZATION='Bearer bogus-invalid-token',
        )
        self.assertEqual(resp_ignored.status_code, 200)
        self.assertEqual(resp_ignored.data['status'], 'ignored')

        # Flutterwave webhook activates yearly subscription before redirect /verify/ arrives
        mock_get.return_value = Mock(
            status_code=200,
            json=lambda: {
                'status': 'success',
                'data': {
                    'id': 778899,
                    'tx_ref': 'flw_yearly_1',
                    'status': 'successful',
                    'amount': 96.0,
                    'currency': 'USD',
                    'customer': {'id': 1122},
                    'meta': {
                        'user_id': str(self.user.id),
                        'plan_id': str(self.yearly_plan.id),
                        'billing_cycle': 'yearly',
                    },
                },
            },
        )
        flw_body = json.dumps({
            'event': 'charge.completed',
            'data': {
                'id': 778899,
                'tx_ref': 'flw_yearly_1',
                'status': 'successful',
                'amount': 96.0,
                'currency': 'USD',
            },
        }).encode('utf-8')
        before = timezone.now()
        wh_resp = csrf_client.post(
            reverse('billing-webhook', kwargs={'provider': 'flutterwave'}),
            data=flw_body,
            content_type='application/json',
            HTTP_VERIF_HASH='flw_hash_secret',
        )
        self.assertEqual(wh_resp.status_code, 200)
        self.assertEqual(Payment.objects.count(), 1)
        sub = Subscription.objects.get(user=self.user, status=Subscription.Status.ACTIVE)
        self.assertGreaterEqual(sub.current_period_end, before + timedelta(days=364, hours=23))

        # Redirect /verify/ afterwards is idempotent (activated=False)
        verify_resp = self.client.post(
            reverse('billing-verify'),
            {'provider': 'flutterwave', 'transaction_id': '778899', 'tx_ref': 'flw_yearly_1'},
            format='json',
        )
        self.assertEqual(verify_resp.status_code, 200)
        self.assertFalse(verify_resp.data['activated'])
        self.assertEqual(Payment.objects.count(), 1)

        # Flutterwave pass cannot be cancelled (400)
        cancel_flw = self.client.post(reverse('billing-cancel'), {}, format='json')
        self.assertEqual(cancel_flw.status_code, 400)

    def test_billing_service_reuse_sub_id_preserves_high_credits_and_error_statuses(self):
        from billing.services import BillingService

        # No active subscription -> cancel returns 404
        resp_no_sub = self.client.post(reverse('billing-cancel'), {}, format='json')
        self.assertEqual(resp_no_sub.status_code, 404)

        # Existing high credits_balance is never lowered on activation
        self.user.credits_balance = 150
        self.user.save(update_fields=['credits_balance'])
        sub1, created1 = BillingService.activate_or_extend_subscription(
            user=self.user,
            plan=self.monthly_plan,
            provider='stripe',
            provider_payment_id='pay_reuse_1',
            amount=Decimal('12.00'),
            currency='USD',
            provider_subscription_id='sub_reuse_1',
            provider_customer_id='cus_reuse_1',
        )
        self.assertTrue(created1)
        self.user.refresh_from_db()
        self.assertEqual(self.user.credits_balance, 150)

        # Missing Stripe key in DEBUG=False on cancel -> 503
        with override_settings(DEBUG=False, STRIPE_SECRET_KEY=''):
            resp_cancel_503 = self.client.post(reverse('billing-cancel'), {}, format='json')
            self.assertEqual(resp_cancel_503.status_code, 503)

        # Re-activating with the same provider_subscription_id updates without IntegrityError
        BillingService.mark_cancelled(provider_subscription_id='sub_reuse_1')
        sub2, created2 = BillingService.activate_or_extend_subscription(
            user=self.user,
            plan=self.yearly_plan,
            provider='stripe',
            provider_payment_id='pay_reuse_2',
            amount=Decimal('96.00'),
            currency='USD',
            provider_subscription_id='sub_reuse_1',
            provider_customer_id='cus_reuse_1',
        )
        self.assertTrue(created2)
        self.assertEqual(sub2.pk, sub1.pk)
        self.assertEqual(sub2.status, Subscription.Status.ACTIVE)
        self.assertIsNone(sub2.cancelled_at)

        # Verify endpoint edge cases: invalid provider (400), billing_cycle mismatch (400), DEBUG=False missing key (503)
        self.assertEqual(
            self.client.post(reverse('billing-verify'), {'provider': 'crypto'}, format='json').status_code,
            400,
        )
        with override_settings(DEBUG=False, STRIPE_SECRET_KEY=''):
            self.assertEqual(
                self.client.post(
                    reverse('billing-verify'),
                    {'provider': 'stripe', 'session_id': 'cs_1'},
                    format='json',
                ).status_code,
                503,
            )
        with override_settings(
            DEBUG=True,
            INTERNAL_IPS=[],
            BILLING_ALLOW_SIMULATED_CHECKOUT=True,
            STRIPE_SECRET_KEY='',
        ):
            chk = self.client.post(
                f"{reverse('billing-checkout')}?country=US",
                {'billing_cycle': 'monthly'},
                format='json',
            )
            q = parse_qs(urlparse(chk.data['checkout_url']).query)
            mismatch_resp = self.client.post(
                reverse('billing-verify'),
                {
                    'provider': 'stripe',
                    'billing_cycle': 'yearly',
                    'reference': q['reference'][0],
                    'sim_token': q['sim_token'][0],
                },
                format='json',
            )
            self.assertEqual(mismatch_resp.status_code, 400)

    @override_settings(
        DEBUG=False,
        STRIPE_SECRET_KEY='sk_test_stripe',
        STRIPE_WEBHOOK_SECRET='whsec_test_secret',
    )
    def test_billing_service_stripe_safety_and_cross_user_guards(self):
        from billing.services import BillingService

        # (a) Out-of-order Stripe webhooks with unknown sub_new + existing cus_shared must not mutate sub_old
        old_sub, created = BillingService.activate_or_extend_subscription(
            user=self.user,
            plan=self.monthly_plan,
            provider='stripe',
            provider_payment_id='pay_old_1',
            amount=Decimal('12.00'),
            currency='USD',
            provider_subscription_id='sub_old',
            provider_customer_id='cus_shared',
        )
        self.assertTrue(created)
        old_end = old_sub.current_period_end

        wh_url = reverse('billing-webhook', kwargs={'provider': 'stripe'})
        csrf_client = APIClient(enforce_csrf_checks=True)
        now_ts = int(time.time())

        for payload in (
            {
                'type': 'invoice.payment_succeeded',
                'data': {
                    'object': {
                        'id': 'in_out_of_order_1',
                        'billing_reason': 'subscription_cycle',
                        'amount_paid': 1200,
                        'currency': 'usd',
                        'customer': 'cus_shared',
                        'subscription': 'sub_new',
                        'lines': {'data': [{'period': {'end': now_ts + 86400 * 60}}]},
                    },
                },
            },
            {
                'type': 'invoice.payment_failed',
                'data': {
                    'object': {
                        'id': 'in_out_of_order_fail_1',
                        'amount_due': 1200,
                        'currency': 'usd',
                        'customer': 'cus_shared',
                        'subscription': 'sub_new',
                    },
                },
            },
            {
                'type': 'customer.subscription.deleted',
                'data': {
                    'object': {
                        'id': 'sub_new',
                        'customer': 'cus_shared',
                        'current_period_end': now_ts + 86400 * 30,
                    },
                },
            },
        ):
            body = json.dumps(payload).encode('utf-8')
            resp = csrf_client.post(
                wh_url,
                data=body,
                content_type='application/json',
                HTTP_STRIPE_SIGNATURE=self._sign_stripe(body, now_ts),
            )
            self.assertEqual(resp.status_code, 200)

        old_sub.refresh_from_db()
        self.assertEqual(old_sub.status, Subscription.Status.ACTIVE)
        self.assertEqual(old_sub.current_period_end, old_end)
        self.assertFalse(Payment.objects.filter(provider_payment_id='in_out_of_order_1').exists())

        # (b) Duplicate provider_payment_id belonging to another user raises ValueError
        with self.assertRaises(ValueError):
            BillingService.activate_or_extend_subscription(
                user=self.other_user,
                plan=self.monthly_plan,
                provider='stripe',
                provider_payment_id='pay_old_1',
                amount=Decimal('12.00'),
                currency='USD',
                provider_subscription_id='sub_other_1',
                provider_customer_id='cus_other_1',
            )
        self.assertFalse(Subscription.objects.filter(user=self.other_user).exists())

        # (c) apply_stripe_renewal transitions PAST_DUE -> ACTIVE, but never resurrects CANCELLED
        BillingService.mark_past_due(provider_subscription_id='sub_old')
        old_sub.refresh_from_db()
        self.assertEqual(old_sub.status, Subscription.Status.PAST_DUE)

        renewed_sub, renewed_created = BillingService.apply_stripe_renewal(
            provider_subscription_id='sub_old',
            provider_payment_id='in_past_due_recovered_1',
            amount=Decimal('12.00'),
            currency='USD',
            period_end=timezone.now() + timedelta(days=45),
        )
        self.assertTrue(renewed_created)
        self.assertEqual(renewed_sub.status, Subscription.Status.ACTIVE)

        BillingService.mark_cancelled(provider_subscription_id='sub_old')
        old_sub.refresh_from_db()
        self.assertEqual(old_sub.status, Subscription.Status.CANCELLED)

        late_sub, late_created = BillingService.apply_stripe_renewal(
            provider_subscription_id='sub_old',
            provider_payment_id='in_after_cancel_1',
            amount=Decimal('12.00'),
            currency='USD',
            period_end=timezone.now() + timedelta(days=75),
        )
        self.assertIsNone(late_sub)
        self.assertFalse(late_created)
        old_sub.refresh_from_db()
        self.assertEqual(old_sub.status, Subscription.Status.CANCELLED)
        self.assertFalse(Payment.objects.filter(provider_payment_id='in_after_cancel_1').exists())
        self.assertFalse(UsageService.is_premium(self.user))

    @override_settings(STRIPE_WEBHOOK_SECRET='whsec_test_secret')
    def test_stripe_webhook_huge_timestamp_and_billing_service_value_error_return_400(self):
        wh_url = reverse('billing-webhook', kwargs={'provider': 'stripe'})
        csrf_client = APIClient(enforce_csrf_checks=True)

        # >309-digit t= timestamp must return 400 (not OverflowError 500)
        huge_ts = '9' * 400
        resp_huge_ts = csrf_client.post(
            wh_url,
            data=json.dumps({'type': 'checkout.session.completed', 'data': {'object': {}}}).encode('utf-8'),
            content_type='application/json',
            HTTP_STRIPE_SIGNATURE=f't={huge_ts},v1=deadbeef',
        )
        self.assertEqual(resp_huge_ts.status_code, 400)

        # ValueError raised by BillingService inside WebhookView.post returns 400 (not 500)
        now_ts = int(time.time())
        body = json.dumps({
            'type': 'checkout.session.completed',
            'data': {
                'object': {
                    'id': 'cs_wh_valerr_1',
                    'client_reference_id': 'cm_valerr_1',
                    'payment_status': 'paid',
                    'amount_total': 1200,
                    'currency': 'usd',
                    'customer': 'cus_valerr_1',
                    'subscription': 'sub_valerr_1',
                    'metadata': {
                        'user_id': str(self.user.id),
                        'plan_id': str(self.monthly_plan.id),
                        'reference': 'cm_valerr_1',
                    },
                },
            },
        }).encode('utf-8')
        with patch(
            'billing.views.BillingService.activate_or_extend_subscription',
            side_effect=ValueError('Payment id belongs to a different user.'),
        ) as mock_activate:
            resp_valerr = csrf_client.post(
                wh_url,
                data=body,
                content_type='application/json',
                HTTP_STRIPE_SIGNATURE=self._sign_stripe(body, now_ts),
            )
        mock_activate.assert_called_once()
        self.assertEqual(resp_valerr.status_code, 400)
        self.assertEqual(resp_valerr.data['detail'], 'Payment id belongs to a different user.')

    @override_settings(
        DEBUG=True,
        INTERNAL_IPS=[],
        BILLING_ALLOW_SIMULATED_CHECKOUT=True,
        PAYSTACK_SECRET_KEY='',
        STRIPE_SECRET_KEY='',
    )
    def test_non_object_json_body_and_verify_value_error_return_400(self):
        # JSON array [] on checkout/ and verify/ returns 400 (not AttributeError 500)
        for url_name in ('billing-checkout', 'billing-verify'):
            resp = self.client.post(reverse(url_name), [], format='json')
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.data['detail'], 'Request body must be a JSON object.')

        # ValueError raised by BillingService inside VerifyPaymentView.post returns 400
        chk = self.client.post(
            f"{reverse('billing-checkout')}?country=NG",
            {'billing_cycle': 'monthly'},
            format='json',
        )
        self.assertEqual(chk.status_code, 200)
        q = parse_qs(urlparse(chk.data['checkout_url']).query)
        with patch(
            'billing.views.BillingService.activate_or_extend_subscription',
            side_effect=ValueError('Payment id belongs to a different user.'),
        ) as mock_activate:
            resp_verify_valerr = self.client.post(
                reverse('billing-verify'),
                {
                    'provider': 'paystack',
                    'reference': q['reference'][0],
                    'sim_token': q['sim_token'][0],
                },
                format='json',
            )
        mock_activate.assert_called_once()
        self.assertEqual(resp_verify_valerr.status_code, 400)
        self.assertEqual(resp_verify_valerr.data['detail'], 'Payment id belongs to a different user.')





