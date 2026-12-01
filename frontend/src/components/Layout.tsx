import { useQuery } from '@tanstack/react-query'
import { BarChart3, BookOpen, CandlestickChart, Coins, Globe2, LineChart, UserRound, WifiOff } from 'lucide-react'
import { useState } from 'react'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import { useMe, useOnline } from '../lib/hooks'
import { haptic } from '../lib/telegram'
import { useApp } from '../store/app'
import { Onboarding } from './Onboarding'
import { AccountBadge, Button, Input, Loading } from './ui'

function PromptModal() {
  const prompt = useApp((s) => s.prompt)
  const [value, setValue] = useState('')
  if (!prompt) return null
  const done = (v: string | null) => { setValue(''); prompt.resolve(v) }
  return (
    <div className="fixed inset-0 z-[60] flex items-end justify-center bg-black/60 p-4 sm:items-center">
      <div className="w-full max-w-[440px] space-y-3 rounded-xl2 border border-line bg-card p-4">
        <div className="font-semibold">{prompt.label}</div>
        <Input autoFocus value={value} onChange={(e) => setValue(e.target.value)} placeholder="Минимум 3 символа" />
        <div className="grid grid-cols-2 gap-2">
          <Button variant="secondary" onClick={() => done(null)}>Отмена</Button>
          <Button disabled={value.trim().length < 3} onClick={() => done(value.trim())}>OK</Button>
        </div>
      </div>
    </div>
  )
}

const TABS = [
  { to: '/options', label: 'Options', Icon: CandlestickChart },
  { to: '/futures', label: 'Futures', Icon: LineChart },
  { to: '/forex', label: 'Forex', Icon: Globe2 },
  { to: '/education', label: 'Education', Icon: BookOpen },
]

function Ticker() {
  const { data } = useQuery({
    queryKey: ['activity'],
    queryFn: () => api<{ items: { id: number; text: string; is_demo: boolean }[] }>('/activity'),
    refetchInterval: 30_000,
  })
  const items = data?.items ?? []
  if (!items.length) return null
  const line = [...items, ...items]
  return (
    <div className="overflow-hidden border-t border-line bg-bg/95 py-1.5">
      <div className="ticker flex w-max gap-8 whitespace-nowrap text-[12px] text-muted">
        {line.map((e, i) => (
          <span key={`${e.id}-${i}`} className="flex items-center gap-1.5">
            {e.is_demo && <span className="rounded bg-muted/20 px-1 text-[10px] font-semibold text-muted">DEMO</span>}
            <span className="h-1 w-1 rounded-full bg-accent" />
            {e.text}
          </span>
        ))}
      </div>
    </div>
  )
}

export function Header() {
  const { data: me } = useMe()
  const account = useApp((s) => s.account)
  const nav = useNavigate()
  return (
    <header className="sticky top-0 z-20 flex items-center justify-between border-b border-line bg-bg/90 px-4 py-3 backdrop-blur">
      <button onClick={() => nav('/options')} className="flex items-center gap-2">
        <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-accent text-[13px] font-black text-black">B</span>
        <span className="text-[16px] font-bold tracking-tight">{me?.app.name ?? 'BinoTrade'}</span>
        {me?.app.mode === 'mock' && <span className="rounded bg-muted/20 px-1.5 text-[10px] font-semibold text-muted">MOCK</span>}
      </button>
      <div className="flex items-center gap-2">
        <AccountBadge account={account} />
        <button onClick={() => nav('/tokens')} className="flex items-center gap-1 rounded-lg bg-card px-2 py-1 font-mono text-[13px]">
          <Coins className="h-3.5 w-3.5 text-accent" /> {me?.tokens ?? '—'}
        </button>
        <button onClick={() => nav('/stats')} className="rounded-lg bg-card p-1.5" aria-label="Статистика">
          <BarChart3 className="h-4 w-4 text-muted" />
        </button>
        <button onClick={() => nav('/profile')} className="rounded-lg bg-card p-1.5" aria-label="Профиль">
          <UserRound className="h-4 w-4 text-muted" />
        </button>
      </div>
    </header>
  )
}

export function Layout() {
  const online = useOnline()
  const toast = useApp((s) => s.toast)
  const me = useMe()
  const loc = useLocation()
  // Referral-only access (decided by the server). Admin routes stay reachable; the server checks roles there.
  const locked = me.data ? !me.data.access.granted && !loc.pathname.startsWith('/admin') : false
  return (
    <div className="mx-auto flex min-h-[100dvh] max-w-[720px] flex-col">
      <Header />
      {!online && (
        <div className="flex items-center gap-2 bg-loss/15 px-4 py-2 text-[13px] text-loss">
          <WifiOff className="h-4 w-4" /> Нет подключения к интернету
        </div>
      )}
      <main className="flex-1 px-4 pb-36 pt-3">
        {me.isLoading ? <Loading /> : locked && me.data ? <Onboarding me={me.data} /> : <Outlet />}
      </main>
      {!locked && <div className="fixed inset-x-0 bottom-0 z-30 mx-auto max-w-[720px]" style={{ paddingBottom: 'env(safe-area-inset-bottom)' }}>
        <Ticker />
        <nav className="grid grid-cols-4 border-t border-line bg-card/95 backdrop-blur">
          {TABS.map(({ to, label, Icon }) => (
            <NavLink
              key={to}
              to={to}
              onClick={() => haptic('light')}
              className={({ isActive }) => `flex flex-col items-center gap-0.5 py-2.5 text-[11px] font-semibold ${isActive ? 'text-accent' : 'text-muted'}`}
            >
              <Icon className="h-5 w-5" />
              {label.toUpperCase()}
            </NavLink>
          ))}
        </nav>
      </div>}
      <PromptModal />
      {toast && (
        <div className={`fixed left-1/2 top-16 z-50 w-[92%] max-w-[480px] -translate-x-1/2 rounded-xl px-4 py-3 text-[14px] shadow-lg
          ${toast.kind === 'error' ? 'bg-loss text-black' : toast.kind === 'ok' ? 'bg-profit text-black' : 'bg-card2 text-white border border-line'}`}>
          {toast.text}
        </div>
      )}
    </div>
  )
}
