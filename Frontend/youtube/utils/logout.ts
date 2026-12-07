export interface PerformLogoutDeps {
  refreshToken:     string | null | undefined
  revokeRefresh:    (refreshToken: string) => Promise<unknown>
  clearAuth:        () => void
  clearQueryCache?: () => void
  navigate:         (path: string) => void | Promise<unknown>
}

export interface SidebarProfileDisplay {
  displayName: string
  avatarName:  string
  avatarUrl:   string | null
}

/**
 * Revoke the refresh token best-effort on the server, then always wipe local
 * caches/auth state and navigate to `/auth/login`.
 */
export async function performLogout({
  refreshToken,
  revokeRefresh,
  clearAuth,
  clearQueryCache,
  navigate,
}: PerformLogoutDeps): Promise<void> {
  try {
    if (refreshToken) {
      await revokeRefresh(refreshToken)
    }
  } catch {
    // Best-effort server revocation: never trap the user if offline or token expired
  } finally {
    clearQueryCache?.()
    clearAuth()
    await navigate('/auth/login')
  }
}

/**
 * Derive Sidebar footer display metadata from the authenticated user without
 * falling back to mock names or placeholder avatar URLs.
 */
export function getSidebarProfileDisplay(
  user?: { first_name?: string; last_name?: string; avatar_url?: string | null } | null
): SidebarProfileDisplay {
  const fullName = user ? `${user.first_name ?? ''} ${user.last_name ?? ''}`.trim() : ''
  return {
    displayName: fullName || 'Account',
    avatarName:  fullName,
    avatarUrl:   user?.avatar_url || null,
  }
}
