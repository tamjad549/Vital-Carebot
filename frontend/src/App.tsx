import { createElement, useCallback, useEffect, useRef, useState, type ElementType } from 'react'
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  Bell,
  CalendarDays,
  Check,
  ChevronDown,
  Clock3,
  FileText,
  Headphones,
  HeartPulse,
  LayoutDashboard,
  LogOut,
  Menu,
  MessageCircle,
  Moon,
  Plus,
  Search,
  Settings,
  ShieldCheck,
  Sparkles,
  Sun,
  Users,
  X,
} from 'lucide-react'
import { request } from './api'
import { ErrorBoundary } from './components/ErrorBoundary'
import { AuthModal } from './components/AuthModal'
import { AppointmentsPanel, BookingModal, RescheduleModal } from './components/AppointmentsPanel'
import { ChatPanel, PatientHistoryConsole } from './components/ChatPanel'
import { ConversationConsole } from './components/StaffConsole'
import {
  AccountsConsole,
  AnalyticsPanel,
  AuditLogsConsole,
  FAQConsole,
  IntegrationsPanel,
  KnowledgeConsole,
  WhatsAppSettings,
} from './components/AdminConsoles'
import { ProfileSettings } from './components/ProfileSettings'
import {
  initialBotGreeting,
  type AnalyticsData,
  type Appointment,
  type ChatItem,
  type ConversationSummary,
  type NotificationSummary,
  type User,
} from './types'

function App() {
  const [user, setUser] = useState<User | null>(null)
  const [checkingSession, setCheckingSession] = useState(true)
  const [resetToken, setResetToken] = useState(() => new URLSearchParams(window.location.search).get('reset_token') || '')
  const [verifyToken, setVerifyToken] = useState(() => new URLSearchParams(window.location.search).get('verify_token') || '')
  const [authOpen, setAuthOpen] = useState(() => Boolean(new URLSearchParams(window.location.search).get('reset_token')))
  const [authRegister, setAuthRegister] = useState(false)
  const [active, setActive] = useState('Overview')
  const [dark, setDark] = useState(localStorage.getItem('vc_theme') === 'dark')
  const [mobileNav, setMobileNav] = useState(false)
  const [appointments, setAppointments] = useState<Appointment[]>([])
  const [rescheduleTarget, setRescheduleTarget] = useState<Appointment | null>(null)
  const [chat, setChat] = useState<ChatItem[]>([initialBotGreeting()])
  const [conversationId, setConversationId] = useState<number | undefined>()
  const [conversationStatus, setConversationStatus] = useState<string>('open')
  const [notice, setNotice] = useState('')
  const [showBooking, setShowBooking] = useState(false)
  const [search, setSearch] = useState('')
  const [metrics, setMetrics] = useState<AnalyticsData | null>(null)
  const [conversations, setConversations] = useState<ConversationSummary[]>([])
  const [notifications, setNotifications] = useState<NotificationSummary>({ total: 0, items: [] })
  const [notifOpen, setNotifOpen] = useState(false)
  const searchInputRef = useRef<HTMLInputElement | null>(null)

  // Clean up any legacy localStorage access token from earlier versions.
  useEffect(() => {
    localStorage.removeItem('vc_token')
  }, [])

  // Theme persistence (non-sensitive UI preference).
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light'
    localStorage.setItem('vc_theme', dark ? 'dark' : 'light')
  }, [dark])

  // Keyboard shortcut: Ctrl+K / Cmd+K focuses global search.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        searchInputRef.current?.focus()
      } else if (e.key === 'Escape') {
        setNotifOpen(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // Handle global session-expired events from API layer.
  useEffect(() => {
    const onExpired = () => {
      setUser(null)
      setAppointments([])
      setConversations([])
      setMetrics(null)
      setNotifications({ total: 0, items: [] })
    }
    window.addEventListener('vc:session-expired', onExpired)
    return () => window.removeEventListener('vc:session-expired', onExpired)
  }, [])

  // Email verification query param flow.
  useEffect(() => {
    if (!verifyToken) return
    request('/api/auth/verify-email', { method: 'POST', body: JSON.stringify({ token: verifyToken }) })
      .then(() => setNotice('Your email is verified. You can sign in now.'))
      .catch(e => setNotice(e instanceof Error ? e.message : 'Verification failed'))
      .finally(() => {
        setVerifyToken('')
        const url = new URL(window.location.href)
        url.searchParams.delete('verify_token')
        window.history.replaceState({}, '', url)
      })
  }, [verifyToken])

  // Restore cookie-backed session on page load (auto-refreshes expired access cookie).
  useEffect(() => {
    request<User>('/api/auth/me')
      .then(u => setUser(u))
      .catch(() => setUser(null))
      .finally(() => setCheckingSession(false))
  }, [])

  const refreshAppointments = useCallback(async () => {
    if (!user) return
    try {
      setAppointments(await request<Appointment[]>('/api/appointments?limit=100'))
    } catch (e) {
      setNotice(e instanceof Error ? e.message : 'Could not load appointments')
    }
  }, [user])

  const refreshConversations = useCallback(async () => {
    if (!user) return
    try {
      setConversations(await request<ConversationSummary[]>('/api/conversations?limit=100'))
    } catch {
      // Background refresh failure is non-fatal.
    }
  }, [user])

  const refreshMetrics = useCallback(async () => {
    if (user?.role !== 'admin') return
    try {
      setMetrics(await request<AnalyticsData>('/api/analytics'))
    } catch {
      // Silent overview refresh failure.
    }
  }, [user])

  const refreshNotifications = useCallback(async () => {
    if (!user) return
    try {
      setNotifications(await request<NotificationSummary>('/api/notifications'))
    } catch {
      // Silent notification refresh failure.
    }
  }, [user])

  useEffect(() => {
    if (!user) return
    void refreshAppointments()
    void refreshConversations()
    void refreshNotifications()
    if (user.role === 'admin') void refreshMetrics()
  }, [user, refreshAppointments, refreshConversations, refreshNotifications, refreshMetrics])

  async function logout() {
    try {
      await request('/api/auth/logout', { method: 'POST' })
    } catch {
      // Proceed with local UI reset even if network fails.
    }
    setUser(null)
    setAppointments([])
    setConversations([])
    setMetrics(null)
    setNotifications({ total: 0, items: [] })
    setConversationId(undefined)
    setConversationStatus('open')
    setChat([initialBotGreeting()])
    setActive('Overview')
  }

  function clearResetToken() {
    setResetToken('')
    const url = new URL(window.location.href)
    url.searchParams.delete('reset_token')
    window.history.replaceState({}, '', url)
  }

  function openAuth(register: boolean) {
    setResetToken('')
    setAuthRegister(register)
    setAuthOpen(true)
  }

  const handoffCount =
    user?.role === 'admin'
      ? (metrics?.handoffs ?? conversations.filter(c => c.status === 'handoff').length)
      : conversations.filter(c => c.status === 'handoff').length
  const myActiveCount = user ? conversations.filter(c => c.status === 'active' && c.assigned_staff_id === user.id).length : 0
  const resolvedCount = conversations.filter(c => c.status === 'resolved').length
  const appointmentsView = user?.role === 'patient' ? 'My appointments' : 'Appointments'

  const links =
    user?.role === 'admin'
      ? ['Overview', 'Appointments', 'Patients', 'Staff', 'Conversations', 'Knowledge base', 'Analytics', 'Audit logs', 'Settings']
      : user?.role === 'staff'
        ? ['Overview', 'Conversations', 'Handoffs', 'Appointments', 'Settings']
        : ['Overview', 'My appointments', 'Chat assistant', 'Conversation history', 'Profile & settings']

  const title = active === 'Overview' ? (user ? `Welcome back, ${user.name.split(' ')[0]}` : 'Patient support, made simpler.') : active
  const subtitle =
    active === 'Overview'
      ? user?.role === 'admin'
        ? 'Monitor clinic operations, knowledge indexing, and escalations.'
        : user?.role === 'staff'
          ? 'Respond to patient handoffs and confirm upcoming visits.'
          : 'Here’s what’s happening with your care today.'
      : `Manage your ${active.toLowerCase()} in one place.`

  const overviewMetrics =
    user?.role === 'admin'
      ? [
          ['Total conversations', metrics?.conversations ?? conversations.length, MessageCircle, 'Live database count'],
          ['Bot-handled rate', metrics ? `${Math.max(0, 100 - metrics.handoff_rate_percent).toFixed(0)}%` : '—', Activity, 'Without handoff'],
          ['Human handoffs', handoffCount, Headphones, 'Requires follow-up'],
          ['Appointments', metrics?.appointments ?? appointments.length, CalendarDays, `${metrics?.confirmed_appointments ?? appointments.filter(a => a.status === 'confirmed').length} confirmed`],
        ]
      : user?.role === 'staff'
        ? [
            ['Waiting handoffs', handoffCount, Headphones, 'Needs acceptance'],
            ['My active chats', myActiveCount, MessageCircle, 'Assigned to you'],
            ['Pending visits', appointments.filter(a => a.status === 'pending').length, CalendarDays, 'Awaiting confirmation'],
            ['Resolved chats', resolvedCount, Check, 'Closed threads'],
          ]
        : [
            ['Upcoming appointments', appointments.filter(a => !['cancelled', 'completed'].includes(a.status)).length, CalendarDays, 'Your schedule'],
            ['Chat assistant', 'Available', MessageCircle, 'Ask us anything'],
            ['Past conversations', conversations.length, FileText, 'Saved history'],
            ['Support team', 'Online', Headphones, 'Here to help'],
          ]

  const bannerCopy =
    user?.role === 'admin'
      ? {
          tag: 'ADMIN SNAPSHOT',
          heading: 'Keep clinic operations running smoothly.',
          body: 'Manage approved knowledge documents, FAQs, staff accounts, audit logs, and escalated patient chats.',
          action: 'Manage knowledge base',
          target: 'Knowledge base',
        }
      : user?.role === 'staff'
        ? {
            tag: 'STAFF QUEUE',
            heading:
              handoffCount > 0
                ? `${handoffCount} patient handoff${handoffCount === 1 ? '' : 's'} waiting for review.`
                : 'All patient handoffs are caught up.',
            body: 'Accept escalated conversations, reply to patients, and confirm pending appointments.',
            action: 'Open handoffs',
            target: 'Handoffs',
          }
        : {
            tag: 'CARE SNAPSHOT',
            heading: 'A little support goes a long way.',
            body: 'Keep your appointments organized and get clinic answers whenever you need them.',
            action: 'Talk to CareBot',
            target: 'Chat assistant',
          }

  const iconForLink = (item: string): ElementType => {
    switch (item) {
      case 'Overview':
        return LayoutDashboard
      case 'Appointments':
      case 'My appointments':
        return CalendarDays
      case 'Chat assistant':
      case 'Conversation history':
      case 'Conversations':
        return MessageCircle
      case 'Handoffs':
        return Headphones
      case 'Patients':
      case 'Staff':
        return Users
      case 'Knowledge base':
        return FileText
      case 'Analytics':
        return Activity
      case 'Audit logs':
        return ShieldCheck
      default:
        return Settings
    }
  }

  return (
    <ErrorBoundary>
      <div className="app-shell">
        {user && (
          <aside className={`sidebar ${mobileNav ? 'open' : ''}`}>
            <div className="brand">
              <div className="brand-mark">
                <HeartPulse size={19} />
              </div>
              <span>
                vital<span className="brand-light">carebot</span>
              </span>
              <button className="icon-btn mobile-close" onClick={() => setMobileNav(false)} aria-label="Close menu">
                <X size={18} />
              </button>
            </div>
            <div className="workspace-label">WORKSPACE</div>
            <div className="side-links">
              {links.map(item => (
                <button
                  key={item}
                  className={`side-link ${active === item ? 'selected' : ''}`}
                  onClick={() => {
                    setActive(item)
                    setMobileNav(false)
                  }}
                >
                  {createElement(iconForLink(item), { size: 17, strokeWidth: 1.8 })}
                  <span>{item}</span>
                  {item === 'Handoffs' && handoffCount > 0 && <b className="count-pill">{handoffCount}</b>}
                </button>
              ))}
            </div>
            <div className="sidebar-bottom">
              {user.role === 'patient' && (
                <div className="support-card">
                  <div className="support-icon">
                    <Headphones size={17} />
                  </div>
                  <strong>Need a hand?</strong>
                  <span>Our support team is here for you.</span>
                  <button
                    onClick={() => {
                      setActive('Chat assistant')
                      setNotice('Ask for a staff member in the chat for help.')
                    }}
                  >
                    Contact support <ArrowRight size={14} />
                  </button>
                </div>
              )}
              <button className="side-link" onClick={() => void logout()}>
                <LogOut size={17} />
                <span>Sign out</span>
              </button>
              <button
                type="button"
                className="user-mini"
                onClick={() => setActive(user.role === 'patient' ? 'Profile & settings' : 'Settings')}
              >
                <div className="avatar">
                  {user.name
                    .split(' ')
                    .map(x => x[0])
                    .join('')
                    .slice(0, 2)}
                </div>
                <div className="user-meta">
                  <strong>{user.name}</strong>
                  <span>{user.role[0].toUpperCase() + user.role.slice(1)} account</span>
                </div>
                <ChevronDown size={15} />
              </button>
            </div>
          </aside>
        )}

        <main className={user ? 'main-content' : ''}>
          {!user ? (
            <>
              <header className="public-nav">
                <div className="brand">
                  <div className="brand-mark">
                    <HeartPulse size={19} />
                  </div>
                  <span>
                    vital<span className="brand-light">carebot</span>
                  </span>
                </div>
                <div className="public-links">
                  <a href="#features">Features</a>
                  <a href="#how">How it works</a>
                  <a href="#faq">FAQs</a>
                </div>
                <div className="nav-actions">
                  <button className="icon-btn" onClick={() => setDark(!dark)} aria-label="Toggle color theme">
                    {dark ? <Sun size={18} /> : <Moon size={18} />}
                  </button>
                  <button className="text-button" onClick={() => openAuth(false)}>
                    Sign in
                  </button>
                  <button className="button primary small" onClick={() => openAuth(true)}>
                    Get started <ArrowRight size={15} />
                  </button>
                </div>
                <button className="icon-btn nav-mobile" onClick={() => setMobileNav(!mobileNav)} aria-label="Toggle navigation menu">
                  {mobileNav ? <X size={20} /> : <Menu size={20} />}
                </button>
              </header>
              {mobileNav && (
                <div className="mobile-public-drawer open">
                  <a href="#features" onClick={() => setMobileNav(false)}>
                    Features
                  </a>
                  <a href="#how" onClick={() => setMobileNav(false)}>
                    How it works
                  </a>
                  <a href="#faq" onClick={() => setMobileNav(false)}>
                    FAQs
                  </a>
                  <div className="mobile-public-actions">
                    <button className="icon-btn" onClick={() => setDark(!dark)} aria-label="Toggle color theme">
                      {dark ? <Sun size={18} /> : <Moon size={18} />}
                    </button>
                    <button
                      className="text-button"
                      onClick={() => {
                        setMobileNav(false)
                        openAuth(false)
                      }}
                    >
                      Sign in
                    </button>
                    <button
                      className="button primary small"
                      onClick={() => {
                        setMobileNav(false)
                        openAuth(true)
                      }}
                    >
                      Get started <ArrowRight size={15} />
                    </button>
                  </div>
                </div>
              )}
            </>
          ) : (
            <header className="topbar">
              <div className="crumb">
                <button className="icon-btn mobile-menu" onClick={() => setMobileNav(true)} aria-label="Open menu">
                  <Menu size={19} />
                </button>
                <span>Workspace</span>
                <span className="slash">/</span>
                <strong>{active}</strong>
              </div>
              <div className="top-actions">
                <div className="searchbox">
                  <Search size={15} />
                  <input
                    ref={searchInputRef}
                    aria-label="Search current view"
                    placeholder={`Filter ${active.toLowerCase()}…`}
                    value={search}
                    onChange={e => setSearch(e.target.value)}
                  />
                  <kbd>⌘K</kbd>
                </div>
                <button className="icon-btn" onClick={() => setDark(!dark)} aria-label="Toggle color theme">
                  {dark ? <Sun size={18} /> : <Moon size={18} />}
                </button>
                <div className="notif-wrap">
                  <button
                    className="icon-btn notification-btn"
                    aria-label="Notifications"
                    onClick={() => {
                      void refreshNotifications()
                      setNotifOpen(v => !v)
                    }}
                  >
                    <Bell size={17} />
                    {notifications.total > 0 && <b className="notif-badge">{Math.min(99, notifications.total)}</b>}
                  </button>
                  {notifOpen && (
                    <div className="notif-dropdown">
                      <strong>Notifications</strong>
                      {notifications.items.length === 0 ? (
                        <p className="notif-empty">You’re all caught up.</p>
                      ) : (
                        notifications.items.map(item => (
                          <button
                            key={item.id}
                            className="notif-item"
                            onClick={() => {
                              setActive(item.target)
                              setNotifOpen(false)
                            }}
                          >
                            <span>{item.label}</span>
                            <ArrowRight size={13} />
                          </button>
                        ))
                      )}
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  className="top-avatar"
                  title="Profile & settings"
                  onClick={() => setActive(user.role === 'patient' ? 'Profile & settings' : 'Settings')}
                >
                  {user.name
                    .split(' ')
                    .map(x => x[0])
                    .join('')
                    .slice(0, 2)}
                </button>
              </div>
            </header>
          )}

          <section className={user ? 'page' : 'landing'}>
            {checkingSession ? (
              <div className="empty-state session-loader">
                <span>Loading workspace…</span>
              </div>
            ) : user ? (
              <>
                <div className="page-heading">
                  <div>
                    <div className="eyebrow">
                      <span className="pulse-dot" /> {user.role === 'patient' ? 'YOUR CARE, CONNECTED' : `${user.role.toUpperCase()} WORKSPACE`}
                    </div>
                    <h1>{title}</h1>
                    <p>{subtitle}</p>
                  </div>
                  {user.role === 'patient' && (
                    <button className="button primary" onClick={() => setShowBooking(true)}>
                      <Plus size={17} /> Book appointment
                    </button>
                  )}
                </div>

                {active === 'Overview' && (
                  <>
                    <div className="welcome-strip">
                      <div className="welcome-copy">
                        <span className="strip-tag">
                          <Sparkles size={13} /> {bannerCopy.tag}
                        </span>
                        <h2>{bannerCopy.heading}</h2>
                        <p>{bannerCopy.body}</p>
                        <button className="strip-action" onClick={() => setActive(bannerCopy.target)}>
                          {bannerCopy.action} <ArrowRight size={15} />
                        </button>
                      </div>
                      <div className="strip-art">
                        <div className="art-orbit orbit-one" />
                        <div className="art-orbit orbit-two" />
                        <div className="art-circle">
                          <HeartPulse size={42} />
                        </div>
                        <span className="art-chip chip-top">
                          <ShieldCheck size={14} /> Trusted info
                        </span>
                        <span className="art-chip chip-bottom">
                          <Clock3 size={14} /> Here anytime
                        </span>
                      </div>
                    </div>
                    <div className="section-title">
                      <div>
                        <h2>{user.role === 'patient' ? 'Your care at a glance' : 'Operations at a glance'}</h2>
                        <p>{user.role === 'patient' ? 'Stay on top of your health journey' : 'Live counts from the clinic database'}</p>
                      </div>
                      <button className="link-button" onClick={() => setActive(appointmentsView)}>
                        View appointments <ArrowRight size={15} />
                      </button>
                    </div>
                    <div className="metrics-grid">
                      {overviewMetrics.map(([label, value, Icon, hint], i) => (
                        <div className="metric-card" key={String(label)}>
                          <div className={`metric-icon tone-${i}`}>{createElement(Icon as ElementType, { size: 18 })}</div>
                          <div className="metric-label">{String(label)}</div>
                          <div className="metric-value">{String(value)}</div>
                          <div className="metric-hint">
                            <span className="hint-dot" />
                            {String(hint)}
                          </div>
                        </div>
                      ))}
                    </div>
                    <div className="lower-grid">
                      <div className="panel appointments-panel">
                        <div className="panel-head">
                          <div>
                            <h3>{user.role === 'patient' ? 'Upcoming appointments' : 'Recent clinic appointments'}</h3>
                            <p>{user.role === 'patient' ? 'Your next scheduled visits' : 'Pending and confirmed visits'}</p>
                          </div>
                          <button className="icon-btn" onClick={() => setActive(appointmentsView)} aria-label="View all appointments">
                            <ArrowUpRight size={17} />
                          </button>
                        </div>
                        {appointments.length === 0 ? (
                          <div className="empty-state">
                            <div className="empty-icon">
                              <CalendarDays size={21} />
                            </div>
                            <strong>No appointments yet</strong>
                            <span>{user.role === 'patient' ? 'When you book a visit, it will appear here.' : 'Patient appointment requests will appear here.'}</span>
                            {user.role === 'patient' && (
                              <button className="button outline small" onClick={() => setShowBooking(true)}>
                                Book a visit <ArrowRight size={14} />
                              </button>
                            )}
                          </div>
                        ) : (
                          <div className="appointment-list">
                            {appointments.slice(0, 4).map(a => (
                              <div className="appointment-row" key={a.id}>
                                <div className="date-block">
                                  <strong>{new Date(a.starts_at).toLocaleDateString(undefined, { day: '2-digit' })}</strong>
                                  <span>{new Date(a.starts_at).toLocaleDateString(undefined, { month: 'short' })}</span>
                                </div>
                                <div className="appt-info">
                                  <strong>{a.doctor}</strong>
                                  <span>{new Date(a.starts_at).toLocaleString(undefined, { weekday: 'short', hour: 'numeric', minute: '2-digit' })}</span>
                                </div>
                                <span className={`status ${a.status}`}>{a.status}</span>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                      <div className="panel quick-panel">
                        <div className="panel-head">
                          <div>
                            <h3>Quick actions</h3>
                            <p>What would you like to do?</p>
                          </div>
                          <div className="quick-spark">
                            <Sparkles size={17} />
                          </div>
                        </div>
                        {user.role === 'patient' ? (
                          <>
                            <button className="quick-action" onClick={() => setActive('Chat assistant')}>
                              <div className="quick-icon teal">
                                <MessageCircle size={17} />
                              </div>
                              <span>
                                <strong>Ask a question</strong>
                                <small>Get answers from clinic FAQs</small>
                              </span>
                              <ArrowRight size={16} />
                            </button>
                            <button className="quick-action" onClick={() => setShowBooking(true)}>
                              <div className="quick-icon blue">
                                <CalendarDays size={17} />
                              </div>
                              <span>
                                <strong>Schedule a visit</strong>
                                <small>Request an appointment time</small>
                              </span>
                              <ArrowRight size={16} />
                            </button>
                            <button className="quick-action" onClick={() => setActive('Conversation history')}>
                              <div className="quick-icon violet">
                                <FileText size={17} />
                              </div>
                              <span>
                                <strong>Conversation history</strong>
                                <small>Review your past chats</small>
                              </span>
                              <ArrowRight size={16} />
                            </button>
                          </>
                        ) : user.role === 'staff' ? (
                          <>
                            <button className="quick-action" onClick={() => setActive('Handoffs')}>
                              <div className="quick-icon teal">
                                <Headphones size={17} />
                              </div>
                              <span>
                                <strong>Review handoffs</strong>
                                <small>{handoffCount} waiting for acceptance</small>
                              </span>
                              <ArrowRight size={16} />
                            </button>
                            <button className="quick-action" onClick={() => setActive('Conversations')}>
                              <div className="quick-icon blue">
                                <MessageCircle size={17} />
                              </div>
                              <span>
                                <strong>Open inbox</strong>
                                <small>Reply to active conversations</small>
                              </span>
                              <ArrowRight size={16} />
                            </button>
                            <button className="quick-action" onClick={() => setActive('Appointments')}>
                              <div className="quick-icon violet">
                                <CalendarDays size={17} />
                              </div>
                              <span>
                                <strong>Manage appointments</strong>
                                <small>Confirm, reschedule, or complete</small>
                              </span>
                              <ArrowRight size={16} />
                            </button>
                          </>
                        ) : (
                          <>
                            <button className="quick-action" onClick={() => setActive('Knowledge base')}>
                              <div className="quick-icon teal">
                                <FileText size={17} />
                              </div>
                              <span>
                                <strong>Knowledge base & FAQs</strong>
                                <small>Upload PDF/DOCX and manage FAQs</small>
                              </span>
                              <ArrowRight size={16} />
                            </button>
                            <button className="quick-action" onClick={() => setActive('Audit logs')}>
                              <div className="quick-icon blue">
                                <ShieldCheck size={17} />
                              </div>
                              <span>
                                <strong>Audit logs</strong>
                                <small>Review security & admin actions</small>
                              </span>
                              <ArrowRight size={16} />
                            </button>
                            <button className="quick-action" onClick={() => setActive('Settings')}>
                              <div className="quick-icon violet">
                                <Settings size={17} />
                              </div>
                              <span>
                                <strong>Integrations & WhatsApp</strong>
                                <small>Status checks & contact links</small>
                              </span>
                              <ArrowRight size={16} />
                            </button>
                          </>
                        )}
                        <div className="privacy-note">
                          <ShieldCheck size={15} />
                          <span>Your conversations are handled with care.</span>
                        </div>
                      </div>
                    </div>
                  </>
                )}

                {active === 'Chat assistant' && (
                  <ChatPanel
                    user={user}
                    chat={chat}
                    conversationId={conversationId}
                    conversationStatus={conversationStatus}
                    onSetChat={setChat}
                    onSetConversation={(id, status) => {
                      setConversationId(id)
                      setConversationStatus(status)
                    }}
                    onRefreshConversations={() => {
                      void refreshConversations()
                      void refreshNotifications()
                    }}
                    onNotice={setNotice}
                  />
                )}

                {(active === 'My appointments' || active === 'Appointments') && (
                  <AppointmentsPanel
                    user={user}
                    appointments={appointments}
                    search={search}
                    onChanged={async () => {
                      await refreshAppointments()
                      await refreshNotifications()
                      if (user.role === 'admin') await refreshMetrics()
                    }}
                    onOpenBooking={() => setShowBooking(true)}
                    onOpenReschedule={setRescheduleTarget}
                    onNotice={setNotice}
                  />
                )}

                {active === 'Conversation history' && user.role === 'patient' && (
                  <PatientHistoryConsole
                    user={user}
                    onResume={(item, loadedMessages) => {
                      setConversationId(item.id)
                      setConversationStatus(item.status)
                      setChat(loadedMessages)
                      setActive('Chat assistant')
                    }}
                    onStartNew={() => {
                      setConversationId(undefined)
                      setConversationStatus('open')
                      setChat([initialBotGreeting()])
                      setActive('Chat assistant')
                    }}
                  />
                )}

                {active === 'Knowledge base' && user.role === 'admin' && (
                  <>
                    <KnowledgeConsole globalSearch={search} onNotice={setNotice} />
                    <FAQConsole />
                  </>
                )}

                {(active === 'Conversations' || active === 'Handoffs') && (user.role === 'admin' || user.role === 'staff') && (
                  <ConversationConsole
                    user={user}
                    handoffsOnly={active === 'Handoffs'}
                    search={search}
                    onChanged={() => {
                      void refreshConversations()
                      void refreshNotifications()
                      if (user.role === 'admin') void refreshMetrics()
                    }}
                  />
                )}

                {(active === 'Patients' || active === 'Staff') && user.role === 'admin' && (
                  <AccountsConsole currentUserId={user.id} view={active} globalSearch={search} onNotice={setNotice} />
                )}

                {active === 'Audit logs' && user.role === 'admin' && <AuditLogsConsole globalSearch={search} />}

                {active === 'Analytics' && user.role === 'admin' && (
                  <AnalyticsPanel metrics={metrics} onRefresh={() => void refreshMetrics()} />
                )}

                {active === 'Settings' && user.role === 'admin' && (
                  <>
                    <ProfileSettings user={user} onUserUpdated={setUser} onNotice={setNotice} />
                    <IntegrationsPanel />
                    <WhatsAppSettings />
                  </>
                )}

                {(active === 'Profile & settings' || (active === 'Settings' && user.role === 'staff')) && (
                  <ProfileSettings user={user} onUserUpdated={setUser} onNotice={setNotice} />
                )}
              </>
            ) : (
              <>
                <div className="hero">
                  <div className="hero-copy">
                    <div className="eyebrow">
                      <span className="pulse-dot" /> A MORE HUMAN WAY TO GET CARE
                    </div>
                    <h1>
                      Care that feels
                      <br />
                      closer<span className="hero-period">.</span>
                    </h1>
                    <p className="hero-description">
                      Everyday clinic questions, appointments, and support—thoughtfully brought together in one place.
                    </p>
                    <div className="hero-actions">
                      <button className="button primary large" onClick={() => openAuth(true)}>
                        Get started <ArrowRight size={17} />
                      </button>
                      <button className="button quiet large" onClick={() => openAuth(false)}>
                        <span className="play-button">
                          <MessageCircle size={15} />
                        </span>{' '}
                        Explore the assistant
                      </button>
                    </div>
                    <div className="hero-trust">
                      <div className="trust-avatars">
                        <span>J</span>
                        <span>M</span>
                        <span>A</span>
                      </div>
                      <div>
                        <strong>Here for the questions in between.</strong>
                        <small>Clinic information, on your time.</small>
                      </div>
                    </div>
                  </div>
                  <div className="hero-visual">
                    <div className="visual-backdrop" />
                    <div className="hero-card">
                      <div className="hero-card-top">
                        <div className="hero-bot-icon">
                          <HeartPulse size={20} />
                        </div>
                        <div>
                          <strong>CareBot assistant</strong>
                          <span>
                            <b /> Ready to help
                          </span>
                        </div>
                        <span className="dots">···</span>
                      </div>
                      <div className="chat-date">TODAY, 10:42 AM</div>
                      <div className="hero-chat-bubble patient">Hi! I have a question about my upcoming visit.</div>
                      <div className="hero-chat-bubble bot">
                        Of course. I can help with general clinic information, or connect you with our team.{' '}
                        <span className="bubble-check">
                          <Check size={12} />
                        </span>
                      </div>
                      <div className="hero-card-bottom">
                        <span>Ask a question...</span>
                        <div>
                          <ArrowRight size={15} />
                        </div>
                      </div>
                      <div className="float-card appointment-float">
                        <div className="float-cal">
                          <CalendarDays size={17} />
                        </div>
                        <div>
                          <small>NEXT APPOINTMENT</small>
                          <strong>Everything in one place</strong>
                        </div>
                        <Check size={15} className="float-check" />
                      </div>
                      <div className="float-card privacy-float">
                        <div className="float-shield">
                          <ShieldCheck size={17} />
                        </div>
                        <span>
                          Clinic approved
                          <br />
                          <strong>Care you can trust</strong>
                        </span>
                      </div>
                    </div>
                  </div>
                </div>
                <div className="landing-meta">
                  <span>DESIGNED FOR BETTER EVERYDAY CARE</span>
                  <div>
                    <span>
                      <ShieldCheck size={14} /> Responsible by design
                    </span>
                    <span>
                      <MessageCircle size={14} /> Human support available
                    </span>
                    <span>
                      <CalendarDays size={14} /> Easy appointment requests
                    </span>
                  </div>
                </div>
                <div className="landing-section" id="features">
                  <div className="section-intro">
                    <div className="eyebrow">SUPPORT THAT FITS YOUR DAY</div>
                    <h2>
                      Small questions deserve
                      <br />
                      thoughtful answers.
                    </h2>
                    <p>Vital CareBot makes it easier to stay connected with your clinic, whether you need a quick answer or a little extra help.</p>
                  </div>
                  <div className="feature-grid">
                    <div className="feature-card">
                      <div className="feature-icon teal">
                        <MessageCircle size={19} />
                      </div>
                      <h3>Answers from your clinic</h3>
                      <p>Find approved information about services, visits, and common questions.</p>
                    </div>
                    <div className="feature-card">
                      <div className="feature-icon blue">
                        <CalendarDays size={19} />
                      </div>
                      <h3>Appointments, made easier</h3>
                      <p>Request a visit and keep your upcoming appointments in one view.</p>
                    </div>
                    <div className="feature-card">
                      <div className="feature-icon violet">
                        <Headphones size={19} />
                      </div>
                      <h3>A person when you need one</h3>
                      <p>Ask for clinic staff whenever a question needs personal attention.</p>
                    </div>
                  </div>
                </div>
                <div className="how-section" id="how">
                  <div>
                    <div className="eyebrow">HOW IT WORKS</div>
                    <h2>
                      Care support,
                      <br />
                      without the runaround.
                    </h2>
                  </div>
                  <div className="steps">
                    <div>
                      <span>01</span>
                      <div>
                        <strong>Create your account</strong>
                        <p>Set up your secure patient account in a few moments.</p>
                      </div>
                    </div>
                    <div>
                      <span>02</span>
                      <div>
                        <strong>Ask or book</strong>
                        <p>Get clinic information or send an appointment request.</p>
                      </div>
                    </div>
                    <div>
                      <span>03</span>
                      <div>
                        <strong>Stay connected</strong>
                        <p>Follow up with clinic staff when you need a human touch.</p>
                      </div>
                    </div>
                  </div>
                </div>
                <div className="faq-section" id="faq">
                  <div className="faq-heading">
                    <div className="eyebrow">A FEW THINGS TO KNOW</div>
                    <h2>Good to know.</h2>
                    <p>Simple, clear support at every step.</p>
                  </div>
                  <div className="faq-list">
                    <details>
                      <summary>
                        Can Vital CareBot diagnose a condition? <ChevronDown size={17} />
                      </summary>
                      <p>No. CareBot provides general clinic information only. It is not a doctor and does not diagnose conditions or recommend treatment.</p>
                    </details>
                    <details>
                      <summary>
                        Can I talk to a person? <ChevronDown size={17} />
                      </summary>
                      <p>Yes. Ask the assistant to connect you with clinic staff whenever you need personal help.</p>
                    </details>
                    <details>
                      <summary>
                        How do I book an appointment? <ChevronDown size={17} />
                      </summary>
                      <p>Create an account, then choose “Book appointment” from your patient workspace.</p>
                    </details>
                  </div>
                </div>
                <div className="cta-band">
                  <div className="cta-mark">
                    <HeartPulse size={21} />
                  </div>
                  <div>
                    <h2>Let’s make care a little easier.</h2>
                    <p>Get started with your clinic support workspace.</p>
                  </div>
                  <button className="button white-button" onClick={() => openAuth(true)}>
                    Create your account <ArrowRight size={16} />
                  </button>
                </div>
                <footer className="footer">
                  <div className="brand">
                    <div className="brand-mark">
                      <HeartPulse size={17} />
                    </div>
                    <span>
                      vital<span className="brand-light">carebot</span>
                    </span>
                  </div>
                  <span>Clinic information and patient support, thoughtfully connected.</span>
                  <span>© {new Date().getFullYear()} Vital CareBot</span>
                </footer>
              </>
            )}
          </section>
        </main>

        <AuthModal
          open={authOpen}
          resetToken={resetToken}
          initialRegister={authRegister}
          onClose={() => setAuthOpen(false)}
          onAuthenticated={u => {
            setUser(u)
            setActive('Overview')
          }}
          onNotice={setNotice}
          onClearResetToken={clearResetToken}
        />

        <BookingModal
          open={showBooking}
          onClose={() => setShowBooking(false)}
          onBooked={async () => {
            await refreshAppointments()
            await refreshNotifications()
            if (user?.role === 'admin') await refreshMetrics()
          }}
          onNotice={setNotice}
        />

        <RescheduleModal
          target={rescheduleTarget}
          onClose={() => setRescheduleTarget(null)}
          onSaved={async () => {
            await refreshAppointments()
            await refreshNotifications()
            if (user?.role === 'admin') await refreshMetrics()
          }}
          onNotice={setNotice}
        />

        {notice && (
          <div className="toast" role="status">
            <span>
              <Check size={15} />
            </span>
            {notice}
            <button className="icon-btn" onClick={() => setNotice('')} aria-label="Dismiss notification">
              <X size={15} />
            </button>
          </div>
        )}
      </div>
    </ErrorBoundary>
  )
}

export default App
