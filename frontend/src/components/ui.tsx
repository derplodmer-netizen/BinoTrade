import { AlertTriangle, Loader2, Lock, RefreshCw, WifiOff, Inbox } from 'lucide-react'
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode } from 'react'
import { ApiError, errorText } from '../lib/api'

// Surfaces: `card` for regular blocks, `hero` (gradient hairline + lift) for the one key block of a screen.
export function Card({ children, className = '', tone = 'card' }: { children: ReactNode; className?: string; tone?: 'card' | 'hero' | 'flat' }) {
  const t = tone === 'hero' ? 'border border-white/[0.09] bg-card2 shadow-lift'
    : tone === 'flat' ? 'bg-card/60' : 'border border-white/[0.06] bg-card'
  return <div className={`rounded-2xl p-4 ${t} ${className}`}>{children}</div>
}

export function SectionTitle({ children, right }: { children: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-2.5 mt-7 flex items-baseline justify-between px-0.5">
      <h2 className="text-[13px] font-semibold text-muted">{children}</h2>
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
    primary: 'bg-accent text-[#16120B] shadow-[inset_0_1px_0_rgba(255,255,255,0.25)] hover:bg-[#D3B57C] active:bg-accent-deep',
    secondary: 'bg-card2 text-ink shadow-[inset_0_0_0_1px_rgba(255,255,255,0.08)] hover:bg-[#222120]',
    ghost: 'text-muted hover:text-ink',
    danger: 'bg-loss/10 text-loss shadow-[inset_0_0_0_1px_rgba(255,93,110,0.28)]',
    up: 'bg-profit text-[#0D1711]',
    down: 'bg-loss text-white',
  }
  return (
    <button
      {...rest}
      disabled={disabled || loading}
      className={`inline-flex h-12 select-none items-center justify-center gap-2 rounded-xl px-4 text-[15px] font-semibold transition-[background-color,transform,opacity]
        duration-150 active:scale-[0.985] disabled:cursor-not-allowed disabled:opacity-40 ${styles[variant]} ${full ? 'w-full' : ''} ${className}`}
    >
      {loading && <Loader2 className="h-4 w-4 animate-spin" />}
      {children}
    </button>
  )
}

export function Badge({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <span className={`inline-flex items-center rounded-md px-1.5 py-0.5 text-[11px] font-semibold ${className}`}>{children}</span>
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
    <div className="flex gap-0.5 rounded-xl bg-card p-[3px] shadow-[inset_0_0_0_1px_rgba(255,255,255,0.06)]">
      {options.map((o) => (
        <button
          key={String(o.value)}
          disabled={o.disabled}
          onClick={() => onChange(o.value)}
          className={`flex-1 rounded-[9px] py-[7px] text-[13px] font-semibold transition-colors disabled:opacity-30 ${
            o.value === value ? 'bg-[#262524] text-ink shadow-[0_1px_2px_rgba(0,0,0,0.4)]' : 'text-muted hover:text-ink'
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

// Underline tabs for switching a whole screen mode (lighter than a segmented control).
export function Tabs<T extends string>({ value, options, onChange }: { value: T; options: { value: T; label: ReactNode }[]; onChange: (v: T) => void }) {
  return (
    <div className="flex gap-6 border-b border-white/[0.07]">
      {options.map((o) => (
        <button key={o.value} onClick={() => onChange(o.value)}
          className={`relative -mb-px pb-2.5 text-[15px] font-semibold transition-colors ${o.value === value ? 'text-ink' : 'text-muted hover:text-ink'}`}>
          {o.label}
          <span className={`absolute inset-x-0 bottom-0 h-[2px] rounded-full ${o.value === value ? 'bg-accent' : 'bg-transparent'}`} />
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
      className={`h-12 w-full rounded-xl border border-line bg-bg/60 px-4 text-[15px] font-semibold text-ink outline-none transition
        placeholder:font-medium placeholder:text-muted/50 focus:border-accent/70 focus:bg-bg ${props.className ?? ''}`}
    />
  )
}

export function Toggle({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: ReactNode; disabled?: boolean }) {
  return (
    <button role="switch" aria-checked={checked} disabled={disabled} onClick={() => onChange(!checked)}
      className="flex w-full items-center justify-between gap-3 py-2.5 text-left disabled:opacity-40">
      <span className="text-[14px] font-medium">{label}</span>
      <span className={`relative h-[26px] w-[44px] shrink-0 rounded-full transition-colors ${checked ? 'bg-accent' : 'bg-[#2E2C29]'}`}>
        <span className={`absolute top-[3px] h-5 w-5 rounded-full bg-white shadow transition-all ${checked ? 'left-[21px]' : 'left-[3px]'}`} />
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
  return <div className={`animate-pulse rounded-2xl bg-card ${className}`} />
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
