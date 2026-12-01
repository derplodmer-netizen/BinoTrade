import { AlertTriangle, Loader2, Lock, RefreshCw, WifiOff, Inbox } from 'lucide-react'
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode } from 'react'
import { ApiError, errorText } from '../lib/api'

// Surfaces: `card` for regular blocks, `hero` (gradient hairline + lift) for the one key block of a screen.
export function Card({ children, className = '', tone = 'card' }: { children: ReactNode; className?: string; tone?: 'card' | 'hero' | 'flat' }) {
  const t = tone === 'hero' ? 'edge bg-gradient-to-b from-card2 to-card shadow-lift'
    : tone === 'flat' ? 'bg-card/60' : 'border border-white/[0.07] bg-card/80 backdrop-blur-md'
  return <div className={`rounded-xl2 p-4 ${t} ${className}`}>{children}</div>
}

export function SectionTitle({ children, right }: { children: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-2 mt-6 flex items-baseline justify-between px-1">
      <h2 className="text-[15px] font-bold tracking-tight text-ink">{children}</h2>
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
    primary: 'bg-gradient-to-b from-[#6A9DFF] to-[#2F66F0] text-white shadow-glow hover:brightness-110',
    secondary: 'bg-card2 text-ink border border-line hover:border-muted/40',
    ghost: 'text-muted hover:text-ink',
    danger: 'bg-loss/12 text-loss border border-loss/30',
    up: 'bg-gradient-to-b from-[#5ED39A] to-profit text-[#04170D]',
    down: 'bg-gradient-to-b from-[#F47E78] to-loss text-[#1C0606]',
  }
  return (
    <button
      {...rest}
      disabled={disabled || loading}
      className={`inline-flex h-12 items-center justify-center gap-2 rounded-[14px] px-4 text-[15px] font-bold tracking-tight transition
        active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-40 disabled:shadow-none ${styles[variant]} ${full ? 'w-full' : ''} ${className}`}
    >
      {loading && <Loader2 className="h-4 w-4 animate-spin" />}
      {children}
    </button>
  )
}

export function Badge({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-bold ${className}`}>{children}</span>
}

export function AccountBadge({ account }: { account: string | null | undefined }) {
  if (!account) return null
  const cls = account === 'real' ? 'bg-loss/15 text-loss ring-1 ring-loss/30' : account === 'mock' ? 'bg-muted/15 text-muted' : 'bg-profit/12 text-profit ring-1 ring-profit/25'
  return <Badge className={cls}>{account === 'real' ? 'Real' : account === 'mock' ? 'Mock' : 'Demo'}</Badge>
}

export function Segmented<T extends string | number>({ value, options, onChange }: {
  value: T
  options: { value: T; label: ReactNode; disabled?: boolean }[]
  onChange: (v: T) => void
}) {
  return (
    <div className="flex gap-1 rounded-[14px] border border-line/70 bg-card p-1">
      {options.map((o) => (
        <button
          key={String(o.value)}
          disabled={o.disabled}
          onClick={() => onChange(o.value)}
          className={`flex-1 rounded-[10px] py-2 text-[13px] font-bold transition disabled:opacity-30 ${
            o.value === value ? 'bg-card2 text-ink shadow-[inset_0_0_0_1px_rgba(91,146,255,0.5)]' : 'text-muted hover:text-ink'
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
      <span className="mb-1.5 block text-[12.5px] font-semibold text-muted">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-[11.5px] text-muted/80">{hint}</span>}
    </label>
  )
}

export function Input(props: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      {...props}
      className={`h-12 w-full rounded-[14px] border border-line bg-bg/60 px-4 text-[15px] font-semibold text-ink outline-none transition
        placeholder:font-medium placeholder:text-muted/50 focus:border-accent/70 focus:bg-bg ${props.className ?? ''}`}
    />
  )
}

export function Toggle({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: ReactNode; disabled?: boolean }) {
  return (
    <button role="switch" aria-checked={checked} disabled={disabled} onClick={() => onChange(!checked)}
      className="flex w-full items-center justify-between gap-3 py-2.5 text-left disabled:opacity-40">
      <span className="text-[14px] font-medium">{label}</span>
      <span className={`relative h-7 w-12 shrink-0 rounded-full transition ${checked ? 'bg-accent' : 'bg-line'}`}>
        <span className={`absolute top-1 h-5 w-5 rounded-full bg-white shadow transition-all ${checked ? 'left-6' : 'left-1'}`} />
      </span>
    </button>
  )
}

export function Stat({ label, value, className = '' }: { label: string; value: ReactNode; className?: string }) {
  return (
    <div>
      <div className="text-[12px] font-medium text-muted">{label}</div>
      <div className={`mt-0.5 text-[16px] font-bold tracking-tight ${className}`}>{value}</div>
    </div>
  )
}

// ------------------------------------------------------------------ states
export function Loading({ text = 'Загрузка…' }: { text?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 py-12 text-muted">
      <Loader2 className="h-5 w-5 animate-spin text-accent" /> <span className="text-[14px] font-medium">{text}</span>
    </div>
  )
}

export function Skeleton({ className = 'h-16' }: { className?: string }) {
  return <div className={`animate-pulse rounded-xl2 bg-card ${className}`} />
}

function StateIcon({ children, tone = 'muted' }: { children: ReactNode; tone?: 'muted' | 'loss' }) {
  return (
    <div className={`mb-4 flex h-14 w-14 items-center justify-center rounded-2xl ${tone === 'loss' ? 'bg-loss/10 text-loss' : 'bg-card2 text-muted'}`}>
      {children}
    </div>
  )
}

export function Empty({ title, text, action }: { title: string; text?: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center px-6 py-10 text-center">
      <StateIcon><Inbox className="h-6 w-6" /></StateIcon>
      <div className="text-[15px] font-bold">{title}</div>
      {text && <div className="mt-1 max-w-[300px] text-[13px] text-muted">{text}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const e = error instanceof ApiError ? error : null
  const offline = e?.code === 'offline' || e?.code === 'network'
  const Icon = offline ? WifiOff : e?.status === 401 || e?.status === 403 ? Lock : AlertTriangle
  const title = offline ? 'Нет соединения' : e?.code === 'api_unreachable' ? 'Сервер недоступен'
    : e?.code === 'session_expired' ? 'Сессия истекла' : e?.status === 401 ? 'Нужен вход' : e?.status === 403 ? 'Нет доступа' : 'Не получилось'
  return (
    <div className="flex flex-col items-center px-6 py-10 text-center">
      <StateIcon tone={offline ? 'muted' : 'loss'}><Icon className="h-6 w-6" /></StateIcon>
      <div className="text-[15px] font-bold">{title}</div>
      <div className="mt-1 max-w-[320px] text-[13px] text-muted">{errorText(error)}</div>
      {onRetry && (
        <Button variant="secondary" className="mt-5" onClick={onRetry}>
          <RefreshCw className="h-4 w-4" /> Повторить
        </Button>
      )}
    </div>
  )
}

export function Disabled({ title, text }: { title: string; text: string }) {
  return (
    <Card className="flex items-start gap-3">
      <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-card2"><Lock className="h-5 w-5 text-muted" /></div>
      <div>
        <div className="font-bold">{title}</div>
        <div className="mt-0.5 text-[13px] text-muted">{text}</div>
      </div>
    </Card>
  )
}

export function Notice({ kind = 'info', children }: { kind?: 'info' | 'warn' | 'danger'; children: ReactNode }) {
  const cls = kind === 'danger' ? 'border-loss/30 bg-loss/10 text-[#F7A39F]' : kind === 'warn' ? 'border-accent/30 bg-accent-soft text-[#F3B27F]' : 'border-line bg-card2/70 text-muted'
  return <div className={`rounded-[14px] border px-3.5 py-2.5 text-[13px] font-medium leading-snug ${cls}`}>{children}</div>
}
