"""
billing/tests.py
================
Unit tests for credit deductions, freemium limits, cached queries, and billing endpoints.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from billing.models import SubscriptionPlan, Subscription, UsageSummary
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
