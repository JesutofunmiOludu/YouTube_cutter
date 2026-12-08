# Checkout Clarity & Dev Simulation Payment Modal — Short Design

**Size:** Small change (1 boolean field on `CheckoutView`, copy clarity on `/pricing`, a `Modal` for dev-simulated payment entry, and pure validation helpers + unit tests).
**Approach Selected:** Option 1 — Keep PCI-safe hosted provider checkout for live keys, clarify `/pricing` summary copy so users expect card entry on the next screen, and add an interactive `Dev simulation` payment modal locally when gateway keys are unset.

---

## 1. Intent & Goals
Users viewing `/pricing` saw only an order summary card (*"Complete your upgrade"* → *"Upgrade with Stripe"*) with no indication of where card details are entered, and clicking upgrade in local `Dev simulation` mode silently approved without any simulated payment form.

### Goals
- Clarify the `/pricing` summary card and `"Renew / Extend pass"` copy so users clearly know card / local payment entry happens on the secure provider step next (or in the local test form during `Dev simulation`).
- Expose `simulated: bool` on `POST /api/billing/checkout/` (`CheckoutView`) directly from `create_checkout(...)`.
- When `simulated === true`, open an accessible **`Dev simulation` Checkout Modal** on `/pricing` (for both new upgrades and fixed-term pass extensions) so developers/reviewers can fill or one-click prefill test Card / Bank Transfer / Mobile Money details, simulate payment success (`window.location.assign(checkoutUrl)`) or payment failure, or cancel safely.
- When `simulated === false` (real Paystack, Flutterwave, or Stripe keys configured), preserve direct redirect (`window.location.assign(checkoutUrl)`) to the provider's hosted checkout page without any behavioral change.

### Non-Goals / Anti-Goals
- Never transmit or store raw card numbers, CVVs, or expiries in any API request (`POST /api/billing/checkout/` or `POST /api/billing/verify/`).
- No third-party gateway frontend SDKs (`@stripe/stripe-js`, Paystack Inline, Flutterwave Inline) or DB migrations.
- No bypass of `TimestampSigner` verification (`VerifyPaymentView` still verifies server-issued `sim_token` or real gateway API state).

---

## 2. Architecture & Changes

### Backend (`Backend/billing/views.py`, `Backend/billing/tests.py`)
1. **`CheckoutView.post`:** Include `'simulated': bool(checkout.get('simulated'))` in the `200 OK` response payload (`checkout_url`, `reference`, `provider`, `currency`, `amount`, `simulated`).
2. **Tests (`Backend/billing/tests.py`):** Assert `simulated` is `True` when simulated checkout runs and `False` when live gateway checkout mocks/keys run.

### Frontend (`Frontend/youtube/`)
1. **Validation & test-card helper (`Frontend/youtube/utils/simulatedCheckout.ts` + `__tests__/simulatedCheckout.test.mjs`):**
   - Supported simulator methods by provider (`stripe`: `['card']`; `paystack`: `['card', 'bank_transfer']`; `flutterwave`: `['card', 'mobile_money']`).
   - Client-side format validators for simulated inputs (16-digit Luhn/length check on card number, valid `MM/YY` future expiry, 3–4 digit CVC, non-empty cardholder name; phone/network check for mobile money; test transfer confirmation for bank transfer) plus safe formatting helpers and one-click sample test-card presets (strictly client-side test fixtures).
2. **`Frontend/youtube/pages/pricing/index.tsx`:**
   - Update `MatchedCheckoutCard` CTA to `"Continue to ${providerName} checkout"` and update caption below CTA to state clearly whether the next step opens the provider's secure payment page (live) or the local `Dev simulation` payment form.
   - Store `pendingSimulatedCheckout` in `PricingPage` state when `CheckoutView` returns `simulated === true`, and render `<SimulatedCheckoutModal>` above both the `isPremium` (`Renew / Extend pass`) and Free/Guest return branches so both initial upgrades and renewals show it.
   - Inside `<SimulatedCheckoutModal>`:
     - Header badge `Dev simulation` + provider label + billed amount (`$12.00 USD` / `₦12,000 NGN`) + reference.
     - Payment method selector (when provider supports multiple), "Fill test details" button, validated inputs, explicit banner noting test data never leaves the browser, **"Pay `<amount>` (Simulate success)"**, **"Simulate declined payment"**, and **"Cancel"**.
     - Submitting simulated success runs `window.location.assign(pendingSimulatedCheckout.checkoutUrl)` to complete the existing `TimestampSigner` verification loop.

---

## 3. Verification Plan
- **Backend:** `cd Backend; uv run python manage.py check; uv run python manage.py test`
- **Frontend:** `cd Frontend/youtube; npx tsc --noEmit` + Node unit tests including `utils/__tests__/simulatedCheckout.test.mjs`.
