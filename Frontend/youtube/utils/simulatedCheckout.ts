export type SimulatedProvider = 'paystack' | 'flutterwave' | 'stripe'
export type SimulatedMethod   = 'card' | 'bank_transfer' | 'mobile_money'

export interface SimulatedFormValues {
  cardholderName:    string
  cardNumber:        string
  expiry:            string
  cvc:               string
  mobilePhone:       string
  mobileNetwork:     string
  transferConfirmed: boolean
}

const METHODS_BY_PROVIDER: Record<SimulatedProvider, SimulatedMethod[]> = {
  stripe:      ['card'],
  paystack:    ['card', 'bank_transfer'],
  flutterwave: ['card', 'mobile_money'],
}

export const SIMULATED_METHOD_LABELS: Record<SimulatedMethod, string> = {
  card:          'Card',
  bank_transfer: 'Bank Transfer',
  mobile_money:  'Mobile Money',
}

/** Return supported local simulation payment methods for a regional provider. */
export function getSimulatedMethodsForProvider(provider: SimulatedProvider): SimulatedMethod[] {
  return METHODS_BY_PROVIDER[provider] ?? ['card']
}

/** Format digits into grouped 4-digit card blocks (max 16 digits). */
export function formatCardNumberInput(raw: string): string {
  const digits = raw.replace(/\D/g, '').slice(0, 16)
  return digits.replace(/(\d{4})(?=\d)/g, '$1 ')
}

/** Format expiry digits cleanly as MM/YY (max 4 digits). */
export function formatExpiryInput(raw: string): string {
  const digits = raw.replace(/\D/g, '').slice(0, 4)
  if (digits.length <= 2) return digits
  return `${digits.slice(0, 2)}/${digits.slice(2)}`
}

/** Return strictly client-side test fixture inputs for one-click dev testing. */
export function getSimulatedTestPreset(
  provider: SimulatedProvider,
  method: SimulatedMethod
): SimulatedFormValues {
  const base: SimulatedFormValues = {
    cardholderName:    'Test Customer',
    cardNumber:        provider === 'paystack' ? '4084 0840 8408 4081' : '4242 4242 4242 4242',
    expiry:            '12/28',
    cvc:               '424',
    mobilePhone:       provider === 'flutterwave' ? '+254712345678' : '',
    mobileNetwork:     provider === 'flutterwave' ? 'M-Pesa' : '',
    transferConfirmed: method === 'bank_transfer',
  }
  return base
}

export function createEmptySimulatedForm(): SimulatedFormValues {
  return {
    cardholderName:    '',
    cardNumber:        '',
    expiry:            '',
    cvc:               '',
    mobilePhone:       '',
    mobileNetwork:     'M-Pesa',
    transferConfirmed: false,
  }
}

function passesLuhn(digits: string): boolean {
  let sum = 0
  let doubleDigit = false
  for (let i = digits.length - 1; i >= 0; i--) {
    let n = Number(digits[i])
    if (doubleDigit) {
      n *= 2
      if (n > 9) n -= 9
    }
    sum += n
    doubleDigit = !doubleDigit
  }
  return sum % 10 === 0
}

/**
 * Validate simulated client-side inputs before redirecting to the signed
 * callback URL. Inputs never leave the browser.
 */
export function validateSimulatedCheckoutForm(
  method: SimulatedMethod,
  values: SimulatedFormValues,
  nowDate: Date = new Date()
): Record<string, string> {
  const errors: Record<string, string> = {}

  if (method === 'card') {
    if (!values.cardholderName.trim()) {
      errors.cardholderName = 'Cardholder name is required.'
    }

    const digits = values.cardNumber.replace(/\D/g, '')
    if (digits.length < 13 || digits.length > 16 || !passesLuhn(digits)) {
      errors.cardNumber = 'Enter a valid test card number (try Fill test details).'
    }

    const match = /^(\d{2})\/(\d{2})$/.exec(values.expiry.trim())
    if (!match) {
      errors.expiry = 'Use MM/YY format.'
    } else {
      const month = Number(match[1])
      const year = 2000 + Number(match[2])
      const currentYear = nowDate.getUTCFullYear()
      const currentMonth = nowDate.getUTCMonth() + 1
      if (month < 1 || month > 12) {
        errors.expiry = 'Enter a valid month (01–12).'
      } else if (year < currentYear || (year === currentYear && month < currentMonth)) {
        errors.expiry = 'Card expiry date is in the past.'
      }
    }

    const cvcDigits = values.cvc.replace(/\D/g, '')
    if (cvcDigits.length < 3 || cvcDigits.length > 4) {
      errors.cvc = 'Enter a 3 or 4 digit CVC.'
    }
    return errors
  }

  if (method === 'bank_transfer') {
    if (!values.transferConfirmed) {
      errors.transferConfirmed = 'Confirm that you simulated sending the test bank transfer.'
    }
    return errors
  }

  if (method === 'mobile_money') {
    if (!values.mobileNetwork.trim()) {
      errors.mobileNetwork = 'Select a mobile money network.'
    }
    const phoneDigits = values.mobilePhone.replace(/\D/g, '')
    if (phoneDigits.length < 7) {
      errors.mobilePhone = 'Enter a valid mobile money number.'
    }
  }

  return errors
}
