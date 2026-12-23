export type Role = 'client' | 'operator' | 'admin'
export type AccountStatus = 'ACTIVE' | 'BLOCKED' | 'CLOSED'
export type TransferStatus = 'PENDING_CONFIRMATION' | 'RESERVED' | 'COMPLETED' | 'FAILED' | 'EXPIRED' | 'CANCELLED' | 'REJECTED'
export type Channel = 'sms' | 'email'
export type User = { login: string; name: string; role: Role; phone: string; channels: Channel[]; blocked: boolean }
export type Customer = User & { single_limit: number; daily_limit: number }
export type Session = { access_token: string; refresh_token: string; user: User }
export type Account = { id: string; owner: string; title: string; balance: number; available: number; reserved: number; status: AccountStatus; currency: 'RUB' }
export type Transfer = { id: string; trace_id: string; sender: string; recipient: string; amount: number; fee: number; status: TransferStatus; created_at: string; scheduled_at: string | null; expires_at: string | null; reason?: string | null }
export type TransferDraft = { sender: string; recipient: string; amount: number; scheduled_at: string | null }
export type Quote = { recipient: string; name: string; amount: number; fee: number; total: number }
export type TemplateDraft = { name: string; recipient: string; amount: number; favorite: boolean }
export type Template = TemplateDraft & { id: string; version: number }
export type Notice = { id: string; transfer_id: string; channel: Channel; message: string; created_at: string }
export type Health = { status: string; version: string; mode: string; now: string }
export type Collection<T> = { items: T[]; total: number }

const queryLab = new URLSearchParams(location.search)
export const labId = queryLab.get('lab_id') || queryLab.get('lab') || sessionStorage.getItem('dbank:lab') || 'demo'
sessionStorage.setItem('dbank:lab', labId)
const storageKey = `dbank:session:${labId}`

function readSession(): Session | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(storageKey) || 'null')
    return value?.access_token && value?.refresh_token && value?.user?.role ? value : null
  } catch {
    return null
  }
}

export let session = readSession()
const listeners = new Set<(value: Session | null) => void>()

export function subscribeSession(listener: (value: Session | null) => void) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

export function setSession(value: Session | null) {
  session = value
  if (value) sessionStorage.setItem(storageKey, JSON.stringify(value))
  else sessionStorage.removeItem(storageKey)
  listeners.forEach(listener => listener(value))
}

export class ApiError extends Error {
  status: number
  code: string
  trace: string

  constructor(status: number, message: string, code = '', trace = '') {
    super(message)
    this.status = status
    this.code = code
    this.trace = trace
  }
}

type Request = { method?: string; body?: unknown; auth?: boolean; base?: boolean; headers?: Record<string, string>; signal?: AbortSignal }

async function response(path: string, options: Request, token?: string) {
  try {
    return await fetch(`${options.base ? '' : '/api/v1'}${path}`, {
      method: options.method,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
      headers: {
        'X-Lab-Id': labId,
        ...(token && { Authorization: `Bearer ${token}` }),
        ...(options.body !== undefined && { 'Content-Type': 'application/json' }),
        ...options.headers,
      },
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, 'Нет связи с банком. Попробуйте ещё раз.')
  }
}

async function parseError(result: Response) {
  const requestError = await result.json().catch(() => null)
  return new ApiError(
    result.status,
    requestError?.error?.message || `Банк вернул ошибку (${result.status}).`,
    requestError?.error?.code,
    requestError?.trace_id || result.headers.get('X-Trace-Id') || '',
  )
}

let refreshing: Promise<Session | null> | null = null

function refresh(current: Session) {
  refreshing ??= (async () => {
    const result = await response('/auth/refresh', { method: 'POST', body: { refresh_token: current.refresh_token } })
    if (!result.ok && result.status !== 401 && result.status !== 403) throw await parseError(result)
    const value: Session | null = result.ok ? await result.json() : null
    if (session?.refresh_token === current.refresh_token) setSession(value)
    return session
  })().finally(() => { refreshing = null })
  return refreshing
}

async function request(path: string, options: Request) {
  const current = options.auth === false ? null : session
  let result = await response(path, options, current?.access_token)
  if (result.status === 401 && current && session) {
    const updated = current.access_token === session.access_token ? await refresh(session) : session
    if (updated?.user.login === current.user.login) result = await response(path, options, updated.access_token)
  }
  if (!result.ok) throw await parseError(result)
  return result
}

export async function api<T>(path: string, options: Request = {}): Promise<T> {
  const result = await request(path, options)
  return result.status === 204 ? undefined as T : result.json()
}

export const post = <T>(path: string, body: unknown = {}, headers?: Record<string, string>) =>
  api<T>(path, { method: 'POST', body, headers })

export async function login(login: string, password: string) {
  const value = await api<Session>('/auth/login', { method: 'POST', body: { login, password }, auth: false })
  setSession(value)
}

export async function logout() {
  const current = session
  try {
    if (current) await post('/auth/logout')
  } finally {
    setSession(null)
  }
}

export function params(values: Record<string, string | number | boolean | undefined>) {
  const query = new URLSearchParams()
  for (const [name, value] of Object.entries(values)) {
    if (value !== '' && value !== undefined) query.set(name, String(value))
  }
  return query.size ? `?${query}` : ''
}

export async function download(path: string, filename: string) {
  const result = await request(path, {})
  const url = URL.createObjectURL(await result.blob())
  const element = document.createElement('a')
  element.href = url
  element.download = filename
  element.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
