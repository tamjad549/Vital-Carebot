import { API } from './types'

function readCookie(name: string): string {
  const prefix = `${name}=`
  for (const part of document.cookie.split(';')) {
    const trimmed = part.trim()
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length))
    }
  }
  return ''
}

function isMutatingMethod(method?: string): boolean {
  const m = (method || 'GET').toUpperCase()
  return m !== 'GET' && m !== 'HEAD' && m !== 'OPTIONS'
}

export async function rawRequest(path: string, options: RequestInit = {}): Promise<Response> {
  const multipart = options.body instanceof FormData
  const csrf = isMutatingMethod(options.method) ? readCookie('vc_csrf') : ''
  return fetch(`${API}${path}`, {
    ...options,
    credentials: 'include',
    headers: {
      ...(multipart ? {} : { 'Content-Type': 'application/json' }),
      ...(csrf ? { 'X-CSRF-Token': csrf } : {}),
      ...(options.headers || {}),
    },
  })
}

const _NO_REFRESH_PATHS = new Set([
  '/api/auth/login',
  '/api/auth/register',
  '/api/auth/refresh',
  '/api/auth/logout',
  '/api/auth/verify-email',
  '/api/auth/verification/request',
  '/api/auth/password-reset/request',
  '/api/auth/password-reset/confirm',
])

let _refreshPromise: Promise<boolean> | null = null

async function tryRefreshSession(): Promise<boolean> {
  if (!_refreshPromise) {
    _refreshPromise = rawRequest('/api/auth/refresh', { method: 'POST' })
      .then(res => res.ok)
      .catch(() => false)
      .finally(() => {
        _refreshPromise = null
      })
  }
  return _refreshPromise
}

export async function request<T = any>(path: string, options: RequestInit = {}, _retried = false): Promise<T> {
  const res = await rawRequest(path, options)
  if (res.status === 401 && !_retried && !_NO_REFRESH_PATHS.has(path)) {
    const refreshed = await tryRefreshSession()
    if (refreshed) {
      return request<T>(path, options, true)
    }
    window.dispatchEvent(new CustomEvent('vc:session-expired'))
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(body.detail || 'Something went wrong. Please try again.')
  }
  return (res.status === 204 ? null : await res.json()) as T
}

export async function requestWithTotal<T = any>(
  path: string,
  options: RequestInit = {},
  _retried = false,
): Promise<{ data: T; total: number }> {
  const res = await rawRequest(path, options)
  if (res.status === 401 && !_retried && !_NO_REFRESH_PATHS.has(path)) {
    const refreshed = await tryRefreshSession()
    if (refreshed) {
      return requestWithTotal<T>(path, options, true)
    }
    window.dispatchEvent(new CustomEvent('vc:session-expired'))
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(body.detail || 'Something went wrong. Please try again.')
  }
  const totalHeader = Number(res.headers.get('X-Total-Count') || '0')
  const data = (await res.json()) as T
  return { data, total: Number.isFinite(totalHeader) ? totalHeader : 0 }
}

export async function downloadFile(path: string, filename: string): Promise<void> {
  const res = await rawRequest(path, { method: 'GET' })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(body.detail || 'Export failed.')
  }
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}
