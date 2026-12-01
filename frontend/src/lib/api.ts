// API client. The JWT lives only in memory (never localStorage/cookies): every app start re-validates initData.
import { initData } from './telegram'

const BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') ?? ''

export class ApiError extends Error {
  constructor(public code: string, message: string, public status: number, public details?: string[]) {
    super(message)
  }
}

let token: string | null = null
let expiresAt = 0
let authPromise: Promise<void> | null = null

export const DEV_AUTH = import.meta.env.DEV && import.meta.env.VITE_DEV_AUTH === 'true'

async function authenticate(): Promise<void> {
  const data = initData()
  if (!data && !DEV_AUTH) throw new ApiError('no_telegram', 'Открой BinoTrade из Telegram', 401)
  // DEV_AUTH: local browser testing against a backend with DEBUG=true, DEV_USER_ID and no BOT_TOKEN.
  let res: Response
  try {
    res = await fetch(`${BASE}/api/v1/auth/${data ? 'telegram' : 'dev'}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data ? { init_data: data } : {}),
    })
  } catch {
    throw new ApiError('network', 'Не удалось связаться с сервером BinoTrade. Проверьте интернет и попробуйте ещё раз.', 0)
  }
  const body = await res.json().catch(() => null)
  if (!res.ok || !body?.token) {
    if (body?.error) throw new ApiError(body.error.code ?? 'auth_failed', body.error.message ?? 'Ошибка авторизации', res.status)
    // Not our backend's JSON: the request did not reach the API (wrong API_ORIGIN, API service down or restarting).
    throw new ApiError('api_unreachable', `Сервер BinoTrade недоступен (HTTP ${res.status}). Проверьте, что сервис API `
      + 'запущен и что у сервиса web задан API_ORIGIN.', res.status)
  }
  token = body.token
  expiresAt = body.expires_at * 1000
}

export async function ensureAuth(): Promise<void> {
  if (token && Date.now() < expiresAt - 60_000) return
  if (!authPromise) authPromise = authenticate().finally(() => (authPromise = null))
  return authPromise
}

export function newIdempotencyKey(): string {
  return crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`
}

type Opts = { method?: string; body?: unknown; idempotencyKey?: string; retried?: boolean }

export async function api<T = any>(path: string, opts: Opts = {}): Promise<T> {
  if (!navigator.onLine) throw new ApiError('offline', 'Нет подключения к интернету', 0)
  await ensureAuth()
  const headers: Record<string, string> = { Authorization: `Bearer ${token}` }
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json'
  if (opts.idempotencyKey) headers['Idempotency-Key'] = opts.idempotencyKey
  let res: Response
  try {
    res = await fetch(`${BASE}/api/v1${path}`, {
      method: opts.method ?? (opts.body !== undefined ? 'POST' : 'GET'),
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    })
  } catch {
    throw new ApiError('network', 'Сервер недоступен, попробуй ещё раз', 0)
  }
  if (res.status === 401 && !opts.retried) {
    token = null
    return api<T>(path, { ...opts, retried: true })
  }
  const body = await res.json().catch(() => null)
  if (!res.ok) {
    const e = body?.error
    if (!e) throw new ApiError('api_unreachable', `Сервер BinoTrade недоступен (HTTP ${res.status})`, res.status)
    throw new ApiError(e.code ?? 'error', e.message ?? `Ошибка ${res.status}`, res.status, e.details)
  }
  return body as T
}

export const errorText = (e: unknown): string => (e instanceof ApiError ? e.message : 'Что-то пошло не так')
