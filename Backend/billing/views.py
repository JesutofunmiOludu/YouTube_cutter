from collections.abc import Mapping
from decimal import Decimal
import logging
import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import generics, permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .gateways import (
    GatewayConfigError,
    GatewayVerificationError,
    create_checkout,
    is_simulated_mode,
    parse_webhook,
    verify_payment,
)
from .geo import (
    get_routing_for_country,
    maybe_persist_user_country,
    resolve_visitor_country,
)
from .models import SubscriptionPlan, Subscription, UsageSummary
from .serializers import (
    SubscriptionPlanSerializer,
    SubscriptionSerializer,
    UsageSummarySerializer,
)
from .services import BillingService, UsageService

logger = logging.getLogger(__name__)

_PROVIDER_SPECS: dict[str, tuple[str, str]] = {
    'paystack': ('NGN', 'price_ngn'),
    'flutterwave': ('USD', 'price_usd'),
    'stripe': ('USD', 'price_usd'),
}


def _resolve_plan_from_verified(plan_id, billing_cycle) -> SubscriptionPlan | None:
    if plan_id:
        try:
            plan = SubscriptionPlan.objects.filter(pk=plan_id).first()
            if plan is not None:
                return plan
        except (ValueError, ValidationError):
            pass
    cycle = str(billing_cycle or '').strip().lower()
    if cycle in ('monthly', 'yearly'):
        return SubscriptionPlan.objects.filter(
            name__iexact='premium',
            billing_cycle=cycle,
        ).first()
    return None


def _resolve_user_by_id(user_id):
    if not user_id:
        return None
    UserModel = get_user_model()
    try:
        return UserModel.objects.filter(pk=user_id).first()
    except (ValueError, ValidationError):
        return None


def _payment_matches_plan(amount, currency, plan: SubscriptionPlan, provider: str) -> bool:
    expected_currency, price_field = _PROVIDER_SPECS[provider]
    plan_expected_amount = Decimal(str(getattr(plan, price_field)))
    paid_amount = Decimal(str(amount)) if amount is not None else Decimal('0')
    return (
        plan_expected_amount > Decimal('0')
        and str(currency or '').strip().upper() == expected_currency
        and paid_amount >= plan_expected_amount
    )


# ── GET /api/billing/plans/ ────────────────────────────────
class PlanListView(generics.ListAPIView):
    """Return all available subscription plans — public endpoint."""
    queryset           = SubscriptionPlan.objects.all()
    serializer_class   = SubscriptionPlanSerializer
    permission_classes = [permissions.AllowAny]


# ── GET /api/billing/context/ ──────────────────────────────
class BillingContextView(APIView):
    """Resolve visitor country, payment provider routing, simulated mode, and plans."""
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        country_code, from_trusted_network = resolve_visitor_country(
            request,
            request.user,
            override_country=request.query_params.get('country'),
        )
        maybe_persist_user_country(request.user, country_code, from_trusted_network)
        routing = get_routing_for_country(country_code)
        plans = SubscriptionPlan.objects.all().order_by('price_usd', 'billing_cycle')
        return Response({
            'country_code': routing.country_code,
            'provider': routing.provider,
            'currency': routing.currency,
            'is_recurring': routing.is_recurring,
            'simulated_mode': is_simulated_mode(routing.provider),
            'plans': SubscriptionPlanSerializer(plans, many=True).data,
        })


# ── GET /api/billing/subscription/ ────────────────────────
class SubscriptionView(generics.RetrieveAPIView):
    """Return the current user's active unexpired subscription."""
    serializer_class   = SubscriptionSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return (
            Subscription.objects
            .filter(
                user=self.request.user,
                status=Subscription.Status.ACTIVE,
                current_period_end__gt=timezone.now(),
            )
            .select_related('plan')
            .prefetch_related('payments')
            .latest('created_at')
        )

    def retrieve(self, request, *args, **kwargs):
        try:
            instance   = self.get_object()
            serializer = self.get_serializer(instance)
            return Response(serializer.data)
        except Subscription.DoesNotExist:
            return Response({'subscription': None, 'plan': 'free'})


# ── GET /api/billing/usage/ ────────────────────────────────
class UsageView(generics.RetrieveAPIView):
    """Return today's usage summary for the current user."""
    serializer_class   = UsageSummarySerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        summary, _ = UsageSummary.objects.get_or_create(
            user=self.request.user,
            summary_date=timezone.now().date(),
        )
        return summary


# ── GET /api/billing/usage/monthly/ ────────────────────────
class MonthlyUsageView(APIView):
    """
    Return the current calendar-month's aggregated usage counts.
    Monthly-gated actions (research, cut, transcription) are summed
    across ALL days in the month; daily actions reflect today only.

    Response shape:
    {
        "search":        5,   # today
        "cut":           1,   # this month
        "transcription": 2,   # this month
        "research":      1,   # this month  ← key field for deep-research gate
        "chat_message":  12   # today
    }
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        counts = UsageService.get_monthly_usage(request.user)
        return Response(counts)


# ── GET /api/billing/credits/ ─────────────────────────────
class CreditsBalanceView(APIView):
    """
    Return the authenticated user's current AI credits balance,
    subscription plan, and monthly credit allowance.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        balance = UsageService.ensure_monthly_credits(user)
        is_prem = UsageService.is_premium(user)
        now = timezone.now()
        active_sub = (
            Subscription.objects.filter(
                user=user,
                status=Subscription.Status.ACTIVE,
                current_period_end__gt=now,
            )
            .select_related('plan')
            .order_by('-current_period_end')
            .first()
        )
        if active_sub is not None:
            monthly_allowance = active_sub.plan.monthly_credits_allowance
        else:
            monthly_allowance = 100 if is_prem else 10
        return Response({
            'credits_balance': balance,
            'subscription_tier': 'premium' if is_prem else 'free',
            'monthly_allowance': monthly_allowance,
        })


# ── POST /api/billing/checkout/ ────────────────────────────
class CheckoutView(APIView):
    """Initiate a server-routed payment checkout session for a verified user."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        if not isinstance(request.data, Mapping):
            return Response(
                {'detail': 'Request body must be a JSON object.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not getattr(request.user, 'is_verified', False):
            return Response(
                {'detail': 'Please verify your email address before upgrading.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        billing_cycle = str(request.data.get('billing_cycle') or '').strip().lower()
        if billing_cycle not in ('monthly', 'yearly'):
            return Response(
                {'detail': "billing_cycle must be 'monthly' or 'yearly'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        country_code, _ = resolve_visitor_country(
            request,
            request.user,
            override_country=request.query_params.get('country'),
        )
        routing = get_routing_for_country(country_code)

        try:
            plan = SubscriptionPlan.objects.get(
                name__iexact='premium',
                billing_cycle=billing_cycle,
            )
        except SubscriptionPlan.DoesNotExist:
            return Response(
                {'detail': 'Subscription plan not found.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        expected_amount = getattr(plan, routing.price_field)
        reference = f'cm_{uuid.uuid4().hex}'
        try:
            checkout = create_checkout(
                request.user,
                plan,
                routing,
                reference,
                settings.FRONTEND_URL,
            )
        except GatewayConfigError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        return Response({
            'checkout_url': checkout['checkout_url'],
            'reference': checkout['reference'],
            'provider': routing.provider,
            'currency': routing.currency,
            'amount': str(expected_amount),
            'simulated': bool(checkout.get('simulated')),
        })


# ── POST /api/billing/verify/ ──────────────────────────────
class VerifyPaymentView(APIView):
    """Verify a redirected payment callback and idempotently activate the subscription."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        if not isinstance(request.data, Mapping):
            return Response(
                {'detail': 'Request body must be a JSON object.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        provider = str(request.data.get('provider') or '').strip().lower()
        if provider not in _PROVIDER_SPECS:
            return Response(
                {'detail': 'Unsupported payment provider.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        expected_currency, price_field = _PROVIDER_SPECS[provider]
        requested_cycle = str(request.data.get('billing_cycle') or '').strip().lower()
        if requested_cycle and requested_cycle not in ('monthly', 'yearly'):
            return Response(
                {'detail': "billing_cycle must be 'monthly' or 'yearly'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if requested_cycle:
            try:
                requested_plan = SubscriptionPlan.objects.get(
                    name__iexact='premium',
                    billing_cycle=requested_cycle,
                )
            except SubscriptionPlan.DoesNotExist:
                return Response(
                    {'detail': 'Subscription plan not found.'},
                    status=status.HTTP_404_NOT_FOUND,
                )
            expected_amount = Decimal(str(getattr(requested_plan, price_field)))
        else:
            paid_amounts = [
                Decimal(str(getattr(p, price_field)))
                for p in SubscriptionPlan.objects.filter(name__iexact='premium')
                if Decimal(str(getattr(p, price_field))) > Decimal('0')
            ]
            expected_amount = min(paid_amounts) if paid_amounts else Decimal('0.01')

        try:
            verified = verify_payment(
                provider,
                request.user,
                request.data,
                expected_amount,
                expected_currency,
            )
        except GatewayConfigError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except GatewayVerificationError as exc:
            err_status = (
                status.HTTP_403_FORBIDDEN
                if 'ownership' in str(exc).lower()
                else status.HTTP_400_BAD_REQUEST
            )
            return Response({'detail': str(exc)}, status=err_status)

        plan = _resolve_plan_from_verified(
            verified.get('plan_id'),
            verified.get('billing_cycle'),
        )
        if plan is None or plan.name.lower() != 'premium':
            return Response(
                {'detail': 'Unable to verify subscription plan for this payment.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if requested_cycle and plan.billing_cycle != requested_cycle:
            return Response(
                {'detail': 'Payment plan mismatch.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not _payment_matches_plan(verified.get('amount'), verified.get('currency'), plan, provider):
            return Response(
                {'detail': 'Verified payment amount or currency does not match plan.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            sub, created = BillingService.activate_or_extend_subscription(
                user=request.user,
                plan=plan,
                provider=provider,
                provider_payment_id=verified['provider_payment_id'],
                amount=verified['amount'],
                currency=verified['currency'],
                period_end=verified.get('period_end'),
                provider_subscription_id=verified.get('provider_subscription_id'),
                provider_customer_id=verified.get('provider_customer_id'),
                raw_metadata=verified.get('raw_metadata'),
            )
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        request.user.refresh_from_db(fields=['credits_balance'])
        return Response({
            'subscription': SubscriptionSerializer(sub).data,
            'credits_balance': request.user.credits_balance,
            'activated': created,
        })


# ── POST /api/billing/cancel/ ──────────────────────────────
class CancelSubscriptionView(APIView):
    """Cancel auto-renewal for a recurring Stripe subscription."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        try:
            sub = BillingService.cancel_recurring_subscription(request.user)
        except Subscription.DoesNotExist:
            return Response(
                {'detail': 'No active subscription found.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        except ValidationError as exc:
            msg = exc.messages[0] if getattr(exc, 'messages', None) else str(exc)
            return Response({'detail': msg}, status=status.HTTP_400_BAD_REQUEST)
        except GatewayConfigError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except GatewayVerificationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            'subscription': SubscriptionSerializer(sub).data,
            'detail': 'Subscription scheduled for cancellation at the end of the current period.',
        })


# ── POST /api/billing/webhooks/<provider>/ ─────────────────
@method_decorator(csrf_exempt, name='dispatch')
class WebhookView(APIView):
    """Receive and dispatch verified payment provider webhooks."""
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_classes = []

    def post(self, request, provider: str):
        normalized_provider = str(provider or '').strip().lower()
        if normalized_provider not in _PROVIDER_SPECS:
            return Response(
                {'detail': 'Unsupported payment provider.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_request = getattr(request, '_request', request)
        try:
            event = parse_webhook(normalized_provider, raw_request)
        except GatewayConfigError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except GatewayVerificationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if event is None:
            return Response({'status': 'ignored'}, status=status.HTTP_200_OK)

        event_type = event.get('event_type')
        try:
            if event_type == 'payment_succeeded':
                user = _resolve_user_by_id(event.get('user_id'))
                plan = _resolve_plan_from_verified(event.get('plan_id'), None)
                if user is None or plan is None:
                    logger.warning(
                        'Webhook payment_succeeded missing user or plan metadata: %s',
                        event.get('provider_payment_id'),
                    )
                    return Response({'status': 'ignored'}, status=status.HTTP_200_OK)

                if not _payment_matches_plan(event.get('amount'), event.get('currency'), plan, normalized_provider):
                    return Response(
                        {'detail': 'Webhook payment amount or currency mismatch.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                BillingService.activate_or_extend_subscription(
                    user=user,
                    plan=plan,
                    provider=normalized_provider,
                    provider_payment_id=event['provider_payment_id'],
                    amount=event['amount'],
                    currency=event['currency'],
                    period_end=event.get('period_end'),
                    provider_subscription_id=event.get('provider_subscription_id'),
                    provider_customer_id=event.get('provider_customer_id'),
                    raw_metadata=event.get('raw'),
                )
            elif event_type == 'subscription_renewed':
                BillingService.apply_stripe_renewal(
                    provider_subscription_id=event.get('provider_subscription_id'),
                    provider_payment_id=event['provider_payment_id'],
                    amount=event['amount'],
                    currency=event['currency'],
                    period_end=event.get('period_end'),
                    provider_customer_id=event.get('provider_customer_id'),
                    raw_metadata=event.get('raw'),
                )
            elif event_type == 'payment_failed':
                BillingService.mark_past_due(
                    provider_subscription_id=event.get('provider_subscription_id'),
                    provider_customer_id=event.get('provider_customer_id'),
                )
            elif event_type == 'subscription_cancelled':
                BillingService.mark_cancelled(
                    provider_subscription_id=event.get('provider_subscription_id'),
                    provider_customer_id=event.get('provider_customer_id'),
                    period_end=event.get('period_end'),
                )
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({'status': 'ok'}, status=status.HTTP_200_OK)
