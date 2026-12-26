import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Activity, FileText, Headphones, MessageCircle, Send } from 'lucide-react'
import { request } from '../api'
import type { ConversationSummary, StoredMessage, User } from '../types'

export function ConversationConsole({
  user,
  handoffsOnly,
  search,
  onChanged,
}: {
  user: User
  handoffsOnly: boolean
  search: string
  onChanged?: () => void
}) {
  const [items, setItems] = useState<ConversationSummary[]>([])
  const [selected, setSelected] = useState<number | null>(null)
  const [messages, setMessages] = useState<StoredMessage[]>([])
  const [loadingMsgs, setLoadingMsgs] = useState(false)
  const [reply, setReply] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const seqRef = useRef(0)

  const refreshQueue = useCallback(async () => {
    try {
      setItems(await request<ConversationSummary[]>('/api/conversations?limit=100'))
      setError('')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load conversations')
    }
  }, [])

  const refreshMessages = useCallback(async (convId: number, silent = false) => {
    const reqId = ++seqRef.current
    if (!silent) {
      setMessages([])
      setLoadingMsgs(true)
    }
    try {
      const data = await request<StoredMessage[]>(`/api/conversations/${convId}/messages`)
      if (seqRef.current === reqId) setMessages(data)
    } catch (e) {
      if (!silent && seqRef.current === reqId) {
        setError(e instanceof Error ? e.message : 'Could not load messages')
      }
    } finally {
      if (!silent && seqRef.current === reqId) setLoadingMsgs(false)
    }
  }, [])

  useEffect(() => {
    void refreshQueue()
  }, [refreshQueue])

  useEffect(() => {
    if (selected === null) {
      setMessages([])
      return
    }
    void refreshMessages(selected, false)
  }, [selected, refreshMessages])

  // Visibility-aware polling keeps handoff queue and active chat fresh without heavy traffic.
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void refreshQueue()
        if (selected !== null) {
          void refreshMessages(selected, true)
        }
      }
    }, 4500)
    return () => window.clearInterval(timer)
  }, [refreshMessages, refreshQueue, selected])

  const shown = items.filter(item => {
    if (handoffsOnly && item.status !== 'handoff') return false
    if (!search.trim()) return true
    const haystack = `${item.id} ${item.patient_name || ''} ${item.assigned_staff_name || ''} ${item.status}`.toLowerCase()
    return haystack.includes(search.toLowerCase())
  })

  async function accept(id: number) {
    try {
      await request(`/api/conversations/${id}/accept`, { method: 'POST' })
      await refreshQueue()
      onChanged?.()
      setSelected(id)
      await refreshMessages(id, true)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not accept handoff')
    }
  }

  async function send(e: React.FormEvent) {
    e.preventDefault()
    if (selected === null || !reply.trim()) return
    setBusy(true)
    try {
      const out = await request<{ whatsapp_delivered: boolean | null }>(`/api/conversations/${selected}/messages`, {
        method: 'POST',
        body: JSON.stringify({ text: reply }),
      })
      setReply('')
      if (out.whatsapp_delivered === false) {
        setError('Reply saved, but WhatsApp delivery failed or is not configured.')
      } else {
        setError('')
      }
      await refreshMessages(selected, true)
      await refreshQueue()
      onChanged?.()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not send reply')
    } finally {
      setBusy(false)
    }
  }

  async function resolve() {
    if (selected === null) return
    try {
      await request(`/api/conversations/${selected}/resolve`, { method: 'PATCH' })
      await refreshQueue()
      onChanged?.()
      await refreshMessages(selected, true)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not resolve conversation')
    }
  }

  const conversation = items.find(item => item.id === selected)
  const ownedByOther = Boolean(conversation?.assigned_staff_id && conversation.assigned_staff_id !== user.id)
  const canAccept = Boolean(conversation && conversation.status !== 'resolved' && !conversation.assigned_staff_id)
  const canReply = Boolean(
    conversation &&
      conversation.status !== 'resolved' &&
      (user.role === 'admin' || conversation.assigned_staff_id === user.id),
  )
  const patientLabel = (item: ConversationSummary) => item.patient_name || `Patient #${item.patient_id}`
  const ownerLabel = (item: ConversationSummary) =>
    !item.assigned_staff_id
      ? 'Unassigned'
      : item.assigned_staff_id === user.id
        ? 'Assigned to you'
        : `Owned by ${item.assigned_staff_name || `Staff #${item.assigned_staff_id}`}`
  const senderLabel = (m: StoredMessage) => {
    if (m.sender_role === 'bot' || m.sender_id === null) return 'CareBot'
    if (m.sender_id === user.id) return 'You'
    if (m.sender_role === 'patient') return m.sender_name || `Patient #${m.sender_id}`
    if (m.sender_role === 'staff' || m.sender_role === 'admin') return m.sender_name || `Staff #${m.sender_id}`
    if (conversation && m.sender_id === conversation.patient_id) return conversation.patient_name || `Patient #${m.sender_id}`
    return `Staff #${m.sender_id}`
  }

  return (
    <div className="staff-console">
      <div className="panel conversation-queue">
        <div className="panel-head">
          <div>
            <h3>{handoffsOnly ? 'Human handoffs' : 'Conversation inbox'}</h3>
            <p>{shown.length} conversations · live refresh</p>
          </div>
          <button
            className="icon-btn"
            onClick={() => {
              void refreshQueue()
              onChanged?.()
            }}
            aria-label="Refresh conversations"
          >
            <Activity size={16} />
          </button>
        </div>
        {error && <div className="form-error">{error}</div>}
        {shown.length === 0 ? (
          <div className="empty-state">
            <div className="empty-icon">
              <MessageCircle size={20} />
            </div>
            <strong>Inbox is clear</strong>
            <span>New patient handoffs will appear here.</span>
          </div>
        ) : (
          shown.map(item => (
            <button
              className={`queue-item ${selected === item.id ? 'active' : ''}`}
              key={item.id}
              onClick={() => setSelected(item.id)}
            >
              <span className="queue-avatar">{item.patient_name ? item.patient_name.slice(0, 2).toUpperCase() : item.patient_id}</span>
              <span className="queue-copy">
                <strong>{patientLabel(item)}</strong>
                <small>
                  {ownerLabel(item)} · {new Date(item.created_at).toLocaleString()}
                </small>
              </span>
              <span className={`status ${item.status === 'handoff' ? 'pending' : item.status === 'resolved' ? 'completed' : ''}`}>
                {item.status}
              </span>
            </button>
          ))
        )}
      </div>
      <div className="panel conversation-detail">
        {!conversation ? (
          <div className="empty-state">
            <div className="empty-icon">
              <Headphones size={20} />
            </div>
            <strong>Select a conversation</strong>
            <span>Open a handoff to review and respond.</span>
          </div>
        ) : (
          <>
            <div className="panel-head">
              <div>
                <h3>
                  Conversation #{conversation.id} · {patientLabel(conversation)}
                </h3>
                <p>
                  {ownerLabel(conversation)} · {conversation.status}
                </p>
              </div>
              <div className="conversation-actions">
                {canAccept && (
                  <button className="button outline small" onClick={() => void accept(conversation.id)}>
                    Accept
                  </button>
                )}
                {conversation.status !== 'resolved' && (!ownedByOther || user.role === 'admin') && (
                  <button className="button primary small" onClick={() => void resolve()}>
                    Resolve
                  </button>
                )}
              </div>
            </div>
            {loadingMsgs ? (
              <div className="empty-state">
                <span>Loading messages…</span>
              </div>
            ) : (
              <div className="staff-messages">
                {messages.map(m => (
                  <div
                    className={`staff-message ${
                      m.sender_id === user.id ? 'mine' : m.sender_role === 'patient' || m.sender_id === conversation.patient_id ? 'patient' : ''
                    }`}
                    key={m.id}
                  >
                    <div>{senderLabel(m)}</div>
                    <p>{m.body}</p>
                    {m.sources?.length ? (
                      <div className="source-list">
                        {m.sources.map(src => (
                          <span key={src}>
                            <FileText size={11} />
                            {src}
                          </span>
                        ))}
                      </div>
                    ) : null}
                    <small>{new Date(m.created_at).toLocaleString()}</small>
                  </div>
                ))}
              </div>
            )}
            {conversation.status !== 'resolved' &&
              (canReply ? (
                <form className="staff-reply" onSubmit={send}>
                  <input
                    value={reply}
                    onChange={e => setReply(e.target.value)}
                    placeholder="Write a reply to the patient…"
                    maxLength={4000}
                  />
                  <button className="button primary small" disabled={busy || !reply.trim()}>
                    <Send size={14} /> Reply
                  </button>
                </form>
              ) : (
                <div className="form-notice">
                  {ownedByOther
                    ? `This conversation is owned by ${conversation.assigned_staff_name || `Staff #${conversation.assigned_staff_id}`}.`
                    : 'Accept this conversation before replying.'}
                </div>
              ))}
          </>
        )}
      </div>
    </div>
  )
}
