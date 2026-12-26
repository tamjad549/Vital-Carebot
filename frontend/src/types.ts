export const API = import.meta.env.VITE_API_URL || 'http://localhost:8000'

export const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

export type Role = 'patient' | 'staff' | 'admin'

export type User = {
  id: number
  name: string
  email: string
  role: Role
  email_verified?: boolean
  active?: boolean
}

export type Appointment = {
  id: number
  doctor: string
  starts_at: string
  status: string
  reason: string
}

export type AvailabilityRule = {
  id: number
  doctor: string
  doctor_key?: string
  day_of_week: number
  start_time: string
  end_time: string
  active: boolean
}

export type DoctorException = {
  id: number
  doctor: string
  doctor_key: string
  exception_date: string
  start_time: string | null
  end_time: string | null
  reason: string
}

export type ChatItem = {
  id?: number
  who: 'bot' | 'user' | 'staff'
  text: string
  time: string
  sources?: string[]
  label?: string
}

export type KnowledgeDocument = {
  id: string
  filename: string
  status: string
  chunk_count: number
  created_at: string
}

export type ConversationSummary = {
  id: number
  patient_id: number
  patient_name?: string
  assigned_staff_id?: number | null
  assigned_staff_name?: string | null
  status: string
  created_at: string
}

export type StoredMessage = {
  id: number
  sender_id: number | null
  sender_role?: 'bot' | 'patient' | 'staff' | 'admin'
  sender_name?: string
  body: string
  sources?: string[]
  created_at: string
}

export type FAQItem = {
  id: number
  question: string
  answer: string
  active: boolean
  updated_at?: string | null
}

export type AuditEntry = {
  id: number
  created_at: string
  actor_id: number | null
  actor_role: string
  action: string
  target_type: string | null
  target_id: string | null
  detail: string
}

export type WhatsAppContactRow = {
  wa_id: string
  patient_id: number
  patient_name: string | null
  patient_email: string | null
  conversation_id: number | null
  created_at: string
}

export type WhatsAppEventRow = {
  message_id: string
  wa_id: string
  direction: string
  status: string
  last_error: string | null
  attempt_count?: number
  updated_at: string
}

export type IntegrationsStatus = {
  database: { dialect: string; connected: boolean }
  ai_rag: { configured: boolean; embedding_model: string; llm_model_set: boolean; distance_metric?: string }
  email: { configured: boolean; port: number }
  whatsapp: { configured: boolean; webhook_secret_set: boolean; outbound_credentials_set: boolean; graph_version: string }
  rate_limiting: { enabled: boolean; backend?: string }
}

export type DailyActivity = {
  date: string
  conversations: number
  appointments: number
}

export type AnalyticsData = {
  conversations: number
  active_conversations: number
  handoffs: number
  resolved_conversations: number
  bot_handled_conversations: number
  handoff_rate_percent: number
  appointments: number
  confirmed_appointments: number
  pending_appointments: number
  completed_appointments: number
  cancelled_appointments: number
  knowledge_documents: number
  faq_count: number
  total_users: number
  patients: number
  staff: number
  daily_activity: DailyActivity[]
}

export type NotificationSummary = {
  total: number
  items: { id: string; label: string; target: string; count: number }[]
}

export function pad2(n: number): string {
  return String(n).padStart(2, '0')
}

/** Convert an ISO UTC timestamp into a browser-local datetime-local input value. */
export function toDatetimeLocalValue(iso: string): string {
  const d = new Date(iso)
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`
}

/** Current browser-local minimum for datetime-local inputs (+1 minute to avoid past-second races). */
export function localMinDatetimeValue(): string {
  const d = new Date(Date.now() + 60_000)
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`
}

export function browserTimezoneLabel(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'Local time'
  } catch {
    return 'Local time'
  }
}

export function initialBotGreeting(): ChatItem {
  return {
    who: 'bot',
    text: 'Hello! I’m your clinic information assistant. I can help with approved clinic FAQs and appointments. I am not a doctor and cannot diagnose conditions. What can I help you with?',
    time: 'Just now',
  }
}
