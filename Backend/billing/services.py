"""
billing/services.py
===================
Central freemium and credit enforcement service.

Usage
-----
from billing.services import UsageService

# Check + increment quota:
UsageService.check_and_increment(request.user, 'search')

# Check + deduct AI credits:
remaining = UsageService.check_and_deduct_credits(request.user, 1, 'extended_transcription')

# Read-only checks:
if UsageService.is_premium(request.user): ...
credits = UsageService.get_user_credits(request.user)
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
import logging
from typing import TYPE_CHECKING

from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum, F
from django.utils import timezone

from billing.gateways import cancel_stripe_subscription

if TYPE_CHECKING:
    from django.contrib.auth import get_user_model
    User = get_user_model()

logger = logging.getLogger(__name__)

# ── Free-tier hard limits ──────────────────────────────────
FREE_LIMITS: dict[str, int] = {
    'search':        10,  # YouTube searches per day (was 5)
    'cut':           5,   # AI-cut videos per month (was 3)
    'transcription': 5,   # Transcriptions per month (was 3)
    'research':      1,   # Deep research sessions per month
    'chat_message':  30,  # Chat messages per day (was 50)
}

# Actions whose limits reset MONTHLY (not daily).
MONTHLY_ACTIONS: frozenset[str] = frozenset({'research', 'cut', 'transcription'})

# Premium = -1 (unlimited)
PREMIUM_LIMITS: dict[str, int] = {k: -1 for k in FREE_LIMITS}


# ── Public API ─────────────────────────────────────────────

class UsageService:

    @staticmethod
    def is_premium(user) -> bool:
        """Return True if the user has an active unexpired premium subscription."""
        if not user or not user.is_authenticated:
            return False
        if getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False):
            return True

        cache_key = f"user_is_premium:{user.pk}"
        now = timezone.now()
        cached = cache.get(cache_key)
        if cached is False:
            return False
        if isinstance(cached, (tuple, list)) and len(cached) == 2 and cached[0] is True:
            if now.timestamp() < cached[1]:
                return True
            cache.delete(cache_key)

        from billing.models import Subscription
        active_sub = (
            Subscription.objects.filter(
                user=user,
                status=Subscription.Status.ACTIVE,
                plan__name__iexact='premium',
                current_period_end__gt=now,
            )
            .order_by('-current_period_end')
            .first()
        )
        if active_sub is not None:
            period_end_ts = active_sub.current_period_end.timestamp()
            ttl = min(300, max(1, int(period_end_ts - now.timestamp())))
            cache.set(cache_key, (True, period_end_ts), timeout=ttl)
            return True

        cache.set(cache_key, False, timeout=300)
        return False

    @staticmethod
    def invalidate_premium_cache(user_or_pk) -> None:
        """Invalidate cached premium status immediately and after transaction commit."""
        pk = getattr(user_or_pk, 'pk', user_or_pk)
        if not pk:
            return
        cache_key = f"user_is_premium:{pk}"
        cache.delete(cache_key)
        if transaction.get_connection().in_atomic_block:
            transaction.on_commit(lambda _pk=pk: cache.delete(f"user_is_premium:{_pk}"))

    @staticmethod
    def ensure_monthly_credits(user) -> int:
        """
        Lazily top up monthly AI credits for an active unexpired subscription.
        Advances credits_reset_at in 30-day steps while <= min(now, current_period_end)
        and sets credits_balance = max(credits_balance, plan.monthly_credits_allowance).
        """
        if not user or not getattr(user, 'is_authenticated', False):
            return 0

        from django.contrib.auth import get_user_model
        from billing.models import Subscription

        UserModel = get_user_model()
        now = timezone.now()

        has_due_reset = Subscription.objects.filter(
            user_id=user.pk,
            status=Subscription.Status.ACTIVE,
            current_period_end__gt=now,
            credits_reset_at__isnull=False,
            credits_reset_at__lte=now,
        ).exists()
        if not has_due_reset:
            return getattr(user, 'credits_balance', 0)

        with transaction.atomic():
            db_user = UserModel.objects.select_for_update().get(pk=user.pk)
            sub = (
                Subscription.objects.select_for_update()
                .filter(
                    user=db_user,
                    status=Subscription.Status.ACTIVE,
                    current_period_end__gt=now,
                )
                .order_by('-current_period_end')
                .first()
            )
            if sub and sub.credits_reset_at is not None:
                deadline = min(now, sub.current_period_end)
                reset_at = sub.credits_reset_at
                replenished = False
                while reset_at <= deadline:
                    reset_at += timedelta(days=30)
                    replenished = True

                if replenished:
                    sub.credits_reset_at = reset_at
                    sub.save(update_fields=['credits_reset_at'])
                    allowance = sub.plan.monthly_credits_allowance
                    new_balance = max(db_user.credits_balance, allowance)
                    if new_balance != db_user.credits_balance:
                        db_user.credits_balance = new_balance
                        db_user.save(update_fields=['credits_balance'])

            user.credits_balance = db_user.credits_balance
            return db_user.credits_balance

    @staticmethod
    def get_plan_limits(user) -> dict[str, int]:
        """Return the per-action limits for this user's plan."""
        if UsageService.is_premium(user):
            return PREMIUM_LIMITS
        return FREE_LIMITS

    @staticmethod
    def get_user_credits(user) -> int:
        """Return current credit balance for user."""
        if not user or not user.is_authenticated:
            return 0
        return getattr(user, 'credits_balance', 0)

    @staticmethod
    def check_and_deduct_credits(user, amount: int, action: str) -> int:
        """
        Atomically check and deduct credits from the user's balance.
        Raises PermissionDenied if insufficient credits.
        Returns remaining balance.
        """
        from django.contrib.auth import get_user_model
        from billing.models import UsageLog
        UserModel = get_user_model()

        with transaction.atomic():
            UsageService.ensure_monthly_credits(user)
            db_user = UserModel.objects.select_for_update().get(pk=user.pk)
            if db_user.credits_balance < amount:
                raise PermissionDenied(
                    f"Insufficient credits: requires {amount} credit(s), but you currently have {db_user.credits_balance}. "
                    "Please upgrade your plan or top up credits to proceed."
                )
            db_user.credits_balance = db_user.credits_balance - amount
            db_user.save(update_fields=['credits_balance'])
            user.credits_balance = db_user.credits_balance

            # Record usage log
            today = timezone.now().date()
            UsageLog.objects.create(
                user=db_user,
                action_type=action,
                log_date=today,
                resource_id=f"credits:{amount}",
            )

            return db_user.credits_balance

    @staticmethod
    def get_today_usage(user) -> dict[str, int]:
        """Return today's UsageSummary counts for this user."""
        from billing.models import UsageSummary
        today = timezone.now().date()
        summary, _ = UsageSummary.objects.get_or_create(
            user=user,
            summary_date=today,
        )
        return {
            'search':        summary.searches_count,
            'cut':           summary.cuts_count,
            'transcription': summary.transcriptions_count,
            'research':      summary.research_count,
            'chat_message':  summary.chat_messages_count,
        }

    @staticmethod
    def get_monthly_usage(user) -> dict[str, int]:
        """
        Return this calendar month's aggregated usage counts for
        monthly-limited actions, and today's counts for daily actions.
        """
        from billing.models import UsageSummary
        now = timezone.now()

        monthly = UsageSummary.objects.filter(
            user=user,
            summary_date__year=now.year,
            summary_date__month=now.month,
        ).aggregate(
            searches=Sum('searches_count'),
            cuts=Sum('cuts_count'),
            transcriptions=Sum('transcriptions_count'),
            research=Sum('research_count'),
            chat_messages=Sum('chat_messages_count'),
        )

        return {
            'search':        monthly.get('searches') or 0,
            'cut':           monthly.get('cuts') or 0,
            'transcription': monthly.get('transcriptions') or 0,
            'research':      monthly.get('research') or 0,
            'chat_message':  monthly.get('chat_messages') or 0,
        }

    @staticmethod
    def check_limit(user, action: str) -> None:
        """
        Check if the user is within their limit for *action*.
        Raises PermissionDenied if the limit has already been reached.
        """
        if UsageService.is_premium(user):
            return

        limit = FREE_LIMITS.get(action)
        if limit is None:
            return

        from billing.models import UsageSummary
        now = timezone.now()

        if action in MONTHLY_ACTIONS:
            field = _field_for_action(action)
            monthly_total = UsageSummary.objects.filter(
                user=user,
                summary_date__year=now.year,
                summary_date__month=now.month,
            ).aggregate(total=Sum(field))['total'] or 0

            if monthly_total >= limit:
                raise PermissionDenied(
                    f'Free-tier limit reached: {limit} {action.replace("_", " ")}(s) per month. '
                    'Upgrade to Premium for unlimited access.'
                )
        else:
            today = now.date()
            summary = UsageSummary.objects.filter(user=user, summary_date=today).first()
            if summary:
                current = _get_count(summary, action)
                if current >= limit:
                    raise PermissionDenied(
                        f'Free-tier limit reached: {limit} {action.replace("_", " ")}(s) per day. '
                        'Upgrade to Premium for unlimited searches.'
                    )

    @staticmethod
    def increment(user, action: str) -> None:
        """
        Increment the usage counter for *action* by 1 on today's UsageSummary.
        Also creates a raw UsageLog record for audit purposes.
        """
        from billing.models import UsageSummary, UsageLog

        today = timezone.now().date()
        field_name = _field_for_action(action)

        with transaction.atomic():
            summary, _ = UsageSummary.objects.select_for_update().get_or_create(
                user=user,
                summary_date=today,
            )
            setattr(summary, field_name, getattr(summary, field_name) + 1)
            summary.save(update_fields=[field_name])

            UsageLog.objects.create(
                user=user,
                action_type=action,
                log_date=today,
            )

    @staticmethod
    def check_and_increment(user, action: str) -> None:
        """Atomic check + increment helper."""
        UsageService.check_limit(user, action)
        UsageService.increment(user, action)

    @staticmethod
    def refund_usage(user, action: str) -> None:
        """
        Rollback/decrement the usage counter for *action* by 1 on today's UsageSummary
        (or the most recent summary for this month), clamped to >= 0.
        Also removes the latest UsageLog record for this action if present.
        """
        from billing.models import UsageSummary, UsageLog
        today = timezone.now().date()
        field_name = _field_for_action(action)

        with transaction.atomic():
            summary = UsageSummary.objects.filter(
                user=user,
                summary_date=today,
            ).select_for_update().first()

            if not summary and action in MONTHLY_ACTIONS:
                summary = UsageSummary.objects.filter(
                    user=user,
                    summary_date__year=today.year,
                    summary_date__month=today.month,
                ).select_for_update().order_by('-summary_date').first()

            if summary:
                current_val = getattr(summary, field_name, 0)
                if current_val > 0:
                    setattr(summary, field_name, current_val - 1)
                    summary.save(update_fields=[field_name])

            last_log = UsageLog.objects.filter(
                user=user,
                action_type=action,
            ).order_by('-created_at').first()
            if last_log:
                last_log.delete()


class BillingService:
    """Service layer for subscription activation, renewal, webhook updates, and cancellation."""

    @staticmethod
    def _find_stripe_subscription_ref(
        provider_subscription_id: str | None,
        provider_customer_id: str | None = None,
    ) -> tuple[object, object] | None:
        from billing.models import Subscription

        sub_id = (provider_subscription_id or '').strip()
        if sub_id:
            return (
                Subscription.objects.filter(provider_subscription_id=sub_id)
                .values_list('id', 'user_id')
                .first()
            )

        cust_id = (provider_customer_id or '').strip()
        if not sub_id and cust_id:
            return (
                Subscription.objects.filter(
                    payment_provider=Subscription.PaymentProvider.STRIPE,
                    provider_customer_id=cust_id,
                )
                .order_by('-created_at')
                .values_list('id', 'user_id')
                .first()
            )
        return None

    @staticmethod
    def _record_succeeded_payment(
        *,
        existing_payment,
        subscription,
        user,
        amount: Decimal,
        currency: str,
        provider: str,
        provider_payment_id: str,
        raw_metadata: dict | None,
        paid_at,
    ):
        from billing.models import Payment

        amount_dec = Decimal(str(amount))
        normalized_currency = str(currency or 'USD').strip().upper()
        if existing_payment:
            existing_payment.subscription = subscription
            existing_payment.user = user
            existing_payment.amount = amount_dec
            existing_payment.currency = normalized_currency
            existing_payment.payment_provider = provider
            existing_payment.status = Payment.Status.SUCCEEDED
            existing_payment.metadata = raw_metadata
            existing_payment.paid_at = paid_at
            existing_payment.save()
            return existing_payment

        return Payment.objects.create(
            subscription=subscription,
            user=user,
            amount=amount_dec,
            currency=normalized_currency,
            payment_provider=provider,
            provider_payment_id=provider_payment_id,
            status=Payment.Status.SUCCEEDED,
            metadata=raw_metadata,
            paid_at=paid_at,
        )

    @staticmethod
    def _grant_plan_credits(db_user, allowance: int) -> None:
        new_balance = max(db_user.credits_balance, allowance)
        if new_balance != db_user.credits_balance:
            db_user.credits_balance = new_balance
            db_user.save(update_fields=['credits_balance'])

    @staticmethod
    def activate_or_extend_subscription(
        user,
        plan,
        provider: str,
        provider_payment_id: str,
        amount: Decimal,
        currency: str,
        period_start=None,
        period_end=None,
        provider_subscription_id: str | None = None,
        provider_customer_id: str | None = None,
        raw_metadata: dict | None = None,
    ):
        """
        Idempotently activate or extend a user's subscription for a verified payment.
        Returns (subscription, created) where created=False if payment was already processed.
        """
        from django.contrib.auth import get_user_model
        from billing.models import Payment, Subscription

        UserModel = get_user_model()
        payment_id = str(provider_payment_id or '').strip()
        if not payment_id:
            raise ValueError('provider_payment_id is required.')

        normalized_provider = str(provider or '').strip().lower()
        normalized_currency = str(currency or '').strip().upper()
        sub_id = str(provider_subscription_id or '').strip() or None
        cust_id = str(provider_customer_id or '').strip() or None

        with transaction.atomic():
            db_user = UserModel.objects.select_for_update().get(pk=user.pk)

            existing_payment = (
                Payment.objects.select_for_update()
                .select_related('subscription', 'subscription__plan')
                .filter(provider_payment_id=payment_id)
                .first()
            )
            if existing_payment:
                if existing_payment.user_id != db_user.pk:
                    raise ValueError('Payment id belongs to a different user.')
                if existing_payment.status == Payment.Status.SUCCEEDED:
                    user.credits_balance = db_user.credits_balance
                    return existing_payment.subscription, False

            now = timezone.now()
            start_at = period_start or now
            term_delta = timedelta(days=365 if plan.billing_cycle == 'yearly' else 30)

            active_subs = list(
                Subscription.objects.select_for_update()
                .filter(user=db_user, status=Subscription.Status.ACTIVE)
                .order_by('-current_period_end', '-created_at')
            )

            if normalized_provider in (
                Subscription.PaymentProvider.PAYSTACK,
                Subscription.PaymentProvider.FLUTTERWAVE,
            ) or not sub_id:
                unexpired_ends = [s.current_period_end for s in active_subs if s.current_period_end > now]
                base_end = max(unexpired_ends) if unexpired_ends else now
                end_at = max(now, base_end) + term_delta
            else:
                end_at = period_end or (start_at + term_delta)

            existing_by_sub_id = None
            if sub_id:
                existing_by_sub_id = (
                    Subscription.objects.select_for_update()
                    .filter(provider_subscription_id=sub_id)
                    .first()
                )
                if existing_by_sub_id and existing_by_sub_id.user_id != db_user.pk:
                    raise ValueError('Subscription id belongs to a different user.')

            for active_sub in active_subs:
                if existing_by_sub_id and active_sub.pk == existing_by_sub_id.pk:
                    continue
                active_sub.status = Subscription.Status.CANCELLED
                if not active_sub.cancelled_at:
                    active_sub.cancelled_at = now
                active_sub.save(update_fields=['status', 'cancelled_at', 'updated_at'])

            reset_at = now + timedelta(days=30)
            if existing_by_sub_id:
                sub = existing_by_sub_id
                sub.plan = plan
                sub.status = Subscription.Status.ACTIVE
                sub.payment_provider = normalized_provider
                sub.provider_customer_id = cust_id
                sub.current_period_start = start_at
                sub.current_period_end = end_at
                sub.cancelled_at = None
                sub.credits_reset_at = reset_at
                sub.save()
            else:
                sub = Subscription.objects.create(
                    user=db_user,
                    plan=plan,
                    status=Subscription.Status.ACTIVE,
                    payment_provider=normalized_provider,
                    provider_subscription_id=sub_id,
                    provider_customer_id=cust_id,
                    current_period_start=start_at,
                    current_period_end=end_at,
                    credits_reset_at=reset_at,
                )

            BillingService._record_succeeded_payment(
                existing_payment=existing_payment,
                subscription=sub,
                user=db_user,
                amount=amount,
                currency=normalized_currency,
                provider=normalized_provider,
                provider_payment_id=payment_id,
                raw_metadata=raw_metadata,
                paid_at=now,
            )

            BillingService._grant_plan_credits(db_user, plan.monthly_credits_allowance)
            user.credits_balance = db_user.credits_balance

            UsageService.invalidate_premium_cache(db_user.pk)
            return sub, True

    @staticmethod
    def apply_stripe_renewal(
        provider_subscription_id: str | None,
        provider_payment_id: str,
        amount: Decimal,
        currency: str,
        period_end=None,
        provider_customer_id: str | None = None,
        raw_metadata: dict | None = None,
    ):
        """Extend a Stripe subscription on invoice.payment_succeeded renewal."""
        from django.contrib.auth import get_user_model
        from billing.models import Payment, Subscription

        UserModel = get_user_model()
        payment_id = str(provider_payment_id or '').strip()
        if not payment_id:
            raise ValueError('provider_payment_id is required.')

        ref = BillingService._find_stripe_subscription_ref(
            provider_subscription_id,
            provider_customer_id,
        )
        if not ref:
            logger.warning(
                'Stripe renewal ignored: subscription not found (sub=%s, cus=%s)',
                provider_subscription_id,
                provider_customer_id,
            )
            return None, False

        sub_id, user_id = ref
        with transaction.atomic():
            db_user = UserModel.objects.select_for_update().get(pk=user_id)

            existing_payment = (
                Payment.objects.select_for_update()
                .select_related('subscription', 'subscription__plan')
                .filter(provider_payment_id=payment_id)
                .first()
            )
            if existing_payment and existing_payment.status == Payment.Status.SUCCEEDED:
                return existing_payment.subscription, False

            sub = (
                Subscription.objects.select_for_update()
                .select_related('plan')
                .get(pk=sub_id)
            )
            if sub.status == Subscription.Status.CANCELLED:
                logger.warning(
                    'Stripe renewal ignored: subscription is cancelled (sub=%s)',
                    sub.provider_subscription_id or sub.pk,
                )
                return None, False

            now = timezone.now()
            term_delta = timedelta(days=365 if sub.plan.billing_cycle == 'yearly' else 30)
            new_end = period_end or (max(now, sub.current_period_end) + term_delta)

            sub.status = Subscription.Status.ACTIVE
            sub.current_period_start = now
            sub.current_period_end = new_end
            sub.cancelled_at = None
            sub.credits_reset_at = now + timedelta(days=30)
            sub.save()

            BillingService._record_succeeded_payment(
                existing_payment=existing_payment,
                subscription=sub,
                user=db_user,
                amount=amount,
                currency=currency or 'USD',
                provider=Subscription.PaymentProvider.STRIPE,
                provider_payment_id=payment_id,
                raw_metadata=raw_metadata,
                paid_at=now,
            )

            BillingService._grant_plan_credits(db_user, sub.plan.monthly_credits_allowance)

            UsageService.invalidate_premium_cache(db_user.pk)
            return sub, True

    @staticmethod
    def mark_past_due(
        provider_subscription_id: str | None,
        provider_customer_id: str | None = None,
    ):
        """Mark a Stripe subscription as past_due after a failed invoice payment."""
        from billing.models import Subscription

        ref = BillingService._find_stripe_subscription_ref(
            provider_subscription_id,
            provider_customer_id,
        )
        if not ref:
            logger.warning(
                'Stripe payment_failed ignored: subscription not found (sub=%s, cus=%s)',
                provider_subscription_id,
                provider_customer_id,
            )
            return None

        sub_id, user_id = ref
        with transaction.atomic():
            sub = Subscription.objects.select_for_update().get(pk=sub_id)
            if sub.status != Subscription.Status.PAST_DUE:
                sub.status = Subscription.Status.PAST_DUE
                sub.save(update_fields=['status', 'updated_at'])
            UsageService.invalidate_premium_cache(user_id)
            return sub

    @staticmethod
    def mark_cancelled(
        provider_subscription_id: str | None,
        provider_customer_id: str | None = None,
        period_end=None,
    ):
        """Mark a Stripe subscription as cancelled upon customer.subscription.deleted."""
        from billing.models import Subscription

        ref = BillingService._find_stripe_subscription_ref(
            provider_subscription_id,
            provider_customer_id,
        )
        if not ref:
            logger.warning(
                'Stripe subscription.deleted ignored: subscription not found (sub=%s, cus=%s)',
                provider_subscription_id,
                provider_customer_id,
            )
            return None

        sub_id, user_id = ref
        with transaction.atomic():
            sub = Subscription.objects.select_for_update().get(pk=sub_id)
            now = timezone.now()
            sub.status = Subscription.Status.CANCELLED
            if not sub.cancelled_at:
                sub.cancelled_at = now
            if period_end is not None:
                sub.current_period_end = period_end
            sub.save(update_fields=['status', 'cancelled_at', 'current_period_end', 'updated_at'])
            UsageService.invalidate_premium_cache(user_id)
            return sub

    @staticmethod
    def cancel_recurring_subscription(user):
        """
        Schedule cancellation at period end for an active recurring Stripe subscription.
        Raises Subscription.DoesNotExist if no active subscription exists, or
        ValidationError for fixed-term passes.
        """
        from billing.models import Subscription

        now = timezone.now()
        sub = (
            Subscription.objects.filter(
                user=user,
                status=Subscription.Status.ACTIVE,
                current_period_end__gt=now,
            )
            .select_related('plan')
            .order_by('-current_period_end', '-created_at')
            .first()
        )
        if sub is None:
            raise Subscription.DoesNotExist('No active subscription found.')

        if not sub.is_recurring:
            raise ValidationError(
                'Fixed-term passes do not auto-renew; your access expires at the end of the current period.'
            )

        if sub.cancelled_at is None:
            cancel_stripe_subscription(sub.provider_subscription_id)
            with transaction.atomic():
                locked_sub = Subscription.objects.select_for_update().get(pk=sub.pk)
                if locked_sub.cancelled_at is None:
                    locked_sub.cancelled_at = timezone.now()
                    locked_sub.save(update_fields=['cancelled_at', 'updated_at'])
                sub = locked_sub

        return sub


# ── Private helpers ────────────────────────────────────────

def _field_for_action(action: str) -> str:
    mapping = {
        'search':        'searches_count',
        'cut':           'cuts_count',
        'transcription': 'transcriptions_count',
        'research':      'research_count',
        'chat_message':  'chat_messages_count',
    }
    field = mapping.get(action)
    if not field:
        raise ValueError(f'Unknown action: {action!r}')
    return field


def _get_count(summary, action: str) -> int:
    return getattr(summary, _field_for_action(action), 0)
