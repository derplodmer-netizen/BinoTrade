import { useQuery } from '@tanstack/react-query'
import { BarChart3, CandlestickChart, Coins, Globe2, LineChart, UserRound, WifiOff, Zap } from 'lucide-react'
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
      <div className="rise w-full max-w-[440px] space-y-3 rounded-2xl border border-white/[0.08] bg-card2 p-5">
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
  { to: '/options', label: 'Опционы', Icon: CandlestickChart },
  { to: '/futures', label: 'Фьючерсы', Icon: LineChart },
  { to: '/forex', label: 'Форекс', Icon: Globe2 },
  { to: '/tokens', label: 'Токены', Icon: Coins },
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
    <div className="overflow-hidden border-t border-white/[0.04] bg-bg/92 py-1.5 backdrop-blur-xl">
      <div className="ticker flex w-max gap-8 whitespace-nowrap px-4 text-[12px] font-medium text-muted">
        {line.map((e, i) => (
          <span key={`${e.id}-${i}`} className="flex items-center gap-2">
            {e.is_demo && <span className="rounded-md bg-white/[0.06] px-1.5 text-[10px] font-semibold text-muted">Пример</span>}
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
  const icon = 'flex h-9 w-9 items-center justify-center rounded-full text-muted transition-colors hover:bg-card2 hover:text-ink'
  return (
    <header className="sticky top-0 z-20 flex items-center justify-between bg-bg/80 px-4 py-2.5 backdrop-blur-md">
      <button onClick={() => nav('/options')} className="flex items-center gap-2">
        <BrandMark size={30} />
        <span className="text-[16px] font-bold tracking-tight">{me?.app.name ?? 'BinoTrade'}</span>
        {me?.app.mode === 'mock' && <span className="rounded-full bg-muted/20 px-2 text-[10px] font-bold text-muted">Mock</span>}
      </button>
      <div className="flex items-center gap-1.5">
        <AccountBadge account={account} />
        <button onClick={() => nav('/tokens')} className="ml-1 flex h-8 items-center gap-1 rounded-full bg-card2 pl-2 pr-2.5 text-[13px] font-semibold shadow-[inset_0_0_0_1px_rgba(255,255,255,0.06)]">
          <Zap className="h-3.5 w-3.5 fill-accent text-accent" /> {me?.tokens ?? '—'}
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
      <main key={loc.pathname} className="rise flex-1 px-4 pb-36 pt-2">
        {me.isLoading ? <Loading /> : locked && me.data ? <Onboarding me={me.data} /> : <Outlet />}
      </main>
      {!locked && (
        <div className="fixed inset-x-0 bottom-0 z-30 mx-auto max-w-[720px]">
          <Ticker />
          <nav className="grid grid-cols-4 border-t border-white/[0.06] bg-bg/92 px-2 pt-1.5 backdrop-blur-xl"
            style={{ paddingBottom: 'max(env(safe-area-inset-bottom), 8px)' }}>
            {TABS.map(({ to, label, Icon }) => (
              <NavLink
                key={to}
                to={to}
                onClick={() => haptic('light')}
                className={({ isActive }) => `relative flex flex-col items-center gap-1 py-1.5 text-[11px] font-semibold transition-colors
                  ${isActive ? 'text-ink' : 'text-muted hover:text-ink'}`}
              >
                {({ isActive }: { isActive: boolean }) => (
                  <>
                    <span className={`absolute -top-1.5 h-[2px] w-8 rounded-full ${isActive ? 'bg-accent' : 'bg-transparent'}`} />
                    <Icon className={`h-[22px] w-[22px] ${isActive ? 'text-accent' : ''}`} strokeWidth={isActive ? 2.2 : 1.8} />
                    {label}
                  </>
                )}
              </NavLink>
            ))}
          </nav>
        </div>
      )}
      <PromptModal />
      {toast && (
        <div role="status" className={`fixed left-1/2 top-14 z-50 flex w-[92%] max-w-[480px] -translate-x-1/2 items-center gap-2.5 rounded-xl border border-white/[0.08] bg-[#1C1B1A] px-4 py-3 text-[14px] font-medium text-ink shadow-[0_12px_32px_-8px_rgba(0,0,0,0.7)]`}>
          <span className={`h-2 w-2 shrink-0 rounded-full ${toast.kind === 'error' ? 'bg-loss' : toast.kind === 'ok' ? 'bg-profit' : 'bg-accent'}`} />
          {toast.text}
        </div>
      )}
    </div>
  )
}
