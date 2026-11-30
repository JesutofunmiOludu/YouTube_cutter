# Design Specification: Strict Geo-Routed Multi-Gateway Billing & Checkout

## 1. Intent & The Why

ClipMide already enforces tier quotas and Extended AI Studio credits via [`UsageService`](../../../Backend/billing/services.py) and models `SubscriptionPlan`, `Subscription`, and `Payment` in [`Backend/billing/models.py`](../../../Backend/billing/models.py). However, `/pricing` is currently disconnected: checkout uses a `setTimeout` stub, all visitors see USD prices with 3 static tabs, `"You're on Premium"` renders hardcoded placeholder dates/prices, and no live checkout, verification, webhook, or cancellation endpoints exist.

Users visit from different regions where a single global processor fails: Nigerian users convert best with Paystack across cards and local transfers/wallets in NGN, users across other African countries rely on Flutterwave's cards and Mobile Money (`M-Pesa`, `MTN MoMo`), and users outside Africa expect Stripe. Under **Option B (Strict Geo-Matched Routing)**, Cloudflare + Django identify the visitor's country and route them to the single matched provider and currency for their region—removing decision fatigue while preventing client-side currency or gateway tampering.

---

## 2. Confirmed Product & Architecture Decisions

| Decision | Selected Choice | Impact on Implementation |
|---|---|---|
| **Gateway & Currency Mode** | **Option B (Strict Geo-Routing)** | Server selects the single matched provider & currency; no manual gateway tabs shown on `/pricing`. |
| **Country Split & Pricing** | **NG -> Paystack (`NGN`)**<br>**Other Africa -> Flutterwave (`USD`)**<br>**Rest of World -> Stripe (`USD`)** | `NG`: `₦12,000/mo` or `₦96,000/yr`. Rest of Africa & Global: `$12/mo` or `$96/yr` (preserving "Save 33%"). |
| **Billing Type (Q1)** | **Hybrid (`1 hybrid`)** | **Stripe:** auto-renewing `subscription` with one-click cancel at period end.<br>**Paystack & Flutterwave:** fixed **30-day / 365-day term passes** (enabling Bank Transfer, USSD, OPay, Mobile Money, & Cards without recurring card lock-in). |
| **Monthly `100` Credits (Q2)** | **Lazy Monthly Top-Up (`2A`)** | Active Premium plans (monthly & yearly, all 3 gateways) lazily top `user.credits_balance` up to `>= 100` every 30 days (`max(balance, 100)` — no rollover, no Celery needed). |
| **Production Proxy/CDN (Q3)** | **Cloudflare** | Trust `CF-IPCountry` and `CF-Connecting-IP` when Cloudflare ingress is enabled (`BILLING_TRUST_CLOUDFLARE_HEADERS`), never trusting spoofable generic headers or leftmost `X-Forwarded-For`. |
| **Public Pricing & Verification *(Our Call)*** | **Public `/pricing`, Verified Checkout** | Remove `/pricing` from `proxy.ts` `PROTECTED_PREFIXES` so guests can view localized pricing; require login + `is_verified=True` on checkout and preserve `/pricing` redirect across login/email verification. |

### Non-Goals
- Manual user currency/gateway switching UI in production (explicitly rejected under Option B).
- Recurring remote Plan management or auto-renewal debits on Paystack or Flutterwave.
- Standalone one-time credit pack top-up checkout (can reuse the checkout adapters later).
- Server-generated invoice PDF downloads or Stripe Customer Portal embedding.

### Anti-Goals
- Trusting client-submitted `provider`, `currency`, or `amount` at checkout.
- Trusting `?country=` overrides or simulated payment completion when `settings.DEBUG` is `False`.
- Leaving Cloudflare headers trusted if deployed off Cloudflare (controlled via explicit `BILLING_TRUST_CLOUDFLARE_HEADERS` env setting + Cloudflare Origin Protection guidance).
- Allowing unverified redirect params to grant Premium without server verification.

---

## 3. Approaches Considered

### Approach A: Hybrid Auto-Detection with Manual Country/Provider Switcher
Server detects country and pre-selects currency/provider while keeping manual tabs/dropdowns so VPN users or travelers can switch.
- *Tradeoff:* Flexible for VPN edge cases, but adds UI complexity and exposes non-local gateways that Option B intentionally removes.

### Approach B (Selected): Strict Geo-Matched Routing + Hybrid Gateway Lifecycle
Server resolves visitor country behind Cloudflare and locks checkout to the single matched provider and currency (`Paystack` `NGN` for `NG`, `Flutterwave` `USD` for other African countries, `Stripe` `USD` globally). Stripe runs as a recurring subscription; Paystack and Flutterwave issue fixed 30-day / 365-day term passes so local bank transfers and mobile money work reliably.
- *Why Selected:* Simplest `/pricing` UX, highest regional payment rail compatibility, and immune to client price/provider spoofing.

### Approach C: Client-Only Locale Guessing
Frontend infers country from browser timezone with manual provider tabs.
- *Tradeoff:* Unreliable region accuracy and weak backend pricing enforcement.

---

## 4. Technical Architecture & Implementation Details

### 4.1 Data Model, Migrations & Seeding (`Backend/billing/`)
1. **`SubscriptionPlan` Uniqueness (`Backend/billing/models.py`):**
   - Remove `unique=True` from `SubscriptionPlan.name` and add `models.UniqueConstraint(fields=['name', 'billing_cycle'], name='uniq_subscription_plan_name_cycle')`.
   - Seed plans via a data migration (idempotent `get_or_create`):
     - `free` / `monthly` (`$0.00`, `₦0.00`, `max_searches_per_day=10`, `max_cuts_per_month=5`, `max_transcriptions_per_month=5`, `monthly_credits_allowance=10`)
     - `premium` / `monthly` (`$12.00`, `₦12000.00`, `monthly_credits_allowance=100`, all feature flags `True`)
     - `premium` / `yearly` (`$96.00`, `₦96000.00`, `monthly_credits_allowance=100`, all feature flags `True`)
   - Add `'monthly_credits_allowance'` to [`SubscriptionPlanSerializer`](../../../Backend/billing/serializers.py).
2. **`Subscription` Credit Cycle Tracking & Helper (`Backend/billing/models.py` & `serializers.py`):**
   - Add `credits_reset_at = models.DateTimeField(null=True, blank=True, help_text="Next lazy monthly credit top-up timestamp")` to `Subscription`.
   - Add read-only property `is_recurring -> bool` (`self.payment_provider == self.PaymentProvider.STRIPE and bool(self.provider_subscription_id)`) exposed in `SubscriptionSerializer` (`'is_recurring'`).
   - Add `Subscription.Status.SUPERSEDED` (or mark replaced active subscriptions `CANCELLED` with `cancelled_at` on renewal/plan switch — *Builder call:* mark prior active subscriptions `CANCELLED` inside the activation transaction so each user has at most one `ACTIVE` subscription cleanly, keeping existing `Status` choices without extra enum churn).
3. **`UsageService` Period Check & Lazy Credit Replenishment (`Backend/billing/services.py`):**
   - **Active period check:** Update `UsageService.is_premium(user)` to filter `status=Subscription.Status.ACTIVE` **and** `current_period_end__gt=timezone.now()`. *(Invalidate `user_is_premium:{pk}` if no future active sub exists.)*
   - **Lazy monthly credit top-up (`ensure_monthly_credits(user)`):**
     - Inside `transaction.atomic()`, fetch active `Subscription` (`status=ACTIVE`, `current_period_end__gt=now`) with `select_for_update()`.
     - If `credits_reset_at` is set and `credits_reset_at <= now`: advance `credits_reset_at` forward in 30-day steps until `> now` (bounded by `current_period_end`), and set `db_user.credits_balance = max(db_user.credits_balance, sub.plan.monthly_credits_allowance)` (`100`, non-rollover top-up per 2A).
     - Invoke `ensure_monthly_credits(user)` safely in:
       - `BillingService.activate_subscription` (sets `credits_reset_at = period_start + timedelta(days=30)` and ensures `credits_balance >= 100`)
       - `UsageService.check_and_deduct_credits` (before checking `credits_balance < amount`)
       - `CreditsBalanceView.get` and `UserProfileView` (`/api/auth/me/`, so the frontend header/ingestion bar always shows replenished credits cleanly).

### 4.2 Cloudflare Geo-Detection & Provider Routing (`Backend/billing/geo.py`)
1. **Country Resolution Precedence:**
   1. **Local dev preview only (`settings.DEBUG=True`):** If valid 2-letter `override_country` param is supplied (`?country=NG`), return it immediately **without** saving it to `user.country_code`. Ignored completely when `DEBUG=False`.
   2. **Cloudflare edge header (`BILLING_TRUST_CLOUDFLARE_HEADERS`):** When enabled (`config('BILLING_TRUST_CLOUDFLARE_HEADERS', default=not DEBUG, cast=bool)`), read `HTTP_CF_IPCOUNTRY` (ignoring sentinel `'XX'`, `'T1'`, `'A1'`, `'A2'`). *(Deployment assumption: origin server restricts direct traffic via Cloudflare Authenticated Origin Pulls / IP allowlist so clients cannot forge `CF-*` directly against origin.)*
   3. **Cached Public IP Geo Lookup:** Resolve client IP from `HTTP_CF_CONNECTING_IP` (if Cloudflare trusted) -> `REMOTE_ADDR`. If public (non-loopback/non-RFC1918), check Django cache (`billing_geo:{ip}`, 24h TTL) -> lightweight lookup (`https://ipapi.co/{ip}/country/`, 1.5s timeout, fail-safe silent fallback on error).
   4. **Authenticated User Fallback:** `user.country_code` if valid 2-letter ISO code.
   5. **Configured Default:** `getattr(settings, 'BILLING_DEFAULT_COUNTRY', 'US')`.
2. **Persisting `user.country_code`:** On authenticated `GET /api/billing/context/`, if resolved from a real external source (Cloudflare header or public IP, never `DEBUG` override or default fallback) and `user.country_code` is blank, save it once on `User`.
3. **Strict Routing Table (`get_routing_for_country(country_code)`):**
   - `'NG'` -> `{'provider': 'paystack', 'currency': 'NGN', 'price_field': 'price_ngn', 'is_recurring': False, 'country_code': 'NG'}`
   - `country_code in AFRICAN_NON_NG_COUNTRIES` (`GH, KE, ZA, UG, TZ, RW, CI, CM, SN, ZM, MW, ET, EG, MA, DZ, TN, BJ, TG, BF, ML, NE, GM, SL, LR, NA, BW, SZ, LS, MZ, AO, CD, CG, GA, MU, SC`) -> `{'provider': 'flutterwave', 'currency': 'USD', 'price_field': 'price_usd', 'is_recurring': False, ...}`
   - All other codes -> `{'provider': 'stripe', 'currency': 'USD', 'price_field': 'price_usd', 'is_recurring': True, ...}`

### 4.3 Gateway Adapters (`Backend/billing/gateways.py`)
All 3 providers use `requests>=2.34.2` (already in [`pyproject.toml`](../../../Backend/pyproject.toml)) + stdlib `hmac`/`hashlib`, adding zero new Python packages:
- **Paystack (Fixed 30d / 365d Pass in `NGN` kobo):**
  - Initialize: `POST https://api.paystack.co/transaction/initialize` (`Bearer PAYSTACK_SECRET_KEY`, `amount = int(plan.price_ngn * 100)`, `currency='NGN'`, `reference=tx_ref`, `callback_url="{FRONTEND_URL}/pricing?billing_verify=1&provider=paystack"`, `metadata={user_id, plan_id, billing_cycle}`). Note: Do **not** pass a Paystack `plan` parameter so all local payment channels (Bank Transfer, Card, USSD, OPay) remain available.
  - Verify: `GET https://api.paystack.co/transaction/verify/{reference}` verifying `status == 'success'`, `currency == 'NGN'`, `amount >= expected_kobo`.
  - Webhook (`X-Paystack-Signature` HMAC-SHA512 over raw `request.body`): handle `charge.success` (ignoring unrelated events cleanly with `200`).
- **Flutterwave (Fixed 30d / 365d Pass in `USD`):**
  - Initialize: `POST https://api.flutterwave.com/v3/payments` (`Bearer FLUTTERWAVE_SECRET_KEY`, `tx_ref`, `amount=float(plan.price_usd)`, `currency='USD'`, `redirect_url="{FRONTEND_URL}/pricing?billing_verify=1&provider=flutterwave"`, `customer={email, name}`, `meta={user_id, plan_id, billing_cycle}`). No `payment_plan` ID passed.
  - Verify: `GET https://api.flutterwave.com/v3/transactions/{transaction_id}/verify` (or `/verify_by_reference?tx_ref={reference}` fallback) verifying `status == 'successful'`, `tx_ref == reference`, `currency == 'USD'`, `amount >= expected_amount`.
  - Webhook (`verif-hash == settings.FLUTTERWAVE_WEBHOOK_HASH` using `hmac.compare_digest`): handle `charge.completed` (and cross-verify transaction ID with Flutterwave `/verify` API before granting).
- **Stripe (Auto-Renewing Subscription in `USD` cents):**
  - Initialize: `POST https://api.stripe.com/v1/checkout/sessions` (`BasicAuth(STRIPE_SECRET_KEY, '')`), `mode='subscription'`, `customer_email=user.email`, `client_reference_id=tx_ref`, `line_items[0][price_data][currency]=usd`, `unit_amount=int(plan.price_usd * 100)`, `recurring[interval]=month|year`, `success_url="{FRONTEND_URL}/pricing?billing_verify=1&provider=stripe&session_id={CHECKOUT_SESSION_ID}"`, `cancel_url="{FRONTEND_URL}/pricing?status=cancelled"`, `metadata[user_id]`, `metadata[plan_id]`, `metadata[reference]=tx_ref`.
  - Verify: `GET https://api.stripe.com/v1/checkout/sessions/{session_id}?expand[]=subscription` checking `payment_status == 'paid'` and matching metadata `user_id`/`plan_id`.
  - Webhook (`Stripe-Signature` `t=<ts>,v1=<hmac_sha256(STRIPE_WEBHOOK_SECRET, f"{ts}.{raw_body}")>` with `300s` timestamp tolerance):
    - `checkout.session.completed`: activates initial subscription (`provider_subscription_id=sub_id`, `provider_customer_id=cus_id`, period dates from Stripe subscription if available or `30d/365d`).
    - `invoice.payment_succeeded` (`billing_reason == 'subscription_cycle'`): extends existing `Subscription.current_period_end` & resets `credits_reset_at` + records idempotent `Payment` using `invoice.id`.
    - `invoice.payment_failed`: updates `Subscription.status = Subscription.Status.PAST_DUE`.
    - `customer.subscription.deleted`: updates `Subscription.status = Subscription.Status.CANCELLED`, `cancelled_at = now`.
  - Remote Cancel (`POST /api/billing/cancel/`): calls `POST https://api.stripe.com/v1/subscriptions/{provider_subscription_id}` with `cancel_at_period_end=true` and sets local `cancelled_at = now`, preserving `status=ACTIVE` through `current_period_end`.
- **`DEBUG` Local Simulation Mode (Strictly Non-Production):**
  - Active **only** when `settings.DEBUG` is `True`, `settings.BILLING_ALLOW_SIMULATED_CHECKOUT` is `True`, and the selected provider's secret key is empty.
  - Signs payload `{user_id, plan_id, billing_cycle, provider, amount, currency, reference}` with `django.core.signing.TimestampSigner(salt='billing-sim')` (1h max age) and returns `checkout_url = "{FRONTEND_URL}/pricing?billing_verify=1&provider={provider}&reference={reference}&sim_token={token}"`.
  - `POST /api/billing/verify/` verifies the `TimestampSigner` signature only if `settings.DEBUG and settings.BILLING_ALLOW_SIMULATED_CHECKOUT`.
  - When `settings.DEBUG` is `False` and keys are missing, checkout fails closed with HTTP `503`.

### 4.4 Idempotent Activation & API Surface (`Backend/billing/views.py` & `urls.py`)
1. **`BillingService.activate_or_extend_subscription(...)` (`Backend/billing/services.py`):**
   - Runs inside `transaction.atomic()`.
   - Looks up `Payment.objects.select_for_update().filter(provider_payment_id=payment_ref).first()`. If already `SUCCEEDED`, returns `(existing_sub, False)` idempotently (no double period extension or double credit reset).
   - Otherwise, validates `plan` and `amount >= expected_amount` (`NGN` or `USD`), creates `Subscription` (or extends `max(now, active_sub.current_period_end) + term_delta` when extending an active fixed-term pass!), cancels any superseded active subscriptions, creates `Payment(status=SUCCEEDED, paid_at=now)`, ensures `credits_balance = max(user.credits_balance, 100)`, sets `credits_reset_at = now + timedelta(days=30)`, and invalidates `user_is_premium` cache.
2. **Endpoints in [`Backend/billing/urls.py`](../../../Backend/billing/urls.py):**
   - `GET /api/billing/context/` (`AllowAny`) — returns `{ country_code, provider, currency, is_recurring, simulated_mode_providers, plans }`.
   - `POST /api/billing/checkout/` (`IsAuthenticated`) — requires `request.user.is_verified` (`403` `{"detail": "Please verify your email address before upgrading."}` if unverified); validates `billing_cycle in ('monthly', 'yearly')`; ignores any client `provider`/`currency`; returns `{ checkout_url, reference, provider, currency, amount }`.
   - `POST /api/billing/verify/` (`IsAuthenticated`) — verifies `{ provider, reference, transaction_id?, session_id?, sim_token? }` bound to `request.user` (`403` if checkout metadata `user_id != str(request.user.id)`), activates/extends subscription, returns serialized `Subscription` + updated `credits_balance`.
   - `POST /api/billing/cancel/` (`IsAuthenticated`) — only applies to recurring subscriptions (`Stripe`): cancels at period end and sets `cancelled_at`; rejects non-recurring Paystack/Flutterwave passes cleanly (`400` explaining fixed-term passes don't auto-renew).
   - `POST /api/billing/webhooks/<str:provider>/` (`AllowAny`, `authentication_classes=[]`, `throttle_classes=[]`, `@csrf_exempt`).

### 4.5 Frontend `/pricing`, `proxy.ts`, & Auth Redirects
1. **Middleware & Email Verification Preservation:**
   - Remove `'/pricing'` from `PROTECTED_PREFIXES` in [`Frontend/youtube/proxy.ts`](../../../Frontend/youtube/proxy.ts#L20-L30) so logged-out guests can browse localized pricing.
   - *(Builder call on `login.tsx`:)* Update [`Frontend/youtube/pages/auth/login.tsx`](../../../Frontend/youtube/pages/auth/login.tsx#L88) to respect `router.query.from` or `router.query.next` consistently and preserve it in `POST_VERIFY_REDIRECT_KEY` during registration -> email verification -> return to `/pricing`.
2. **[`Frontend/youtube/pages/pricing/index.tsx`](../../../Frontend/youtube/pages/pricing/index.tsx):**
   - Fetch `GET /api/billing/context/` (passing `?country=` in dev if present in router query) and, when `user?.is_verified`, fetch `GET /api/billing/subscription/`.
   - **Pricing Cards:** Display localized `₦12,000` / `₦96,000` (`NGN`) or `$12` / `$96` (`USD`), and align `Free` plan bullets (`10 video searches per day`, `5 AI video cuts per month`, `5 transcriptions per month`, `10 starter AI credits`, `1 deep research report per month`) with [`UsageService`](../../../Backend/billing/services.py#L38-L44) and `Premium` (`100 AI credits / month for Extended Studio`).
   - **Option B Checkout Box:** Remove `PaymentMethodTabs`. Render the locked provider badge (`Paystack · NGN (Nigeria)` / `Flutterwave · USD` / `Stripe · USD` plus clear copy explaining Paystack/Flutterwave are 30-day / 365-day passes supporting Bank Transfer, Card, & Mobile Money, while Stripe auto-renews), and a single `"Upgrade with {ProviderName}"` button. If logged out -> redirect to `/auth/login?from=/pricing`; if unverified -> save `'/pricing'` to `POST_VERIFY_REDIRECT_KEY` and redirect to `/auth/verify-email-pending`.
   - **Callback Verification:** On load with `billing_verify=1` query params, call `POST /api/billing/verify/`, refresh `/api/auth/me/` (updating `useAuthStore` `subscription_tier` and `credits_balance`) and `/api/billing/subscription/`, clean URL params via `router.replace('/pricing')`, and toast success/error.
   - **Live Premium View:** Render active plan price/currency/cycle, provider label, renewal/expiry label (`Next renewal` vs `Cancels on` for Stripe; `Access expires on` + `"Renew / Extend pass"` CTA for Paystack/Flutterwave), and confirmation modal for `"Cancel subscription"` on recurring Stripe subscriptions.

### 4.6 Settings Keys (`Backend/myproject/settings.py`)
- `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`
- `PAYSTACK_SECRET_KEY`
- `FLUTTERWAVE_SECRET_KEY`, `FLUTTERWAVE_WEBHOOK_HASH`
- `BILLING_DEFAULT_COUNTRY` (default `'US'`)
- `BILLING_TRUST_CLOUDFLARE_HEADERS` (default `not DEBUG`)
- `BILLING_ALLOW_SIMULATED_CHECKOUT` (default `DEBUG`)

---

## 5. Verification & Testing Plan

1. **Django Automated Tests (`Backend/billing/tests.py`):**
   - `SubscriptionPlan` migration seeding (`free`, `premium/monthly`, `premium/yearly`) & `UsageService.is_premium` period-expiry boundary tests.
   - `ensure_monthly_credits`: verify Monthly & Yearly subscriptions lazily top `credits_balance` up to `100` (without rollover or overwriting balances `> 100`) and catch up cleanly across skipped 30-day intervals.
   - Geo detection (`geo.py`): Cloudflare `CF-IPCountry` trusted when enabled (`NG -> paystack/NGN`, `KE -> flutterwave/USD`, `US -> stripe/USD`), rejected when disabled, `DEBUG=False` ignores `?country=` override, localhost skips external geo IP HTTP.
   - Gateway checkout payloads (mocked HTTP): Paystack sends `NGN` kobo without `plan`, Flutterwave sends `USD` without `payment_plan`, Stripe sends `mode='subscription'` in `USD` cents; client cannot spoof `provider` or `currency`.
   - Callback `verify/` ownership check (`user_id` mismatch -> `403`), webhook signature verification (`HMAC-SHA512`, `verif-hash`, `Stripe-Signature`), duplicate `provider_payment_id` idempotency, Stripe `invoice.payment_succeeded` / `invoice.payment_failed` / `customer.subscription.deleted`, and `cancel/` behavior (`Stripe` cancels at period end; fixed-term passes reject recurring cancel cleanly).
   - `DEBUG` signed simulation round-trip end-to-end.
   - `uv run python manage.py check` & `uv run python manage.py test billing`.
2. **Frontend Checks:**
   - `cd Frontend/youtube; npx tsc --noEmit`.
   - `impeccable detect --json` on modified frontend files.
3. **Browser Flow Verification:**
   - Verify `/pricing?country=NG`, `/pricing?country=KE`, `/pricing?country=US` in local dev server with simulated checkout, return verification, credit balance sync (`10 -> 100`), Premium status card, and Stripe cancellation flow.
