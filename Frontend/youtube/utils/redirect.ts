/**
 * Resolves a redirect target from query parameters into a safe relative path.
 * Blocks protocol-relative URLs, backslash prefixes, control characters, and external URLs.
 */
export function getSafeRedirectPath(raw: unknown, fallback = '/dashboard'): string {
  const candidate = Array.isArray(raw) ? raw[0] : raw
  if (typeof candidate !== 'string') return fallback

  const trimmed = candidate.trim()
  if (!trimmed.startsWith('/')) return fallback
  if (trimmed.startsWith('//') || trimmed.startsWith('/\\')) return fallback
  if (/[\u0000-\u001f\u007f]/.test(trimmed)) return fallback

  return trimmed
}
