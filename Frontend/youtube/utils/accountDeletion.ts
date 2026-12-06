export interface ActivePaidSubscriptionInfo {
  currentPeriodEnd: string
  isRecurring: boolean
  isCancelled: boolean
  paymentProvider: string
}

/**
 * Parse `/api/billing/subscription/` response and return metadata when the user
 * has an active or trialing unexpired non-free subscription.
 */
export function parseActivePaidSubscription(
  payload: unknown,
  nowMs: number = Date.now()
): ActivePaidSubscriptionInfo | null {
  if (!payload || typeof payload !== 'object') return null

  const record = payload as Record<string, unknown>
  if ('subscription' in record && record.subscription === null) {
    return null
  }

  const rawStatus = typeof record.status === 'string' ? record.status.trim().toLowerCase() : ''
  if (rawStatus !== 'active' && rawStatus !== 'trialing') {
    return null
  }

  const plan = record.plan as { name?: unknown } | null | undefined
  const planName = typeof plan?.name === 'string' ? plan.name.trim().toLowerCase() : ''
  if (!planName || planName === 'free') {
    return null
  }

  const periodEnd = typeof record.current_period_end === 'string' ? record.current_period_end : ''
  const endMs = Date.parse(periodEnd)
  if (!Number.isFinite(endMs) || endMs <= nowMs) {
    return null
  }

  return {
    currentPeriodEnd: periodEnd,
    isRecurring: Boolean(record.is_recurring),
    isCancelled: Boolean(record.cancelled_at),
    paymentProvider: typeof record.payment_provider === 'string' ? record.payment_provider : '',
  }
}

export interface CanSubmitDeleteAccountParams {
  confirmation: string
  hasPassword: boolean | undefined
  currentPassword: string
  hasBlockingSubscription: boolean
  statusReady: boolean
  isSubmitting: boolean
}

/**
 * Return true only when account deletion eligibility and required confirmation inputs are met.
 */
export function canSubmitDeleteAccount({
  confirmation,
  hasPassword,
  currentPassword,
  hasBlockingSubscription,
  statusReady,
  isSubmitting,
}: CanSubmitDeleteAccountParams): boolean {
  if (isSubmitting || !statusReady || hasBlockingSubscription) {
    return false
  }
  if (confirmation.trim() !== 'DELETE') {
    return false
  }
  if (hasPassword !== false && !currentPassword) {
    return false
  }
  return true
}
