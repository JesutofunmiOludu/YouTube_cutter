# Developer Handover Note — ClipMide (YouTube Cutter / VidMind AI)

**Last Updated:** December 10, 2026  
**Project:** ClipMide — AI-powered YouTube video cutting, transcription, chat, and deep research platform  
**Repo:** `c:\Users\Laughter Oludu\Documents\GitHub\YouTube_cutter`  
**Current Branch:** `main` (`1019d1c`; 1 local commit ahead of `origin/main` `fd74824`. `feat/simulated-checkout` is fully merged and pushed via `main`)

---

## 1. Tech Stack & Runtime

| Layer | Technology |
|-------|------------|
| Frontend | Next.js 16 (Pages Router), React 19, TypeScript, TailwindCSS v4, TanStack React Query |
| State | Zustand (`auth.store.ts` persisted to `localStorage` + `vidmind_access_token` cookie) |
| HTTP Client | Axios (`Frontend/youtube/components/utils/apiClient.ts`) with JWT auto-refresh + 429 toast |
| Backend | Django 5, Django REST Framework (DRF), `custom_exception_handler` error envelope |
| Auth | Simple JWT (`access` = 60m, `refresh` = 7d, `token_blacklist`) + Google OAuth + HMAC email verification |
| AI / Video | Google Gemini API (`Backend/chat/gemini_service.py`), YouTube Data API v3 |
| Billing | Geo-routed `Paystack` (NG/NGN), `Flutterwave` (Africa/USD), `Stripe` (Global/USD) + `DEBUG` checkout simulator |
| DB | PostgreSQL 18 locally (database `Clipmide`, configured via `DATABASE_URL`); falls back to SQLite (`Backend/db.sqlite3`) when `DATABASE_URL` is unset |
| Tooling | `uv` (Python), `npm` / `node --experimental-strip-types --test` (Frontend unit tests) |

---

## 2. Running Locally

### Backend
```powershell
cd c:\Users\Laughter Oludu\Documents\GitHub\YouTube_cutter\Backend
uv run python manage.py migrate
uv run python manage.py runserver 8000
```
- API root: `http://localhost:8000`
- Requires PostgreSQL running first (local Windows service `postgresql-x64-18`, port `5432`; versions 13/14/16 also run on 5433/5434/5435).
- Local emails (`EMAIL_BACKEND = console.EmailBackend`) print verification URLs directly to the Django terminal.

### Frontend
```powershell
cd c:\Users\Laughter Oludu\Documents\GitHub\YouTube_cutter\Frontend\youtube
npm run dev
```
- App root: `http://localhost:3000` (`dev.mjs` normalizes Windows NTFS path casing before spawning Next.js).
- If you see old UI behavior after pulling/switching branches, restart `npm run dev` cleanly so Next.js doesn't serve stale chunks.

### Test & Typecheck Commands
```powershell
# Backend (from Backend/)
uv run python manage.py check
uv run python manage.py test

# Frontend (from Frontend/youtube/)
npx tsc --noEmit
node --experimental-strip-types --test utils/__tests__/simulatedCheckout.test.mjs utils/__tests__/logout.test.mjs utils/__tests__/accountDeletion.test.mjs utils/__tests__/authErrors.test.mjs utils/__tests__/redirect.test.mjs utils/__tests__/videoType.test.mjs utils/__tests__/researchExport.test.mjs
```

---

## 3. Environment Variables

### Backend — `Backend/.env`
- Core / AI: `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS` (supports `3000` & `3001`), `FRONTEND_URL` (`http://localhost:3000` in dev), `YOUTUBE_API_KEY`, `GEMINI_AI_API`, `GOOGLE_OAUTH_CLIENT_ID`
- Database: `DATABASE_URL=postgres://postgres:<password>@localhost:5432/Clipmide` (database name is case-sensitive: capital `C`; URL-encode special password characters, e.g. `@` -> `%40`). `Backend/.env` is git-ignored. Unset = SQLite fallback.
- Billing & Geo Routing ([Backend/myproject/settings.py](Backend/myproject/settings.py)):
  - `PAYSTACK_SECRET_KEY` (currently unset locally)
  - `FLUTTERWAVE_SECRET_KEY`, `FLUTTERWAVE_WEBHOOK_HASH` (currently unset locally)
  - `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` (currently unset locally)
  - `BILLING_DEFAULT_COUNTRY` (default `US`)
  - `BILLING_TRUST_CLOUDFLARE_HEADERS` (defaults to `not DEBUG`; trusts `HTTP_CF_IPCOUNTRY` & `HTTP_CF_CONNECTING_IP` in prod)
  - `BILLING_ALLOW_SIMULATED_CHECKOUT` (defaults to `DEBUG`; active locally when gateway keys are unset)

### Frontend — `Frontend/youtube/.env.local`
Already exists locally with:
```env
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_GOOGLE_CLIENT_ID=<google-oauth-client-id>
```

---

## 4. Current Git State & What Was Built

### On `main` (pushed to `origin/main` through `fd74824`)
1. **Geo-Routed Billing Checkout & Credits (`7b5c52f`):**
   - Server resolves visitor country (`Backend/billing/geo.py`) and enforces regional providers (`NG` → `Paystack` `NGN` `₦12,000/mo` / `₦96,000/yr`; other Africa → `Flutterwave` `USD` `$12/mo` / `$96/yr`; global → `Stripe` `USD` `$12/mo` / `$96/yr`).
   - Hybrid billing model: Stripe creates recurring subscriptions (`mode='subscription'`, 1-click cancel at period end); Paystack & Flutterwave create fixed 30d/365d passes with manual `Renew / Extend pass` UI and cross-provider switching notice.
   - Lazy `100` monthly AI credit replenishment (`UsageService.ensure_monthly_credits`), HMAC-signed `TimestampSigner` dev checkout simulator, idempotent verification/webhook handlers, guest-accessible `/pricing` (`proxy.ts`), and `?next=` login redirect preservation (`utils/redirect.ts`).
2. **Registration & Auth Error Fixes (`351c6ac`):**
   - Added `authentication_classes = ()` to `RegisterView`, `VerifyEmailView`, and `GoogleSocialAuthView` so stale browser `Bearer` tokens don't cause `401 Unauthorized` on public auth endpoints.
   - Excluded public credential-less `/auth/` routes from attaching `Authorization` headers (`utils/authErrors.ts` `isPublicAuthRequest` + `apiClient.ts`), fixed `getApiErrorMessage` string vs object `error` handling, mapped DRF `custom_exception_handler` `details` in `pages/auth/login.tsx`, synced `mode=register` toggle after Next hydration, and fixed `useGoogleAuth.ts`, `verify-email`, and `verify-email-pending` error display.
3. **Permanent Delete Account (`e7f0c61..79ca1cb`):**
   - Exposed `has_password` (`user_has_password()` checks `bool(user.password) and user.has_usable_password()` so both `set_unusable_password()` and legacy `password == ""` Google accounts report `False`) on `/api/auth/me/`, and updated `GoogleSocialAuthView` to call `set_unusable_password()` for newly created Google users.
   - Added `POST /api/auth/delete-account/` (`Backend/Users/views.py`) using `transaction.atomic()` + `select_for_update()`: blocks unexpired non-free `ACTIVE`/`TRIALING` subscriptions with `409 Conflict` (`active_subscription`), validates `"DELETE"` + conditional `current_password`, deletes SimpleJWT `OutstandingToken` rows, deletes `User`, and removes verified `CUTS_DIR` files + invalidates premium cache on `transaction.on_commit`.
   - Wired `DangerZoneSection` in `Frontend/youtube/pages/settings/index.tsx` with live `/billing/subscription/` + `/auth/me/` loading, active-subscription block notice + `/pricing` link, and confirmation modal.
4. **Sidebar Profile & Unified Logout (`220a2d7`):**
   - Added unified `performLogout` + `getSidebarProfileDisplay` (`Frontend/youtube/utils/logout.ts`) shared by `Sidebar` and `Topbar` via `AppShell.tsx`: best-effort `POST /api/auth/logout/` refresh-token revocation, `queryClient.clear()`, `clearAuth()`, and `clientReplace('/auth/login')`.
   - Removed `'Alex Rivers'` and `'https://i.pravatar.cc/150?u=alex'` fallbacks in `Sidebar.tsx`, and linked the expanded Sidebar user card to `/settings` separately from the Sign-out button.

### Simulated Checkout (`433deaf..fd74824`, merged into `main` and pushed)
5. **Checkout Copy Clarity & Dev Simulation Payment Modal (`5c132e3`, `fd74824`):**
   - `POST /api/billing/checkout/` (`CheckoutView`) now returns `'simulated': bool(checkout.get('simulated'))`.
   - Updated `/pricing` checkout summary and renewal captions to clarify where card/payment entry happens.
   - Added `Frontend/youtube/utils/simulatedCheckout.ts` (+ unit tests) and `<SimulatedCheckoutModal>` in `Frontend/youtube/pages/pricing/index.tsx` (rendered for both guest/free upgrades and `isPremium` fixed-term pass renewals): when `simulated === true`, opens a browser-only test payment modal (`Card`, `Bank Transfer` for Paystack, `Mobile Money` for Flutterwave, `"Fill test details"`, `"Simulate decline"`, `"Cancel"`, and `"Pay ..."` redirecting to the signed server `checkout_url`). Live gateway keys (`simulated === false`) continue redirecting directly to Stripe/Paystack/Flutterwave hosted checkout pages.
6. **PostgreSQL Migration (`1019d1c`, local commit, NOT YET PUSHED):**
   - `Backend/myproject/settings.py` builds `DATABASES` with `dj_database_url.parse(config('DATABASE_URL', default=<sqlite url>), conn_max_age=600)`. Note: `dj_database_url.config()` only reads real OS env vars, not `.env`, so it must go through `decouple`. SQLite fallback keeps the 30s busy timeout.
   - Added deps `psycopg[binary]` and `dj-database-url` (`pyproject.toml`, `uv.lock`); works on Python 3.14.
   - Local SQLite data was moved into Postgres `Clipmide` via `dumpdata` / `loaddata` (176,021 objects; per-model row counts matched). Browser sessions were intentionally excluded (log in again). Seeded `SubscriptionPlan` rows from migration `0004` were deleted in Postgres first because they clashed on the unique `(name, billing_cycle)` constraint with the SQLite plan IDs. Serial sequences were reset with `sqlsequencereset`.
   - Gotcha: `loaddata` of ~173k transcript segments took ~2 hours on this machine. Stop any running backend before loading data, otherwise it writes to the same DB.
   - Untracked safety copy `Backend/db.sqlite3.bak-20261210` exists (do NOT commit; delete once Postgres is trusted).

---

## 5. Key API Endpoints

| Method | Endpoint | Notes |
|--------|----------|-------|
| POST | `/api/auth/register/` | Create account, dispatches verification email |
| POST | `/api/auth/login/` | Email/password login → JWT pair + user |
| POST | `/api/auth/refresh/` | Refresh access token |
| POST | `/api/auth/logout/` | Blacklists submitted `refresh` token |
| GET/PATCH | `/api/auth/me/` | Profile (includes `has_password`, `subscription_tier`, triggers lazy credits) |
| POST | `/api/auth/delete-account/` | Permanent deletion (`409` if unexpired paid sub active) |
| POST | `/api/auth/verify-email/` | Email token verification |
| POST | `/api/auth/social/google/` | Google OAuth access token login/signup |
| GET | `/api/billing/plans/` | Public plan catalog (`0004` seeded plans) |
| GET | `/api/billing/context/` | Geo-routed provider, currency, `simulated_mode`, plans (`?country=XX` in `DEBUG`) |
| POST | `/api/billing/checkout/` | Creates checkout URL + `simulated` flag (verified user required) |
| POST | `/api/billing/verify/` | Verifies gateway / signed `sim_token` callback |
| POST | `/api/billing/cancel/` | Cancels Stripe auto-renewal at period end |
| GET | `/api/billing/subscription/` | Active unexpired subscription or `{ subscription: null, plan: 'free' }` |
| GET | `/api/billing/credits/` | Current AI credits balance + monthly allowance |
| POST | `/api/billing/webhooks/<provider>/` | `paystack`, `flutterwave`, `stripe` verified webhook handler |

---

## 6. Verification Baseline (Observed on `main` `1019d1c`, PostgreSQL)
- **Backend:** `uv run python manage.py check` (`0` issues) & `uv run python manage.py test` -> `79` tests passing (`OK`) against Postgres.
- **Frontend:** `npx tsc --noEmit` (exit `0`) & Node unit tests (`simulatedCheckout`, `logout`, `accountDeletion`, `authErrors`, `redirect`, `videoType`, `researchExport`) → `24/24` passing.
- **Geo routing (API-level, dev):** `/api/billing/context/?country=NG` -> `paystack`/`NGN`, `KE` -> `flutterwave`/`USD`, `US` -> `stripe`/`USD`, all with `simulated_mode: true`; `/pricing` returns `200`.
- **Not yet done (simulated-checkout work):**
  - Independent whole-branch final code review (`Whole-Branch Final Reviewer` hit `429 RESOURCE_EXHAUSTED` quota limit before running).
  - Live Chrome browser walkthrough (`chrome_devtools` MCP was not connected).

---

## 7. Outstanding Work & Next Steps

1. **Push `1019d1c` (Postgres) to `origin/main`**, and optionally walk through the simulated checkout modal in a real browser on `http://localhost:3000/pricing?country=NG`, `?country=KE`, `?country=US` (only API-level routing has been verified so far).
2. **Gateway Registration & Production Deploy:**
   - Register merchant accounts on **Stripe**, **Paystack**, and **Flutterwave**, populate `Backend/.env` (or prod env vars), and configure webhook URLs (`/api/billing/webhooks/paystack/`, `/api/billing/webhooks/flutterwave/`, `/api/billing/webhooks/stripe/`).
   - Production DB: provision managed PostgreSQL, set `DATABASE_URL` in prod env, run `python manage.py migrate` (local dev already runs on Postgres).
3. **Pre-existing UI TODOs / Polish (deferred, out of prior scope):**
   - `Frontend/youtube/pages/settings/index.tsx`: `ProfileSection`, `SecuritySection`, and `SubscriptionSection` still use local `TODO` stubs (only `DangerZoneSection` is wired to live APIs).
   - Deferred minors from delete-account review: close/reset Settings delete modal before `clearAuth()` on `200`, and wrap `SubscriptionView.get_object()` consistently with `TRIALING` / `free` exclusions if those subscription types are added later.
   - Older workspace items if still present: check `VideoPlayer.tsx` / `workspace/[uservideoId]/index.tsx` research matching & mock cleanup, and reconnect Chrome remote debugging (`chrome://inspect/#remote-debugging`) if using the browser automation agent.
   - Delete `Backend/db.sqlite3.bak-20261210` once Postgres is trusted.
