from django.urls import path
from .views import (
    BillingContextView,
    CancelSubscriptionView,
    CheckoutView,
    CreditsBalanceView,
    MonthlyUsageView,
    PlanListView,
    SubscriptionView,
    UsageView,
    VerifyPaymentView,
    WebhookView,
)

urlpatterns = [
    path('plans/',                    PlanListView.as_view(),           name='billing-plans'),
    path('context/',                  BillingContextView.as_view(),     name='billing-context'),
    path('checkout/',                 CheckoutView.as_view(),           name='billing-checkout'),
    path('verify/',                   VerifyPaymentView.as_view(),      name='billing-verify'),
    path('cancel/',                   CancelSubscriptionView.as_view(), name='billing-cancel'),
    path('webhooks/<str:provider>/',  WebhookView.as_view(),            name='billing-webhook'),
    path('subscription/',             SubscriptionView.as_view(),       name='billing-subscription'),
    path('usage/',                    UsageView.as_view(),              name='billing-usage'),
    path('usage/monthly/',            MonthlyUsageView.as_view(),       name='billing-usage-monthly'),
    path('credits/',                  CreditsBalanceView.as_view(),     name='billing-credits'),
]
