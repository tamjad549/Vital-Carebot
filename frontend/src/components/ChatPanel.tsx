import React, { useCallback, useEffect, useRef, useState } from 'react'
import {
  ArrowRight,
  Clock3,
  FileText,
  Headphones,
  HeartPulse,
  MessageCircle,
  RefreshCw,
  Send,
  ShieldCheck,
  X,
} from 'lucide-react'
import { request } from '../api'
import {
  initialBotGreeting,
  type ChatItem,
  type ConversationSummary,
  type StoredMessage,
  type User,
} from '../types'

function mapStoredMessages(loadedMessages: StoredMessage[], currentUserId: number): ChatItem[] {
  return loadedMessages.map(m => ({
    id: m.id,
    who:
      m.sender_role === 'patient' || m.sender_id === currentUserId
        ? 'user'
        : m.sender_role === 'staff' || m.sender_role === 'admin'
          ? 'staff'
          : 'bot',
    text: m.body,
    time: new Date(m.created_at).toLocaleString(),
    sources: m.sources,
    label: m.sender_role === 'staff' || m.sender_role === 'admin' ? m.sender_name || 'Clinic staff' : undefined,
  }))
}

export function ChatPanel({
  user,
  chat,
  conversationId,
  conversationStatus,
  onSetChat,
  onSetConversation,
  onRefreshConversations,
  onNotice,
}: {
  user: User
  chat: ChatItem[]
  conversationId?: number
  conversationStatus: string
  onSetChat: React.Dispatch<React.SetStateAction<ChatItem[]>>
  onSetConversation: (id: number | undefined, status: string) => void
  onRefreshConversations: () => void
  onNotice: (message: string) => void
}) {
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const endRef = useRef<HTMLDivElement | null>(null)

  const syncThread = useCallback(async () => {
    if (!conversationId) return
    try {
      const [msgs, convs] = await Promise.all([
        request<StoredMessage[]>(`/api/conversations/${conversationId}/messages`),
        request<ConversationSummary[]>('/api/conversations?limit=50'),
      ])
      const current = convs.find(c => c.id === conversationId)
      if (current) {
        onSetConversation(current.id, current.status)
      }
      onSetChat(mapStoredMessages(msgs, user.id))
    } catch {
      // Avoid interrupting the user with background poll errors.
    }
  }, [conversationId, onSetChat, onSetConversation, user.id])

  // Visibility-aware polling so staff replies and status changes appear without manual reload.
  useEffect(() => {
    if (!conversationId || conversationStatus === 'resolved') return
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void syncThread()
      }
    }, 4000)
    return () => window.clearInterval(timer)
  }, [conversationId, conversationStatus, syncThread])

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [chat.length, busy])

  async function sendMessage(e: React.FormEvent) {
    e.preventDefault()
    if (!message.trim()) return
    const text = message.trim()
    setMessage('')
    onSetChat(c => [...c, { who: 'user', text, time: 'Now' }])
    setBusy(true)
    try {
      const result = await request<{
        conversation_id: number
        reply: string | null
        handoff: boolean
        status: string
        sources?: string[]
      }>('/api/chat', { method: 'POST', body: JSON.stringify({ text, conversation_id: conversationId }) })
      onSetConversation(result.conversation_id, result.status || 'open')
      if (result.reply) {
        onSetChat(c => [...c, { who: 'bot', text: result.reply!, time: 'Now', sources: result.sources }])
      } else {
        onNotice('Your message was sent to clinic staff.')
      }
      if (result.handoff) onNotice('Your conversation was sent to the clinic team.')
      onRefreshConversations()
    } catch (err) {
      onSetChat(c => [...c, { who: 'bot', text: err instanceof Error ? err.message : 'Message failed', time: 'Now' }])
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="chat-layout">
      <div className="panel chat-panel">
        <div className="chat-head">
          <div className="bot-avatar">
            <HeartPulse size={19} />
            <i />
          </div>
          <div>
            <strong>Vital CareBot</strong>
            <span>
              <b />{' '}
              {conversationStatus === 'active'
                ? 'Connected with clinic staff (live)'
                : conversationStatus === 'handoff'
                  ? 'Waiting for clinic staff'
                  : 'Clinic information assistant'}
            </span>
          </div>
          <div className="chat-head-right">
            <span className="secure-label">
              <ShieldCheck size={14} /> Secure chat
            </span>
            {conversationId && (
              <button className="icon-btn" onClick={() => void syncThread()} title="Refresh messages" aria-label="Refresh messages">
                <RefreshCw size={15} />
              </button>
            )}
            <button
              className="icon-btn"
              onClick={() => {
                onSetConversation(undefined, 'open')
                onSetChat([initialBotGreeting()])
              }}
              title="New conversation"
              aria-label="New conversation"
            >
              <X size={16} />
            </button>
          </div>
        </div>
        <div className="chat-messages">
          {chat.map((m, i) => (
            <div className={`message-row ${m.who === 'user' ? 'user' : 'bot'}`} key={m.id ?? `tmp-${i}`}>
              {m.who !== 'user' && (
                <div className="message-avatar">{m.who === 'staff' ? <Headphones size={14} /> : <HeartPulse size={14} />}</div>
              )}
              <div>
                {m.label && <span className="message-sender">{m.label}</span>}
                <div className={`bubble ${m.who === 'staff' ? 'staff-bubble' : ''}`}>{m.text}</div>
                {m.sources?.length ? (
                  <div className="source-list">
                    {m.sources.map(source => (
                      <span key={source}>
                        <FileText size={11} />
                        {source}
                      </span>
                    ))}
                  </div>
                ) : null}
                <span className="message-time">{m.time}</span>
              </div>
            </div>
          ))}
          {busy && (
            <div className="message-row bot">
              <div className="message-avatar">
                <HeartPulse size={14} />
              </div>
              <div className="bubble typing">
                <i />
                <i />
                <i />
              </div>
            </div>
          )}
          <div ref={endRef} />
        </div>
        <div className="suggestions">
          <span>TRY ASKING</span>
          {['What are the clinic hours?', 'How do I prepare for a visit?', 'I’d like to speak to staff'].map(q => (
            <button key={q} onClick={() => setMessage(q)}>
              {q}
            </button>
          ))}
        </div>
        <form className="chat-input" onSubmit={sendMessage}>
          <input
            value={message}
            onChange={e => setMessage(e.target.value)}
            placeholder={
              conversationStatus === 'handoff'
                ? 'Waiting for clinic staff to accept…'
                : conversationStatus === 'resolved'
                  ? 'Start a new chat to send another message'
                  : 'Type your question...'
            }
            disabled={conversationStatus === 'handoff' || conversationStatus === 'resolved'}
            aria-label="Message to CareBot"
          />
          <button
            className="button primary"
            disabled={busy || !message.trim() || conversationStatus === 'handoff' || conversationStatus === 'resolved'}
          >
            <Send size={16} /> Send
          </button>
        </form>
        <div className="chat-disclaimer">
          CareBot shares general clinic information only and is not a doctor. It does not diagnose, prescribe, or replace a clinician. For emergencies, contact local emergency services immediately.
        </div>
      </div>
      <aside className="chat-side">
        <div className="panel safety-card">
          <div className="safety-icon">
            <ShieldCheck size={19} />
          </div>
          <h3>Here to help, responsibly.</h3>
          <p>CareBot uses clinic-approved information and automatically updates when clinic staff reply.</p>
          <div className="safety-divider" />
          <button onClick={() => setMessage('Please connect me with a staff member.')}>
            Request a human <ArrowRight size={15} />
          </button>
        </div>
        <div className="panel hours-card">
          <h3>Clinic information</h3>
          <div>
            <Clock3 size={15} />
            <span>
              Hours and availability
              <br />
              <small>Ask CareBot for current details</small>
            </span>
          </div>
          <div>
            <Headphones size={15} />
            <span>
              Need personal help?
              <br />
              <small>Request a staff member above</small>
            </span>
          </div>
        </div>
      </aside>
    </div>
  )
}

export function PatientHistoryConsole({
  user,
  onResume,
  onStartNew,
}: {
  user: User
  onResume: (conv: ConversationSummary, messages: ChatItem[]) => void
  onStartNew: () => void
}) {
  const [items, setItems] = useState<ConversationSummary[]>([])
  const [selected, setSelected] = useState<number | null>(null)
  const [messages, setMessages] = useState<StoredMessage[]>([])
  const [loadingMsgs, setLoadingMsgs] = useState(false)
  const [error, setError] = useState('')
  const seqRef = useRef(0)

  const refresh = useCallback(async () => {
    try {
      setItems(await request<ConversationSummary[]>('/api/conversations?limit=100'))
      setError('')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load conversation history')
    }
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  useEffect(() => {
    if (selected === null) {
      setMessages([])
      return
    }
    const reqId = ++seqRef.current
    setMessages([])
    setLoadingMsgs(true)
    request<StoredMessage[]>(`/api/conversations/${selected}/messages`)
      .then(data => {
        if (seqRef.current === reqId) setMessages(data)
      })
      .catch(e => {
        if (seqRef.current === reqId) setError(e instanceof Error ? e.message : 'Could not load messages')
      })
      .finally(() => {
        if (seqRef.current === reqId) setLoadingMsgs(false)
      })
  }, [selected])

  const current = items.find(item => item.id === selected)

  return (
    <div className="staff-console">
      <div className="panel conversation-queue">
        <div className="panel-head">
          <div>
            <h3>Conversation history</h3>
            <p>{items.length} conversations</p>
          </div>
          <button className="button primary small" onClick={onStartNew}>
            <MessageCircle size={14} /> New chat
          </button>
        </div>
        {error && <div className="form-error">{error}</div>}
        {items.length === 0 ? (
          <div className="empty-state">
            <div className="empty-icon">
              <MessageCircle size={20} />
            </div>
            <strong>No conversations yet</strong>
            <span>Start a chat to see your history here.</span>
          </div>
        ) : (
          items.map(item => (
            <button
              className={`queue-item ${selected === item.id ? 'active' : ''}`}
              key={item.id}
              onClick={() => setSelected(item.id)}
            >
              <span className="queue-avatar">#{item.id}</span>
              <span className="queue-copy">
                <strong>Conversation #{item.id}</strong>
                <small>{new Date(item.created_at).toLocaleString()}</small>
              </span>
              <span className={`status ${item.status === 'handoff' ? 'pending' : item.status === 'resolved' ? 'completed' : ''}`}>
                {item.status}
              </span>
            </button>
          ))
        )}
      </div>
      <div className="panel conversation-detail">
        {!current ? (
          <div className="empty-state">
            <div className="empty-icon">
              <MessageCircle size={20} />
            </div>
            <strong>Select a conversation</strong>
            <span>Review past answers, stored citations, and follow-ups from clinic staff.</span>
          </div>
        ) : (
          <>
            <div className="panel-head">
              <div>
                <h3>Conversation #{current.id}</h3>
                <p>
                  {current.status}
                  {current.assigned_staff_name ? ` · Handled by ${current.assigned_staff_name}` : ''}
                </p>
              </div>
              {(current.status === 'open' || current.status === 'active') && !loadingMsgs && (
                <button className="button outline small" onClick={() => onResume(current, mapStoredMessages(messages, user.id))}>
                  Continue chat
                </button>
              )}
            </div>
            {loadingMsgs ? (
              <div className="empty-state">
                <span>Loading messages…</span>
              </div>
            ) : (
              <div className="staff-messages">
                {messages.map(m => (
                  <div className={`staff-message ${m.sender_id === user.id ? 'mine' : ''}`} key={m.id}>
                    <div>
                      {m.sender_id === user.id
                        ? 'You'
                        : m.sender_role === 'staff' || m.sender_role === 'admin'
                          ? m.sender_name || 'Clinic staff'
                          : 'CareBot'}
                    </div>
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
          </>
        )}
      </div>
    </div>
  )
}
