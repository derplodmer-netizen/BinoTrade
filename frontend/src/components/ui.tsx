import { AlertTriangle, Loader2, Lock, RefreshCw, WifiOff, Inbox } from 'lucide-react'
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode } from 'react'
import { ApiError, errorText } from '../lib/api'

export function Card({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={`rounded-xl2 border border-line bg-card p-4 ${className}`}>{children}</div>
}

export function SectionTitle({ children, right }: { children: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-2 mt-5 flex items-center justify-between px-1">
      <h2 className="text-[13px] font-semibold uppercase tracking-wider text-muted">{children}</h2>
      {right}
    </div>
  )
}

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger' | 'up' | 'down'
  loading?: boolean
  full?: boolean
}

export function Button({ variant = 'primary', loading, full, className = '', children, disabled, ...rest }: BtnProps) {
  const styles: Record<string, string> = {
    primary: 'bg-accent text-black hover:brightness-110',
    secondary: 'bg-card2 text-white border border-line hover:border-muted/40',
    ghost: 'text-muted hover:text-white',
    danger: 'bg-loss/15 text-loss border border-loss/30',
    up: 'bg-profit text-black',
    down: 'bg-loss text-black',
  }
  return (
    <button
      {...rest}
      disabled={disabled || loading}
      className={`inline-flex h-11 items-center justify-center gap-2 rounded-xl px-4 text-[15px] font-semibold transition
        active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-40 ${styles[variant]} ${full ? 'w-full' : ''} ${className}`}
    >
      {loading && <Loader2 className="h-4 w-4 animate-spin" />}
      {children}
    </button>
  )
}

export function Badge({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <span className={`inline-flex items-center rounded-md px-2 py-0.5 text-[11px] font-semibold ${className}`}>{children}</span>
}

export function AccountBadge({ account }: { account: string | null | undefined }) {
  if (!account) return null
  const cls = account === 'real' ? 'bg-loss/15 text-loss' : account === 'mock' ? 'bg-muted/15 text-muted' : 'bg-profit/15 text-profit'
  return <Badge className={cls}>{account.toUpperCase()}</Badge>
}

export function Segmented<T extends string | number>({ value, options, onChange }: {
  value: T
  options: { value: T; label: ReactNode; disabled?: boolean }[]
  onChange: (v: T) => void
}) {
  return (
    <div className="flex rounded-xl bg-card2 p-1">
      {options.map((o) => (
        <button
          key={String(o.value)}
          disabled={o.disabled}
          onClick={() => onChange(o.value)}
          className={`flex-1 rounded-lg py-2 text-[13px] font-semibold transition disabled:opacity-30 ${
            o.value === value ? 'bg-bg text-white shadow' : 'text-muted'
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-[12px] text-muted">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-[11px] text-muted">{hint}</span>}
    </label>
  )
}

export function Input(props: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      {...props}
      className={`h-11 w-full rounded-xl border border-line bg-card2 px-3 text-[15px] text-white outline-none placeholder:text-muted/60 focus:border-accent/60 ${props.className ?? ''}`}
    />
  )
}

export function Toggle({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: ReactNode; disabled?: boolean }) {
  return (
    <button disabled={disabled} onClick={() => onChange(!checked)} className="flex w-full items-center justify-between py-2 text-left disabled:opacity-40">
      <span className="text-[14px]">{label}</span>
      <span className={`relative h-6 w-11 rounded-full transition ${checked ? 'bg-accent' : 'bg-line'}`}>
        <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white transition ${checked ? 'left-[22px]' : 'left-0.5'}`} />
      </span>
    </button>
  )
}

export function Stat({ label, value, className = '' }: { label: string; value: ReactNode; className?: string }) {
  return (
    <div>
      <div className="text-[11px] uppercase tracking-wide text-muted">{label}</div>
      <div className={`mt-0.5 font-mono text-[15px] font-semibold ${className}`}>{value}</div>
    </div>
  )
}

// ------------------------------------------------------------------ states
export function Loading({ text = 'Загрузка…' }: { text?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 py-10 text-muted">
      <Loader2 className="h-5 w-5 animate-spin" /> <span className="text-[14px]">{text}</span>
    </div>
  )
}

export function Skeleton({ className = 'h-16' }: { className?: string }) {
  return <div className={`animate-pulse rounded-xl2 bg-card ${className}`} />
}

export function Empty({ title, text, action }: { title: string; text?: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center px-6 py-10 text-center">
      <Inbox className="mb-3 h-8 w-8 text-muted" />
      <div className="font-semibold">{title}</div>
      {text && <div className="mt-1 text-[13px] text-muted">{text}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const e = error instanceof ApiError ? error : null
  const offline = e?.code === 'offline' || e?.code === 'network'
  const Icon = offline ? WifiOff : e?.status === 401 || e?.status === 403 ? Lock : AlertTriangle
  const title = offline ? 'Нет соединения' : e?.code === 'session_expired' ? 'Сессия истекла'
    : e?.status === 401 ? 'Нужна авторизация' : e?.status === 403 ? 'Недоступно' : 'Ошибка'
  return (
    <div className="flex flex-col items-center px-6 py-10 text-center">
      <Icon className={`mb-3 h-8 w-8 ${offline ? 'text-muted' : 'text-loss'}`} />
      <div className="font-semibold">{title}</div>
      <div className="mt-1 text-[13px] text-muted">{errorText(error)}</div>
      {onRetry && (
        <Button variant="secondary" className="mt-4" onClick={onRetry}>
          <RefreshCw className="h-4 w-4" /> Повторить
        </Button>
      )}
    </div>
  )
}

export function Disabled({ title, text }: { title: string; text: string }) {
  return (
    <Card className="flex items-start gap-3">
      <Lock className="mt-0.5 h-5 w-5 shrink-0 text-muted" />
      <div>
        <div className="font-semibold">{title}</div>
        <div className="mt-0.5 text-[13px] text-muted">{text}</div>
      </div>
    </Card>
  )
}

export function Notice({ kind = 'info', children }: { kind?: 'info' | 'warn' | 'danger'; children: ReactNode }) {
  const cls = kind === 'danger' ? 'border-loss/30 bg-loss/10 text-loss' : kind === 'warn' ? 'border-accent/30 bg-accent-soft text-accent' : 'border-line bg-card2 text-muted'
  return <div className={`rounded-xl border px-3 py-2 text-[12.5px] leading-snug ${cls}`}>{children}</div>
}
