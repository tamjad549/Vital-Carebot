import React, { useCallback, useEffect, useState } from 'react'
import { ArrowRight, CalendarDays, Plus, X } from 'lucide-react'
import { request } from '../api'
import {
  browserTimezoneLabel,
  DAYS,
  localMinDatetimeValue,
  toDatetimeLocalValue,
  type Appointment,
  type AvailabilityRule,
  type DoctorException,
  type User,
} from '../types'

type PanelProps = {
  user: User
  appointments: Appointment[]
  search: string
  onChanged: () => Promise<void>
  onOpenBooking: () => void
  onOpenReschedule: (item: Appointment) => void
  onNotice: (message: string) => void
}

export function AppointmentsPanel({
  user,
  appointments,
  search,
  onChanged,
  onOpenBooking,
  onOpenReschedule,
  onNotice,
}: PanelProps) {
  const [statusFilter, setStatusFilter] = useState('')
  const tz = browserTimezoneLabel()

  async function updateStatus(id: number, status: 'confirmed' | 'completed' | 'cancelled') {
    try {
      if (status === 'cancelled') {
        await request(`/api/appointments/${id}/cancel`, { method: 'PATCH' })
      } else {
        await request(`/api/admin/appointments/${id}/status`, {
          method: 'PATCH',
          body: JSON.stringify({ status }),
        })
      }
      await onChanged()
      onNotice(`Appointment marked ${status}.`)
    } catch (err) {
      onNotice(err instanceof Error ? err.message : 'Could not update appointment')
    }
  }

  const filtered = appointments.filter(a => {
    const matchesSearch = `${a.doctor} ${a.reason} ${a.status}`.toLowerCase().includes(search.toLowerCase())
    const matchesStatus = !statusFilter || a.status === statusFilter
    return matchesSearch && matchesStatus
  })

  return (
    <>
      <div className="panel table-panel">
        <div className="panel-head">
          <div>
            <h3>{user.role === 'patient' ? 'Your appointments' : 'Clinic appointments'}</h3>
            <p>
              {user.role === 'patient'
                ? `Times displayed in your local timezone (${tz}).`
                : `Confirm, reschedule, complete, or cancel visits (${tz}).`}
            </p>
          </div>
          <div className="conversation-actions">
            <select
              className="filter-select"
              aria-label="Filter appointments by status"
              value={statusFilter}
              onChange={e => setStatusFilter(e.target.value)}
            >
              <option value="">All statuses</option>
              <option value="pending">Pending</option>
              <option value="confirmed">Confirmed</option>
              <option value="completed">Completed</option>
              <option value="cancelled">Cancelled</option>
            </select>
            {user.role === 'patient' && (
              <button className="button primary small" onClick={onOpenBooking}>
                <Plus size={15} /> New booking
              </button>
            )}
          </div>
        </div>
        {filtered.length === 0 ? (
          <div className="empty-state">
            <div className="empty-icon">
              <CalendarDays size={21} />
            </div>
            <strong>No appointments to show</strong>
            <span>{user.role === 'patient' ? 'Start by requesting your first visit.' : 'No matching appointments found.'}</span>
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>DATE & TIME ({tz})</th>
                  <th>PROVIDER</th>
                  <th>REASON</th>
                  <th>STATUS</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {filtered.map(a => (
                  <tr key={a.id}>
                    <td>{new Date(a.starts_at).toLocaleString()}</td>
                    <td>{a.doctor}</td>
                    <td>{a.reason || '—'}</td>
                    <td>
                      <span className={`status ${a.status}`}>{a.status}</span>
                    </td>
                    <td>
                      <div className="action-group">
                        {(user.role === 'staff' || user.role === 'admin') && a.status === 'pending' && (
                          <button className="row-action confirm" onClick={() => void updateStatus(a.id, 'confirmed')}>
                            Confirm
                          </button>
                        )}
                        {(user.role === 'staff' || user.role === 'admin') &&
                          (a.status === 'pending' || a.status === 'confirmed') && (
                            <button className="row-action complete" onClick={() => void updateStatus(a.id, 'completed')}>
                              Complete
                            </button>
                          )}
                        {!['cancelled', 'completed'].includes(a.status) && (
                          <button className="row-action complete" onClick={() => onOpenReschedule(a)}>
                            Reschedule
                          </button>
                        )}
                        {!['cancelled', 'completed'].includes(a.status) && (
                          <button className="row-action" onClick={() => void updateStatus(a.id, 'cancelled')}>
                            Cancel
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {(user.role === 'staff' || user.role === 'admin') && <AvailabilityConsole onNotice={onNotice} />}
    </>
  )
}

export function BookingModal({
  open,
  onClose,
  onBooked,
  onNotice,
}: {
  open: boolean
  onClose: () => void
  onBooked: () => Promise<void>
  onNotice: (message: string) => void
}) {
  const [selectedLocal, setSelectedLocal] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  if (!open) return null

  const utcPreview =
    selectedLocal && !Number.isNaN(new Date(selectedLocal).getTime())
      ? new Date(selectedLocal).toISOString().replace('T', ' ').slice(0, 16) + ' UTC'
      : ''

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    setError('')
    const form = new FormData(e.currentTarget)
    const raw = String(form.get('starts_at') || '')
    const parsed = new Date(raw)
    if (Number.isNaN(parsed.getTime()) || parsed.getTime() <= Date.now()) {
      setError('Choose a valid future date and time.')
      return
    }
    setBusy(true)
    try {
      await request('/api/appointments', {
        method: 'POST',
        body: JSON.stringify({
          doctor: String(form.get('doctor') || 'Clinic team'),
          starts_at: parsed.toISOString(),
          reason: String(form.get('reason') || ''),
        }),
      })
      await onBooked()
      setSelectedLocal('')
      onClose()
      onNotice('Appointment request submitted.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Booking failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="booking-modal-heading"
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
            <CalendarDays size={18} />
          </div>
        </div>
        <div className="eyebrow">APPOINTMENT REQUEST</div>
        <h2 id="booking-modal-heading">Plan your next visit.</h2>
        <p>Select a time in your local timezone ({browserTimezoneLabel()}). Staff will confirm availability.</p>
        <form onSubmit={submit}>
          <label>
            Provider
            <input name="doctor" required minLength={2} defaultValue="Clinic team" />
          </label>
          <label>
            Date and time ({browserTimezoneLabel()})
            <input
              name="starts_at"
              type="datetime-local"
              required
              min={localMinDatetimeValue()}
              value={selectedLocal}
              onChange={e => setSelectedLocal(e.target.value)}
            />
          </label>
          {utcPreview && <small className="tz-preview">Equivalent UTC slot: {utcPreview}</small>}
          <label>
            What is your visit about? <span className="optional">Optional</span>
            <input name="reason" maxLength={300} placeholder="A brief note for the clinic" />
          </label>
          {error && <div className="form-error">{error}</div>}
          <button className="button primary full" type="submit" disabled={busy}>
            {busy ? 'Submitting…' : 'Send appointment request'} <ArrowRight size={16} />
          </button>
        </form>
      </div>
    </div>
  )
}

export function RescheduleModal({
  target,
  onClose,
  onSaved,
  onNotice,
}: {
  target: Appointment | null
  onClose: () => void
  onSaved: () => Promise<void>
  onNotice: (message: string) => void
}) {
  const [selectedLocal, setSelectedLocal] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    setSelectedLocal(target ? toDatetimeLocalValue(target.starts_at) : '')
    setError('')
  }, [target])

  if (!target) return null

  const utcPreview =
    selectedLocal && !Number.isNaN(new Date(selectedLocal).getTime())
      ? new Date(selectedLocal).toISOString().replace('T', ' ').slice(0, 16) + ' UTC'
      : ''

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (!target) return
    setError('')
    const parsed = new Date(selectedLocal)
    if (Number.isNaN(parsed.getTime()) || parsed.getTime() <= Date.now()) {
      setError('Choose a valid future date and time.')
      return
    }
    const form = new FormData(e.currentTarget)
    setBusy(true)
    try {
      await request(`/api/appointments/${target.id}/reschedule`, {
        method: 'PATCH',
        body: JSON.stringify({
          doctor: String(form.get('doctor') || target.doctor),
          starts_at: parsed.toISOString(),
        }),
      })
      await onSaved()
      onClose()
      onNotice('Appointment rescheduled.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Reschedule failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="reschedule-modal-heading"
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
            <CalendarDays size={18} />
          </div>
        </div>
        <div className="eyebrow">RESCHEDULE APPOINTMENT</div>
        <h2 id="reschedule-modal-heading">Choose a new time.</h2>
        <p>Update appointment #{target.id}. Patient reschedules reset confirmed visits to pending.</p>
        <form onSubmit={submit}>
          <label>
            Provider
            <input name="doctor" required minLength={2} defaultValue={target.doctor} />
          </label>
          <label>
            New date and time ({browserTimezoneLabel()})
            <input
              name="starts_at"
              type="datetime-local"
              required
              min={localMinDatetimeValue()}
              value={selectedLocal}
              onChange={e => setSelectedLocal(e.target.value)}
            />
          </label>
          {utcPreview && <small className="tz-preview">Equivalent UTC slot: {utcPreview}</small>}
          {error && <div className="form-error">{error}</div>}
          <button className="button primary full" type="submit" disabled={busy}>
            {busy ? 'Saving…' : 'Save new time'} <ArrowRight size={16} />
          </button>
        </form>
      </div>
    </div>
  )
}

function AvailabilityConsole({ onNotice }: { onNotice: (m: string) => void }) {
  const [rules, setRules] = useState<AvailabilityRule[]>([])
  const [exceptions, setExceptions] = useState<DoctorException[]>([])
  const [form, setForm] = useState({ doctor: 'Clinic team', day_of_week: 0, start_time: '09:00', end_time: '17:00' })
  const [excForm, setExcForm] = useState({
    doctor: 'Clinic team',
    all_providers: true,
    exception_date: '',
    start_time: '',
    end_time: '',
    reason: '',
  })
  const [error, setError] = useState('')

  const refresh = useCallback(async () => {
    try {
      const [r, e] = await Promise.all([
        request<AvailabilityRule[]>('/api/doctors/availability'),
        request<DoctorException[]>('/api/doctors/exceptions'),
      ])
      setRules(r)
      setExceptions(e)
      setError('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load availability')
    }
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  async function createRule(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    try {
      await request('/api/admin/availability', {
        method: 'POST',
        body: JSON.stringify({ ...form, day_of_week: Number(form.day_of_week) }),
      })
      await refresh()
      onNotice('Availability window saved (UTC).')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save availability')
    }
  }

  async function createException(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    try {
      await request('/api/admin/availability/exceptions', {
        method: 'POST',
        body: JSON.stringify({
          doctor: excForm.all_providers ? 'All providers' : excForm.doctor,
          all_providers: excForm.all_providers,
          exception_date: excForm.exception_date,
          start_time: excForm.start_time || null,
          end_time: excForm.end_time || null,
          reason: excForm.reason,
        }),
      })
      setExcForm({ ...excForm, exception_date: '', start_time: '', end_time: '', reason: '' })
      await refresh()
      onNotice('Holiday / unavailable window saved.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save exception')
    }
  }

  return (
    <>
      <div className="panel table-panel faq-admin">
        <div className="panel-head">
          <div>
            <h3>Doctor availability (UTC)</h3>
            <p>Provider names match case-insensitively. When rules exist, patients can only book inside them.</p>
          </div>
        </div>
        {error && <div className="form-error account-error">{error}</div>}
        <form className="staff-create" onSubmit={createRule}>
          <label>
            Provider
            <input required minLength={2} value={form.doctor} onChange={e => setForm({ ...form, doctor: e.target.value })} />
          </label>
          <label>
            Day
            <select value={form.day_of_week} onChange={e => setForm({ ...form, day_of_week: Number(e.target.value) })}>
              {DAYS.map((d, i) => (
                <option key={d} value={i}>
                  {d}
                </option>
              ))}
            </select>
          </label>
          <label>
            Start (UTC)
            <input type="time" required value={form.start_time} onChange={e => setForm({ ...form, start_time: e.target.value })} />
          </label>
          <label>
            End (UTC)
            <input type="time" required value={form.end_time} onChange={e => setForm({ ...form, end_time: e.target.value })} />
          </label>
          <button className="button primary small">
            <Plus size={14} /> Add window
          </button>
        </form>
        {rules.length === 0 ? (
          <div className="empty-state">
            <strong>No availability restrictions</strong>
            <span>Any future UTC time slot is currently allowed (subject to holidays/breaks below).</span>
          </div>
        ) : (
          <div className="kb-list">
            {rules.map(r => (
              <div className="kb-row" key={r.id}>
                <div className="kb-meta">
                  <strong>{r.doctor}</strong>
                  <span>
                    {DAYS[r.day_of_week]} · {r.start_time}–{r.end_time} UTC
                  </span>
                </div>
                <button
                  className="row-action"
                  onClick={async () => {
                    try {
                      await request(`/api/admin/availability/${r.id}`, { method: 'DELETE' })
                      await refresh()
                      onNotice('Availability window removed.')
                    } catch (err) {
                      setError(err instanceof Error ? err.message : 'Delete failed')
                    }
                  }}
                >
                  Remove
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="panel table-panel faq-admin">
        <div className="panel-head">
          <div>
            <h3>Holidays, leave dates & breaks (UTC)</h3>
            <p>Block full days or specific UTC time ranges for one provider or the entire clinic.</p>
          </div>
        </div>
        <form className="staff-create" onSubmit={createException}>
          <label className="checkbox-inline">
            <input
              type="checkbox"
              checked={excForm.all_providers}
              onChange={e => setExcForm({ ...excForm, all_providers: e.target.checked })}
            />
            All providers
          </label>
          {!excForm.all_providers && (
            <label>
              Provider
              <input
                required
                minLength={2}
                value={excForm.doctor}
                onChange={e => setExcForm({ ...excForm, doctor: e.target.value })}
              />
            </label>
          )}
          <label>
            Date (UTC)
            <input
              type="date"
              required
              value={excForm.exception_date}
              onChange={e => setExcForm({ ...excForm, exception_date: e.target.value })}
            />
          </label>
          <label>
            Break start
            <input type="time" value={excForm.start_time} onChange={e => setExcForm({ ...excForm, start_time: e.target.value })} />
          </label>
          <label>
            Break end
            <input type="time" value={excForm.end_time} onChange={e => setExcForm({ ...excForm, end_time: e.target.value })} />
          </label>
          <label>
            Reason
            <input
              maxLength={200}
              placeholder="Holiday / Lunch break"
              value={excForm.reason}
              onChange={e => setExcForm({ ...excForm, reason: e.target.value })}
            />
          </label>
          <button className="button primary small">
            <Plus size={14} /> Block slot
          </button>
        </form>
        {exceptions.length === 0 ? (
          <div className="empty-state">
            <strong>No blocked dates</strong>
            <span>Add clinic holidays or provider breaks above.</span>
          </div>
        ) : (
          <div className="kb-list">
            {exceptions.map(ex => (
              <div className="kb-row" key={ex.id}>
                <div className="kb-meta">
                  <strong>
                    {ex.doctor} · {ex.exception_date}
                  </strong>
                  <span>
                    {ex.start_time && ex.end_time ? `${ex.start_time}–${ex.end_time} UTC` : 'Full day closed'}
                    {ex.reason ? ` · ${ex.reason}` : ''}
                  </span>
                </div>
                <button
                  className="row-action"
                  onClick={async () => {
                    try {
                      await request(`/api/admin/availability/exceptions/${ex.id}`, { method: 'DELETE' })
                      await refresh()
                      onNotice('Exception removed.')
                    } catch (err) {
                      setError(err instanceof Error ? err.message : 'Delete failed')
                    }
                  }}
                >
                  Remove
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  )
}
