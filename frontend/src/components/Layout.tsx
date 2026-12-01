import { useQuery } from '@tanstack/react-query'
import { BarChart3, BookOpen, CandlestickChart, Coins, Globe2, LineChart, UserRound, WifiOff } from 'lucide-react'
import { useState } from 'react'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import { useMe, useOnline } from '../lib/hooks'
import { haptic } from '../lib/telegram'
import { useApp } from '../store/app'
import { BrandMark } from './Brand'
import { Onboarding } from './Onboarding'
import { AccountBadge, Button, Input, Loading } from './ui'

function PromptModal() {
  const prompt = useApp((s) => s.prompt)
  const [value, setValue] = useState('')
  if (!prompt) return null
  const done = (v: string | null) => { setValue(''); prompt.resolve(v) }
  return (
    <div className="fixed inset-0 z-[60] flex items-end justify-center bg-black/70 p-4 backdrop-blur-sm sm:items-center">
      <div className="rise w-full max-w-[440px] space-y-3 rounded-xl2 border border-line bg-card p-5 shadow-lift">
        <div className="text-[15px] font-bold">{prompt.label}</div>
        <Input autoFocus value={value} onChange={(e) => setValue(e.target.value)} placeholder="Минимум 3 символа" />
        <div className="grid grid-cols-2 gap-2">
          <Button variant="secondary" onClick={() => done(null)}>Отмена</Button>
          <Button disabled={value.trim().length < 3} onClick={() => done(value.trim())}>Сохранить</Button>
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
    <div className="mx-3 mb-2 overflow-hidden rounded-full border border-line/60 bg-card/80 py-1.5 backdrop-blur">
      <div className="ticker flex w-max gap-8 whitespace-nowrap px-4 text-[12px] font-medium text-muted">
        {line.map((e, i) => (
          <span key={`${e.id}-${i}`} className="flex items-center gap-2">
            {e.is_demo && <span className="rounded-full bg-muted/20 px-1.5 text-[10px] font-bold text-muted">Demo</span>}
            <span className="h-1.5 w-1.5 rounded-full bg-accent" />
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
  const icon = 'flex h-9 w-9 items-center justify-center rounded-xl border border-line/70 bg-card/80 text-muted transition hover:text-ink'
  return (
    <header className="sticky top-0 z-20 flex items-center justify-between px-4 pb-3 pt-3 backdrop-blur-md">
      <button onClick={() => nav('/options')} className="flex items-center gap-2.5">
        <BrandMark />
        <span className="text-[17px] font-extrabold tracking-tight">{me?.app.name ?? 'BinoTrade'}</span>
        {me?.app.mode === 'mock' && <span className="rounded-full bg-muted/20 px-2 text-[10px] font-bold text-muted">Mock</span>}
      </button>
      <div className="flex items-center gap-1.5">
        <AccountBadge account={account} />
        <button onClick={() => nav('/tokens')} className="flex h-9 items-center gap-1.5 rounded-xl border border-line/70 bg-card/80 px-2.5 text-[13px] font-bold">
          <Coins className="h-4 w-4 text-accent" /> {me?.tokens ?? '—'}
        </button>
        <button onClick={() => nav('/stats')} className={icon} aria-label="Статистика"><BarChart3 className="h-4 w-4" /></button>
        <button onClick={() => nav('/profile')} className={icon} aria-label="Профиль"><UserRound className="h-4 w-4" /></button>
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
        <div className="mx-4 flex items-center gap-2 rounded-[14px] bg-loss/15 px-4 py-2.5 text-[13px] font-semibold text-loss">
          <WifiOff className="h-4 w-4" /> Нет подключения к интернету
        </div>
      )}
      <main key={loc.pathname} className="rise flex-1 px-4 pb-40 pt-1">
        {me.isLoading ? <Loading /> : locked && me.data ? <Onboarding me={me.data} /> : <Outlet />}
      </main>
      {!locked && (
        <div className="fixed inset-x-0 bottom-0 z-30 mx-auto max-w-[720px]" style={{ paddingBottom: 'max(env(safe-area-inset-bottom), 10px)' }}>
          <Ticker />
          <nav className="mx-3 grid grid-cols-4 gap-1 rounded-[22px] border border-line/80 bg-card/90 p-1.5 shadow-lift backdrop-blur-xl">
            {TABS.map(({ to, label, Icon }) => (
              <NavLink
                key={to}
                to={to}
                onClick={() => haptic('light')}
                className={({ isActive }) => `flex flex-col items-center gap-0.5 rounded-[16px] py-2 text-[11px] font-bold transition
                  ${isActive ? 'bg-accent-soft text-accent' : 'text-muted hover:text-ink'}`}
              >
                <Icon className="h-5 w-5" />
                {label}
              </NavLink>
            ))}
          </nav>
        </div>
      )}
      <PromptModal />
      {toast && (
        <div role="status" className={`fixed left-1/2 top-16 z-50 w-[92%] max-w-[480px] -translate-x-1/2 rounded-[16px] px-4 py-3 text-[14px] font-semibold shadow-lift
          ${toast.kind === 'error' ? 'bg-loss text-[#1C0606]' : toast.kind === 'ok' ? 'bg-profit text-[#04170D]' : 'border border-line bg-card2 text-ink'}`}>
          {toast.text}
        </div>
      )}
    </div>
  )
}
