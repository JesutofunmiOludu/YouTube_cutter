import React, { useState, useEffect, useCallback, useRef } from 'react'
import { useRouter } from 'next/router'
import {
  AlertCircle,
  ArrowRight,
  Calendar,
  Check,
  CreditCard,
  Crown,
  Globe,
  Lock,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Zap,
} from 'lucide-react'
import { cn } from '@/utils/cn'
import { apiClient, getApiErrorMessage } from '@/utils/apiClient'
import { Button } from '@/components/ui/Button'
import { Badge } from '@/components/ui/Badge'
import { Input } from '@/components/ui/Input'
import { ConfirmModal, Modal } from '@/components/ui/Modal'
import { Skeleton } from '@/components/ui/SkeletonCard'
import { Spinner } from '@/components/ui/Spinner'
import { useToast } from '@/components/ui/Toast'
import { useAuthStore } from '@/store/auth.store'
import { AppShell } from '@/components/layout/AppShell'
import { POST_VERIFY_REDIRECT_KEY } from '@/pages/auth/login'
import {
  SIMULATED_METHOD_LABELS,
  createEmptySimulatedForm,
  formatCardNumberInput,
  formatExpiryInput,
  getSimulatedMethodsForProvider,
  getSimulatedTestPreset,
  validateSimulatedCheckoutForm,
  type SimulatedFormValues,
  type SimulatedMethod,
} from '../../utils/simulatedCheckout'
import type {
  BillingContextResponse,
  BillingCycle,
  PaymentProvider,
  Subscription,
  SubscriptionPlan,
  User,
} from '@/types'

// ── Constants & helpers ───────────────────────────────────

const PROVIDER_LABELS: Record<PaymentProvider, string> = {
  paystack:    'Paystack',
  flutterwave: 'Flutterwave',
  stripe:      'Stripe',
}

const DEFAULT_PRICES: Record<'USD' | 'NGN', { monthly: number; yearly: number }> = {
  USD: { monthly: 12, yearly: 96 },
  NGN: { monthly: 12000, yearly: 96000 },
}

const CALLBACK_PARAM_KEYS = [
  'provider',
  'reference',
  'trxref',
  'session_id',
  'transaction_id',
  'tx_ref',
  'sim_token',
] as const

interface FeatureItem {
  label:    string
  included: boolean
}

const FREE_FEATURES: FeatureItem[] = [
  { label: '10 video searches per day',        included: true  },
  { label: '5 AI video cuts per month',        included: true  },
  { label: '5 transcriptions per month',       included: true  },
  { label: '10 starter AI credits',            included: true  },
  { label: '1 deep research report per month', included: true  },
  { label: 'Basic chat (1 video per session)', included: true  },
  { label: 'YouTube reference storage only',   included: true  },
  { label: 'Unlimited video cuts',             included: false },
  { label: 'Multi-video chat',                 included: false },
  { label: 'Server file storage',              included: false },
  { label: 'Batch download',                   included: false },
  { label: 'Priority AI processing',           included: false },
]

function buildPremiumFeatures(monthlyCredits: number): FeatureItem[] {
  return [
    { label: 'Unlimited video searches',                         included: true },
    { label: 'Unlimited AI video cuts',                          included: true },
    { label: 'Unlimited transcriptions',                         included: true },
    { label: `${monthlyCredits} Extended AI Studio credits / month`, included: true },
    { label: 'Multi-video chat (up to 10)',                      included: true },
    { label: 'Server file storage (20 GB)',                      included: true },
    { label: 'Deep research reports',                            included: true },
    { label: 'Batch download all cuts',                          included: true },
    { label: 'Priority AI processing',                           included: true },
    { label: 'Export to PDF, DOCX, Markdown',                    included: true },
    { label: 'Early access to new features',                     included: true },
  ]
}

function getQueryString(value: string | string[] | undefined): string | undefined {
  const raw = Array.isArray(value) ? value[0] : value
  if (typeof raw !== 'string') return undefined
  const trimmed = raw.trim()
  return trimmed || undefined
}

function formatPrice(amount: number, currency: 'USD' | 'NGN'): string {
  if (currency === 'NGN') {
    return `₦${Math.round(amount).toLocaleString('en-US')}`
  }
  const formatted = Number.isInteger(amount)
    ? amount.toLocaleString('en-US')
    : amount.toFixed(2)
  return `$${formatted}`
}

function getCountryDisplayName(code: string): string {
  const normalized = code.trim().toUpperCase()
  if (!normalized) return 'Global'
  try {
    const regionNames = new Intl.DisplayNames(['en'], { type: 'region' })
    const resolved = regionNames.of(normalized)
    if (resolved && resolved !== normalized) {
      return `${resolved} (${normalized})`
    }
  } catch {
    // Fallback to raw ISO code if Intl.DisplayNames is unavailable
  }
  return normalized
}

function formatDisplayDate(iso: string | null | undefined): string {
  if (!iso) return '—'
  const parsed = new Date(iso)
  if (Number.isNaN(parsed.getTime())) return '—'
  return new Intl.DateTimeFormat('en-US', {
    month: 'short',
    day:   'numeric',
    year:  'numeric',
  }).format(parsed)
}

function parsePositiveAmount(raw: unknown): number | null {
  const num = Number(raw)
  return Number.isFinite(num) && num > 0 ? num : null
}

function resolvePricingFromContext(context: BillingContextResponse | null) {
  const currency: 'USD' | 'NGN' = context?.currency === 'NGN' ? 'NGN' : 'USD'
  const provider: PaymentProvider = context?.provider ?? (currency === 'NGN' ? 'paystack' : 'stripe')
  const isRecurring = context ? context.is_recurring : provider === 'stripe'
  const countryCode = context?.country_code ?? 'US'
  const simulatedMode = Boolean(context?.simulated_mode)
  const fallbacks = DEFAULT_PRICES[currency]

  const plans = context?.plans ?? []
  const findPremiumPlan = (cycle: BillingCycle): SubscriptionPlan | undefined =>
    plans.find((p) => p.name.toLowerCase() === 'premium' && p.billing_cycle === cycle)

  const monthlyPlan = findPremiumPlan('monthly')
  const yearlyPlan = findPremiumPlan('yearly')

  const monthlyAmount =
    parsePositiveAmount(currency === 'NGN' ? monthlyPlan?.price_ngn : monthlyPlan?.price_usd) ??
    fallbacks.monthly
  const yearlyAmount =
    parsePositiveAmount(currency === 'NGN' ? yearlyPlan?.price_ngn : yearlyPlan?.price_usd) ??
    fallbacks.yearly

  const monthlyCredits =
    monthlyPlan?.monthly_credits_allowance ??
    yearlyPlan?.monthly_credits_allowance ??
    100

  const annualFullPrice = monthlyAmount * 12
  const savingsPct =
    annualFullPrice > yearlyAmount
      ? Math.round(((annualFullPrice - yearlyAmount) / annualFullPrice) * 100)
      : 33

  return {
    currency,
    provider,
    providerName: PROVIDER_LABELS[provider],
    isRecurring,
    countryCode,
    simulatedMode,
    monthlyAmount,
    yearlyAmount,
    monthlyCredits,
    savingsPct,
  }
}

function extractSubscription(data: unknown): Subscription | null {
  if (!data || typeof data !== 'object') return null
  const candidate = 'subscription' in data
    ? (data as { subscription: unknown }).subscription
    : data
  if (!candidate || typeof candidate !== 'object') return null
  const sub = candidate as Partial<Subscription>
  if (!sub.id || !sub.plan || typeof sub.plan !== 'object') return null
  return sub as Subscription
}

function buildVerifyPayload(
  query: Record<string, string | string[] | undefined>,
): Record<string, string> {
  const payload: Record<string, string> = {}
  for (const key of CALLBACK_PARAM_KEYS) {
    const val = getQueryString(query[key])
    if (val) payload[key] = val
  }
  return payload
}

// ── Feature row ───────────────────────────────────────────

function FeatureRow({ label, included }: FeatureItem) {
  return (
    <li className="flex items-start gap-2.5">
      <span
        className={cn(
          'w-4 h-4 rounded-full flex items-center justify-center shrink-0 mt-0.5',
          included
            ? 'bg-success-50 text-success-800'
            : 'bg-[var(--color-bg-tertiary)] text-[var(--color-text-tertiary)]',
        )}
      >
        {included
          ? <Check className="w-2.5 h-2.5" aria-hidden="true" />
          : <span className="w-1.5 h-px bg-current" aria-hidden="true" />}
      </span>
      <span
        className={cn(
          'text-body-sm',
          included
            ? 'text-[var(--color-text-primary)]'
            : 'text-[var(--color-text-tertiary)] line-through decoration-[var(--color-text-tertiary)]',
        )}
      >
        {label}
      </span>
    </li>
  )
}

// ── Plan card ─────────────────────────────────────────────

interface PlanCardProps {
  id:            'free' | 'premium'
  name:          string
  description:   string
  cta:           string
  highlighted:   boolean
  monthlyPrice:  number
  yearlyPrice:   number
  currency:      'USD' | 'NGN'
  savingsPct:    number
  features:      FeatureItem[]
  billing:       BillingCycle
  isCurrentPlan: boolean
  isUpgrading?:  boolean
  onUpgrade?:    () => void
}

function PlanCard({
  id,
  name,
  description,
  cta,
  highlighted,
  monthlyPrice,
  yearlyPrice,
  currency,
  savingsPct,
  features,
  billing,
  isCurrentPlan,
  isUpgrading = false,
  onUpgrade,
}: PlanCardProps) {
  const displayMonthlyPrice = billing === 'yearly' ? yearlyPrice / 12 : monthlyPrice

  return (
    <div
      className={cn(
        'relative flex flex-col rounded-2xl p-6 border',
        highlighted
          ? 'border-2 border-primary-200 bg-[var(--color-bg-primary)]'
          : 'border-[var(--color-border-tertiary)] bg-[var(--color-bg-secondary)]',
      )}
    >
      {highlighted && (
        <div className="absolute -top-3.5 left-1/2 -translate-x-1/2">
          <span className="inline-flex items-center gap-1 px-3 py-1 rounded-full bg-primary-600 text-white text-caption font-medium">
            <Crown className="w-3 h-3" aria-hidden="true" />
            Most popular
          </span>
        </div>
      )}

      <div className="mb-4">
        <h2 className="text-heading-lg text-[var(--color-text-primary)] mb-1">{name}</h2>
        <p className="text-body-sm text-[var(--color-text-secondary)]">{description}</p>
      </div>

      <div className="mb-5">
        <div className="flex items-end gap-1">
          <span className="text-display-lg text-[var(--color-text-primary)] font-medium tabular-nums">
            {formatPrice(displayMonthlyPrice, currency)}
          </span>
          <span className="text-body-sm text-[var(--color-text-tertiary)] mb-2">/month</span>
        </div>
        {billing === 'yearly' && yearlyPrice > 0 && (
          <p className="text-caption text-success-800 tabular-nums">
            Billed {formatPrice(yearlyPrice, currency)}/year · Save {savingsPct}%
          </p>
        )}
        {monthlyPrice === 0 && (
          <p className="text-caption text-[var(--color-text-tertiary)]">Free forever</p>
        )}
      </div>

      <Button
        variant={highlighted ? 'primary' : 'secondary'}
        size="md"
        fullWidth
        loading={id === 'premium' && isUpgrading}
        disabled={isCurrentPlan && id === 'free'}
        onClick={id === 'premium' ? onUpgrade : undefined}
        rightIcon={highlighted ? <ArrowRight className="w-4 h-4" /> : undefined}
        className="mb-6"
      >
        {isCurrentPlan && id === 'free' ? 'Current plan' : cta}
      </Button>

      <ul className="flex flex-col gap-2.5">
        {features.map((f) => (
          <FeatureRow key={f.label} {...f} />
        ))}
      </ul>
    </div>
  )
}

// ── Option B Matched-Region Checkout Card ─────────────────

interface MatchedCheckoutCardProps {
  billing:       BillingCycle
  currency:      'USD' | 'NGN'
  providerName:  string
  countryCode:   string
  isRecurring:   boolean
  simulatedMode: boolean
  monthlyAmount: number
  yearlyAmount:  number
  savingsPct:    number
  isUpgrading:   boolean
  hasContext:    boolean
  onCheckout:    () => void
}

function MatchedCheckoutCard({
  billing,
  currency,
  providerName,
  countryCode,
  isRecurring,
  simulatedMode,
  monthlyAmount,
  yearlyAmount,
  savingsPct,
  isUpgrading,
  hasContext,
  onCheckout,
}: MatchedCheckoutCardProps) {
  const activeAmount = billing === 'yearly' ? yearlyAmount : monthlyAmount
  const billingTermText = isRecurring
    ? 'Auto-renews · Cancel anytime'
    : `${billing === 'yearly' ? '365-day' : '30-day'} pass · Supports Cards, Bank Transfer & Mobile Money · No auto-renewal`
  const buttonLabel = isUpgrading
    ? 'Starting checkout…'
    : hasContext
      ? `Continue to ${providerName} checkout`
      : 'Proceed to checkout'
  const nextStepHint = simulatedMode
    ? `Dev simulation: opens a local test payment form instead of redirecting to live ${providerName}.`
    : isRecurring
      ? `You'll enter your card or payment details on ${providerName}'s secure page next.`
      : `You'll enter your card, bank transfer, or mobile money details on ${providerName}'s secure page next.`

  return (
    <section
      aria-label="Checkout summary"
      className="max-w-lg mx-auto w-full bg-[var(--color-bg-primary)] border border-[var(--color-border-tertiary)] rounded-xl p-6 flex flex-col gap-5"
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="text-heading-md text-[var(--color-text-primary)] mb-1">
            Complete your upgrade
          </h2>
          <p className="text-body-sm text-[var(--color-text-secondary)] tabular-nums">
            {billing === 'yearly'
              ? `Billed ${formatPrice(activeAmount, currency)}/year · Save ${savingsPct}%`
              : `Billed ${formatPrice(activeAmount, currency)}/month`}
          </p>
        </div>
        {simulatedMode && (
          <Badge variant="warning" size="sm" dot>
            Dev simulation
          </Badge>
        )}
      </div>

      <dl className="divide-y divide-[var(--color-border-tertiary)] border-y border-[var(--color-border-tertiary)] text-body-sm">
        <div className="flex items-center justify-between gap-4 py-2.5">
          <dt className="text-[var(--color-text-secondary)] flex items-center gap-1.5">
            <Globe className="w-3.5 h-3.5 text-[var(--color-text-tertiary)]" aria-hidden="true" />
            Detected region
          </dt>
          <dd className="font-medium text-[var(--color-text-primary)] text-right">
            {getCountryDisplayName(countryCode)}
          </dd>
        </div>

        <div className="flex items-center justify-between gap-4 py-2.5">
          <dt className="text-[var(--color-text-secondary)] flex items-center gap-1.5">
            <ShieldCheck className="w-3.5 h-3.5 text-[var(--color-text-tertiary)]" aria-hidden="true" />
            Matched provider
          </dt>
          <dd className="flex items-center gap-2">
            <Badge variant="primary" size="sm">{providerName}</Badge>
            <span className="text-caption text-[var(--color-text-tertiary)] tabular-nums">
              {currency}
            </span>
          </dd>
        </div>

        <div className="flex items-start justify-between gap-4 py-2.5">
          <dt className="text-[var(--color-text-secondary)] flex items-center gap-1.5 shrink-0">
            <Calendar className="w-3.5 h-3.5 text-[var(--color-text-tertiary)]" aria-hidden="true" />
            Billing model
          </dt>
          <dd className="text-[var(--color-text-primary)] text-right">
            {billingTermText}
          </dd>
        </div>
      </dl>

      <Button
        variant="primary"
        size="lg"
        fullWidth
        loading={isUpgrading}
        leftIcon={<Zap className="w-4 h-4" />}
        onClick={onCheckout}
      >
        {buttonLabel}
      </Button>

      <p className="text-caption text-[var(--color-text-tertiary)] text-center">
        {nextStepHint}
      </p>
    </section>
  )
}

// ── Dev Simulation Checkout Modal ─────────────────────────

interface PendingSimulatedCheckout {
  checkoutUrl:  string
  reference:    string
  provider:     PaymentProvider
  currency:     'USD' | 'NGN'
  amount:       number
  billingCycle: BillingCycle
}

function SimulatedCheckoutModal({
  checkout,
  onClose,
}: {
  checkout: PendingSimulatedCheckout | null
  onClose:  () => void
}) {
  const [method, setMethod] = useState<SimulatedMethod>('card')
  const [values, setValues] = useState<SimulatedFormValues>(() => createEmptySimulatedForm())
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [declineMessage, setDeclineMessage] = useState<string | null>(null)
  const [isCompleting, setIsCompleting] = useState(false)

  useEffect(() => {
    if (!checkout) return
    const methods = getSimulatedMethodsForProvider(checkout.provider)
    setMethod(methods[0] ?? 'card')
    setValues(createEmptySimulatedForm())
    setErrors({})
    setDeclineMessage(null)
    setIsCompleting(false)
  }, [checkout])

  const methods = checkout ? getSimulatedMethodsForProvider(checkout.provider) : ['card' as const]
  const providerLabel = checkout ? (PROVIDER_LABELS[checkout.provider] ?? checkout.provider) : ''
  const formattedAmount = checkout ? formatPrice(checkout.amount, checkout.currency) : ''

  const updateField = <K extends keyof SimulatedFormValues>(key: K, value: SimulatedFormValues[K]) => {
    setValues((prev) => ({ ...prev, [key]: value }))
    setErrors((prev) => {
      if (!(key in prev)) return prev
      const next = { ...prev }
      delete next[key]
      return next
    })
    if (declineMessage) setDeclineMessage(null)
  }

  const handleMethodChange = (nextMethod: SimulatedMethod) => {
    setMethod(nextMethod)
    setErrors({})
    setDeclineMessage(null)
  }

  const handleFillTestDetails = () => {
    if (!checkout) return
    setValues(getSimulatedTestPreset(checkout.provider, method))
    setErrors({})
    setDeclineMessage(null)
  }

  const handleSimulateDecline = () => {
    if (isCompleting) return
    setErrors({})
    setDeclineMessage('Your payment was declined (simulated dev test). Check details or cancel.')
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!checkout || isCompleting) return

    const validationErrors = validateSimulatedCheckoutForm(method, values)
    if (Object.keys(validationErrors).length > 0) {
      setErrors(validationErrors)
      setDeclineMessage(null)
      return
    }

    setIsCompleting(true)
    window.location.assign(checkout.checkoutUrl)
  }

  return (
    <Modal
      open={Boolean(checkout)}
      onClose={() => { if (!isCompleting) onClose() }}
      size="md"
      preventBackdropClose={isCompleting}
    >
      <Modal.Header showClose={!isCompleting}>
        <div className="flex items-center gap-2 mb-1">
          <Badge variant="warning" size="sm" dot>
            Dev simulation
          </Badge>
          <Badge variant="primary" size="sm">
            {providerLabel}
          </Badge>
        </div>
        <h3 className="text-heading-md text-[var(--color-text-primary)]">
          {providerLabel} Checkout
        </h3>
        <p className="text-body-sm text-[var(--color-text-secondary)] tabular-nums mt-0.5">
          {formattedAmount} · {checkout?.billingCycle === 'yearly' ? 'Yearly plan' : 'Monthly plan'} · Ref{' '}
          <span className="font-mono text-caption">{checkout?.reference}</span>
        </p>
      </Modal.Header>

      <form onSubmit={handleSubmit} className="flex flex-col flex-1 min-h-0">
        <Modal.Body className="flex flex-col gap-4">
          <div className="rounded-lg border border-warning-200 bg-warning-50 px-3 py-2.5 flex items-center justify-between gap-3">
            <p className="text-caption text-warning-900">
              Dev test mode only — card inputs stay in your browser and are never sent to our server.
            </p>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={handleFillTestDetails}
              disabled={isCompleting}
              className="shrink-0"
            >
              Fill test details
            </Button>
          </div>

          {methods.length > 1 && (
            <div className="grid grid-cols-2 gap-2" role="tablist" aria-label="Payment method">
              {methods.map((item) => {
                const active = method === item
                return (
                  <button
                    key={item}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    disabled={isCompleting}
                    onClick={() => handleMethodChange(item)}
                    className={cn(
                      'px-3 py-2 rounded-lg border text-body-sm font-medium transition-colors',
                      active
                        ? 'border-primary-600 bg-primary-50 text-primary-900'
                        : 'border-[var(--color-border-secondary)] bg-[var(--color-bg-primary)] text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]',
                    )}
                  >
                    {SIMULATED_METHOD_LABELS[item]}
                  </button>
                )
              })}
            </div>
          )}

          {declineMessage && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-danger-200 bg-danger-50 p-3 text-body-sm text-danger-800"
            >
              <AlertCircle className="w-4 h-4 text-danger-600 shrink-0 mt-0.5" aria-hidden="true" />
              <span>{declineMessage}</span>
            </div>
          )}

          {method === 'card' && (
            <div className="flex flex-col gap-3">
              <Input
                label="Cardholder name"
                placeholder="Jane Doe"
                autoComplete="off"
                value={values.cardholderName}
                error={errors.cardholderName}
                disabled={isCompleting}
                onChange={(e) => updateField('cardholderName', e.target.value)}
              />
              <Input
                label="Card number"
                placeholder="4242 4242 4242 4242"
                inputMode="numeric"
                autoComplete="off"
                maxLength={19}
                leftIcon={<CreditCard className="w-4 h-4" />}
                value={values.cardNumber}
                error={errors.cardNumber}
                disabled={isCompleting}
                onChange={(e) => updateField('cardNumber', formatCardNumberInput(e.target.value))}
              />
              <div className="grid grid-cols-2 gap-3">
                <Input
                  label="Expiry (MM/YY)"
                  placeholder="12/28"
                  inputMode="numeric"
                  autoComplete="off"
                  maxLength={5}
                  value={values.expiry}
                  error={errors.expiry}
                  disabled={isCompleting}
                  onChange={(e) => updateField('expiry', formatExpiryInput(e.target.value))}
                />
                <Input
                  label="CVC"
                  placeholder="424"
                  inputMode="numeric"
                  autoComplete="off"
                  maxLength={4}
                  leftIcon={<Lock className="w-3.5 h-3.5" />}
                  value={values.cvc}
                  error={errors.cvc}
                  disabled={isCompleting}
                  onChange={(e) => updateField('cvc', e.target.value.replace(/\D/g, '').slice(0, 4))}
                />
              </div>
            </div>
          )}

          {method === 'bank_transfer' && (
            <div className="rounded-lg border border-[var(--color-border-tertiary)] bg-[var(--color-bg-secondary)] p-4 flex flex-col gap-3">
              <div className="flex items-center justify-between text-body-sm">
                <span className="text-[var(--color-text-secondary)]">Test bank</span>
                <span className="font-medium text-[var(--color-text-primary)]">Paystack Titan (Dev)</span>
              </div>
              <div className="flex items-center justify-between text-body-sm">
                <span className="text-[var(--color-text-secondary)]">Account number</span>
                <span className="font-mono font-medium text-[var(--color-text-primary)]">0000 123 456</span>
              </div>
              <div className="flex items-center justify-between text-body-sm">
                <span className="text-[var(--color-text-secondary)]">Exact amount</span>
                <span className="font-medium tabular-nums text-[var(--color-text-primary)]">{formattedAmount}</span>
              </div>
              <label className="flex items-start gap-2.5 pt-2 border-t border-[var(--color-border-tertiary)] text-body-sm text-[var(--color-text-primary)] cursor-pointer">
                <input
                  type="checkbox"
                  checked={values.transferConfirmed}
                  disabled={isCompleting}
                  onChange={(e) => updateField('transferConfirmed', e.target.checked)}
                  className="mt-0.5"
                />
                <span>Simulate completed bank transfer for this pass</span>
              </label>
              {errors.transferConfirmed && (
                <p className="text-caption text-danger-800">{errors.transferConfirmed}</p>
              )}
            </div>
          )}

          {method === 'mobile_money' && (
            <div className="flex flex-col gap-3">
              <Input
                label="Mobile money network"
                placeholder="M-Pesa / MTN MoMo / Airtel"
                autoComplete="off"
                value={values.mobileNetwork}
                error={errors.mobileNetwork}
                disabled={isCompleting}
                onChange={(e) => updateField('mobileNetwork', e.target.value)}
              />
              <Input
                label="Mobile money phone number"
                placeholder="+254712345678"
                inputMode="tel"
                autoComplete="off"
                value={values.mobilePhone}
                error={errors.mobilePhone}
                disabled={isCompleting}
                onChange={(e) => updateField('mobilePhone', e.target.value)}
              />
            </div>
          )}
        </Modal.Body>

        <Modal.Footer className="justify-between">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={handleSimulateDecline}
            disabled={isCompleting}
          >
            Simulate decline
          </Button>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              size="md"
              onClick={onClose}
              disabled={isCompleting}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              size="md"
              loading={isCompleting}
              leftIcon={<ShieldCheck className="w-4 h-4" />}
            >
              Pay {formattedAmount}
            </Button>
          </div>
        </Modal.Footer>
      </form>
    </Modal>
  )
}

// ── Loading skeleton ──────────────────────────────────────

function PricingLoadingState() {
  return (
    <div className="max-w-content mx-auto flex flex-col gap-8" aria-busy="true" aria-label="Loading pricing">
      <div className="flex flex-col items-center gap-3">
        <Skeleton height="34px" width="320px" />
        <Skeleton height="20px" width="400px" />
      </div>
      <div className="flex justify-center">
        <Skeleton height="28px" width="220px" />
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6 max-w-3xl mx-auto w-full">
        <div className="rounded-2xl p-6 border border-[var(--color-border-tertiary)] bg-[var(--color-bg-secondary)] flex flex-col gap-4">
          <Skeleton height="22px" width="90px" />
          <Skeleton height="16px" width="80%" />
          <Skeleton height="42px" width="140px" />
          <Skeleton height="38px" />
          <Skeleton height="14px" width="70%" />
          <Skeleton height="14px" width="65%" />
          <Skeleton height="14px" width="75%" />
        </div>
        <div className="rounded-2xl p-6 border border-[var(--color-border-tertiary)] bg-[var(--color-bg-primary)] flex flex-col gap-4">
          <Skeleton height="22px" width="110px" />
          <Skeleton height="16px" width="85%" />
          <Skeleton height="42px" width="150px" />
          <Skeleton height="38px" />
          <Skeleton height="14px" width="75%" />
          <Skeleton height="14px" width="70%" />
          <Skeleton height="14px" width="80%" />
        </div>
      </div>
    </div>
  )
}

// ── Live Premium management view ──────────────────────────

interface PremiumSubscriptionViewProps {
  user:               User | null
  subscription:       Subscription | null
  subLoading:         boolean
  subError:           string | null
  pricing:            ReturnType<typeof resolvePricingFromContext>
  contextLoading:     boolean
  contextError:       string | null
  hasContext:         boolean
  onRetryContext:     () => void
  isUpgrading:        boolean
  isCancellingSub:    boolean
  showCancelModal:    boolean
  onRetrySub:         () => void
  onExtendPass:       (cycle: BillingCycle) => void
  onOpenCancelModal:  () => void
  onCloseCancelModal: () => void
  onConfirmCancel:    () => void
}

function PremiumSubscriptionView({
  user,
  subscription,
  subLoading,
  subError,
  pricing,
  contextLoading,
  contextError,
  hasContext,
  onRetryContext,
  isUpgrading,
  isCancellingSub,
  showCancelModal,
  onRetrySub,
  onExtendPass,
  onOpenCancelModal,
  onCloseCancelModal,
  onConfirmCancel,
}: PremiumSubscriptionViewProps) {
  const [extendCycle, setExtendCycle] = useState<BillingCycle>(
    subscription?.plan.billing_cycle ?? 'monthly',
  )

  useEffect(() => {
    if (subscription?.plan.billing_cycle) {
      setExtendCycle(subscription.plan.billing_cycle)
    }
  }, [subscription?.plan.billing_cycle])

  const subCurrency: 'USD' | 'NGN' =
    subscription?.payment_provider === 'paystack' ? 'NGN' : 'USD'
  const subAmount = subscription
    ? parsePositiveAmount(
        subCurrency === 'NGN' ? subscription.plan.price_ngn : subscription.plan.price_usd,
      ) ??
      (subscription.plan.billing_cycle === 'yearly'
        ? DEFAULT_PRICES[subCurrency].yearly
        : DEFAULT_PRICES[subCurrency].monthly)
    : pricing.yearlyAmount

  const isRecurring = Boolean(subscription?.is_recurring)
  const isCancelling = Boolean(subscription?.cancelled_at) || subscription?.status === 'cancelled'
  const dateLabel = isRecurring
    ? isCancelling
      ? 'Cancels on'
      : 'Next renewal'
    : 'Access expires on'
  const statusBadge = isCancelling
    ? <Badge variant="warning" dot>Cancelling</Badge>
    : subscription?.status === 'past_due'
      ? <Badge variant="danger" dot>Past due</Badge>
      : <Badge variant="success" dot>Active</Badge>

  const extendAmount =
    extendCycle === 'yearly' ? pricing.yearlyAmount : pricing.monthlyAmount
  const currentProviderLabel = subscription
    ? (PROVIDER_LABELS[subscription.payment_provider] ?? subscription.payment_provider)
    : ''
  const isCrossProvider = Boolean(
    subscription && hasContext && pricing.provider !== subscription.payment_provider,
  )

  return (
    <div className="max-w-lg mx-auto py-12 flex flex-col items-center gap-6">
      <div className="w-16 h-16 rounded-full bg-premium-50 border border-premium-200 flex items-center justify-center">
        <Crown className="w-8 h-8 text-premium-600" aria-hidden="true" />
      </div>

      <div className="text-center">
        <h1 className="text-heading-xl text-[var(--color-text-primary)] mb-2">
          You're on Premium
        </h1>
        <p className="text-body-md text-[var(--color-text-secondary)]">
          You have full access to all ClipMide features. Manage your subscription below.
        </p>
      </div>

      {subLoading && !subscription ? (
        <div
          className="w-full bg-[var(--color-bg-primary)] border border-[var(--color-border-tertiary)] rounded-xl p-5 flex flex-col gap-3"
          aria-busy="true"
          aria-label="Loading subscription details"
        >
          <Skeleton height="18px" />
          <Skeleton height="18px" />
          <Skeleton height="18px" />
          <Skeleton height="18px" />
        </div>
      ) : subError && !subscription ? (
        <div
          role="alert"
          className="w-full rounded-xl p-4 border border-danger-200 bg-danger-50 text-danger-800 flex items-center justify-between gap-3"
        >
          <div className="flex items-start gap-2.5">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-danger-600" aria-hidden="true" />
            <p className="text-body-sm">{subError}</p>
          </div>
          <Button
            variant="secondary"
            size="sm"
            leftIcon={<RefreshCw className="w-3.5 h-3.5" />}
            onClick={onRetrySub}
          >
            Retry
          </Button>
        </div>
      ) : !subscription ? (
        <div className="w-full bg-[var(--color-bg-secondary)] border border-[var(--color-border-tertiary)] rounded-xl divide-y divide-[var(--color-border-tertiary)] px-5">
          <div className="flex items-center justify-between py-3">
            <span className="text-body-sm text-[var(--color-text-secondary)]">Plan</span>
            <Badge variant="premium">Premium</Badge>
          </div>
          <div className="flex items-center justify-between py-3">
            <span className="text-body-sm text-[var(--color-text-secondary)]">Status</span>
            <Badge variant="success" dot>Active</Badge>
          </div>
          <div className="flex items-center justify-between py-3">
            <span className="text-body-sm text-[var(--color-text-secondary)]">Access</span>
            <span className="text-body-sm font-medium text-[var(--color-text-primary)]">
              Full workspace entitlement
            </span>
          </div>
          <div className="flex items-center justify-between py-3">
            <span className="text-body-sm text-[var(--color-text-secondary)]">AI credits</span>
            <span className="text-body-sm font-medium text-[var(--color-text-primary)] tabular-nums">
              {user?.credits_balance ?? 100} available
            </span>
          </div>
        </div>
      ) : (
        <>
          <div className="w-full bg-[var(--color-bg-primary)] border border-[var(--color-border-tertiary)] rounded-xl divide-y divide-[var(--color-border-tertiary)] px-5">
            <div className="flex items-center justify-between py-3">
              <span className="text-body-sm text-[var(--color-text-secondary)]">Plan</span>
              <div className="flex items-center gap-2">
                <Badge variant="premium">Premium</Badge>
                <span className="text-caption text-[var(--color-text-tertiary)] capitalize">
                  {subscription.plan.billing_cycle}
                </span>
              </div>
            </div>

            <div className="flex items-center justify-between py-3">
              <span className="text-body-sm text-[var(--color-text-secondary)]">Provider</span>
              <Badge variant="primary">
                {PROVIDER_LABELS[subscription.payment_provider] ?? subscription.payment_provider}
              </Badge>
            </div>

            <div className="flex items-center justify-between py-3">
              <span className="text-body-sm text-[var(--color-text-secondary)]">Status</span>
              {statusBadge}
            </div>

            <div className="flex items-center justify-between py-3">
              <span className="text-body-sm text-[var(--color-text-secondary)]">Billing</span>
              <span className="text-body-sm font-medium text-[var(--color-text-primary)] tabular-nums">
                {formatPrice(subAmount, subCurrency)} /{' '}
                {subscription.plan.billing_cycle === 'yearly' ? 'year' : 'month'}
              </span>
            </div>

            <div className="flex items-center justify-between py-3">
              <span className="text-body-sm text-[var(--color-text-secondary)]">{dateLabel}</span>
              <span className="text-body-sm font-medium text-[var(--color-text-primary)] tabular-nums">
                {formatDisplayDate(subscription.current_period_end)}
              </span>
            </div>

            <div className="flex items-center justify-between py-3">
              <span className="text-body-sm text-[var(--color-text-secondary)]">AI credits</span>
              <span className="text-body-sm font-medium text-[var(--color-text-primary)] tabular-nums">
                {user?.credits_balance ?? subscription.plan.monthly_credits_allowance ?? 100} available
              </span>
            </div>
          </div>

          {isRecurring && !subscription.cancelled_at && (
            <Button variant="danger" size="md" onClick={onOpenCancelModal}>
              Cancel subscription
            </Button>
          )}

          {isRecurring && subscription.cancelled_at && (
            <div className="w-full rounded-xl border border-warning-200 bg-warning-50 text-warning-800 px-4 py-3 text-body-sm text-center">
              Auto-renewal is turned off. Your Premium access remains active until{' '}
              <span className="font-medium tabular-nums">
                {formatDisplayDate(subscription.current_period_end)}
              </span>
              .
            </div>
          )}

          {!isRecurring && (
            <section
              aria-label="Renew or extend pass"
              className="w-full bg-[var(--color-bg-secondary)] border border-[var(--color-border-tertiary)] rounded-xl p-5 flex flex-col gap-4"
            >
              {contextLoading && !hasContext ? (
                <div
                  className="flex flex-col gap-3"
                  aria-busy="true"
                  aria-label="Loading regional pricing"
                >
                  <div>
                    <h2 className="text-heading-sm text-[var(--color-text-primary)]">
                      Renew / Extend pass
                    </h2>
                    <p className="text-caption text-[var(--color-text-secondary)] mt-0.5">
                      Loading regional pricing…
                    </p>
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <Skeleton height="58px" />
                    <Skeleton height="58px" />
                  </div>
                  <Skeleton height="38px" />
                </div>
              ) : (
                <>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h2 className="text-heading-sm text-[var(--color-text-primary)]">
                        Renew / Extend pass
                      </h2>
                      <p className="text-caption text-[var(--color-text-secondary)] mt-0.5">
                        {isCrossProvider
                          ? `Fixed-term ${currentProviderLabel} pass does not auto-renew. Checkout from your current region uses ${pricing.providerName} (${pricing.currency}) and switches to that plan from today rather than adding days to your ${currentProviderLabel} pass.`
                          : hasContext
                            ? `Fixed-term ${currentProviderLabel} pass does not auto-renew. Extending adds time onto your current expiry date.`
                            : `Fixed-term ${currentProviderLabel} pass does not auto-renew. Local pricing must load before you can extend.`}
                      </p>
                    </div>
                    {hasContext && pricing.simulatedMode && (
                      <Badge variant="warning" size="sm" dot>
                        Dev simulation
                      </Badge>
                    )}
                  </div>

                  {contextError && (
                    <div
                      role="alert"
                      className={cn(
                        'w-full rounded-lg p-3 border flex items-center justify-between gap-3',
                        hasContext
                          ? 'border-warning-200 bg-warning-50 text-warning-800'
                          : 'border-danger-200 bg-danger-50 text-danger-800',
                      )}
                    >
                      <div className="flex items-start gap-2">
                        <AlertCircle
                          className={cn(
                            'w-4 h-4 shrink-0 mt-0.5',
                            hasContext ? 'text-warning-600' : 'text-danger-600',
                          )}
                          aria-hidden="true"
                        />
                        <p className="text-body-sm">
                          {hasContext
                            ? `${contextError} Showing previously loaded ${pricing.currency} pricing.`
                            : contextError}
                        </p>
                      </div>
                      <Button
                        variant="secondary"
                        size="sm"
                        loading={contextLoading}
                        leftIcon={<RefreshCw className="w-3.5 h-3.5" />}
                        onClick={onRetryContext}
                      >
                        Retry
                      </Button>
                    </div>
                  )}

                  <div className="grid grid-cols-2 gap-2" role="group" aria-label="Extension duration">
                    {(['monthly', 'yearly'] as const).map((cycle) => {
                      const selected = extendCycle === cycle
                      const amount = cycle === 'yearly' ? pricing.yearlyAmount : pricing.monthlyAmount
                      return (
                        <button
                          key={cycle}
                          type="button"
                          disabled={!hasContext}
                          onClick={() => setExtendCycle(cycle)}
                          aria-pressed={selected}
                          className={cn(
                            'flex flex-col items-start rounded-lg px-3.5 py-2.5 border text-left transition-colors disabled:opacity-50 disabled:cursor-not-allowed',
                            selected
                              ? 'border-primary-600 bg-primary-50 text-primary-900'
                              : 'border-[var(--color-border-secondary)] bg-[var(--color-bg-primary)] text-[var(--color-text-primary)] hover:border-[var(--color-border-primary)]',
                          )}
                        >
                          <span className="text-body-sm font-medium">
                            {isCrossProvider && pricing.isRecurring
                              ? cycle === 'yearly'
                                ? 'Yearly plan (Auto-renews)'
                                : 'Monthly plan (Auto-renews)'
                              : cycle === 'yearly'
                                ? '365-day pass (Yearly)'
                                : '30-day pass (Monthly)'}
                          </span>
                          <span className="text-caption text-[var(--color-text-secondary)] tabular-nums">
                            {hasContext ? (
                              <>
                                {formatPrice(amount, pricing.currency)}
                                {cycle === 'yearly' ? ` · Save ${pricing.savingsPct}%` : ''}
                              </>
                            ) : (
                              'Pricing unavailable'
                            )}
                          </span>
                        </button>
                      )
                    })}
                  </div>

                  <Button
                    variant="primary"
                    size="md"
                    fullWidth
                    loading={isUpgrading}
                    disabled={!hasContext}
                    leftIcon={<Sparkles className="w-4 h-4" />}
                    onClick={() => onExtendPass(extendCycle)}
                  >
                    {isUpgrading
                      ? 'Starting checkout…'
                      : !hasContext
                        ? 'Renew / Extend pass'
                        : isCrossProvider
                          ? `Continue with ${pricing.providerName} (${formatPrice(extendAmount, pricing.currency)})`
                          : `Renew / Extend pass (${formatPrice(extendAmount, pricing.currency)})`}
                  </Button>
                  {hasContext && (
                    <p className="text-caption text-[var(--color-text-tertiary)] text-center">
                      {pricing.simulatedMode
                        ? `Dev simulation: opens a local test payment form instead of redirecting to live ${pricing.providerName}.`
                        : `You'll enter your card or local payment details on ${pricing.providerName}'s secure checkout page next.`}
                    </p>
                  )}
                </>
              )}
            </section>
          )}
        </>
      )}

      <ConfirmModal
        open={showCancelModal}
        onClose={onCloseCancelModal}
        onConfirm={onConfirmCancel}
        title="Cancel Premium subscription?"
        description={`Auto-renewal will be stopped immediately, and your Premium access will continue until ${formatDisplayDate(subscription?.current_period_end)}.`}
        confirmLabel="Yes, cancel subscription"
        cancelLabel="Keep Premium"
        variant="danger"
        loading={isCancellingSub}
      />
    </div>
  )
}

// ── Page ─────────────────────────────────────────────────

export default function PricingPage() {
  const router = useRouter()
  const { user, isLoading: authLoading, updateUser, setCredits } = useAuthStore()
  const { toast } = useToast()

  const [billing, setBilling] = useState<BillingCycle>('yearly')
  const [billingContext, setBillingContext] = useState<BillingContextResponse | null>(null)
  const [contextLoading, setContextLoading] = useState(true)
  const [contextError, setContextError] = useState<string | null>(null)

  const [subscription, setSubscription] = useState<Subscription | null>(null)
  const [subLoading, setSubLoading] = useState(false)
  const [subError, setSubError] = useState<string | null>(null)

  const [isUpgrading, setIsUpgrading] = useState(false)
  const [isVerifyingPayment, setIsVerifyingPayment] = useState(false)
  const [pendingSimulatedCheckout, setPendingSimulatedCheckout] =
    useState<PendingSimulatedCheckout | null>(null)
  const [showCancelModal, setShowCancelModal] = useState(false)
  const [isCancellingSub, setIsCancellingSub] = useState(false)

  const handledCallbackKeyRef = useRef<string | null>(null)
  const unauthCallbackWarnedRef = useRef<string | null>(null)
  const isMountedRef = useRef(true)
  const subFetchSeqRef = useRef(0)
  const skipNextSubFetchRef = useRef(false)

  const userId = user?.id
  const userTier = user?.subscription_tier
  const isPremium = userTier === 'premium'
  const countryOverride = router.isReady ? getQueryString(router.query.country) : undefined
  const pricing = resolvePricingFromContext(billingContext)

  useEffect(() => {
    isMountedRef.current = true
    return () => {
      isMountedRef.current = false
    }
  }, [])

  const fetchBillingContext = useCallback(async () => {
    if (!router.isReady) return
    setContextLoading(true)
    setContextError(null)
    try {
      const res = await apiClient.get<BillingContextResponse>('/billing/context/', {
        params: countryOverride ? { country: countryOverride } : undefined,
      })
      if (!isMountedRef.current) return
      setBillingContext(res.data)
    } catch (err: unknown) {
      if (!isMountedRef.current) return
      setContextError(getApiErrorMessage(err, 'Could not load regional pricing.'))
    } finally {
      if (isMountedRef.current) {
        setContextLoading(false)
      }
    }
  }, [router.isReady, countryOverride])

  const fetchSubscription = useCallback(async () => {
    if (!userId || userTier !== 'premium') {
      setSubscription(null)
      return
    }
    const seq = ++subFetchSeqRef.current
    const isStale = () => !isMountedRef.current || subFetchSeqRef.current !== seq

    setSubLoading(true)
    setSubError(null)
    try {
      const res = await apiClient.get('/billing/subscription/')
      if (isStale()) return

      const extracted = extractSubscription(res.data)
      if (extracted === null && useAuthStore.getState().user?.subscription_tier === 'premium') {
        const meRes = await apiClient.get<User>('/auth/me/')
        if (isStale()) return

        if (meRes.data && typeof meRes.data === 'object') {
          const { updateUser: syncUser, setCredits: syncCredits } = useAuthStore.getState()
          syncUser(meRes.data)
          if (typeof meRes.data.credits_balance === 'number') {
            syncCredits(meRes.data.credits_balance)
          }
        }
      }

      setSubscription(extracted)
    } catch (err: unknown) {
      if (isStale()) return
      setSubError(getApiErrorMessage(err, 'Could not load subscription details.'))
    } finally {
      if (!isStale()) {
        setSubLoading(false)
      }
    }
  }, [userId, userTier])

  useEffect(() => {
    void fetchBillingContext()
  }, [fetchBillingContext])

  useEffect(() => {
    if (userId && isPremium) {
      if (skipNextSubFetchRef.current) {
        skipNextSubFetchRef.current = false
        return () => {
          subFetchSeqRef.current += 1
        }
      }
      void fetchSubscription()
      return () => {
        subFetchSeqRef.current += 1
      }
    }

    subFetchSeqRef.current += 1
    setSubscription(null)
    setSubError(null)
    setSubLoading(false)
    return () => {
      subFetchSeqRef.current += 1
    }
  }, [userId, isPremium, fetchSubscription])

  useEffect(() => {
    if (!router.isReady) return

    const statusParam = getQueryString(router.query.status)
    const verifyParam = getQueryString(router.query.billing_verify)
    if (statusParam !== 'cancelled' && verifyParam !== '1') {
      return
    }

    const callbackKey = [
      statusParam ?? '',
      verifyParam ?? '',
      getQueryString(router.query.provider) ?? '',
      getQueryString(router.query.reference) ?? '',
      getQueryString(router.query.trxref) ?? '',
      getQueryString(router.query.session_id) ?? '',
      getQueryString(router.query.transaction_id) ?? '',
      getQueryString(router.query.tx_ref) ?? '',
      getQueryString(router.query.sim_token) ?? '',
    ].join('|')

    if (handledCallbackKeyRef.current === callbackKey) return

    if (statusParam === 'cancelled') {
      handledCallbackKeyRef.current = callbackKey
      toast.info('Checkout was cancelled. No charge was made.')
      void router.replace('/pricing', undefined, { shallow: true })
      return
    }

    if (!userId) {
      if (!authLoading && unauthCallbackWarnedRef.current !== callbackKey) {
        unauthCallbackWarnedRef.current = callbackKey
        toast.info('Please sign in to verify your payment.')
      }
      return
    }

    handledCallbackKeyRef.current = callbackKey
    const payload = buildVerifyPayload(router.query)

    const verifyCheckoutCallback = async () => {
      setIsVerifyingPayment(true)
      try {
        const verifyRes = await apiClient.post<{
          subscription:    Subscription
          credits_balance: number
          activated:       boolean
        }>('/billing/verify/', payload)
        if (!isMountedRef.current) return

        const verifiedSub = extractSubscription(verifyRes.data)
        const wasAlreadyPremium = useAuthStore.getState().user?.subscription_tier === 'premium'
        try {
          const [meRes, subRes] = await Promise.all([
            apiClient.get<User>('/auth/me/'),
            apiClient.get('/billing/subscription/'),
          ])
          if (!isMountedRef.current) return

          const resolvedSub = extractSubscription(subRes.data) ?? verifiedSub
          subFetchSeqRef.current += 1
          if (resolvedSub && !wasAlreadyPremium && meRes.data.subscription_tier === 'premium') {
            skipNextSubFetchRef.current = true
          }
          updateUser(meRes.data)
          setCredits(meRes.data.credits_balance ?? verifyRes.data.credits_balance ?? 100)
          setSubscription(resolvedSub)
          setSubError(null)
          setSubLoading(false)
        } catch {
          if (!isMountedRef.current) return

          subFetchSeqRef.current += 1
          if (verifiedSub && !wasAlreadyPremium) {
            skipNextSubFetchRef.current = true
          }
          updateUser({
            subscription_tier: 'premium',
            ...(typeof verifyRes.data?.credits_balance === 'number'
              ? { credits_balance: verifyRes.data.credits_balance }
              : {}),
          })
          if (typeof verifyRes.data?.credits_balance === 'number') {
            setCredits(verifyRes.data.credits_balance)
          }
          if (verifiedSub) {
            setSubscription(verifiedSub)
            setSubError(null)
          }
          setSubLoading(false)
        }

        toast.success('Welcome to ClipMide Premium! Your account has been upgraded.')
      } catch (err: unknown) {
        if (!isMountedRef.current) return
        toast.error(
          getApiErrorMessage(err, 'Payment verification failed. Please contact support if you were charged.'),
        )
      } finally {
        if (isMountedRef.current) {
          setIsVerifyingPayment(false)
          void router.replace('/pricing', undefined, { shallow: true })
        }
      }
    }

    void verifyCheckoutCallback()
  }, [router, router.isReady, router.query, userId, authLoading, toast, updateUser, setCredits])

  const handleCheckout = async (cycle: BillingCycle) => {
    if (!user) {
      void router.push('/auth/login?from=/pricing')
      return
    }
    if (!user.is_verified) {
      if (typeof window !== 'undefined') {
        sessionStorage.setItem(POST_VERIFY_REDIRECT_KEY, '/pricing')
      }
      void router.push('/auth/verify-email-pending')
      return
    }

    setIsUpgrading(true)
    try {
      const res = await apiClient.post<{
        checkout_url: string
        reference:    string
        provider:     PaymentProvider
        currency:     'USD' | 'NGN'
        amount:       string
        simulated?:   boolean
      }>(
        '/billing/checkout/',
        { billing_cycle: cycle },
        countryOverride ? { params: { country: countryOverride } } : undefined,
      )

      const checkoutUrl = res.data?.checkout_url
      if (!checkoutUrl) {
        throw new Error('Checkout URL missing from server response.')
      }

      if (res.data?.simulated) {
        const parsedAmount = Number(res.data.amount)
        setPendingSimulatedCheckout({
          checkoutUrl,
          reference:    res.data.reference,
          provider:     res.data.provider,
          currency:     res.data.currency,
          amount:       Number.isFinite(parsedAmount)
            ? parsedAmount
            : cycle === 'yearly'
              ? pricing.yearlyAmount
              : pricing.monthlyAmount,
          billingCycle: cycle,
        })
        setIsUpgrading(false)
        return
      }

      toast.success('Redirecting to checkout…')
      window.location.assign(checkoutUrl)
    } catch (err: unknown) {
      toast.error(getApiErrorMessage(err, 'Failed to start checkout. Please try again.'))
      setIsUpgrading(false)
    }
  }

  const handleConfirmCancel = async () => {
    setIsCancellingSub(true)
    try {
      const res = await apiClient.post<{ subscription: Subscription; detail?: string }>(
        '/billing/cancel/',
      )
      if (!isMountedRef.current) return
      const updated = extractSubscription(res.data)
      if (updated) {
        subFetchSeqRef.current += 1
        setSubscription(updated)
      } else {
        await fetchSubscription()
        if (!isMountedRef.current) return
      }
      setShowCancelModal(false)
      toast.success(
        res.data?.detail ?? 'Subscription scheduled for cancellation at the end of the current period.',
      )
    } catch (err: unknown) {
      if (!isMountedRef.current) return
      toast.error(getApiErrorMessage(err, 'Failed to cancel subscription. Please try again.'))
    } finally {
      if (isMountedRef.current) {
        setIsCancellingSub(false)
      }
    }
  }

  if (isVerifyingPayment) {
    return (
      <div className="max-w-md mx-auto py-20 flex flex-col items-center text-center gap-4">
        <Spinner size="lg" label="Verifying payment…" />
        <div>
          <h1 className="text-heading-lg text-[var(--color-text-primary)] mb-1">
            Confirming your payment
          </h1>
          <p className="text-body-sm text-[var(--color-text-secondary)]">
            Please wait while we verify your checkout and activate your Premium benefits.
          </p>
        </div>
      </div>
    )
  }

  if (isPremium) {
    return (
      <>
        <PremiumSubscriptionView
          user={user}
          subscription={subscription}
          subLoading={subLoading}
          subError={subError}
          pricing={pricing}
          contextLoading={contextLoading}
          contextError={contextError}
          hasContext={Boolean(billingContext)}
          onRetryContext={() => { void fetchBillingContext() }}
          isUpgrading={isUpgrading}
          isCancellingSub={isCancellingSub}
          showCancelModal={showCancelModal}
          onRetrySub={() => { void fetchSubscription() }}
          onExtendPass={(cycle) => { void handleCheckout(cycle) }}
          onOpenCancelModal={() => setShowCancelModal(true)}
          onCloseCancelModal={() => setShowCancelModal(false)}
          onConfirmCancel={() => { void handleConfirmCancel() }}
        />
        <SimulatedCheckoutModal
          checkout={pendingSimulatedCheckout}
          onClose={() => setPendingSimulatedCheckout(null)}
        />
      </>
    )
  }

  if (contextLoading && !billingContext && !contextError) {
    return <PricingLoadingState />
  }

  const premiumFeatures = buildPremiumFeatures(pricing.monthlyCredits)

  return (
    <div className="max-w-content mx-auto flex flex-col gap-8">
      {/* Error banner if regional context fails */}
      {contextError && (
        <div
          role="alert"
          className="max-w-3xl mx-auto w-full rounded-xl border border-danger-200 bg-danger-50 text-danger-800 px-4 py-3 flex items-center justify-between gap-3"
        >
          <div className="flex items-start gap-2.5">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-danger-600" aria-hidden="true" />
            <p className="text-body-sm">
              {contextError} Showing standard USD pricing below.
            </p>
          </div>
          <Button
            variant="secondary"
            size="sm"
            leftIcon={<RefreshCw className="w-3.5 h-3.5" />}
            onClick={() => { void fetchBillingContext() }}
          >
            Retry
          </Button>
        </div>
      )}

      {/* Header */}
      <div className="text-center">
        <h1 className="text-display-md text-[var(--color-text-primary)] mb-3">
          Simple, transparent pricing
        </h1>
        <p className="text-body-lg text-[var(--color-text-secondary)] max-w-lg mx-auto">
          Start free. Upgrade when you're ready to unlock everything.
        </p>
      </div>

      {/* Billing toggle */}
      <div className="flex items-center justify-center gap-3">
        <button
          type="button"
          onClick={() => setBilling('monthly')}
          className={cn(
            'text-body-sm font-medium transition-colors',
            billing === 'monthly'
              ? 'text-[var(--color-text-primary)]'
              : 'text-[var(--color-text-tertiary)]',
          )}
        >
          Monthly
        </button>
        <button
          type="button"
          onClick={() => setBilling(billing === 'monthly' ? 'yearly' : 'monthly')}
          className={cn(
            'relative w-12 h-6 rounded-full transition-colors',
            billing === 'yearly' ? 'bg-primary-600' : 'bg-[var(--color-border-secondary)]',
          )}
          aria-label="Toggle billing cycle"
          role="switch"
          aria-checked={billing === 'yearly'}
        >
          <span
            className={cn(
              'absolute top-1 w-4 h-4 rounded-full bg-white transition-[left] duration-base',
              billing === 'yearly' ? 'left-7' : 'left-1',
            )}
          />
        </button>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setBilling('yearly')}
            className={cn(
              'text-body-sm font-medium transition-colors',
              billing === 'yearly'
                ? 'text-[var(--color-text-primary)]'
                : 'text-[var(--color-text-tertiary)]',
            )}
          >
            Yearly
          </button>
          <Badge variant="success" size="sm">Save {pricing.savingsPct}%</Badge>
        </div>
      </div>

      {/* Plan cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6 max-w-3xl mx-auto w-full">
        <PlanCard
          id="free"
          name="Free"
          description="Perfect for trying ClipMide and light personal use."
          cta="Current plan"
          highlighted={false}
          monthlyPrice={0}
          yearlyPrice={0}
          currency={pricing.currency}
          savingsPct={0}
          features={FREE_FEATURES}
          billing={billing}
          isCurrentPlan={!isPremium}
        />
        <PlanCard
          id="premium"
          name="Premium"
          description="For serious learners, researchers, and content creators."
          cta="Upgrade to Premium"
          highlighted={true}
          monthlyPrice={pricing.monthlyAmount}
          yearlyPrice={pricing.yearlyAmount}
          currency={pricing.currency}
          savingsPct={pricing.savingsPct}
          features={premiumFeatures}
          billing={billing}
          isCurrentPlan={false}
          isUpgrading={isUpgrading}
          onUpgrade={() => { void handleCheckout(billing) }}
        />
      </div>

      {/* Option B Geo-Matched Checkout Box */}
      <MatchedCheckoutCard
        billing={billing}
        currency={pricing.currency}
        providerName={pricing.providerName}
        countryCode={pricing.countryCode}
        isRecurring={pricing.isRecurring}
        simulatedMode={pricing.simulatedMode}
        monthlyAmount={pricing.monthlyAmount}
        yearlyAmount={pricing.yearlyAmount}
        savingsPct={pricing.savingsPct}
        isUpgrading={isUpgrading}
        hasContext={Boolean(billingContext)}
        onCheckout={() => { void handleCheckout(billing) }}
      />

      {/* FAQ */}
      <div className="max-w-2xl mx-auto w-full">
        <h2 className="text-heading-lg text-[var(--color-text-primary)] mb-5 text-center">FAQ</h2>
        <div className="flex flex-col gap-3">
          {[
            {
              q: 'Can I cancel anytime?',
              a: 'Yes — recurring subscriptions can be cancelled in one click and remain active through the end of the current period. Regional passes automatically expire with no recurring charges.',
            },
            {
              q: 'What payment methods do you accept?',
              a: 'Your checkout automatically routes to the best local gateway: Paystack (Cards, Bank Transfer, USSD & mobile wallets in NGN) in Nigeria, Flutterwave (Cards & Mobile Money) across Africa, and Stripe worldwide.',
            },
            {
              q: 'Is the free plan really free?',
              a: 'Yes, completely. No credit card required. The free plan stays free forever with its limits.',
            },
            {
              q: 'What happens to my files if I downgrade?',
              a: 'Your YouTube references are kept. Server-stored files are archived for 30 days then deleted.',
            },
          ].map(({ q, a }) => (
            <div key={q} className="bg-[var(--color-bg-secondary)] rounded-lg p-4">
              <p className="text-body-sm font-medium text-[var(--color-text-primary)] mb-1">{q}</p>
              <p className="text-body-sm text-[var(--color-text-secondary)]">{a}</p>
            </div>
          ))}
        </div>
      </div>

      <SimulatedCheckoutModal
        checkout={pendingSimulatedCheckout}
        onClose={() => setPendingSimulatedCheckout(null)}
      />
    </div>
  )
}

PricingPage.getLayout = function getLayout(page: React.ReactElement) {
  return <AppShell>{page}</AppShell>
}
