import { test } from 'node:test'
import assert from 'node:assert/strict'
import { isPublicAuthRequest, extractApiFieldErrors } from '../authErrors.ts'

test('isPublicAuthRequest matches credential-less auth endpoints and excludes protected ones', () => {
  assert.equal(isPublicAuthRequest('/auth/register/'), true)
  assert.equal(isPublicAuthRequest('/auth/login/'), true)
  assert.equal(isPublicAuthRequest('/auth/refresh/'), true)
  assert.equal(isPublicAuthRequest('/auth/verify-email/?next=/pricing'), true)
  assert.equal(isPublicAuthRequest('http://localhost:8000/api/auth/social/google/'), true)

  assert.equal(isPublicAuthRequest('/auth/me/'), false)
  assert.equal(isPublicAuthRequest('/auth/logout/'), false)
  assert.equal(isPublicAuthRequest('/auth/send-verification/'), false)
  assert.equal(isPublicAuthRequest('/billing/checkout/'), false)
  assert.equal(isPublicAuthRequest(undefined), false)
})

test('extractApiFieldErrors parses custom_exception_handler details and applies aliases', () => {
  const err = {
    response: {
      data: {
        error: {
          code: 'validation_error',
          message: 'Request validation failed.',
          details: [
            { field: 'email', message: 'user with this email already exists.' },
            { field: 'password', message: 'This password is too common.' },
            { field: 'password', message: 'Second error should not overwrite first.' },
            { field: 'password2', message: 'Passwords do not match.' },
          ],
        },
      },
    },
  }

  assert.deepEqual(
    extractApiFieldErrors(err, { password2: 'confirm_password' }),
    {
      email: 'user with this email already exists.',
      password: 'This password is too common.',
      confirm_password: 'Passwords do not match.',
    }
  )
})

test('extractApiFieldErrors ignores error envelope without field details', () => {
  const err = {
    response: {
      data: {
        error: {
          code: 'unauthorized',
          message: 'Given token not valid for any token type',
        },
      },
    },
  }
  assert.deepEqual(extractApiFieldErrors(err), {})
})
