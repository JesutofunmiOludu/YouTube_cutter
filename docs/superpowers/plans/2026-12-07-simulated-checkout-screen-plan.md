# Checkout Clarity & Dev Simulation Payment Modal Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Return `simulated: bool` from `POST /api/billing/checkout/`, clarify `/pricing` checkout copy so users know card/payment entry happens on the next screen, and open a local `Dev simulation` payment modal (for both new upgrades and fixed-term pass renewals) whenever `simulated === true`.

**Architecture:** `CheckoutView` surfaces the existing `checkout['simulated']` boolean without changing live hosted-checkout redirects. On `/pricing`, when `simulated` is `true`, `handleCheckout` opens an accessible `Modal` backed by pure validation/preset helpers in `Frontend/youtube/utils/simulatedCheckout.ts`; live mode (`simulated === false`) still immediately executes `window.location.assign(checkoutUrl)`.

**Tech Stack:** Django 5 / DRF (`Backend/billing`), Next.js Pages Router / React 19 / TypeScript / Tailwind (`Frontend/youtube`), Node built-in test runner (`--experimental-strip-types`).

**Spec:** [2026-12-07-simulated-checkout-screen-design.md](../specs/2026-12-07-simulated-checkout-screen-design.md)

## Global Constraints
- Never send simulated card number, expiry, CVC, phone, or bank details to `/api/billing/checkout/`, `/api/billing/verify/`, or any server endpoint.
- No new npm or Python dependencies, no third-party gateway SDKs, and no DB migrations.
- Live gateway mode (`simulated === false`) must keep redirecting straight to the provider's hosted `checkout_url`.
- Must preserve `TimestampSigner` verification (`VerifyPaymentView`) for simulated success callbacks.

## Review Focus
- **Early return in `PricingPage` (`isPremium === true`):** `PremiumSubscriptionView` renders before the non-premium JSX (`pages/pricing/index.tsx:1194`); `<SimulatedCheckoutModal>` must render in both states so `"Renew / Extend pass"` works in `Dev simulation` too.
- **No card data leaks:** Clicking simulated Pay must only navigate to `pendingSimulatedCheckout.checkoutUrl` (never include card fields in query params, body, or error logs).
- **Method-specific validation & state cleanup:** Switching between `Card`, `Bank Transfer` (`paystack`), and `Mobile Money` (`flutterwave`) clears prior field/decline errors; past `MM/YY` dates and bad card lengths/Luhn fail clearly; `"Fill test details"` populates valid inputs and clears errors.
- **Live vs simulated branch behavior:** When `CheckoutView` returns `simulated: false`, `handleCheckout` skips the modal and calls `window.location.assign(checkoutUrl)` immediately.
- **Decline & Cancel resilience:** `"Simulate declined payment"` displays an inline decline message inside the modal without navigating or mutating subscription state; `"Cancel"` / modal close resets `pendingSimulatedCheckout` and leaves `isUpgrading` false.

---

### Task 1: Expose `simulated` Flag on `CheckoutView`

**Files:**
- Modify: `Backend/billing/views.py:274-281`
- Test: `Backend/billing/tests.py:1666-1715`

**Interfaces:**
- Consumes: `create_checkout(...) -> {'checkout_url': str, 'reference': str, 'simulated': bool}` (`Backend/billing/gateways.py`)
- Produces: `POST /api/billing/checkout/` response key `'simulated': bool`

- [ ] **Step 1: Write failing assertions in `Backend/billing/tests.py`**

Extend `test_checkout_enforces_verified_user_and_server_routing` (`~line 1682`) and add a mocked-live Stripe `create_checkout` assertion (`@override_settings(DEBUG=False, STRIPE_SECRET_KEY='sk_test_stripe')` + `@patch('billing.gateways.requests.post')`) verifying:
- `resp_spoof.data['simulated']` is `True` in dev simulated mode.
- `resp_live.data['simulated']` is `False` when a live gateway key is active.

- [ ] **Step 2: Run targeted billing checkout test to verify it fails**

Run: `cd Backend; uv run python manage.py test billing.tests` (filtering the `CheckoutView` test class)
Expected: FAIL with `KeyError: 'simulated'`.

- [ ] **Step 3: Update `CheckoutView.post` in `Backend/billing/views.py:274-280`**

Include `'simulated': bool(checkout.get('simulated'))` in the returned `Response` dictionary.

- [ ] **Step 4: Run billing tests to verify they pass**

Run: `cd Backend; uv run python manage.py check; uv run python manage.py test billing`
Expected: System check `0` issues; all `billing` tests PASS.

---

### Task 2: Pure Simulated Checkout Helpers, Copy Updates & `SimulatedCheckoutModal` on `/pricing`

**Files:**
- Create: `Frontend/youtube/utils/simulatedCheckout.ts`
- Test: `Frontend/youtube/utils/__tests__/simulatedCheckout.test.mjs`
- Modify: `Frontend/youtube/pages/pricing/index.tsx:358-456, 735-855, 1109-1230`

**Interfaces:**
- Consumes:
  - `POST /api/billing/checkout/` (`{ checkout_url, reference, provider, currency, amount, simulated }`)
  - Existing `Modal` (`@components/ui/Modal`), `Input` (`@components/ui/Input`), `Button`, `Badge`
- Produces:
  - `getSimulatedMethodsForProvider(provider: PaymentProvider): SimulatedMethod[]`
  - `getSimulatedTestPreset(provider: PaymentProvider, method: SimulatedMethod): SimulatedFormValues`
  - `formatCardNumberInput(raw: string): string` & `formatExpiryInput(raw: string): string`
  - `validateSimulatedCheckoutForm(method: SimulatedMethod, values: SimulatedFormValues, nowDate?: Date): Record<string, string>`
  - Updated `MatchedCheckoutCard`, `PremiumSubscriptionView`, and `<SimulatedCheckoutModal>` rendered for both guest/free upgrades and `isPremium` renewals on `/pricing`.

- [ ] **Step 1: Write failing unit tests in `Frontend/youtube/utils/__tests__/simulatedCheckout.test.mjs`**

Test:
- `getSimulatedMethodsForProvider` returns `['card']` for `'stripe'`, `['card', 'bank_transfer']` for `'paystack'`, and `['card', 'mobile_money']` for `'flutterwave'`.
- `getSimulatedTestPreset` produces valid values that pass `validateSimulatedCheckoutForm` for every provider + method combination.
- `formatCardNumberInput` groups digits in blocks of 4 up to 16 digits; `formatExpiryInput` formats `MM/YY`.
- `validateSimulatedCheckoutForm` rejects empty name, invalid Luhn / short card number, expired `MM/YY`, invalid month (`13/28`), invalid CVC, empty mobile money phone (`< 7` digits), and unconfirmed bank transfer; accepts valid inputs.

- [ ] **Step 2: Run unit test to verify it fails**

Run: `cd Frontend/youtube; node --experimental-strip-types --test utils/__tests__/simulatedCheckout.test.mjs`
Expected: FAIL (`ERR_MODULE_NOT_FOUND`).

- [ ] **Step 3: Implement `Frontend/youtube/utils/simulatedCheckout.ts`**

Implement `SimulatedMethod`, `SimulatedFormValues`, `getSimulatedMethodsForProvider`, `getSimulatedTestPreset`, `formatCardNumberInput`, `formatExpiryInput`, and `validateSimulatedCheckoutForm` (Luhn check + current month/year boundary check).

- [ ] **Step 4: Run `simulatedCheckout` unit test to verify it passes**

Run: `cd Frontend/youtube; node --experimental-strip-types --test utils/__tests__/simulatedCheckout.test.mjs`
Expected: All assertions PASS.

- [ ] **Step 5: Update `Frontend/youtube/pages/pricing/index.tsx`**

- Update `MatchedCheckoutCard` button copy (`"Continue to ${providerName} checkout"`) and clarify the footnote directly beneath CTA for live vs `simulatedMode`.
- Update `PremiumSubscriptionView` renewal caption when `simulatedMode` is true so users expect the local test payment modal cleanly.
- Track `pendingSimulatedCheckout` state in `PricingPage`:
  - In `handleCheckout(cycle)`: when `res.data.simulated` is `true`, set `pendingSimulatedCheckout`, call `setIsUpgrading(false)`, and open `<SimulatedCheckoutModal>` without redirecting yet; otherwise keep `toast.success('Redirecting to checkout…')` + `window.location.assign(checkoutUrl)`.
- Implement `<SimulatedCheckoutModal>`:
  - Displays `Dev simulation` badge, provider label, billed amount/cycle, reference, optional provider method tabs, explicit browser-only test notice, `"Fill test details"` button, validated inputs, `"Simulate declined payment"` error preview button, `"Cancel"`, and `"Pay <amount> (Test)"` (which navigates to `pendingSimulatedCheckout.checkoutUrl` using `window.location.assign`).
  - Render `<SimulatedCheckoutModal>` in a shared JSX element returned alongside **both** `if (isPremium)` and the standard pricing view so initial upgrades and renewals both display it.

- [ ] **Step 6: Run full verification suites**

Run:
- `cd Backend; uv run python manage.py check; uv run python manage.py test`
- `cd Frontend/youtube; npx tsc --noEmit; node --experimental-strip-types --test utils/__tests__/simulatedCheckout.test.mjs utils/__tests__/logout.test.mjs utils/__tests__/accountDeletion.test.mjs utils/__tests__/authErrors.test.mjs utils/__tests__/redirect.test.mjs utils/__tests__/videoType.test.mjs utils/__tests__/researchExport.test.mjs`
Expected: Backend exits `0` with all tests OK; Frontend `tsc` exits `0` and all unit tests pass.
