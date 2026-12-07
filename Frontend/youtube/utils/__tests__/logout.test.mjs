import { test } from 'node:test'
import assert from 'node:assert/strict'
import { performLogout, getSidebarProfileDisplay } from '../logout.ts'

test('performLogout revokes refresh token before clearing query cache, auth, and navigating', async () => {
  const calls = []

  await performLogout({
    refreshToken: 'refresh-jwt-123',
    revokeRefresh: async (token) => {
      calls.push(['revoke', token])
    },
    clearQueryCache: () => {
      calls.push(['clearQueryCache'])
    },
    clearAuth: () => {
      calls.push(['clearAuth'])
    },
    navigate: (path) => {
      calls.push(['navigate', path])
    },
  })

  assert.deepEqual(calls, [
    ['revoke', 'refresh-jwt-123'],
    ['clearQueryCache'],
    ['clearAuth'],
    ['navigate', '/auth/login'],
  ])
})

test('performLogout still clears auth and navigates if server revocation fails or refresh token is missing', async () => {
  const callsWhenRejected = []
  await performLogout({
    refreshToken: 'expired-refresh',
    revokeRefresh: async () => {
      callsWhenRejected.push('revoke-attempted')
      throw new Error('Network Error')
    },
    clearQueryCache: () => {
      callsWhenRejected.push('clearQueryCache')
    },
    clearAuth: () => {
      callsWhenRejected.push('clearAuth')
    },
    navigate: (path) => {
      callsWhenRejected.push(`navigate:${path}`)
    },
  })

  assert.deepEqual(callsWhenRejected, [
    'revoke-attempted',
    'clearQueryCache',
    'clearAuth',
    'navigate:/auth/login',
  ])

  const callsWithoutToken = []
  await performLogout({
    refreshToken: null,
    revokeRefresh: async () => {
      callsWithoutToken.push('should-not-call')
    },
    clearAuth: () => {
      callsWithoutToken.push('clearAuth')
    },
    navigate: (path) => {
      callsWithoutToken.push(`navigate:${path}`)
    },
  })

  assert.deepEqual(callsWithoutToken, ['clearAuth', 'navigate:/auth/login'])
})

test('getSidebarProfileDisplay uses user name and null avatar instead of hardcoded placeholder mock data', () => {
  assert.deepEqual(
    getSidebarProfileDisplay({
      first_name: 'Kunle',
      last_name: 'Okafor',
      avatar_url: null,
    }),
    {
      displayName: 'Kunle Okafor',
      avatarName: 'Kunle Okafor',
      avatarUrl: null,
    }
  )

  assert.deepEqual(
    getSidebarProfileDisplay({
      first_name: 'Ada',
      last_name: '',
      avatar_url: 'https://example.com/ada.png',
    }),
    {
      displayName: 'Ada',
      avatarName: 'Ada',
      avatarUrl: 'https://example.com/ada.png',
    }
  )

  assert.deepEqual(getSidebarProfileDisplay(null), {
    displayName: 'Account',
    avatarName: '',
    avatarUrl: null,
  })
})
