import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  parseActivePaidSubscription,
  canSubmitDeleteAccount,
} from '../accountDeletion.ts'

const NOW_MS = Date.parse('2026-12-03T12:00:00Z')

test('parseActivePaidSubscription returns null for free, missing, inactive, or expired plans', () => {
  assert.equal(parseActivePaidSubscription(null, NOW_MS), null)
  assert.equal(parseActivePaidSubscription({ subscription: null, plan: 'free' }, NOW_MS), null)
  assert.equal(
    parseActivePaidSubscription(
      {
        id: 'sub-free',
        status: 'active',
        payment_provider: 'stripe',
        is_recurring: false,
        current_period_end: '2027-01-01T00:00:00Z',
        cancelled_at: null,
        plan: { name: 'free' },
      },
      NOW_MS
    ),
    null
  )
  assert.equal(
    parseActivePaidSubscription(
      {
        id: 'sub-cancelled',
        status: 'cancelled',
        payment_provider: 'stripe',
        is_recurring: true,
        current_period_end: '2027-01-01T00:00:00Z',
        cancelled_at: '2026-12-01T00:00:00Z',
        plan: { name: 'premium' },
      },
      NOW_MS
    ),
    null
  )
  assert.equal(
    parseActivePaidSubscription(
      {
        id: 'sub-expired',
        status: 'active',
        payment_provider: 'paystack',
        is_recurring: false,
        current_period_end: '2026-12-03T11:59:59Z',
        cancelled_at: null,
        plan: { name: 'premium' },
      },
      NOW_MS
    ),
    null
  )
})

test('parseActivePaidSubscription returns metadata for active or trialing unexpired paid plans', () => {
  assert.deepEqual(
    parseActivePaidSubscription(
      {
        id: 'sub-stripe-cancelled-pending',
        status: 'active',
        payment_provider: 'stripe',
        is_recurring: true,
        current_period_end: '2026-12-20T00:00:00Z',
        cancelled_at: '2026-12-02T00:00:00Z',
        plan: { name: 'premium' },
      },
      NOW_MS
    ),
    {
      currentPeriodEnd: '2026-12-20T00:00:00Z',
      isRecurring: true,
      isCancelled: true,
      paymentProvider: 'stripe',
    }
  )

  assert.deepEqual(
    parseActivePaidSubscription(
      {
        id: 'sub-paystack',
        status: 'trialing',
        payment_provider: 'paystack',
        is_recurring: false,
        current_period_end: '2026-12-15T00:00:00Z',
        cancelled_at: null,
        plan: { name: 'Premium' },
      },
      NOW_MS
    ),
    {
      currentPeriodEnd: '2026-12-15T00:00:00Z',
      isRecurring: false,
      isCancelled: false,
      paymentProvider: 'paystack',
    }
  )
})

test('canSubmitDeleteAccount validates confirmation, password necessity, blocker, and loading states', () => {
  assert.equal(
    canSubmitDeleteAccount({
      confirmation: 'DELETE',
      hasPassword: true,
      currentPassword: 'Password123!',
      hasBlockingSubscription: false,
      statusReady: true,
      isSubmitting: false,
    }),
    true
  )

  // Trimmed DELETE is accepted; wrong case rejected
  assert.equal(
    canSubmitDeleteAccount({
      confirmation: ' DELETE ',
      hasPassword: false,
      currentPassword: '',
      hasBlockingSubscription: false,
      statusReady: true,
      isSubmitting: false,
    }),
    true
  )
  assert.equal(
    canSubmitDeleteAccount({
      confirmation: 'delete',
      hasPassword: false,
      currentPassword: '',
      hasBlockingSubscription: false,
      statusReady: true,
      isSubmitting: false,
    }),
    false
  )

  // Missing password rejected when hasPassword is true or unknown (undefined)
  assert.equal(
    canSubmitDeleteAccount({
      confirmation: 'DELETE',
      hasPassword: true,
      currentPassword: '',
      hasBlockingSubscription: false,
      statusReady: true,
      isSubmitting: false,
    }),
    false
  )
  assert.equal(
    canSubmitDeleteAccount({
      confirmation: 'DELETE',
      hasPassword: undefined,
      currentPassword: '',
      hasBlockingSubscription: false,
      statusReady: true,
      isSubmitting: false,
    }),
    false
  )

  // Blocking subscription, unready status, or in-flight submission always blocks
  assert.equal(
    canSubmitDeleteAccount({
      confirmation: 'DELETE',
      hasPassword: false,
      currentPassword: '',
      hasBlockingSubscription: true,
      statusReady: true,
      isSubmitting: false,
    }),
    false
  )
  assert.equal(
    canSubmitDeleteAccount({
      confirmation: 'DELETE',
      hasPassword: false,
      currentPassword: '',
      hasBlockingSubscription: false,
      statusReady: false,
      isSubmitting: false,
    }),
    false
  )
  assert.equal(
    canSubmitDeleteAccount({
      confirmation: 'DELETE',
      hasPassword: false,
      currentPassword: '',
      hasBlockingSubscription: false,
      statusReady: true,
      isSubmitting: true,
    }),
    false
  )
})
