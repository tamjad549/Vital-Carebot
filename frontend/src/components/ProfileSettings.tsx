import React, { useState } from 'react'
import { Check, KeyRound, Mail, ShieldCheck, User as UserIcon } from 'lucide-react'
import { request } from '../api'
import { browserTimezoneLabel, type User } from '../types'

type Props = {
  user: User
  onUserUpdated: (user: User) => void
  onNotice: (message: string) => void
}

export function ProfileSettings({ user, onUserUpdated, onNotice }: Props) {
  const [name, setName] = useState(user.name)
  const [savingName, setSavingName] = useState(false)
  const [pwForm, setPwForm] = useState({ current_password: '', new_password: '', confirm_password: '' })
  const [savingPw, setSavingPw] = useState(false)
  const [error, setError] = useState('')
  const [pwError, setPwError] = useState('')

  async function saveProfile(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    setSavingName(true)
    try {
      const updated = await request<User>('/api/auth/me', {
        method: 'PATCH',
        body: JSON.stringify({ name: name.trim() }),
      })
      onUserUpdated(updated)
      onNotice('Profile updated.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update profile')
    } finally {
      setSavingName(false)
    }
  }

  async function changePassword(e: React.FormEvent) {
    e.preventDefault()
    setPwError('')
    if (pwForm.new_password !== pwForm.confirm_password) {
      setPwError('New passwords do not match.')
      return
    }
    setSavingPw(true)
    try {
      await request('/api/auth/change-password', {
        method: 'POST',
        body: JSON.stringify({
          current_password: pwForm.current_password,
          new_password: pwForm.new_password,
        }),
      })
      setPwForm({ current_password: '', new_password: '', confirm_password: '' })
      onNotice('Password changed. Other active sessions were revoked.')
    } catch (err) {
      setPwError(err instanceof Error ? err.message : 'Could not change password')
    } finally {
      setSavingPw(false)
    }
  }

  async function resendVerify() {
    try {
      await request('/api/auth/verification/request', {
        method: 'POST',
        body: JSON.stringify({ email: user.email }),
      })
      onNotice('If email delivery is configured, a verification link will be sent.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not request verification email')
    }
  }

  return (
    <div className="settings-stack">
      <div className="panel table-panel">
        <div className="panel-head">
          <div>
            <h3>Account profile</h3>
            <p>Manage your display name and review account details.</p>
          </div>
          <span className={`status ${user.email_verified ? 'confirmed' : 'pending'}`}>
            {user.email_verified ? 'Email verified' : 'Email unverified'}
          </span>
        </div>
        {error && <div className="form-error account-error">{error}</div>}
        <form className="profile-form" onSubmit={saveProfile}>
          <label>
            <span className="inline-label">
              <UserIcon size={13} /> Display name
            </span>
            <input required minLength={2} maxLength={120} value={name} onChange={e => setName(e.target.value)} />
          </label>
          <label>
            <span className="inline-label">
              <Mail size={13} /> Email address
            </span>
            <input disabled value={user.email} />
          </label>
          <label>
            Role
            <input disabled value={user.role[0].toUpperCase() + user.role.slice(1)} />
          </label>
          <label>
            Browser timezone
            <input disabled value={browserTimezoneLabel()} />
          </label>
          <div className="profile-actions">
            <button className="button primary small" disabled={savingName || !name.trim()}>
              <Check size={14} /> {savingName ? 'Saving…' : 'Save profile'}
            </button>
            {!user.email_verified && (
              <button type="button" className="button outline small" onClick={() => void resendVerify()}>
                Resend verification email
              </button>
            )}
          </div>
        </form>
      </div>

      <div className="panel table-panel">
        <div className="panel-head">
          <div>
            <h3>Change password</h3>
            <p>Updating your password signs out all other devices immediately.</p>
          </div>
          <span className="secure-label">
            <ShieldCheck size={14} /> Argon2 protected
          </span>
        </div>
        {pwError && <div className="form-error account-error">{pwError}</div>}
        <form className="profile-form" onSubmit={changePassword}>
          <label>
            <span className="inline-label">
              <KeyRound size={13} /> Current password
            </span>
            <input
              type="password"
              required
              autoComplete="current-password"
              value={pwForm.current_password}
              onChange={e => setPwForm({ ...pwForm, current_password: e.target.value })}
            />
          </label>
          <label>
            New password
            <input
              type="password"
              required
              minLength={10}
              autoComplete="new-password"
              placeholder="At least 10 characters"
              value={pwForm.new_password}
              onChange={e => setPwForm({ ...pwForm, new_password: e.target.value })}
            />
          </label>
          <label>
            Confirm new password
            <input
              type="password"
              required
              minLength={10}
              autoComplete="new-password"
              value={pwForm.confirm_password}
              onChange={e => setPwForm({ ...pwForm, confirm_password: e.target.value })}
            />
          </label>
          <div className="profile-actions">
            <button className="button primary small" disabled={savingPw}>
              {savingPw ? 'Updating…' : 'Update password'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
