import React, { useState } from 'react'
import { ArrowRight, HeartPulse, ShieldCheck, X } from 'lucide-react'
import { request } from '../api'
import type { User } from '../types'

type Props = {
  open: boolean
  resetToken: string
  initialRegister: boolean
  onClose: () => void
  onAuthenticated: (user: User) => void
  onNotice: (message: string) => void
  onClearResetToken: () => void
}

export function AuthModal({
  open,
  resetToken,
  initialRegister,
  onClose,
  onAuthenticated,
  onNotice,
  onClearResetToken,
}: Props) {
  const [forgot, setForgot] = useState(false)
  const [register, setRegister] = useState(initialRegister)
  const [authError, setAuthError] = useState('')
  const [authBusy, setAuthBusy] = useState(false)
  const [authForm, setAuthForm] = useState({ name: '', email: '', password: '' })

  React.useEffect(() => {
    setRegister(initialRegister)
    setForgot(false)
    setAuthError('')
  }, [initialRegister, open])

  if (!open) return null

  const authHeading = resetToken
    ? 'Set a new password'
    : forgot
      ? 'Reset your password'
      : register
        ? 'Create your account'
        : 'Good to see you again.'
  const authDescription = resetToken
    ? 'Choose a new password with at least 10 characters.'
    : forgot
      ? 'Enter your email and we will send recovery instructions if email delivery is configured.'
      : register
        ? 'Create a patient account to ask clinic questions and book visits. Staff and Admin accounts are provisioned by a clinic administrator.'
        : 'Sign in to your clinic workspace.'
  const authSubmitLabel = resetToken
    ? 'Update password'
    : forgot
      ? 'Send reset link'
      : register
        ? 'Create account'
        : 'Sign in'

  async function submitAuth(e: React.FormEvent) {
    e.preventDefault()
    setAuthError('')
    setAuthBusy(true)
    try {
      if (resetToken) {
        await request('/api/auth/password-reset/confirm', {
          method: 'POST',
          body: JSON.stringify({ token: resetToken, password: authForm.password }),
        })
        onClearResetToken()
        setAuthForm({ ...authForm, password: '' })
        onNotice('Password changed. Sign in with your new password.')
      } else if (forgot) {
        const out = await request<{ message: string }>('/api/auth/password-reset/request', {
          method: 'POST',
          body: JSON.stringify({ email: authForm.email }),
        })
        onNotice(out.message)
        setForgot(false)
      } else if (register) {
        const out = await request<{ name: string; verification_required: boolean; verification_sent: boolean }>(
          '/api/auth/register',
          { method: 'POST', body: JSON.stringify(authForm) },
        )
        onNotice(
          out.verification_required
            ? out.verification_sent
              ? 'Account created. Check your email to verify before signing in.'
              : 'Account created. Email delivery needs configuration; ask the clinic administrator.'
            : `Account created for ${out.name}. You can sign in.`,
        )
        setRegister(false)
      } else {
        const out = await request<{ user: User }>('/api/auth/login', {
          method: 'POST',
          body: JSON.stringify({ email: authForm.email, password: authForm.password }),
        })
        setAuthForm({ name: '', email: '', password: '' })
        onAuthenticated(out.user)
        onClose()
      }
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Request failed')
    } finally {
      setAuthBusy(false)
    }
  }

  async function resendVerification() {
    if (!authForm.email.trim()) {
      setAuthError('Enter your email address first to resend verification.')
      return
    }
    setAuthError('')
    try {
      await request('/api/auth/verification/request', {
        method: 'POST',
        body: JSON.stringify({ email: authForm.email.trim() }),
      })
      onNotice('If the account needs verification and email is configured, a link will be sent.')
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Could not request verification')
    }
  }

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="auth-modal-heading"
      onMouseDown={e => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="modal">
        <button className="icon-btn modal-close" onClick={onClose} aria-label="Close">
          <X size={18} />
        </button>
        <div className="modal-brand">
          <div className="brand-mark">
            <HeartPulse size={18} />
          </div>
        </div>
        <div className="eyebrow">WELCOME TO VITAL CAREBOT</div>
        <h2 id="auth-modal-heading">{authHeading}</h2>
        <p>{authDescription}</p>
        <form onSubmit={submitAuth}>
          {!resetToken && !forgot && register && (
            <label>
              Full name
              <input
                required
                minLength={2}
                value={authForm.name}
                onChange={e => setAuthForm({ ...authForm, name: e.target.value })}
                placeholder="Your name"
              />
            </label>
          )}
          {!resetToken && (
            <label>
              Email address
              <input
                type="email"
                required
                autoComplete="email"
                value={authForm.email}
                onChange={e => setAuthForm({ ...authForm, email: e.target.value })}
                placeholder="you@example.com"
              />
            </label>
          )}
          {!forgot && (
            <label>
              {resetToken ? 'New password' : 'Password'}
              <input
                type="password"
                required
                autoComplete={register || resetToken ? 'new-password' : 'current-password'}
                minLength={register || resetToken ? 10 : 1}
                value={authForm.password}
                onChange={e => setAuthForm({ ...authForm, password: e.target.value })}
                placeholder={register || resetToken ? 'At least 10 characters' : 'Your password'}
              />
            </label>
          )}
          {authError && <div className="form-error">{authError}</div>}
          <button className="button primary full" type="submit" disabled={authBusy}>
            {authBusy ? 'Please wait…' : authSubmitLabel} <ArrowRight size={16} />
          </button>
        </form>
        {!resetToken && !forgot && !register && (
          <div className="auth-links">
            <button
              type="button"
              className="link-inline"
              onClick={() => {
                setForgot(true)
                setAuthError('')
              }}
            >
              Forgot password?
            </button>
            <button type="button" className="link-inline" onClick={() => void resendVerification()}>
              Resend verification
            </button>
          </div>
        )}
        <div className="switch-auth">
          {resetToken ? (
            <>
              Done resetting?{' '}
              <button
                type="button"
                onClick={() => {
                  onClearResetToken()
                  setAuthError('')
                }}
              >
                Back to sign in
              </button>
            </>
          ) : forgot ? (
            <>
              Remembered your password?{' '}
              <button
                type="button"
                onClick={() => {
                  setForgot(false)
                  setAuthError('')
                }}
              >
                Back to sign in
              </button>
            </>
          ) : (
            <>
              {register ? 'Already have an account?' : 'New to Vital CareBot?'}{' '}
              <button
                type="button"
                onClick={() => {
                  setRegister(!register)
                  setAuthError('')
                }}
              >
                {register ? 'Sign in' : 'Create account'}
              </button>
            </>
          )}
        </div>
        <div className="modal-privacy">
          <ShieldCheck size={14} /> Your session uses HttpOnly cookies with CSRF protection.
        </div>
      </div>
    </div>
  )
}
