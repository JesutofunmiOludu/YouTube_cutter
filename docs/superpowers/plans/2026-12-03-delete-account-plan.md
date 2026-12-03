# Delete Account Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` (recommended) or `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enable permanent account deletion in Settings → Danger zone, gated on having no unexpired paid subscription and confirmed via `"DELETE"` plus current password when a usable password exists (handling Google OAuth accounts cleanly).

**Architecture:** Expose `has_password` on `/api/auth/me/`, add `POST /api/auth/delete-account/` inside `transaction.atomic()` with `select_for_update()` to block active paid plans (`409`), clean `OutstandingToken` rows and local `CUTS_DIR` files safely on commit, and replace the stubbed `DangerZoneSection` in `Frontend/youtube/pages/settings/index.tsx` with a live subscription check and confirmation modal.

**Tech Stack:** Django 5 / DRF / SimpleJWT (`token_blacklist`), Next.js Pages Router / React 19 / TypeScript / Tailwind, Node built-in test runner (`--experimental-strip-types`).

**Spec:** [2026-12-03-delete-account-design.md](../specs/2026-12-03-delete-account-design.md)

## Global Constraints
- Permanent immediate deletion only — no DB migrations or soft-delete `deleted_at` columns.
- Use `POST /api/auth/delete-account/` (never an HTTP `DELETE` body).
- Unexpired active/trialing non-free subscriptions (`current_period_end > now`) block deletion with `409 Conflict` (`code: "active_subscription"`).
- Confirmation requires exact `"DELETE"` plus `current_password` when `user_has_password(user)` is `True`; Google-only users (`password == ""` or unusable `!`) confirm with `"DELETE"` only.
- Leave unrelated `ProfileSection`, `SecuritySection`, and `SubscriptionSection` stubs in `Frontend/youtube/pages/settings/index.tsx` untouched.

## Review Focus
- **Legacy Google OAuth empty password (`password == ""`):** Django's `has_usable_password()` returns `True` for `""` — `user_has_password(user)` must check `bool(user.password) and user.has_usable_password()`, otherwise existing Google sign-in users are locked out of deleting their account.
- **Hybrid email+Google accounts:** A user who registered with a password and later logged in via Google retains their password (`has_password == True`) and must still provide `current_password`.
- **Stripe subscription with `cancelled_at` set before period end:** Cancelling turns off auto-renewal only; `status='active'` with `current_period_end > now` still blocks deletion (`409`) until `current_period_end` passes.
- **UI fetch failure / concurrent checkout:** If `GET /api/billing/subscription/` fails in `DangerZoneSection`, keep deletion disabled with a retry banner; on the backend, lock `User` and `Subscription` with `select_for_update()` inside `transaction.atomic()`.
- **File traversal & orphan JWT rows:** Only remove files strictly inside `settings.CUTS_DIR` matched to the deleted user's `UserVideo`/`VideoCut` IDs (after `on_commit`), never another user's files; delete `OutstandingToken` rows for the user before `user.delete()` because SimpleJWT uses `SET_NULL`.

---

### Task 1: Backend Delete Account Endpoint, Token/Media Cleanup & Google OAuth Password Fix

**Files:**
- Modify: `Backend/Users/serializers.py:38-85`
- Modify: `Backend/Users/views.py:180-360`
- Modify: `Backend/Users/urls.py:1-23`
- Test: `Backend/Users/tests.py`

**Interfaces:**
- Produces:
  - `user_has_password(user) -> bool` (shared helper in `Users/serializers.py`)
  - `UserProfileSerializer.has_password: bool` (`GET /api/auth/me/`, login/register/verify/google auth `user` payload)
  - `DeleteAccountSerializer(confirmation: str, current_password?: str)`
  - `POST /api/auth/delete-account/` (`DeleteAccountView`, returns `200 {"message": "Account deleted successfully."}`, `400` validation errors, or `409 {"error": {"code": "active_subscription", "message": ...}, "current_period_end": str, "is_recurring": bool, "cancelled_at": str | None, "payment_provider": str}`)

- [ ] **Step 1: Write failing tests in `Backend/Users/tests.py`**

Add `DeleteAccountViewTest` covering all spec & Review Focus cases:
- `test_free_email_user_deletes_account_cleans_tokens_and_cut_files`: creates user + `UserVideo` + `VideoCut` with temp `CUTS_DIR` file + another user's file + `OutstandingToken`; `POST /api/auth/delete-account/` with `{"confirmation": "DELETE", "current_password": "SecurePass123!"}` returns `200`, removes `User`, `UserVideo`, `OutstandingToken`, and this user's cut file while keeping the other user's cut file.
- `test_google_unusable_and_empty_password_users_delete_without_password`: tests both `set_unusable_password()` and legacy `password=""` Google users (`SocialAuth(provider='google')`) report `has_password == False` on `/api/auth/me/` and delete cleanly with `{"confirmation": "DELETE"}`.
- `test_hybrid_google_and_password_user_still_requires_password`: user with usable password + Google `SocialAuth` reports `has_password == True`, fails `400` without `current_password`, succeeds `200` with valid `current_password`.
- `test_google_signup_sets_unusable_password`: mocking `http_requests.get` on `POST /api/auth/social/google/` creates user with `has_password == False` (`not user.has_usable_password()`).
- `test_wrong_confirmation_or_wrong_password_returns_400`: rejects `"delete"` (or missing) and wrong `current_password`.
- `test_active_unexpired_paid_subscriptions_block_deletion_with_409`: blocks active recurring Stripe sub, cancelled-at-period-end Stripe sub (`cancelled_at` set, `current_period_end > now`), and active Paystack pass (`409`, `error.code == "active_subscription"`), while allowing deletion once `current_period_end < now` or on a `free` plan.

- [ ] **Step 2: Run `Users` tests to verify they fail**

Run: `cd Backend; uv run python manage.py test Users`
Expected: FAIL (`404` on `/api/auth/delete-account/` and missing `has_password`).

- [ ] **Step 3: Update `Backend/Users/serializers.py`**

- Add `user_has_password(user) -> bool` checking `bool(getattr(user, 'password', '')) and user.has_usable_password()`.
- Add `has_password = serializers.SerializerMethodField()` (`get_has_password` calls `user_has_password(obj)`) to `UserProfileSerializer.Meta.fields` & `read_only_fields`.
- Add `DeleteAccountSerializer` validating `confirmation` equals `'DELETE'` (after stripping surrounding whitespace) and optional `current_password = serializers.CharField(required=False, allow_blank=True, write_only=True)`.

- [ ] **Step 4: Update `Backend/Users/views.py` and `Backend/Users/urls.py`**

- In `GoogleSocialAuthView.post`: when `user_created` is `True`, call `user.set_unusable_password()` and `user.save(update_fields=['password'])`.
- Add `_collect_user_cut_files(user) -> list[Path]` collecting verified existing files inside `Path(settings.CUTS_DIR).resolve()` matching the user's `VideoCut.download_url`, `{cut.id}_*`, `{uv.id}_*`, and `highlight_{uv.id}_*` (never following or deleting outside `CUTS_DIR`).
- Add `DeleteAccountView(APIView)` with `permission_classes = [permissions.IsAuthenticated]`, `throttle_classes = [ScopedRateThrottle]`, `throttle_scope = 'auth'`:
  - Inside `transaction.atomic()`, lock `User` via `select_for_update()`.
  - Check blocking `Subscription` (`select_for_update()`, `status__in=[ACTIVE, TRIALING]`, `current_period_end__gt=now`, `.exclude(plan__name__iexact='free')`); if present return `409 Conflict` with the spec's payload.
  - Validate `DeleteAccountSerializer(data=request.data)`; if `user_has_password(locked_user)` check `current_password` with `locked_user.check_password(...)`, raising validation error on missing/wrong password.
  - Collect cut file paths, delete `OutstandingToken.objects.filter(user=locked_user)`, delete `locked_user`, register `transaction.on_commit` to unlink collected files safely and call `UsageService.invalidate_premium_cache(user_pk)`.
  - Return `200 {"message": "Account deleted successfully."}`.
- Register `path('delete-account/', DeleteAccountView.as_view(), name='auth-delete-account')` in `Backend/Users/urls.py`.

- [ ] **Step 5: Run Django check and `Users` tests**

Run: `cd Backend; uv run python manage.py check; uv run python manage.py test Users`
Expected: System check `0` issues; all `Users` tests PASS.

---

### Task 2: Frontend Danger Zone Subscription Guard, Types & Confirmation Modal

**Files:**
- Modify: `Frontend/youtube/types/index.ts:66-86`
- Create: `Frontend/youtube/utils/accountDeletion.ts`
- Modify: `Frontend/youtube/pages/settings/index.tsx:1-25, 294-345`
- Test: `Frontend/youtube/utils/__tests__/accountDeletion.test.mjs`

**Interfaces:**
- Consumes:
  - `UserProfileSerializer` (`GET /api/auth/me/` -> `User.has_password?: boolean`)
  - `GET /api/billing/subscription/` (`Subscription` payload or `{'subscription': null, 'plan': 'free'}`)
  - `POST /api/auth/delete-account/` (`{ confirmation: 'DELETE', current_password?: string }`)
- Produces:
  - `parseActivePaidSubscription(payload: unknown, nowMs?: number): ActivePaidSubscriptionInfo | null`
  - `canSubmitDeleteAccount({ confirmation, hasPassword, currentPassword, hasBlockingSubscription, statusReady, isSubmitting }): boolean`
  - `DangerZoneSection` UI & confirmation `Modal` in `Frontend/youtube/pages/settings/index.tsx`

- [ ] **Step 1: Write failing unit tests in `Frontend/youtube/utils/__tests__/accountDeletion.test.mjs`**

Test:
- `parseActivePaidSubscription` returns `null` for `{'subscription': null, 'plan': 'free'}`, `null`, free-named plans, non-active cancelled statuses, or expired `current_period_end`.
- `parseActivePaidSubscription` returns `{ currentPeriodEnd, isRecurring, isCancelled, paymentProvider }` for active/trialing unexpired Stripe (recurring + cancelled-at-period-end), Paystack, and Flutterwave plans.
- `canSubmitDeleteAccount` enforces exact `'DELETE'`, requires non-empty `currentPassword` only when `hasPassword !== false` (`false` skips password), blocks when `hasBlockingSubscription` is true or `!statusReady` or `isSubmitting`.

- [ ] **Step 2: Run unit test to verify it fails**

Run: `cd Frontend/youtube; node --experimental-strip-types --test utils/__tests__/accountDeletion.test.mjs`
Expected: FAIL (`ERR_MODULE_NOT_FOUND`).

- [ ] **Step 3: Implement `Frontend/youtube/utils/accountDeletion.ts` and update `Frontend/youtube/types/index.ts`**

- Add `has_password?: boolean` on `User` in `Frontend/youtube/types/index.ts`.
- Implement `ActivePaidSubscriptionInfo`, `parseActivePaidSubscription`, and `canSubmitDeleteAccount` in `Frontend/youtube/utils/accountDeletion.ts`.

- [ ] **Step 4: Update `DangerZoneSection` in `Frontend/youtube/pages/settings/index.tsx`**

- On mount, load live `GET /api/billing/subscription/` and refresh `GET /api/auth/me/` (`updateUser(...)`) with cleanup / error handling.
- Render:
  - Loading skeleton/spinner state while verifying subscription status (Delete button disabled until confirmed).
  - Load failure alert with a Retry button (Delete remains disabled).
  - Active unexpired paid subscription blocker banner displaying the formatted end date, auto-renewal note when `isRecurring && !isCancelled`, and a `Link` / `Button` to `/pricing` (Delete disabled).
  - Eligible state: Danger Zone card + Delete button opening a `Modal` (`Modal.Header`, `Modal.Body`, `Modal.Footer`) containing:
    - Permanent data warning list
    - `Input` requiring typing `DELETE`
    - `Input` (`type="password"`) for `Current password` shown when `user?.has_password !== false` (replaced by a short note for Google sign-in accounts without a password)
    - Inline API error alert using `getApiErrorMessage` (including handling `409` active subscription if purchased in another tab)
    - Cancel + Danger submit button calling `POST /api/auth/delete-account/`, then `clearAuth()`, success toast, and `router.replace('/')`.

- [ ] **Step 5: Run full verification suites**

Run:
- `cd Backend; uv run python manage.py check; uv run python manage.py test`
- `cd Frontend/youtube; npx tsc --noEmit; node --experimental-strip-types --test utils/__tests__/accountDeletion.test.mjs utils/__tests__/authErrors.test.mjs utils/__tests__/redirect.test.mjs utils/__tests__/videoType.test.mjs utils/__tests__/researchExport.test.mjs`
Expected: Backend exits `0` with all tests OK; Frontend `tsc` exits `0` and all unit tests pass.
