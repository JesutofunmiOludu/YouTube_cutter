# Strict Geo-Routed Multi-Gateway Billing & Checkout Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wire end-to-end strict geo-routed billing checkout, return verification, webhooks, cancellation, and lazy monthly credit replenishment across Django (`Backend/billing`) and Next.js (`Frontend/youtube`).

**Architecture:** Django resolves visitor country via Cloudflare headers (`CF-IPCountry` / `CF-Connecting-IP`) or cached public IP fallback, mapping `NG` -> Paystack (`NGN`), other Africa -> Flutterwave (`USD`), and global -> Stripe (`USD`). Stripe creates auto-renewing subscriptions while Paystack/Flutterwave create 30d/365d fixed-term passes over plain `requests` + stdlib `hmac` adapters, backed by idempotent DB activation and lazy 30-day credit top-ups (`>= 100`).

**Tech Stack:** Django 6 + DRF (`requests>=2.34.2`, `hmac`, `hashlib`, `django.core.signing`), Next.js 16 + TypeScript + Zustand + Tailwind CSS.

**Spec:** [`docs/superpowers/specs/2026-11-30-geo-billing-checkout-design.md`](../specs/2026-11-30-geo-billing-checkout-design.md)

## Global Constraints

- **No New Backend Packages:** Do NOT add `stripe` or GeoIP SDKs to `Backend/pyproject.toml`; use existing `requests>=2.34.2`, Python stdlib (`hmac`, `hashlib`, `ipaddress`), and `django.core.signing.TimestampSigner`.
- **Strict Option B Routing & Locked Server Pricing:** Never render provider tabs on `/pricing`; `POST /api/billing/checkout/` ignores client `provider`/`currency`/`amount` and computes them strictly server-side from resolved `country_code` and `billing_cycle`.
- **Plan Prices & Term Durations:** `free/monthly`: `$0`, `₦0`, `10` credits; `premium/monthly`: `$12.00`, `₦12000.00`, `30d`, `100` credits/mo; `premium/yearly`: `$96.00`, `₦96000.00`, `365d`, `100` credits/mo.
- **DEBUG Fail-Closed Guard:** `?country=` override and `BILLING_ALLOW_SIMULATED_CHECKOUT` simulated checkout URLs/tokens are active ONLY when `settings.DEBUG` is `True`; production (`DEBUG=False`) ignores query overrides and returns HTTP `503` if a matched provider key is empty.
- **Verified Account Checkout Gate:** `/pricing` is publicly readable, while `POST /api/billing/checkout/` requires `IsAuthenticated` and `user.is_verified == True`.

## Review Focus

1. **Callback + Webhook Race / Refresh Idempotency:** Concurrent webhook delivery + `POST /api/billing/verify/` (or repeated page refresh) for the same transaction must record one `Payment`, grant `100` credits once, and never extend `current_period_end` twice (tested in Task 4).
2. **`DEBUG` Preview Country Leakage & Prod Bypass:** Visiting `/api/billing/context/?country=NG` in `DEBUG=True` must NOT overwrite blank `user.country_code`, and `DEBUG=False` must ignore `?country=` completely (tested in Task 2).
3. **Cross-User Verify & Spoofed Gateway Ownership:** Submitting another user's Stripe `session_id` / Paystack `reference` / `sim_token` to `POST /api/billing/verify/` must fail with `403` without upgrading the caller (tested in Task 4).
4. **Cancel-Until-Period-End & Post-Expiry Access:** Cancelled Stripe subscription (`cancelled_at != None`, `status='active'`) must keep `is_premium == True` until `current_period_end` and return `False` once `current_period_end <= now` even if previously cached (tested in Task 1).
5. **Unverified User & Guest Upgrade Redirect Loop:** Signing up or logging in after clicking Upgrade on `/pricing` (including clicking email verification) must return the user to `/pricing` rather than dropping them at `/dashboard` (tested in Task 5 & Task 6).

---

### Task 1: Schema Uniqueness Fix, Plan Seeding, Period Expiry & Lazy Monthly Credits

**Files:**
- Modify: `Backend/billing/models.py:10-119`
- Create: `Backend/billing/migrations/0004_billing_plan_constraints_and_seed.py`
- Modify: `Backend/billing/serializers.py:5-37`
- Modify: `Backend/billing/services.py:55-130`
- Modify: `Backend/billing/views.py:84-99`
- Modify: `Backend/Users/views.py:177-186`
- Test: `Backend/billing/tests.py`

**Interfaces:**
- Produces:
  - `Subscription.credits_reset_at` (`DateTimeField(null=True, blank=True)`) and `Subscription.is_recurring` property (`bool`).
  - Seeded `SubscriptionPlan` rows `(free, monthly)`, `(premium, monthly)`, `(premium, yearly)` via `UniqueConstraint(fields=['name', 'billing_cycle'], name='uniq_subscription_plan_name_cycle')`.
  - `UsageService.is_premium(user) -> bool` (checks `status=ACTIVE` and `current_period_end__gt=timezone.now()`, invalidating stale cache on expiry).
  - `UsageService.ensure_monthly_credits(user) -> int` (atomically tops up `credits_balance` to `max(balance, plan.monthly_credits_allowance)` for every elapsed 30-day cycle up to `min(now, current_period_end)`).

- [ ] **Step 1: Write failing tests in `Backend/billing/tests.py`**

Add `SubscriptionModelAndCreditsTests` testing:
- Both `SubscriptionPlan` `(name='premium', billing_cycle='monthly')` and `(name='premium', billing_cycle='yearly')` exist after migration with `₦12000.00` / `$12.00` and `₦96000.00` / `$96.00`.
- `UsageService.is_premium(user)` returns `True` when `status='active'`, `cancelled_at` is set, and `current_period_end = now + 5d`, and returns `False` once `current_period_end = now - 1s` even if `user_is_premium:{pk}` was cached `True` (bypassing cache / respecting expiry timestamp).
- `UsageService.ensure_monthly_credits(user)` on a Yearly subscription with `credits_balance=20` and `credits_reset_at = now - 35d` sets `credits_balance == 100` (not `120` or `220`) and advances `credits_reset_at` cleanly ahead of `now`; does not lower `credits_balance=150`.

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run python manage.py test billing.tests.SubscriptionModelAndCreditsTests` (in `Backend/`)
Expected: FAIL (`credits_reset_at` / `ensure_monthly_credits` / seeded plans missing).

- [ ] **Step 3: Update `Backend/billing/models.py` & create migration `0004_billing_plan_constraints_and_seed.py`**

- Remove `unique=True` on `SubscriptionPlan.name`; add `Meta.constraints = [models.UniqueConstraint(fields=['name', 'billing_cycle'], name='uniq_subscription_plan_name_cycle')]`.
- Add `credits_reset_at = models.DateTimeField(null=True, blank=True, help_text="Next lazy monthly credit top-up timestamp")` and `@property def is_recurring(self) -> bool: return self.payment_provider == self.PaymentProvider.STRIPE and bool(self.provider_subscription_id)` on `Subscription`.
- Generate schema migration (`makemigrations billing`) and add `migrations.RunPython` seeding `(free, monthly)`, `(premium, monthly)`, and `(premium, yearly)` via `update_or_create`.

- [ ] **Step 4: Update `serializers.py`, `UsageService`, `CreditsBalanceView`, and `MeView`**

- Add `'monthly_credits_allowance'` to `SubscriptionPlanSerializer` and `'is_recurring'`, `'credits_reset_at'` to `SubscriptionSerializer`.
- Update `UsageService.is_premium`: store expiry deadline with cache or query active future subs (`current_period_end__gt=timezone.now()`, caching `(True, period_end.timestamp())` so cached entries auto-expire when `time.time() >= cached_end_ts` without stale access after `current_period_end`).
- Implement `UsageService.ensure_monthly_credits(user) -> int` using `@transaction.atomic()` + `select_for_update()` (catching up `credits_reset_at += timedelta(days=30)` while `credits_reset_at <= min(now, current_period_end)` and clamping `max(credits_balance, allowance)`). Call it inside `UsageService.check_and_deduct_credits`, `CreditsBalanceView.get`, and `MeView.get_object` (on GET requests).

- [ ] **Step 5: Run tests to verify pass and commit**

Run: `cd Backend; uv run python manage.py migrate; uv run python manage.py test billing`
Expected: All `billing` tests PASS.
```bash
git add Backend/billing Backend/Users/views.py
git commit -m "feat(billing): support monthly/yearly plan constraints, expiry check, and lazy monthly credits"
```

---

### Task 2: Cloudflare Geo-Detection, Env Settings & Strict Provider Routing

**Files:**
- Modify: `Backend/myproject/settings.py:240-243`
- Create: `Backend/billing/geo.py`
- Test: `Backend/billing/tests.py`

**Interfaces:**
- Produces in `Backend/billing/geo.py`:
  - `AFRICAN_NON_NG_COUNTRIES: frozenset[str]`
  - `RoutingConfig` TypedDict/dataclass (`country_code: str`, `provider: str`, `currency: str`, `price_field: str`, `is_recurring: bool`)
  - `resolve_visitor_country(request, user=None, override_country: str | None = None) -> tuple[str, bool]` *(returns `(iso_code, from_trusted_network)`)*
  - `get_routing_for_country(country_code: str) -> RoutingConfig`
  - `maybe_persist_user_country(user, country_code: str, from_trusted_network: bool) -> None`

- [ ] **Step 1: Write failing tests (`GeoRoutingTests`) in `Backend/billing/tests.py`**

Assert:
- `get_routing_for_country('NG')` -> `provider='paystack', currency='NGN', price_field='price_ngn', is_recurring=False`
- `get_routing_for_country('KE')` and `get_routing_for_country('GH')` and `get_routing_for_country('ZA')` -> `provider='flutterwave', currency='USD', price_field='price_usd', is_recurring=False`
- `get_routing_for_country('US')` and `get_routing_for_country('GB')` -> `provider='stripe', currency='USD', is_recurring=True`
- `BILLING_TRUST_CLOUDFLARE_HEADERS=True` resolves `HTTP_CF_IPCOUNTRY='NG'`; `BILLING_TRUST_CLOUDFLARE_HEADERS=False` ignores forged `HTTP_CF_IPCOUNTRY='NG'` on loopback `127.0.0.1` (falling back to `BILLING_DEFAULT_COUNTRY='US'`).
- Public IP without `CF-IPCountry` uses `HTTP_CF_CONNECTING_IP` (when Cloudflare trusted) or `REMOTE_ADDR` via mocked `requests.get('https://ipapi.co/...')` and caches result (`billing_geo:{ip}`).
- `override_country='NG'` works when `DEBUG=True` returning `from_trusted_network=False`, does NOT modify blank `user.country_code`, and is ignored when `DEBUG=False`.

- [ ] **Step 2: Run tests to verify failure**

Run: `cd Backend; uv run python manage.py test billing.tests.GeoRoutingTests`
Expected: FAIL (`ModuleNotFoundError: No module named 'billing.geo'`).

- [ ] **Step 3: Add settings defaults & create `Backend/billing/geo.py`**

- In `Backend/myproject/settings.py`: add `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `PAYSTACK_SECRET_KEY`, `FLUTTERWAVE_SECRET_KEY`, `FLUTTERWAVE_WEBHOOK_HASH`, `BILLING_DEFAULT_COUNTRY` (`'US'`), `BILLING_TRUST_CLOUDFLARE_HEADERS` (default `not DEBUG`), `BILLING_ALLOW_SIMULATED_CHECKOUT` (default `DEBUG`).
- Implement `Backend/billing/geo.py` strictly following precedence: validated `DEBUG` override (`^[A-Z]{2}$`) -> `HTTP_CF_IPCOUNTRY` (ignoring `'XX'`, `'T1'`, `'A1'`, `'A2'`) when `BILLING_TRUST_CLOUDFLARE_HEADERS` -> cached public IP lookup (`ipaddress.ip_address(...).is_global`) via `requests.get(f'https://ipapi.co/{ip}/country/', timeout=1.5)` -> `user.country_code` -> `BILLING_DEFAULT_COUNTRY`. Never read spoofable `X-Vercel-*` or leftmost `X-Forwarded-For`.

- [ ] **Step 4: Run tests to verify pass and commit**

Run: `cd Backend; uv run python manage.py test billing`
Expected: All `billing` tests PASS.
```bash
git add Backend/myproject/settings.py Backend/billing/geo.py Backend/billing/tests.py
git commit -m "feat(billing): add Cloudflare geo-detection and strict country-to-gateway routing"
```

---

### Task 3: Payment Gateway Adapters (Paystack, Flutterwave, Stripe & Signed DEBUG Simulator)

**Files:**
- Create: `Backend/billing/gateways.py`
- Test: `Backend/billing/tests.py`

**Interfaces:**
- Consumes: `SubscriptionPlan`, `settings` keys, `RoutingConfig` (`provider`, `currency`)
- Produces in `Backend/billing/gateways.py`:
  - `GatewayConfigError(Exception)` *(raised when live keys missing in non-simulated / prod mode -> HTTP 503)*
  - `GatewayVerificationError(Exception)` *(raised on invalid signature, unpaid status, user mismatch, or amount mismatch -> HTTP 400/403)*
  - `is_simulated_mode(provider: str) -> bool`
  - `create_checkout(user, plan: SubscriptionPlan, routing: dict, reference: str, frontend_url: str) -> dict` *(returns `{checkout_url, reference, simulated}`)*
  - `verify_payment(provider: str, user, params: dict, expected_amount: Decimal, expected_currency: str) -> dict` *(returns `{provider_payment_id, plan_id, billing_cycle, amount, currency, provider_subscription_id, provider_customer_id, period_end, raw_metadata}`)*
  - `parse_webhook(provider: str, request) -> dict | None` *(returns normalized event dict `{event_type, provider_payment_id, user_id, plan_id, amount, currency, provider_subscription_id, provider_customer_id, period_end, raw}` or `None` for non-actionable events; raises `GatewayVerificationError` on invalid signature)*
  - `cancel_stripe_subscription(provider_subscription_id: str) -> dict`

- [ ] **Step 1: Write failing unit tests (`GatewayAdapterTests`) in `Backend/billing/tests.py`**

With `unittest.mock.patch('billing.gateways.requests.post/get')` assert:
- Paystack `create_checkout` sends NGN amount in kobo (`1200000` for monthly, `9600000` for yearly) and omits `plan`.
- Flutterwave `create_checkout` sends `currency='USD'`, `amount=12.0` / `96.0`, and omits `payment_plan`.
- Stripe `create_checkout` sends `mode='subscription'`, `line_items[0][price_data][currency]='usd'`, `unit_amount=1200` / `9600`, `recurring[interval]='month'` / `'year'`.
- When keys are empty & `DEBUG=True` & `BILLING_ALLOW_SIMULATED_CHECKOUT=True`, `create_checkout` returns signed `sim_token` URL and `verify_payment` rejects tampered `sim_token` or mismatched `user.id`. When `DEBUG=False` and keys empty, raises `GatewayConfigError`.
- `parse_webhook` validates `X-Paystack-Signature` (`HMAC-SHA512`), `verif-hash` (`hmac.compare_digest` + server `/verify` cross-check), and `Stripe-Signature` (`t=...,v1=...` within 300s tolerance), raising `GatewayVerificationError` on invalid signatures or expired Stripe timestamps.

- [ ] **Step 2: Run tests to verify failure**

Run: `cd Backend; uv run python manage.py test billing.tests.GatewayAdapterTests`
Expected: FAIL (`ModuleNotFoundError: No module named 'billing.gateways'`).

- [ ] **Step 3: Implement `Backend/billing/gateways.py`**

Implement Paystack, Flutterwave, Stripe, and `TimestampSigner(salt='billing-sim')` simulation adapters using `requests` + `hmac`/`hashlib`, validating server-side amount/currency and webhook timestamps strictly.

- [ ] **Step 4: Run tests to verify pass and commit**

Run: `cd Backend; uv run python manage.py test billing`
Expected: All `billing` tests PASS.
```bash
git add Backend/billing/gateways.py Backend/billing/tests.py
git commit -m "feat(billing): implement Paystack, Flutterwave, Stripe, and DEBUG simulation adapters"
```

---

### Task 4: BillingService Activation/Cancellation & Billing API Endpoints

**Files:**
- Modify: `Backend/billing/services.py`
- Modify: `Backend/billing/views.py`
- Modify: `Backend/billing/urls.py`
- Test: `Backend/billing/tests.py`

**Interfaces:**
- Consumes: `geo.py`, `gateways.py`, `SubscriptionPlan`, `Subscription`, `Payment`, `UsageService`
- Produces:
  - `BillingService.activate_or_extend_subscription(...)` *(idempotent on `Payment.provider_payment_id`, extends `max(now, active_sub.current_period_end)` for fixed passes, grants `credits_balance >= 100` & sets `credits_reset_at = now + 30d`, cancels superseded active subscriptions)*
  - `BillingService.apply_stripe_renewal(...)`, `BillingService.mark_past_due(...)`, `BillingService.mark_cancelled(...)`, `BillingService.cancel_recurring_subscription(user)`
  - Endpoints in `Backend/billing/urls.py`:
    - `GET /api/billing/context/` (`AllowAny`)
    - `POST /api/billing/checkout/` (`IsAuthenticated` + `is_verified`)
    - `POST /api/billing/verify/` (`IsAuthenticated`)
    - `POST /api/billing/cancel/` (`IsAuthenticated`)
    - `POST /api/billing/webhooks/<str:provider>/` (`AllowAny`, `authentication_classes=[]`, `throttle_classes=[]`, `@csrf_exempt`)

- [ ] **Step 1: Write failing API & idempotency tests (`BillingEndpointsTests`) in `Backend/billing/tests.py`**

Assert:
- `GET /api/billing/context/` works unauthenticated, returning localized Nigeria `paystack`/`NGN` prices for `CF-IPCountry=NG` (when Cloudflare trusted) and `stripe`/`USD` for `US`.
- `POST /api/billing/checkout/` rejects unverified user (`is_verified=False`) with `403`, ignores client spoof `{billing_cycle: 'monthly', provider: 'paystack', currency: 'NGN'}` when country resolves to `'US'` (forces `'stripe'`/`'USD'`), returns `503` if `DEBUG=False` with missing key.
- Simulated checkout round-trip (`DEBUG=True`): `checkout/` -> `verify/` -> creates 1 `Payment`, activates `Subscription`, sets `user.credits_balance == 100`, sets `credits_reset_at`. Calling `verify/` again (or firing duplicate webhook with same `provider_payment_id`) is idempotent (still 1 `Payment`, unchanged `current_period_end`, no double credit change).
- Calling `verify/` with another user's `sim_token`/session returns `403`.
- Re-purchasing an active Paystack fixed pass extends `current_period_end` from previous `current_period_end + 30d`.
- `POST /api/billing/cancel/` on Paystack pass returns `400`; on Stripe recurring sub calls `cancel_stripe_subscription`, sets `cancelled_at`, keeps `status='active'` and `is_premium == True` until period end. Stripe `invoice.payment_succeeded` extends period; `invoice.payment_failed` sets `past_due`; `customer.subscription.deleted` sets `cancelled`.

- [ ] **Step 2: Run tests to verify failure**

Run: `cd Backend; uv run python manage.py test billing.tests.BillingEndpointsTests`
Expected: FAIL (`404` / missing views and `BillingService`).

- [ ] **Step 3: Implement `BillingService` in `Backend/billing/services.py` and views/routes in `views.py` + `urls.py`**

Wire `BillingContextView`, `CheckoutView`, `VerifyPaymentView`, `CancelSubscriptionView`, and `@method_decorator(csrf_exempt, name='dispatch') WebhookView`. In `BillingContextView`, serialize plans alongside `routing`, `simulated_checkout_enabled`, and computed `display_prices`. Keep `SubscriptionView` returning active `status=ACTIVE, current_period_end__gt=now` subscription (or `{'subscription': None, 'plan': 'free'}`).

- [ ] **Step 4: Run full backend test suite + Django system check and commit**

Run: `cd Backend; uv run python manage.py check; uv run python manage.py test billing Users`
Expected: `System check identified no issues (0 silenced)` and all tests PASS.
```bash
git add Backend/billing
git commit -m "feat(billing): add geo context, checkout, verification, webhooks, and cancel APIs"
```

---

### Task 5: Public `/pricing` Edge Routing, Auth Redirect Preservation & Shared Subscription Types

**Files:**
- Create: `Frontend/youtube/utils/redirect.ts`
- Test: `Frontend/youtube/utils/__tests__/redirect.test.mjs`
- Modify: `Frontend/youtube/proxy.ts:20-31,142-161`
- Modify: `Frontend/youtube/pages/auth/login.tsx:88-98`
- Modify: `Frontend/youtube/types/index.ts:93-125`
- Modify: `Frontend/youtube/hooks/useSubscription.ts:20-38`

**Interfaces:**
- Produces:
  - `getSafeRedirectPath(raw: unknown, fallback?: string): string`
  - `SubscriptionPlan` (`monthly_credits_allowance?: number`), `Subscription` (`is_recurring?: boolean`, `credits_reset_at?: Nullable<string>`)
  - `BillingContextResponse`: `{ country_code: string; provider: PaymentProvider; currency: 'USD' | 'NGN'; is_recurring: boolean; simulated_mode: boolean; plans: SubscriptionPlan[] }`

- [ ] **Step 1: Write failing unit test for safe upgrade redirect resolution**

Create `Frontend/youtube/utils/__tests__/redirect.test.mjs` verifying:
- `getSafeRedirectPath('/pricing') === '/pricing'`
- `getSafeRedirectPath('/pricing?country=NG') === '/pricing?country=NG'`
- `getSafeRedirectPath('//evil.com') === '/dashboard'` and `getSafeRedirectPath('https://evil.com') === '/dashboard'`
- `getSafeRedirectPath(undefined, '/dashboard') === '/dashboard'`

- [ ] **Step 2: Run test to verify failure**

Run: `cd Frontend/youtube; node --experimental-strip-types --test utils/__tests__/redirect.test.mjs`
Expected: FAIL (`Cannot find module '../redirect.ts'`).

- [ ] **Step 3: Implement `redirect.ts`, update `proxy.ts`, `auth/login.tsx`, `types/index.ts`, and `useSubscription.ts`**

- Implement `getSafeRedirectPath(raw, fallback = '/dashboard')` in `Frontend/youtube/utils/redirect.ts`.
- Remove `'/pricing'` from `PROTECTED_PREFIXES` and `'/pricing/:path*'` from `config.matcher` in `Frontend/youtube/proxy.ts`.
- In `Frontend/youtube/pages/auth/login.tsx`, compute `const from = getSafeRedirectPath(router.query.from ?? router.query.next, '/dashboard')`, and preserve `from` (when `from !== '/dashboard'` and no `url`/`q` overrides) in `postVerifyRedirect` so registering & verifying email after clicking Upgrade on `/pricing` returns to `/pricing`.
- Align `FREE_CAPS` in `Frontend/youtube/hooks/useSubscription.ts` (`ai_cuts: 5`, `transcription: 5`, `search: 10`) with `Backend/billing/services.py` `FREE_LIMITS`.
- Add `BillingContextResponse`, `is_recurring`, `credits_reset_at`, and `monthly_credits_allowance` to `Frontend/youtube/types/index.ts`.

- [ ] **Step 4: Run redirect unit tests + frontend type-check and commit**

Run: `cd Frontend/youtube; node --experimental-strip-types --test utils/__tests__/redirect.test.mjs; npx tsc --noEmit`
Expected: 4/4 tests PASS, `tsc --noEmit` exits `0`.
```bash
git add Frontend/youtube/utils/redirect.ts Frontend/youtube/utils/__tests__/redirect.test.mjs Frontend/youtube/proxy.ts Frontend/youtube/pages/auth/login.tsx Frontend/youtube/types/index.ts Frontend/youtube/hooks/useSubscription.ts
git commit -m "feat(billing): open /pricing to guests, preserve upgrade auth redirect, sync billing types"
```

---

### Task 6: Option B `/pricing` Checkout, Callback Verification & Live Premium Management UI

**Files:**
- Modify: `Frontend/youtube/pages/pricing/index.tsx`

**Interfaces:**
- Consumes: `GET /api/billing/context/`, `GET /api/billing/subscription/`, `POST /api/billing/checkout/`, `POST /api/billing/verify/`, `POST /api/billing/cancel/`, `GET /api/auth/me/`, `POST_VERIFY_REDIRECT_KEY`, `useAuthStore`

- [ ] **Step 1: Wire geo billing context & aligned Free/Premium cards in `pages/pricing/index.tsx`**

- Load `GET /api/billing/context/` (forwarding `?country=` query param if present in dev), falling back cleanly with loading state and retry error banner if network fails.
- Render prices in `context.currency` (`₦12,000` / `₦96,000` when `'NGN'`, `$12` / `$96` when `'USD'`), keep **"Save 33%"**, and align Free feature bullets (`10 video searches per day`, `5 AI video cuts per month`, `5 transcriptions per month`, `10 starter AI credits`, `1 deep research report per month`) + Premium (`100 Extended AI Studio credits / month`).

- [ ] **Step 2: Replace manual 3-tab selector with Option B matched provider checkout & auth guard**

- Remove `PaymentMethodTabs`. Display the geo-matched checkout panel showing detected country, matched gateway (`Paystack`, `Flutterwave`, or `Stripe`), currency/price, and renewal vs fixed-pass notice (`30-day / 365-day pass · Cards, Bank Transfer, Mobile Money` vs `Auto-renews · Cancel anytime`).
- Clicking `"Proceed to checkout"`:
  - If `!user`: `router.push('/auth/login?from=/pricing')`
  - If `!user.is_verified`: save `'/pricing'` to `sessionStorage.getItem/setItem(POST_VERIFY_REDIRECT_KEY, '/pricing')` and `router.push('/auth/verify-email-pending')`
  - Otherwise call `POST /api/billing/checkout/` with `{ billing_cycle: billing }` (and `?country=` query param only when present in URL) and redirect browser (`window.location.assign(res.data.checkout_url)`).

- [ ] **Step 3: Implement callback verification & live `"You're on Premium"` view**

- Detect `billing_verify=1` return params (`provider`, `reference`, `session_id`, `transaction_id`, `tx_ref`, `sim_token`) once `router.isReady`: call `POST /api/billing/verify/`, refresh `GET /api/auth/me/` -> `setAuth`/`updateUser`, refetch `/api/billing/subscription/`, clear URL via `router.replace('/pricing', undefined, { shallow: true })`, and toast confirmation.
- When `isPremium`, fetch `GET /api/billing/subscription/` cleanly: display real plan price + currency + billing cycle, `payment_provider` badge, status badge (`Active` / `Cancelling`), date (`Next renewal` or `Cancels on` for Stripe; `Access expires on` for fixed-term Paystack/Flutterwave), **"Renew / Extend pass"** button for fixed passes, and confirmed **`POST /api/billing/cancel/`** modal for recurring Stripe subscriptions.

- [ ] **Step 4: Run TypeScript check, `impeccable detect`, live checks, and commit**

Run:
- `cd Frontend/youtube; npx tsc --noEmit` -> Exit code `0`
- `& "C:\Users\Laughter Oludu\.gemini\config\skills\impeccable\scripts\impeccable.cmd" detect --json "Frontend/youtube/pages/pricing/index.tsx"` -> `[]` (0 findings)
- `cd Backend; uv run python manage.py test billing Users` -> All tests PASS
- Live dev test on `http://localhost:3000/pricing?country=NG`, `?country=KE`, `?country=US` verifying simulated checkout, `/pricing` verify callback, credit update (`10 -> 100`), Premium card render, and cancel flow.
```bash
git add Frontend/youtube/pages/pricing/index.tsx
git commit -m "feat(billing): wire geo-routed checkout, verification callback, and live subscription UI"
```

---

## Self-Review Check (Completed)

- **Spec coverage:** Every section in `docs/superpowers/specs/2026-11-30-geo-billing-checkout-design.md` (`4.1`–`4.6`, `5`) is covered cleanly across Tasks 1–6.
- **No silent placeholders:** Every task specifies concrete files, interfaces, test assertions, commands, and commit messages.
- **Cross-task consistency:** `resolve_visitor_country`, `get_routing_for_country`, `UsageService.ensure_monthly_credits`, `BillingService.activate_or_extend_subscription`, `SubscriptionSerializer.is_recurring`, and `BillingContextResponse` match across backend and frontend tasks.
