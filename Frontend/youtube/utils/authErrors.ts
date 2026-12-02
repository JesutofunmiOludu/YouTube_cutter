const PUBLIC_AUTH_PATHS = new Set([
  '/auth/login',
  '/auth/register',
  '/auth/refresh',
  '/auth/verify-email',
  '/auth/social/google',
])

/**
 * Return true for credential-less /auth/ endpoints that must ignore stored JWTs.
 */
export function isPublicAuthRequest(url?: string): boolean {
  if (!url) return false
  const withoutOrigin = url.replace(/^https?:\/\/[^/]+/i, '')
  const pathOnly = withoutOrigin.split('?')[0].split('#')[0].replace(/\/+$/, '')
  const normalized = pathOnly.startsWith('/api/') ? pathOnly.slice(4) : pathOnly
  return PUBLIC_AUTH_PATHS.has(normalized)
}

/**
 * Extract field-level validation errors from DRF responses
 * (both custom_exception_handler `{ error: { details: [{ field, message }] } }`
 * and legacy flat `{ field: [messages] }` payloads).
 */
export function extractApiFieldErrors(
  err: unknown,
  fieldAliases?: Record<string, string>
): Record<string, string> {
  const data = (err as { response?: { data?: unknown } })?.response?.data
  if (!data || typeof data !== 'object') return {}

  const result: Record<string, string> = {}
  const record = data as Record<string, unknown>

  const errorObj = record.error as { details?: unknown } | undefined
  if (errorObj && typeof errorObj === 'object' && Array.isArray(errorObj.details)) {
    for (const item of errorObj.details) {
      if (!item || typeof item !== 'object') continue
      const rawField = (item as { field?: unknown }).field
      const rawMsg = (item as { message?: unknown }).message
      if (typeof rawField !== 'string' || typeof rawMsg !== 'string' || !rawMsg) continue
      if (rawField === 'non_field_errors' || rawField === 'detail') continue
      const targetField = fieldAliases?.[rawField] ?? rawField
      if (!(targetField in result)) {
        result[targetField] = rawMsg
      }
    }
    return result
  }

  for (const [rawField, rawValue] of Object.entries(record)) {
    if (
      rawField === 'non_field_errors' ||
      rawField === 'detail' ||
      rawField === 'error' ||
      rawField === 'message'
    ) {
      continue
    }
    const msg = Array.isArray(rawValue) ? rawValue[0] : rawValue
    if (typeof msg !== 'string' || !msg) continue
    const targetField = fieldAliases?.[rawField] ?? rawField
    if (!(targetField in result)) {
      result[targetField] = msg
    }
  }

  return result
}
