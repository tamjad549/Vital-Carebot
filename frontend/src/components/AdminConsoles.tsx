import React, { useCallback, useEffect, useState } from 'react'
import { Activity, ArrowRight, Download, Edit3, FileText, Plus, Search, ShieldCheck, Users } from 'lucide-react'
import { downloadFile, request, requestWithTotal } from '../api'
import type {
  AnalyticsData,
  AuditEntry,
  FAQItem,
  IntegrationsStatus,
  KnowledgeDocument,
  User,
  WhatsAppContactRow,
  WhatsAppEventRow,
} from '../types'

const PAGE_SIZE = 25

function PaginationBar({
  total,
  offset,
  pageSize,
  onChange,
}: {
  total: number
  offset: number
  pageSize: number
  onChange: (nextOffset: number) => void
}) {
  if (total <= pageSize) return null
  const page = Math.floor(offset / pageSize) + 1
  const pages = Math.max(1, Math.ceil(total / pageSize))
  return (
    <div className="pagination-bar">
      <span>
        Showing {offset + 1}–{Math.min(offset + pageSize, total)} of {total}
      </span>
      <div>
        <button className="row-action" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - pageSize))}>
          Previous
        </button>
        <span className="page-indicator">
          Page {page} / {pages}
        </span>
        <button className="row-action" disabled={offset + pageSize >= total} onClick={() => onChange(offset + pageSize)}>
          Next
        </button>
      </div>
    </div>
  )
}

export function KnowledgeConsole({ globalSearch, onNotice }: { globalSearch: string; onNotice: (m: string) => void }) {
  const [knowledge, setKnowledge] = useState<KnowledgeDocument[]>([])
  const [uploading, setUploading] = useState(false)

  const refresh = useCallback(async () => {
    try {
      setKnowledge(await request<KnowledgeDocument[]>('/api/admin/knowledge'))
    } catch (err) {
      onNotice(err instanceof Error ? err.message : 'Could not load knowledge base')
    }
  }, [onNotice])

  useEffect(() => {
    void refresh()
  }, [refresh])

  // Poll automatically while any document is still indexing in background.
  const hasIndexing = knowledge.some(doc => doc.status === 'indexing' || doc.status === 'pending')
  useEffect(() => {
    if (!hasIndexing) return
    const timer = window.setInterval(() => void refresh(), 3000)
    return () => window.clearInterval(timer)
  }, [hasIndexing, refresh])

  async function uploadKnowledge(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget
    const file = (form.elements.namedItem('document') as HTMLInputElement).files?.[0]
    if (!file) return
    setUploading(true)
    try {
      const data = new FormData()
      data.append('upload', file)
      await request('/api/admin/knowledge', { method: 'POST', body: data })
      await refresh()
      onNotice('Knowledge document uploaded. Indexing status updates automatically.')
      form.reset()
    } catch (err) {
      onNotice(err instanceof Error ? err.message : 'Upload failed')
    } finally {
      setUploading(false)
    }
  }

  const visible = knowledge.filter(d => d.filename.toLowerCase().includes(globalSearch.toLowerCase()))

  return (
    <div className="panel table-panel">
      <div className="panel-head">
        <div>
          <h3>Clinic knowledge documents</h3>
          <p>Upload approved PDF or DOCX guidance for CareBot retrieval.</p>
        </div>
        <span className="secure-label">
          <ShieldCheck size={14} /> Admin only
        </span>
      </div>
      <form className="kb-upload" onSubmit={uploadKnowledge}>
        <label>
          Choose a PDF or DOCX document
          <input
            name="document"
            type="file"
            accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            required
          />
        </label>
        <button className="button primary small" disabled={uploading}>
          {uploading ? 'Uploading…' : 'Upload and index'} <ArrowRight size={15} />
        </button>
        <span>Maximum file size: 10 MB. Documents are clinic data; upload approved content only.</span>
      </form>
      {visible.length === 0 ? (
        <div className="empty-state">
          <div className="empty-icon">
            <FileText size={21} />
          </div>
          <strong>No knowledge documents</strong>
          <span>Upload a clinic PDF or DOCX to start indexing.</span>
        </div>
      ) : (
        <div className="kb-list">
          {visible.map(doc => (
            <div className="kb-row" key={doc.id}>
              <div className="quick-icon teal">
                <FileText size={17} />
              </div>
              <div className="kb-meta">
                <strong>{doc.filename}</strong>
                <span>
                  {doc.chunk_count} chunks · {new Date(doc.created_at).toLocaleDateString()}
                </span>
              </div>
              <span
                className={`status ${doc.status === 'indexed' ? 'confirmed' : doc.status === 'error' ? 'cancelled' : 'pending'}`}
              >
                {doc.status.replace(/_/g, ' ')}
              </span>
              <button
                className="row-action"
                onClick={async () => {
                  try {
                    await request(`/api/admin/knowledge/${doc.id}/reprocess`, { method: 'POST' })
                    await refresh()
                    onNotice('Document reprocess started.')
                  } catch (err) {
                    await refresh()
                    onNotice(err instanceof Error ? err.message : 'Reprocess failed')
                  }
                }}
              >
                Reprocess
              </button>
              <button
                className="row-action"
                onClick={async () => {
                  if (!window.confirm(`Delete ${doc.filename} and its indexed chunks?`)) return
                  try {
                    await request(`/api/admin/knowledge/${doc.id}`, { method: 'DELETE' })
                    await refresh()
                    onNotice('Document deleted.')
                  } catch (err) {
                    onNotice(err instanceof Error ? err.message : 'Delete failed')
                  }
                }}
              >
                Delete
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

export function FAQConsole() {
  const [items, setItems] = useState<FAQItem[]>([])
  const [form, setForm] = useState({ question: '', answer: '' })
  const [editing, setEditing] = useState<FAQItem | null>(null)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  const refresh = useCallback(async () => {
    try {
      setItems(await request<FAQItem[]>('/api/admin/faqs'))
      setError('')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load FAQs')
    }
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  async function save(e: React.FormEvent) {
    e.preventDefault()
    setSaving(true)
    setError('')
    try {
      if (editing) {
        await request(`/api/admin/faqs/${editing.id}`, {
          method: 'PATCH',
          body: JSON.stringify({ question: form.question, answer: form.answer }),
        })
        setEditing(null)
      } else {
        await request('/api/admin/faqs', { method: 'POST', body: JSON.stringify(form) })
      }
      setForm({ question: '', answer: '' })
      await refresh()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not save FAQ')
    } finally {
      setSaving(false)
    }
  }

  async function toggleActive(faq: FAQItem) {
    try {
      await request(`/api/admin/faqs/${faq.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ active: !faq.active }),
      })
      await refresh()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not update FAQ')
    }
  }

  return (
    <div className="panel table-panel faq-admin">
      <div className="panel-head">
        <div>
          <h3>Frequently asked questions</h3>
          <p>Active approved answers are checked before vector retrieval.</p>
        </div>
        <span className="secure-label">
          <ShieldCheck size={14} /> Admin only
        </span>
      </div>
      {error && <div className="form-error account-error">{error}</div>}
      <form className="faq-create" onSubmit={save}>
        <label>
          Question
          <input
            required
            minLength={5}
            maxLength={500}
            value={form.question}
            onChange={e => setForm({ ...form, question: e.target.value })}
            placeholder="What are the clinic hours?"
          />
        </label>
        <label>
          Approved answer
          <textarea
            required
            minLength={5}
            maxLength={5000}
            value={form.answer}
            onChange={e => setForm({ ...form, answer: e.target.value })}
            placeholder="Use verified clinic information only."
          />
        </label>
        <div className="faq-form-buttons">
          <button className="button primary small" disabled={saving}>
            {editing ? <Edit3 size={14} /> : <Plus size={14} />} {editing ? 'Update FAQ' : 'Add FAQ'}
          </button>
          {editing && (
            <button
              type="button"
              className="row-action"
              onClick={() => {
                setEditing(null)
                setForm({ question: '', answer: '' })
              }}
            >
              Cancel
            </button>
          )}
        </div>
      </form>
      <div className="kb-list">
        {items.map(faq => (
          <div className="faq-admin-row" key={faq.id}>
            <div>
              <strong>
                {faq.question}{' '}
                <span className={`status inline-pill ${faq.active ? 'confirmed' : 'cancelled'}`}>
                  {faq.active ? 'Active' : 'Hidden'}
                </span>
              </strong>
              <span>{faq.answer}</span>
            </div>
            <div className="action-group">
              <button
                className="row-action complete"
                onClick={() => {
                  setEditing(faq)
                  setForm({ question: faq.question, answer: faq.answer })
                }}
              >
                Edit
              </button>
              <button className="row-action" onClick={() => void toggleActive(faq)}>
                {faq.active ? 'Disable' : 'Enable'}
              </button>
              <button
                className="row-action"
                onClick={async () => {
                  if (!window.confirm('Delete this approved FAQ?')) return
                  try {
                    await request(`/api/admin/faqs/${faq.id}`, { method: 'DELETE' })
                    await refresh()
                  } catch (e) {
                    setError(e instanceof Error ? e.message : 'Could not delete FAQ')
                  }
                }}
              >
                Delete
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

export function AccountsConsole({
  currentUserId,
  view,
  globalSearch,
  onNotice,
}: {
  currentUserId: number
  view: string
  globalSearch: string
  onNotice: (m: string) => void
}) {
  const [users, setUsers] = useState<User[]>([])
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [localSearch, setLocalSearch] = useState('')
  const [error, setError] = useState('')
  const [form, setForm] = useState({ name: '', email: '', password: '' })
  const [saving, setSaving] = useState(false)

  const role = view === 'Staff' ? 'staff' : 'patient'
  const queryText = (localSearch || globalSearch).trim()

  useEffect(() => {
    setOffset(0)
  }, [view, queryText])

  const refresh = useCallback(async () => {
    try {
      const params = new URLSearchParams({ role, limit: String(PAGE_SIZE), offset: String(offset) })
      if (queryText) params.set('search', queryText)
      const res = await requestWithTotal<User[]>(`/api/admin/users?${params.toString()}`)
      setUsers(res.data)
      setTotal(res.total)
      setError('')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load accounts')
    }
  }, [role, offset, queryText])

  useEffect(() => {
    void refresh()
  }, [refresh])

  async function create(e: React.FormEvent) {
    e.preventDefault()
    setSaving(true)
    setError('')
    try {
      await request('/api/admin/staff', { method: 'POST', body: JSON.stringify(form) })
      setForm({ name: '', email: '', password: '' })
      await refresh()
      onNotice('Staff account created.')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not create staff account')
    } finally {
      setSaving(false)
    }
  }

  async function toggleActive(person: User) {
    try {
      await request(`/api/admin/users/${person.id}/status`, {
        method: 'PATCH',
        body: JSON.stringify({ active: person.active === false }),
      })
      await refresh()
      onNotice(`${person.name} is now ${person.active === false ? 'active' : 'inactive'}.`)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not update account status')
    }
  }

  return (
    <div className="panel table-panel">
      <div className="panel-head">
        <div>
          <h3>{view} accounts</h3>
          <p>
            {total} {view.toLowerCase()} accounts
          </p>
        </div>
        <button className="icon-btn" onClick={() => void refresh()} aria-label="Refresh accounts">
          <Users size={16} />
        </button>
      </div>
      {error && <div className="form-error account-error">{error}</div>}
      {view === 'Staff' && (
        <form className="staff-create" onSubmit={create}>
          <label>
            Name
            <input required minLength={2} value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} />
          </label>
          <label>
            Work email
            <input required type="email" value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} />
          </label>
          <label>
            Temporary password
            <input
              required
              minLength={10}
              type="password"
              value={form.password}
              onChange={e => setForm({ ...form, password: e.target.value })}
            />
          </label>
          <button className="button primary small" disabled={saving}>
            <Plus size={14} /> Create staff
          </button>
        </form>
      )}
      <div className="table-toolbar">
        <div className="searchbox">
          <Search size={14} />
          <input placeholder={`Search ${view.toLowerCase()}…`} value={localSearch} onChange={e => setLocalSearch(e.target.value)} />
        </div>
      </div>
      {users.length === 0 ? (
        <div className="empty-state">
          <div className="empty-icon">
            <Users size={20} />
          </div>
          <strong>No matching accounts</strong>
          <span>{view === 'Staff' ? 'Create an authorized staff account above.' : 'Patient accounts appear after registration.'}</span>
        </div>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>NAME</th>
                <th>EMAIL</th>
                <th>VERIFIED</th>
                <th>STATUS</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {users.map(person => (
                <tr key={person.id}>
                  <td>{person.name}</td>
                  <td>{person.email}</td>
                  <td>{person.email_verified ? 'Yes' : 'No'}</td>
                  <td>
                    <span className={`status ${person.active === false ? 'cancelled' : 'confirmed'}`}>
                      {person.active === false ? 'Inactive' : 'Active'}
                    </span>
                  </td>
                  <td>
                    {person.id !== currentUserId && (
                      <button
                        className={`row-action ${person.active === false ? 'confirm' : ''}`}
                        onClick={() => void toggleActive(person)}
                      >
                        {person.active === false ? 'Activate' : 'Deactivate'}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <PaginationBar total={total} offset={offset} pageSize={PAGE_SIZE} onChange={setOffset} />
    </div>
  )
}

export function AuditLogsConsole({ globalSearch }: { globalSearch: string }) {
  const [logs, setLogs] = useState<AuditEntry[]>([])
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [filter, setFilter] = useState('')
  const [error, setError] = useState('')
  const effectiveFilter = (filter || globalSearch).trim()

  useEffect(() => {
    setOffset(0)
  }, [effectiveFilter])

  const refresh = useCallback(async () => {
    try {
      const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) })
      if (effectiveFilter) params.set('action', effectiveFilter)
      const res = await requestWithTotal<AuditEntry[]>(`/api/admin/audit-logs?${params.toString()}`)
      setLogs(res.data)
      setTotal(res.total)
      setError('')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load audit logs')
    }
  }, [offset, effectiveFilter])

  useEffect(() => {
    void refresh()
  }, [refresh])

  return (
    <div className="panel table-panel">
      <div className="panel-head">
        <div>
          <h3>Security & admin audit logs</h3>
          <p>{total} non-sensitive event records</p>
        </div>
        <div className="conversation-actions">
          <button
            className="button outline small"
            onClick={() => {
              const q = effectiveFilter ? `?action=${encodeURIComponent(effectiveFilter)}` : ''
              void downloadFile(`/api/admin/audit-logs/export${q}`, 'vital-carebot-audit-logs.csv').catch(e =>
                setError(e instanceof Error ? e.message : 'Export failed'),
              )
            }}
          >
            <Download size={14} /> Export CSV
          </button>
          <button className="icon-btn" onClick={() => void refresh()} aria-label="Refresh audit logs">
            <Activity size={16} />
          </button>
        </div>
      </div>
      {error && <div className="form-error account-error">{error}</div>}
      <div className="table-toolbar">
        <div className="searchbox">
          <Search size={14} />
          <input placeholder="Filter by action prefix (e.g. auth.)" value={filter} onChange={e => setFilter(e.target.value)} />
        </div>
      </div>
      {logs.length === 0 ? (
        <div className="empty-state">
          <div className="empty-icon">
            <ShieldCheck size={20} />
          </div>
          <strong>No audit records</strong>
          <span>Actions will appear here as they occur.</span>
        </div>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>TIME</th>
                <th>ACTION</th>
                <th>ACTOR</th>
                <th>TARGET</th>
                <th>DETAIL</th>
              </tr>
            </thead>
            <tbody>
              {logs.map(row => (
                <tr key={row.id}>
                  <td>{new Date(row.created_at).toLocaleString()}</td>
                  <td>
                    <code>{row.action}</code>
                  </td>
                  <td>
                    {row.actor_role}
                    {row.actor_id ? ` #${row.actor_id}` : ''}
                  </td>
                  <td>
                    {row.target_type || '—'}
                    {row.target_id ? ` #${row.target_id}` : ''}
                  </td>
                  <td>{row.detail || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <PaginationBar total={total} offset={offset} pageSize={PAGE_SIZE} onChange={setOffset} />
    </div>
  )
}

export function AnalyticsPanel({ metrics, onRefresh }: { metrics: AnalyticsData | null; onRefresh: () => void }) {
  const [error, setError] = useState('')
  if (!metrics) {
    return (
      <div className="panel table-panel">
        <div className="empty-state">
          <span>Loading live clinic analytics…</span>
        </div>
      </div>
    )
  }

  const daily = metrics.daily_activity || []
  const maxVal = Math.max(1, ...daily.flatMap(d => [d.conversations, d.appointments]))

  const cards = [
    ['Total conversations', metrics.conversations],
    ['Bot-handled', metrics.bot_handled_conversations],
    ['Handoff rate', `${metrics.handoff_rate_percent}%`],
    ['Waiting handoffs', metrics.handoffs],
    ['Appointments', metrics.appointments],
    ['Confirmed / Completed', `${metrics.confirmed_appointments} / ${metrics.completed_appointments}`],
    ['Cancelled visits', metrics.cancelled_appointments],
    ['Active users', `${metrics.total_users} (${metrics.patients}P · ${metrics.staff}S)`],
    ['Knowledge docs / FAQs', `${metrics.knowledge_documents} / ${metrics.faq_count}`],
  ]

  return (
    <div className="settings-stack">
      <div className="panel table-panel">
        <div className="panel-head">
          <div>
            <h3>Clinic analytics & reporting</h3>
            <p>Live metrics computed from persisted database records.</p>
          </div>
          <div className="conversation-actions">
            <button
              className="button outline small"
              onClick={() =>
                void downloadFile('/api/analytics/export', 'vital-carebot-analytics.csv').catch(e =>
                  setError(e instanceof Error ? e.message : 'Export failed'),
                )
              }
            >
              <Download size={14} /> Export CSV
            </button>
            <button className="icon-btn" onClick={onRefresh} aria-label="Refresh analytics">
              <Activity size={16} />
            </button>
          </div>
        </div>
        {error && <div className="form-error account-error">{error}</div>}
        <div className="metrics-grid mini">
          {cards.map(([label, value]) => (
            <div className="metric-card" key={String(label)}>
              <div className="metric-label">{String(label)}</div>
              <div className="metric-value small-val">{String(value)}</div>
            </div>
          ))}
        </div>
      </div>

      <div className="panel table-panel">
        <div className="panel-head">
          <div>
            <h3>7-day activity (UTC)</h3>
            <p>Daily new conversations and appointment requests.</p>
          </div>
          <div className="chart-legend">
            <span>
              <i className="legend-dot conv" /> Conversations
            </span>
            <span>
              <i className="legend-dot appt" /> Appointments
            </span>
          </div>
        </div>
        <div className="bar-chart" role="img" aria-label="7-day conversations and appointments chart">
          {daily.map(day => (
            <div className="bar-group" key={day.date}>
              <div className="bar-pair">
                <div
                  className="bar conv"
                  style={{ height: `${Math.max(4, (day.conversations / maxVal) * 100)}%` }}
                  title={`${day.date}: ${day.conversations} conversations`}
                />
                <div
                  className="bar appt"
                  style={{ height: `${Math.max(4, (day.appointments / maxVal) * 100)}%` }}
                  title={`${day.date}: ${day.appointments} appointments`}
                />
              </div>
              <span className="bar-label">{day.date.slice(5)}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

export function IntegrationsPanel() {
  const [status, setStatus] = useState<IntegrationsStatus | null>(null)
  const [error, setError] = useState('')
  const refresh = useCallback(async () => {
    try {
      setStatus(await request<IntegrationsStatus>('/api/admin/integrations/status'))
      setError('')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load integration status')
    }
  }, [])
  useEffect(() => {
    void refresh()
  }, [refresh])
  return (
    <div className="panel table-panel">
      <div className="panel-head">
        <div>
          <h3>Integration readiness</h3>
          <p>Server-side configuration status without exposing secrets.</p>
        </div>
        <button className="icon-btn" onClick={() => void refresh()} aria-label="Refresh integration status">
          <Activity size={16} />
        </button>
      </div>
      {error && <div className="form-error account-error">{error}</div>}
      {status && (
        <div className="wa-status">
          <div>
            <strong>Database</strong>
            <span>
              {status.database.dialect} · {status.database.connected ? 'Connected' : 'Disconnected'}
            </span>
          </div>
          <div>
            <strong>AI / RAG</strong>
            <span>
              {status.ai_rag.configured ? 'Configured' : 'Credentials missing'} · {status.ai_rag.embedding_model} ({status.ai_rag.distance_metric || 'cosine'})
            </span>
          </div>
          <div>
            <strong>Email (SMTP)</strong>
            <span>{status.email.configured ? `Configured (port ${status.email.port})` : 'Not configured'}</span>
          </div>
          <div>
            <strong>Rate limiting</strong>
            <span>
              {status.rate_limiting.enabled ? 'Enabled' : 'Disabled'} · {status.rate_limiting.backend || 'memory'}
            </span>
          </div>
        </div>
      )}
    </div>
  )
}

export function WhatsAppSettings() {
  const [status, setStatus] = useState<{ configured: boolean; graph_version: string } | null>(null)
  const [contacts, setContacts] = useState<WhatsAppContactRow[]>([])
  const [events, setEvents] = useState<WhatsAppEventRow[]>([])
  const [form, setForm] = useState({ wa_id: '', patient_id: '' })
  const [message, setMessage] = useState('')
  const refresh = useCallback(async () => {
    try {
      const [s, c, e] = await Promise.all([
        request<{ configured: boolean; graph_version: string }>('/api/admin/integrations/whatsapp'),
        request<WhatsAppContactRow[]>('/api/admin/whatsapp/contacts'),
        request<WhatsAppEventRow[]>('/api/admin/whatsapp/events?limit=25'),
      ])
      setStatus(s)
      setContacts(c)
      setEvents(e)
    } catch (err) {
      setMessage(err instanceof Error ? err.message : 'Could not load WhatsApp settings')
    }
  }, [])
  useEffect(() => {
    void refresh()
  }, [refresh])
  async function link(e: React.FormEvent) {
    e.preventDefault()
    try {
      await request('/api/admin/whatsapp/contacts', {
        method: 'POST',
        body: JSON.stringify({ wa_id: form.wa_id, patient_id: Number(form.patient_id) }),
      })
      setForm({ wa_id: '', patient_id: '' })
      setMessage('WhatsApp contact linked to the patient account.')
      await refresh()
    } catch (err) {
      setMessage(err instanceof Error ? err.message : 'Could not link contact')
    }
  }
  return (
    <div className="panel table-panel faq-admin">
      <div className="panel-head">
        <div>
          <h3>WhatsApp Cloud API</h3>
          <p>Manage patient contact links and inspect recent delivery statuses.</p>
        </div>
        <span className={`status ${status?.configured ? 'confirmed' : 'pending'}`}>
          {status?.configured ? 'Configured' : 'Credentials missing'}
        </span>
      </div>
      {message && <div className="form-notice">{message}</div>}
      <div className="wa-status">
        <div>
          <strong>Connection readiness</strong>
          <span>
            {status?.configured
              ? 'Webhook validation and outbound credentials are configured.'
              : 'Add WhatsApp tokens and webhook secrets to backend environment variables.'}
          </span>
        </div>
        <div>
          <strong>Graph API version</strong>
          <span>{status?.graph_version || 'Checking…'}</span>
        </div>
      </div>
      <form className="staff-create" onSubmit={link}>
        <label>
          WhatsApp user ID
          <input
            required
            pattern="[A-Za-z0-9_-]{3,40}"
            value={form.wa_id}
            onChange={e => setForm({ ...form, wa_id: e.target.value })}
            placeholder="Business scoped user ID"
          />
        </label>
        <label>
          Patient account ID
          <input
            required
            type="number"
            min="1"
            value={form.patient_id}
            onChange={e => setForm({ ...form, patient_id: e.target.value })}
            placeholder="Patient ID"
          />
        </label>
        <button className="button primary small">
          <Plus size={14} /> Link contact
        </button>
      </form>
      <h4 className="subhead">Linked contacts ({contacts.length})</h4>
      {contacts.length === 0 ? (
        <p className="settings-footnote">No linked WhatsApp contacts yet.</p>
      ) : (
        <div className="kb-list">
          {contacts.map(c => (
            <div className="kb-row" key={c.wa_id}>
              <div className="kb-meta">
                <strong>
                  {c.wa_id} · {c.patient_name || `Patient #${c.patient_id}`}
                </strong>
                <span>
                  {c.patient_email || '—'}
                  {c.conversation_id ? ` · Conversation #${c.conversation_id}` : ''}
                </span>
              </div>
              <button
                className="row-action"
                onClick={async () => {
                  if (!window.confirm(`Unlink WhatsApp contact ${c.wa_id}?`)) return
                  try {
                    await request(`/api/admin/whatsapp/contacts/${encodeURIComponent(c.wa_id)}`, { method: 'DELETE' })
                    setMessage('Contact unlinked.')
                    await refresh()
                  } catch (e) {
                    setMessage(e instanceof Error ? e.message : 'Could not unlink contact')
                  }
                }}
              >
                Unlink
              </button>
            </div>
          ))}
        </div>
      )}
      <h4 className="subhead">Recent webhook events ({events.length})</h4>
      {events.length === 0 ? (
        <p className="settings-footnote">No webhook events recorded yet.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>DIRECTION</th>
                <th>WA ID</th>
                <th>STATUS</th>
                <th>ATTEMPTS</th>
                <th>ERROR</th>
                <th>UPDATED</th>
              </tr>
            </thead>
            <tbody>
              {events.map(ev => (
                <tr key={ev.message_id}>
                  <td>{ev.direction}</td>
                  <td>{ev.wa_id}</td>
                  <td>
                    <span
                      className={`status ${
                        ev.status === 'processed' || ev.status === 'sent' || ev.status === 'delivered' || ev.status === 'read'
                          ? 'confirmed'
                          : ev.status === 'failed' || ev.status === 'not_configured' || ev.status === 'unsupported'
                            ? 'cancelled'
                            : 'pending'
                      }`}
                    >
                      {ev.status}
                    </span>
                  </td>
                  <td>{ev.attempt_count ?? 1}</td>
                  <td>{ev.last_error || '—'}</td>
                  <td>{new Date(ev.updated_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="settings-footnote">Credentials remain server-side and are never shown here. Live Meta delivery requires real credentials.</p>
    </div>
  )
}
