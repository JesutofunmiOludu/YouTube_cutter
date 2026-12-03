# Delete Account Feature — Short Design

**Size:** Small change (1 new endpoint, 1 serializer flag, file/token cleanup, and Settings Danger Zone modal/guard).
**Approach Selected:** Approach 1 — Dedicated `POST /api/auth/delete-account/` endpoint with atomic immediate wipe and pre-delete active subscription guard.

---

## 1. Intent & Goals
Allow ClipMide users to permanently delete their account and all personal workspace data from **Settings → Danger zone**, replacing the existing `TODO` stub cleanly while preventing accidental deletion and blocking deletion while a paid subscription is still running.

### Goals
- Block account deletion whenever the user has an unexpired active/trialing paid subscription (`current_period_end > now`) until that billing period ends.
- Require explicit ownership confirmation before deletion: typing `"DELETE"` for all users, plus current password verification for accounts that have a password (`has_usable_password()`), while allowing Google-only OAuth accounts (no usable password) to confirm by typing `"DELETE"`.
- Cleanly remove database records, orphaned SimpleJWT `OutstandingToken` rows, cached premium state, and generated media files in `CUTS_DIR` belonging to the deleted user.

### Non-Goals / Anti-Goals
- No soft-delete / scheduled retention window or recovery flow (Danger Zone copy explicitly states permanent, immediate deletion).
- No HTTP `DELETE` body reliance (uses `POST /api/auth/delete-account/` so proxies/clients never strip payload fields).
- No automatic Stripe/Paystack cancellation on delete — active paid subscribers are blocked until their billing period ends.
- Do not modify unrelated Profile, Security, or Subscription TODO stubs in `Frontend/youtube/pages/settings/index.tsx`.

---

## 2. Approaches Considered
1. **Dedicated `POST /api/auth/delete-account/` + atomic wipe (Selected):** Clean JSON body validation, avoids `DELETE`-body stripping across proxies, requires zero DB migrations, and cleanly handles password/typed-confirmation validation and `409 Conflict` subscription blocks.
2. **`DELETE /api/auth/me/` on `MeView`:** Saves one URL route, but relies on HTTP `DELETE` JSON payloads and conflates profile reads/patches with destructive deletion.
3. **Soft-delete flag (`deleted_at`) + delayed purge job:** Reversible, but adds migrations, query filtering across all apps, and a background scheduler beyond the current permanent-delete product scope.

---

## 3. Architecture & Changes

### Backend (`Backend/Users/`, `Backend/videos/`, `Backend/billing/`)
1. **Serializer flag & Google OAuth fix (`Backend/Users/serializers.py` & `Backend/Users/views.py`):**
   - Expose read-only `has_password = serializers.SerializerMethodField()` on `UserProfileSerializer` using helper `user_has_password(user)` (`bool(user.password) and user.has_usable_password()`). The non-empty check is essential because existing Google OAuth users created via `User.objects.get_or_create(...)` have `password == ""`, and Django's `has_usable_password()` returns `True` for empty strings.
   - In `GoogleSocialAuthView`, call `user.set_unusable_password()` and save `password` when `user_created` is `True` so new Google-only accounts explicitly store an unusable (`!`) password. Users who signed up with email/password and later link Google retain `has_password: True`.
   - Add `DeleteAccountSerializer` validating `confirmation == "DELETE"` and optional `current_password`.
2. **Deletion endpoint (`POST /api/auth/delete-account/` in `Backend/Users/views.py` & `urls.py`):**
   - `permission_classes = [permissions.IsAuthenticated]`, `throttle_classes = [ScopedRateThrottle]`, `throttle_scope = 'auth'`.
   - Inside `with transaction.atomic()`:
     1. Lock the user row (`User.objects.select_for_update().get(pk=request.user.pk)`).
     2. Query `Subscription.objects.select_for_update().filter(user=locked_user, status__in=[ACTIVE, TRIALING], current_period_end__gt=now).exclude(plan__name__iexact='free').select_related('plan').order_by('-current_period_end').first()`. If found, return `409 Conflict`:
        ```json
        {
          "error": {
            "code": "active_subscription",
            "message": "Your subscription is active until <YYYY-MM-DD>. You can delete your account once your billing period ends."
          },
          "current_period_end": "<iso8601>",
          "is_recurring": true,
          "cancelled_at": "<iso8601|null>",
          "payment_provider": "stripe"
        }
        ```
     3. Validate input (`confirmation == "DELETE"`), and if `user_has_password(locked_user)` is true, verify `current_password` with `locked_user.check_password(...)` (returning `400` validation error on mismatch/missing). Google-only users (`user_has_password(locked_user) == False`, covering both unusable `!` passwords and legacy `""` empty passwords) bypass the password check and confirm by typing `"DELETE"`.
     4. Collect user-owned media file paths under `settings.CUTS_DIR` (`VideoCut` URLs + `{cut_id}_*`, `{user_video_id}_*`, `highlight_{user_video_id}_*`), strictly guarded with `Path.resolve().is_relative_to(cuts_dir.resolve())`.
     5. Delete `OutstandingToken.objects.filter(user=locked_user)` (preventing `SET_NULL` orphan tokens), then delete `locked_user` (cascading videos, cuts, transcriptions, chats, research, searches, social auths, subscriptions, payments, usage).
     6. Register `transaction.on_commit(...)` to unlink collected files (best-effort `FileNotFoundError`-safe) and call `UsageService.invalidate_premium_cache(user_pk)`.
   - Return `200 OK` (`{"message": "Account deleted successfully."}`).

### Frontend (`Frontend/youtube/`)
1. **Types (`Frontend/youtube/types/index.ts`):**
   - Add optional `has_password?: boolean` on `User`.
2. **Settings Danger Zone (`Frontend/youtube/pages/settings/index.tsx`):**
   - Load current subscription (`GET /api/billing/subscription/`) and refresh user profile (`GET /api/auth/me/`, updating `useAuthStore`) when `DangerZoneSection` mounts so `has_password` and active subscription status reflect live server state rather than stale local storage.
   - **Active paid sub state (`status === 'active' || 'trialing'`, `plan.name !== 'free'`, `current_period_end > now`):**
     - Disable Delete and display an inline notice with the exact end date (`current_period_end`), guidance to cancel auto-renewal first if `is_recurring && !cancelled_at`, and a secondary link/button to `/pricing`.
   - **Subscription-check load failure state:** Show a retry error banner and keep deletion disabled until status confirms.
   - **Eligible user flow (Free or expired):**
     - Clicking **Delete** opens an accessible `Modal` (`@components/ui/Modal.tsx`) listing permanent consequences, requiring typed `DELETE`, and rendering a `Current password` input when `has_password !== false`.
     - Submits `POST /api/auth/delete-account/`, displays inline/toast API errors via `getApiErrorMessage` (including `409` if a subscription became active in another tab), and on success calls `clearAuth()`, shows success toast, and navigates to `/`.

---

## 4. Verification Plan
- **Backend unit/API tests (`Backend/Users/tests.py`):**
  - Free / expired-sub email user deletes account with `"DELETE"` + valid password → `200`, user & cascading records removed, `OutstandingToken` rows deleted, user-owned cut file in `CUTS_DIR` removed while other users' files remain untouched.
  - Google-only user (`set_unusable_password()` AND legacy empty-string `password == ""`) deletes account with `"DELETE"` and no password → `200`, `SocialAuth` rows cascade, and `has_password` is `False` on `UserProfileSerializer`.
  - Hybrid user (registered with password + linked `SocialAuth`) keeps `has_password == True` and still requires valid `current_password` + `"DELETE"`.
  - Wrong/missing `"DELETE"` confirmation or wrong/missing password for password user → `400`.
  - Active unexpired paid subscription (Stripe recurring, Stripe cancelled-at-period-end, Paystack/Flutterwave pass) → `409 active_subscription` and user preserved.
- **Frontend verification:** `npx tsc --noEmit` + auth/settings helper unit checks if extracted cleanly.
