import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownToLine, ArrowUpFromLine, ChevronRight, Coins, LifeBuoy, LogOut, ShieldAlert, Shield, Users } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { Link } from 'react-router-dom'
import { BrokerLink } from '../components/BrokerLink'
import { Button, Card, ErrorState, Field, Input, Loading, Notice, SectionTitle, Stat, Toggle } from '../components/ui'
import { api, errorText } from '../lib/api'
import { dateTime, money } from '../lib/format'
import { useMe } from '../lib/hooks'
import { confirmDialog, haptic, openExternal, openTelegram } from '../lib/telegram'
import { useApp } from '../store/app'

const PayPanel = lazy(() => import('../components/PayPanel'))
const siteCashier = (platformUrl: string | undefined, mode: 'deposit' | 'withdraw') => {
  const base = (platformUrl || 'https://binodex.app').replace(/\/$/, '')
  return mode === 'deposit' ? `${base}/?deposit=crypto` : base
}

function Row({ to, icon, label, value }: { to: string; icon: React.ReactNode; label: string; value?: React.ReactNode }) {
  return (
    <Link to={to} className="flex items-center gap-3 py-3">
      <span className="text-muted">{icon}</span><span className="flex-1 text-[14px]">{label}</span>
      {value !== undefined && <span className="font-mono text-[13px] text-muted">{value}</span>}
      <ChevronRight className="h-4 w-4 text-muted" />
    </Link>
  )
}

function BalanceCard() {
  const status = useQuery({ queryKey: ['broker-status'], queryFn: () => api<any>('/broker/status') })
  const bal = useQuery({ queryKey: ['balance'], queryFn: () => api<any>('/broker/balance'), retry: 1 })
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const [pay, setPay] = useState<'deposit' | 'withdraw' | null>(null)
  const topup = useMutation({
    mutationFn: () => api<any>('/broker/binodex/demo-topup', { method: 'POST' }),
    onSuccess: (r) => {
      if (r.ok) { showToast('Демо-счёт пополнен до $10 000', 'ok'); qc.invalidateQueries({ queryKey: ['balance'] }) }
      else showToast(r.code === 'DEMO_TOPUP_COOLDOWN' ? `Пополнение доступно через ${Math.ceil((r.retry_after ?? 600) / 60)} мин`
        : r.code === 'DEMO_BALANCE_LIMIT_EXCEEDED' ? 'Пополнение доступно, когда на демо не больше $10' : r.message, 'info')
    },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  if (bal.isLoading) return <Loading />
  if (bal.isError) return <ErrorState error={bal.error} onRetry={() => bal.refetch()} />
  const d = bal.data
  if (d.is_mock) return <Card><Stat label="MOCK баланс (тестовые данные)" value={money(d.mock.available)} /></Card>
  return (
    <Card className="space-y-3">
      <div className="grid grid-cols-2 gap-3">
        <Stat label="DEMO" value={money(d.demo.available)} className="text-profit" />
        <Stat label="REAL" value={money(d.real.available)} />
      </div>
      <div className="text-[11.5px] text-muted">Мин. сделка {money(d.min_trade_amount)} · уровень {d.level || '—'}</div>
      <div className="grid grid-cols-2 gap-2">
        <Button variant="secondary" onClick={() => setPay('deposit')}><ArrowDownToLine className="h-4 w-4" /> Пополнить</Button>
        <Button variant="secondary" onClick={() => setPay('withdraw')}><ArrowUpFromLine className="h-4 w-4" /> Вывести</Button>
      </div>
      {Number(d.demo.total ?? d.demo.available) <= 10 && (
        <Button variant="ghost" full onClick={() => topup.mutate()} loading={topup.isPending}>Пополнить демо-счёт</Button>
      )}
      {pay && (
        <div className="overflow-hidden rounded-xl border border-line">
          <Suspense fallback={<Loading text="Открываем кассу…" />}>
            <PayPanel mode={pay} clientId={status.data?.client_id} platformUrl={status.data?.platform_url} onClose={() => setPay(null)} />
          </Suspense>
        </div>
      )}
      {pay && (
        <button className="w-full text-center text-[12.5px] font-semibold text-accent" onClick={() => openExternal(siteCashier(status.data?.platform_url, pay))}>
          Касса не открывается? {pay === 'deposit' ? 'Пополнить' : 'Вывести'} на сайте Binodex
        </button>
      )}
    </Card>
  )
}

function RealTerms() {
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const q = useQuery({ queryKey: ['real'], queryFn: () => api<any>('/broker/binodex/real'), retry: false })
  const [limit, setLimit] = useState('')
  const [agree, setAgree] = useState(false)
  const accept = useMutation({
    mutationFn: () => api('/broker/binodex/real/accept', { body: { accept: true, understood_risk: true } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['real'] }); haptic('success') },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  const revoke = useMutation({ mutationFn: () => api('/broker/binodex/real/revoke', { method: 'POST' }), onSuccess: () => qc.invalidateQueries({ queryKey: ['real'] }) })
  const setL = useMutation({
    mutationFn: () => api('/broker/binodex/real/limit', { body: { daily_loss: limit ? Number(limit) : null } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['real'] }); showToast('Лимит сохранён', 'ok') },
  })
  if (!q.data || !q.data.enabled) return null
  const r = q.data
  if (!r.allowed) return <Notice>Торговля на реальном счёте пока доступна не всем пользователям.</Notice>
  return (
    <Card className="space-y-3">
      <div className="flex items-center gap-2 font-semibold"><ShieldAlert className="h-5 w-5 text-loss" /> Реальный счёт</div>
      {!r.accepted ? (
        <>
          <Notice kind="danger">Автоматическая торговля на реальном счёте может привести к потере средств. Результат не гарантирован. Используйте только суммы, потерю которых готовы принять.</Notice>
          <Toggle checked={agree} onChange={setAgree} label="Я понимаю риски и принимаю условия" />
          <Button full variant="danger" disabled={!agree} loading={accept.isPending} onClick={() => accept.mutate()}>Разрешить торговлю на REAL</Button>
        </>
      ) : (
        <>
          <div className="text-[13px] text-muted">Условия приняты. Убыток сегодня: {money(r.loss_today)} · лимит: {r.limits.daily_loss !== null ? money(r.limits.daily_loss) : 'не задан'}</div>
          <Field label="Мой дневной лимит убытка на REAL, USD" hint="Действует более строгий из вашего и серверного лимита">
            <div className="flex gap-2">
              <Input inputMode="decimal" placeholder={r.limits.user_daily_loss ?? 'не задан'} value={limit} onChange={(e) => setLimit(e.target.value)} />
              <Button variant="secondary" onClick={() => setL.mutate()} loading={setL.isPending}>OK</Button>
            </div>
          </Field>
          <Button variant="ghost" full onClick={async () => { if (await confirmDialog('Отозвать разрешение на торговлю REAL?')) revoke.mutate() }}>Отозвать разрешение</Button>
        </>
      )}
    </Card>
  )
}

export default function ProfilePage() {
  const me = useMe()
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const patch = useMutation({
    mutationFn: (body: Record<string, unknown>) => api('/users/me/settings', { method: 'PATCH', body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['me'] }),
  })
  const kill = useMutation({
    mutationFn: (on: boolean) => api<any>('/users/me/kill-switch', { body: { on } }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['me'] }); qc.invalidateQueries({ queryKey: ['active-session'] })
      showToast(r.kill_switch ? `Личный стоп включён${r.sessions_stopping ? `, сессий останавливается: ${r.sessions_stopping}` : ''}` : 'Личный стоп выключен', 'info') },
  })
  const unlink = useMutation({
    mutationFn: () => api('/broker/binodex/unlink', { method: 'POST' }),
    onSuccess: () => { qc.invalidateQueries(); showToast('Аккаунт Binodex отключён', 'info') },
  })
  const status = useQuery({ queryKey: ['broker-status'], queryFn: () => api<any>('/broker/status'), enabled: me.data?.app.mode === 'binodex' })
  if (me.isLoading) return <Loading />
  if (me.isError) return <ErrorState error={me.error} onRetry={() => me.refetch()} />
  const m = me.data!
  const s = status.data
  return (
    <div className="space-y-3">
      <Card className="flex items-center gap-3">
        {m.photo_url ? <img src={m.photo_url} alt="" className="h-12 w-12 rounded-full" /> :
          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-accent-soft text-[18px] font-bold text-accent">{(m.first_name ?? 'U')[0]}</div>}
        <div className="flex-1">
          <div className="font-semibold">{m.first_name ?? ''} {m.username && <span className="text-muted">@{m.username}</span>}</div>
          <div className="text-[12px] text-muted">ID {m.id} · с {dateTime(m.registered_at).split(',')[0]}</div>
        </div>
        {m.role !== 'USER' && <Link to="/admin" className="rounded-lg bg-accent-soft px-2 py-1 text-[12px] font-semibold text-accent"><Shield className="mr-1 inline h-3.5 w-3.5" />{m.role}</Link>}
      </Card>

      <SectionTitle>Брокер</SectionTitle>
      {m.app.mode === 'binodex' && (!m.broker.linked ? <BrokerLink /> : (
        <>
          <Card className="space-y-1 text-[13px]">
            <div className="flex justify-between"><span className="text-muted">Binodex</span><span>{s?.email_masked ?? '…'}</span></div>
            <div className="flex justify-between"><span className="text-muted">ID</span><span className="font-mono">{s?.external_user_id ?? '—'}</span></div>
            <div className="flex justify-between"><span className="text-muted">Статус</span>
              <span className={m.broker.status === 'active' ? 'text-profit' : 'text-loss'}>{m.broker.status === 'active' ? 'подключён' : 'нужно переподключить'}</span></div>
            {s?.restrictions && !s.restrictions.can_trade && <Notice kind="warn">Binodex ограничил торговлю на этом аккаунте.</Notice>}
          </Card>
          {m.broker.status !== 'active' && <BrokerLink compact />}
          <BalanceCard />
          <RealTerms />
          <Button variant="ghost" full onClick={async () => { if (await confirmDialog('Отключить аккаунт Binodex от BinoTrade?')) unlink.mutate() }}>
            <LogOut className="h-4 w-4" /> Отключить Binodex
          </Button>
        </>
      ))}
      {m.app.mode === 'mock' && <><Notice>MOCK MODE: реальный брокер не используется, котировки и результаты тестовые.</Notice><BalanceCard /></>}

      <SectionTitle>Безопасность торговли</SectionTitle>
      <Card>
        <Toggle checked={m.kill_switch} onChange={(on) => kill.mutate(on)} label={<span>Личный стоп торговли<span className="block text-[11.5px] text-muted">Останавливает все мои сессии автоторговли и запрещает новые</span></span>} />
      </Card>

      <SectionTitle>Разделы</SectionTitle>
      <Card className="divide-y divide-line py-0">
        <Row to="/tokens" icon={<Coins className="h-4 w-4" />} label="Токены" value={m.tokens} />
        <Row to="/stats" icon={<ShieldAlert className="h-4 w-4" />} label="Статистика и история" />
        <Row to="/referrals" icon={<Users className="h-4 w-4" />} label="Пригласить друзей" />
      </Card>

      <SectionTitle>Уведомления</SectionTitle>
      <Card>
        <Toggle checked={m.settings.notifications} onChange={(v) => patch.mutate({ notifications: v })} label="Отчёты и уведомления в боте" />
        <Toggle checked={m.settings.signal_alerts} onChange={(v) => patch.mutate({ signal_alerts: v })} label="Сообщать о найденных сигналах" />
      </Card>

      <Button variant="secondary" full onClick={() => openTelegram(`https://t.me/${m.app.support.replace('@', '')}`)}>
        <LifeBuoy className="h-4 w-4" /> Поддержка
      </Button>
      <p className="px-2 text-center text-[11px] text-muted">Торговля связана с риском. Сигналы и автоматизация не гарантируют прибыль.</p>
    </div>
  )
}
