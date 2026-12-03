"""
Users/tests.py — Auth endpoint and verification tests
"""
from datetime import timedelta
from pathlib import Path
import tempfile
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.test import override_settings
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken

from Users.models import SocialAuth
from Users.serializers import CustomTokenObtainPairSerializer
from billing.models import Subscription, SubscriptionPlan
from videos.models import Video, VideoCut, UserVideo

User = get_user_model()


class RegisterViewTest(APITestCase):
    url = '/api/auth/register/'

    def test_register_returns_201_and_tokens_and_sends_email(self):
        res = self.client.post(self.url, {
            'email':      'alice@example.com',
            'first_name': 'Alice',
            'last_name':  'Smith',
            'password':   'SecurePass123!',
            'password2':  'SecurePass123!',
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertIn('access',  res.data)
        self.assertIn('refresh', res.data)
        self.assertTrue(User.objects.filter(email='alice@example.com').exists())
        user = User.objects.get(email='alice@example.com')
        self.assertFalse(user.is_verified)
        # Check email was dispatched
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Verify your ClipMide account', mail.outbox[0].subject)

    def test_register_duplicate_email_returns_400(self):
        User.objects.create_user(
            email='bob@example.com', password='pass'
        )
        res = self.client.post(self.url, {
            'email':     'bob@example.com',
            'password':  'SecurePass123!',
            'password2': 'SecurePass123!',
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_register_missing_password_returns_400(self):
        res = self.client.post(self.url, {'email': 'c@c.com'}, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_register_ignores_stale_or_invalid_bearer_token(self):
        self.client.credentials(HTTP_AUTHORIZATION='Bearer stale.invalid.jwt')
        res = self.client.post(self.url, {
            'email':      'staleheader@example.com',
            'first_name': 'Stale',
            'last_name':  'Header',
            'password':   'SecurePass123!',
            'password2':  'SecurePass123!',
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertIn('access', res.data)


class LoginViewTest(APITestCase):
    url = '/api/auth/login/'

    def setUp(self):
        self.user = User.objects.create_user(
            email='dan@example.com', password='SecurePass123!'
        )

    def test_login_returns_tokens(self):
        res = self.client.post(self.url, {
            'email': 'dan@example.com', 'password': 'SecurePass123!'
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn('access', res.data)

    def test_login_wrong_password_returns_401(self):
        res = self.client.post(self.url, {
            'email': 'dan@example.com', 'password': 'wrong'
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)


class MeViewTest(APITestCase):
    url = '/api/auth/me/'

    def setUp(self):
        self.user = User.objects.create_user(
            email='eve@example.com', password='pass'
        )
        refresh = RefreshToken.for_user(self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {refresh.access_token}')

    def test_me_returns_user_data(self):
        res = self.client.get(self.url)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['email'], 'eve@example.com')

    def test_me_unauthenticated_returns_401(self):
        self.client.credentials()
        res = self.client.get(self.url)
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)


class EmailVerificationTest(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='verify@example.com',
            password='SecurePass123!',
            first_name='Verify',
            last_name='User',
        )

    def test_send_verification_email(self):
        refresh = RefreshToken.for_user(self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {refresh.access_token}')

        res = self.client.post('/api/auth/send-verification/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.user.email, mail.outbox[0].to)

    def test_verify_email_success(self):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        token = default_token_generator.make_token(self.user)

        res = self.client.post('/api/auth/verify-email/', {
            'uid': uid,
            'token': token,
        }, format='json')

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn('access', res.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_verified)

    def test_verify_email_invalid_token(self):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        res = self.client.post('/api/auth/verify-email/', {
            'uid': uid,
            'token': 'invalid-token-123',
        }, format='json')

        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_verified)

    def test_jwt_contains_is_verified_claim(self):
        token = CustomTokenObtainPairSerializer.get_token(self.user)
        self.assertIn('is_verified', token)
        self.assertFalse(token['is_verified'])

        self.user.is_verified = True
        self.user.save()
        verified_token = CustomTokenObtainPairSerializer.get_token(self.user)
        self.assertTrue(verified_token['is_verified'])

    def test_verify_email_ignores_invalid_bearer_token(self):
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        token = default_token_generator.make_token(self.user)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer expired.invalid.jwt')

        res = self.client.post('/api/auth/verify-email/', {
            'uid': uid,
            'token': token,
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)

    def test_google_auth_ignores_invalid_bearer_token(self):
        self.client.credentials(HTTP_AUTHORIZATION='Bearer expired.invalid.jwt')
        res = self.client.post('/api/auth/social/google/', {}, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)


class DeleteAccountViewTest(APITestCase):
    url = '/api/auth/delete-account/'

    def setUp(self):
        self.user = User.objects.create_user(
            email='delete_me@example.com',
            password='SecurePass123!',
            first_name='Delete',
            last_name='Target',
            is_verified=True,
        )
        self.refresh = RefreshToken.for_user(self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.refresh.access_token}')

        self.free_plan, _ = SubscriptionPlan.objects.get_or_create(
            name='free',
            billing_cycle='monthly',
            defaults={
                'price_usd': 0,
                'price_ngn': 0,
                'monthly_credits_allowance': 10,
            },
        )
        self.premium_plan, _ = SubscriptionPlan.objects.get_or_create(
            name='premium',
            billing_cycle='monthly',
            defaults={
                'price_usd': 12,
                'price_ngn': 12000,
                'monthly_credits_allowance': 100,
            },
        )

    def test_free_email_user_deletes_account_cleans_tokens_and_cut_files(self):
        other_user = User.objects.create_user(
            email='keep_me@example.com',
            password='SecurePass123!',
            first_name='Keep',
            last_name='Other',
            is_verified=True,
        )
        video = Video.objects.create(
            youtube_id='dQw4w9WgXcQ',
            title='Sample Video',
            duration_seconds=120,
            channel_id='UC123',
            channel_name='Sample Channel',
        )
        user_video = UserVideo.objects.create(user=self.user, video=video)
        other_video = UserVideo.objects.create(user=other_user, video=video)
        cut = VideoCut.objects.create(
            user_video=user_video,
            cut_order=1,
            start_seconds=0,
            end_seconds=15,
            title='Intro',
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            cuts_dir = Path(tmp_dir)
            own_cut_file = cuts_dir / f'{cut.id}_Intro.mp4'
            own_bundle_file = cuts_dir / f'{user_video.id}_bundle.zip'
            own_highlight_file = cuts_dir / f'highlight_{user_video.id}_clip.mp4'
            other_file = cuts_dir / f'{other_video.id}_keep.mp4'

            for p in (own_cut_file, own_bundle_file, own_highlight_file, other_file):
                p.write_bytes(b'data')

            cut.download_url = f'/media/cuts/{own_cut_file.name}'
            cut.save(update_fields=['download_url'])

            with override_settings(CUTS_DIR=cuts_dir), self.captureOnCommitCallbacks(execute=True):
                res = self.client.post(
                    self.url,
                    {
                        'confirmation': 'DELETE',
                        'current_password': 'SecurePass123!',
                    },
                    format='json',
                )

            self.assertEqual(res.status_code, status.HTTP_200_OK)
            self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
            self.assertFalse(UserVideo.objects.filter(pk=user_video.pk).exists())
            self.assertFalse(OutstandingToken.objects.filter(user_id=self.user.pk).exists())
            self.assertFalse(OutstandingToken.objects.filter(token=str(self.refresh)).exists())
            self.assertFalse(own_cut_file.exists())
            self.assertFalse(own_bundle_file.exists())
            self.assertFalse(own_highlight_file.exists())
            self.assertTrue(other_file.exists())

    def test_google_unusable_and_empty_password_users_delete_without_password(self):
        unusable_user = User.objects.create(
            email='google_unusable@example.com',
            first_name='Google',
            last_name='New',
            is_verified=True,
        )
        unusable_user.set_unusable_password()
        unusable_user.save()
        SocialAuth.objects.create(
            user=unusable_user,
            provider='google',
            provider_uid='sub-unusable-1',
        )

        legacy_empty_pw_user = User.objects.create(
            email='google_legacy_empty@example.com',
            first_name='Google',
            last_name='Legacy',
            is_verified=True,
        )
        SocialAuth.objects.create(
            user=legacy_empty_pw_user,
            provider='google',
            provider_uid='sub-empty-2',
        )

        for target in (unusable_user, legacy_empty_pw_user):
            token = RefreshToken.for_user(target)
            self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token.access_token}')

            me_res = self.client.get('/api/auth/me/')
            self.assertEqual(me_res.status_code, status.HTTP_200_OK)
            self.assertFalse(me_res.data['has_password'])

            del_res = self.client.post(
                self.url,
                {'confirmation': 'DELETE'},
                format='json',
            )
            self.assertEqual(del_res.status_code, status.HTTP_200_OK)
            self.assertFalse(User.objects.filter(pk=target.pk).exists())
            self.assertFalse(SocialAuth.objects.filter(provider_uid__in=['sub-unusable-1', 'sub-empty-2']).filter(user_id=target.pk).exists())

    def test_hybrid_google_and_password_user_still_requires_password(self):
        SocialAuth.objects.create(
            user=self.user,
            provider='google',
            provider_uid='sub-hybrid-3',
        )
        me_res = self.client.get('/api/auth/me/')
        self.assertEqual(me_res.status_code, status.HTTP_200_OK)
        self.assertTrue(me_res.data['has_password'])

        missing_pw = self.client.post(self.url, {'confirmation': 'DELETE'}, format='json')
        self.assertEqual(missing_pw.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

        ok_res = self.client.post(
            self.url,
            {'confirmation': 'DELETE', 'current_password': 'SecurePass123!'},
            format='json',
        )
        self.assertEqual(ok_res.status_code, status.HTTP_200_OK)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())

    @patch('Users.views.http_requests.get')
    def test_google_signup_sets_unusable_password(self, mock_get):
        mock_resp = Mock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.return_value = {
            'sub': 'google-uid-new-99',
            'email': 'fresh_google_user@example.com',
            'given_name': 'Fresh',
            'family_name': 'Google',
            'picture': 'https://example.com/avatar.png',
        }
        mock_get.return_value = mock_resp

        self.client.credentials()
        res = self.client.post(
            '/api/auth/social/google/',
            {'access_token': 'fake-google-token'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertFalse(res.data['user']['has_password'])

        created_user = User.objects.get(email='fresh_google_user@example.com')
        self.assertFalse(created_user.has_usable_password())

    def test_wrong_confirmation_or_wrong_password_returns_400(self):
        bad_confirm = self.client.post(
            self.url,
            {'confirmation': 'delete', 'current_password': 'SecurePass123!'},
            format='json',
        )
        self.assertEqual(bad_confirm.status_code, status.HTTP_400_BAD_REQUEST)

        bad_password = self.client.post(
            self.url,
            {'confirmation': 'DELETE', 'current_password': 'WrongPassword1!'},
            format='json',
        )
        self.assertEqual(bad_password.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_active_unexpired_paid_subscriptions_block_deletion_with_409(self):
        now = timezone.now()
        cases = [
            (
                'stripe_recurring',
                Subscription.PaymentProvider.STRIPE,
                'sub_active_1',
                None,
                now + timedelta(days=20),
            ),
            (
                'stripe_cancelled_pending_expiry',
                Subscription.PaymentProvider.STRIPE,
                'sub_cancelled_2',
                now - timedelta(days=1),
                now + timedelta(days=15),
            ),
            (
                'paystack_pass',
                Subscription.PaymentProvider.PAYSTACK,
                None,
                None,
                now + timedelta(days=10),
            ),
        ]

        for label, provider, sub_id, cancelled_at, period_end in cases:
            with self.subTest(case=label):
                Subscription.objects.filter(user=self.user).delete()
                Subscription.objects.create(
                    user=self.user,
                    plan=self.premium_plan,
                    status=Subscription.Status.ACTIVE,
                    payment_provider=provider,
                    provider_subscription_id=sub_id,
                    current_period_start=now - timedelta(days=5),
                    current_period_end=period_end,
                    cancelled_at=cancelled_at,
                )
                res = self.client.post(
                    self.url,
                    {'confirmation': 'DELETE', 'current_password': 'SecurePass123!'},
                    format='json',
                )
                self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)
                self.assertEqual(res.data['error']['code'], 'active_subscription')
                self.assertIn('current_period_end', res.data)
                self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

        # Expired paid subscription and free subscription do not block deletion
        Subscription.objects.filter(user=self.user).delete()
        Subscription.objects.create(
            user=self.user,
            plan=self.premium_plan,
            status=Subscription.Status.ACTIVE,
            payment_provider=Subscription.PaymentProvider.STRIPE,
            provider_subscription_id='sub_expired_3',
            current_period_start=now - timedelta(days=35),
            current_period_end=now - timedelta(days=1),
        )
        Subscription.objects.create(
            user=self.user,
            plan=self.free_plan,
            status=Subscription.Status.ACTIVE,
            payment_provider=Subscription.PaymentProvider.STRIPE,
            current_period_start=now - timedelta(days=1),
            current_period_end=now + timedelta(days=29),
        )
        res = self.client.post(
            self.url,
            {'confirmation': 'DELETE', 'current_password': 'SecurePass123!'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
