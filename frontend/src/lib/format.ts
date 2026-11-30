export const money = (v: string | number | null | undefined, sign = false): string => {
  if (v === null || v === undefined || v === '') return '—'
  const n = typeof v === 'number' ? v : Number(v)
  if (!Number.isFinite(n)) return '—'
  const s = Math.abs(n).toLocaleString('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  const pre = n < 0 ? '−' : sign && n > 0 ? '+' : ''
  return `${pre}$${s}`
}

export const pnlClass = (v: string | number | null | undefined): string => {
  const n = Number(v ?? 0)
  return n > 0 ? 'text-profit' : n < 0 ? 'text-loss' : 'text-muted'
}

export const price = (v: string | number | null | undefined): string => {
  if (v === null || v === undefined) return '—'
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  return n >= 1000 ? n.toFixed(2) : n >= 10 ? n.toFixed(3) : n.toFixed(5)
}

export const expiryLabel = (sec: number): string => (sec % 60 === 0 ? `${sec / 60} мин` : `${sec} с`)

export const dateTime = (iso?: string | null): string =>
  iso ? new Date(iso).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—'

export const ACCOUNT_LABEL: Record<string, string> = { demo: 'DEMO', real: 'REAL', mock: 'MOCK' }

export const RISK_LABEL: Record<string, { text: string; cls: string }> = {
  LOW: { text: 'Низкий риск', cls: 'text-profit bg-profit/10' },
  MEDIUM: { text: 'Средний риск', cls: 'text-accent bg-accent-soft' },
  HIGH: { text: 'Высокий риск', cls: 'text-loss bg-loss/10' },
}
