import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  getSimulatedMethodsForProvider,
  getSimulatedTestPreset,
  formatCardNumberInput,
  formatExpiryInput,
  validateSimulatedCheckoutForm,
} from '../simulatedCheckout.ts'

const NOW_DATE = new Date('2026-12-08T12:00:00Z')

test('getSimulatedMethodsForProvider returns expected methods per provider', () => {
  assert.deepEqual(getSimulatedMethodsForProvider('stripe'), ['card'])
  assert.deepEqual(getSimulatedMethodsForProvider('paystack'), ['card', 'bank_transfer'])
  assert.deepEqual(getSimulatedMethodsForProvider('flutterwave'), ['card', 'mobile_money'])
})

test('getSimulatedTestPreset produces valid inputs for every provider and method', () => {
  for (const provider of ['stripe', 'paystack', 'flutterwave']) {
    for (const method of getSimulatedMethodsForProvider(provider)) {
      const preset = getSimulatedTestPreset(provider, method)
      assert.deepEqual(validateSimulatedCheckoutForm(method, preset, NOW_DATE), {})
    }
  }
})

test('formatCardNumberInput and formatExpiryInput normalize user input cleanly', () => {
  assert.equal(formatCardNumberInput('4242424242424242'), '4242 4242 4242 4242')
  assert.equal(formatCardNumberInput('4242-4242-4242-4242999'), '4242 4242 4242 4242')
  assert.equal(formatExpiryInput('1228'), '12/28')
  assert.equal(formatExpiryInput('08/30abc'), '08/30')
  assert.equal(formatExpiryInput('12'), '12')
})

test('validateSimulatedCheckoutForm validates card, bank transfer, and mobile money fields', () => {
  // Invalid card values
  const badCard = validateSimulatedCheckoutForm(
    'card',
    {
      cardholderName: '   ',
      cardNumber: '4111 1111 1111 1112',
      expiry: '13/28',
      cvc: '12',
      mobilePhone: '',
      mobileNetwork: '',
      transferConfirmed: false,
    },
    NOW_DATE
  )
  assert.ok(badCard.cardholderName)
  assert.ok(badCard.cardNumber)
  assert.ok(badCard.expiry)
  assert.ok(badCard.cvc)

  // Expired card rejected, current month accepted
  const expired = validateSimulatedCheckoutForm(
    'card',
    {
      ...getSimulatedTestPreset('stripe', 'card'),
      expiry: '11/26',
    },
    NOW_DATE
  )
  assert.ok(expired.expiry)

  const currentMonth = validateSimulatedCheckoutForm(
    'card',
    {
      ...getSimulatedTestPreset('stripe', 'card'),
      expiry: '12/26',
    },
    NOW_DATE
  )
  assert.deepEqual(currentMonth, {})

  // Bank transfer requires confirmation checkbox
  const unconfirmedTransfer = validateSimulatedCheckoutForm(
    'bank_transfer',
    {
      ...getSimulatedTestPreset('paystack', 'bank_transfer'),
      transferConfirmed: false,
    },
    NOW_DATE
  )
  assert.ok(unconfirmedTransfer.transferConfirmed)

  // Mobile money validates phone digits and network
  const badMobile = validateSimulatedCheckoutForm(
    'mobile_money',
    {
      ...getSimulatedTestPreset('flutterwave', 'mobile_money'),
      mobilePhone: '123',
      mobileNetwork: '',
    },
    NOW_DATE
  )
  assert.ok(badMobile.mobilePhone)
  assert.ok(badMobile.mobileNetwork)
})
