import { test } from 'node:test'
import assert from 'node:assert/strict'
import { getSafeRedirectPath } from '../redirect.ts'

test('getSafeRedirectPath allows relative internal paths and query strings', () => {
  assert.equal(getSafeRedirectPath('/pricing'), '/pricing')
  assert.equal(getSafeRedirectPath('/pricing?country=NG'), '/pricing?country=NG')
  assert.equal(getSafeRedirectPath('  /pricing  '), '/pricing')
  assert.equal(getSafeRedirectPath(['/pricing', '/dashboard']), '/pricing')
})

test('getSafeRedirectPath blocks protocol-relative and backslash redirects', () => {
  assert.equal(getSafeRedirectPath('//evil.com'), '/dashboard')
  assert.equal(getSafeRedirectPath('/\\evil.com'), '/dashboard')
})

test('getSafeRedirectPath blocks external URLs and control characters', () => {
  assert.equal(getSafeRedirectPath('https://evil.com'), '/dashboard')
  assert.equal(getSafeRedirectPath('javascript:alert(1)'), '/dashboard')
  assert.equal(getSafeRedirectPath('/pricing\nLocation: https://evil.com'), '/dashboard')
  assert.equal(getSafeRedirectPath('/pricing\x00'), '/dashboard')
})

test('getSafeRedirectPath returns fallback for missing or empty values', () => {
  assert.equal(getSafeRedirectPath(undefined, '/dashboard'), '/dashboard')
  assert.equal(getSafeRedirectPath('', '/custom'), '/custom')
  assert.equal(getSafeRedirectPath([], '/custom'), '/custom')
})
