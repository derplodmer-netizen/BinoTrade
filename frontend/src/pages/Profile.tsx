import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownToLine, ArrowUpFromLine, ChevronRight, Coins, LifeBuoy, LogOut, ShieldAlert, Shield, Users } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { BrokerLink } from '../components/BrokerLink'
import { Button, Card, ErrorState, Field, Input, Loading, Notice, SectionTitle, Skeleton, Stat, Toggle } from '../components/ui'
import { api, errorText } from '../lib/api'
import { dateTime, money } from '../lib/format'
import { useMe } from '../lib/hooks'
import { confirmDialog, haptic, openExternal, openTelegram } from '../lib/telegram'
import { useApp } from '../store/app'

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
        <Stat label="Демо-счёт" value={money(d.demo.available)} />
        <Stat label="Реальный счёт" value={money(d.real.available)} />
      </div>
      <div className="text-[11.5px] text-muted">Мин. сделка {money(d.min_trade_amount)} · уровень {d.level || '—'}</div>
      <div className="grid grid-cols-2 gap-2">
        <Button variant="secondary" onClick={() => openExternal(siteCashier(status.data?.platform_url, 'deposit'))}><ArrowDownToLine className="h-4 w-4" /> Пополнить</Button>
        <Button variant="secondary" onClick={() => openExternal(siteCashier(status.data?.platform_url, 'withdraw'))}><ArrowUpFromLine className="h-4 w-4" /> Вывести</Button>
      </div>
      {Number(d.demo.total ?? d.demo.available) <= 10 && (
        <Button variant="ghost" full onClick={() => topup.mutate()} loading={topup.isPending}>Пополнить демо-счёт</Button>
      )}
      <p className="text-[11.5px] text-muted">Пополнение и вывод открываются на сайте Binodex. Войди там в тот же аккаунт, что подключён к BinoTrade.</p>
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
          <Notice kind="danger">Торговля на реальном счёте может привести к потере средств. Результат не гарантирован. Используйте только суммы, потерю которых готовы принять.</Notice>
          <Toggle checked={agree} onChange={setAgree} label="Я понимаю риски и принимаю условия" />
          <Button full variant="danger" disabled={!agree} loading={accept.isPending} onClick={() => accept.mutate()}>Разрешить торговлю на реальном счёте</Button>
        </>
      ) : (
        <>
          <div className="text-[13px] text-muted">Условия приняты. Убыток сегодня: {money(r.loss_today)} · лимит: {r.limits.daily_loss !== null ? money(r.limits.daily_loss) : 'не задан'}</div>
          <Field label="Мой дневной лимит убытка на реальном счёте, USD" hint="Действует более строгий из вашего и серверного лимита">
            <div className="flex gap-2">
              <Input inputMode="decimal" placeholder={r.limits.user_daily_loss ?? 'не задан'} value={limit} onChange={(e) => setLimit(e.target.value)} />
              <Button variant="secondary" onClick={() => setL.mutate()} loading={setL.isPending}>OK</Button>
            </div>
          </Field>
          <Button variant="ghost" full onClick={async () => { if (await confirmDialog('Отозвать разрешение на торговлю реальными деньгами?')) revoke.mutate() }}>Отозвать разрешение</Button>
        </>
      )}
    </Card>
  )
}

// Consent for managed trading: an experienced trader may open trades on this account within the limit set here.
function ManagedCard() {
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const q = useQuery({ queryKey: ['managed'], queryFn: () => api<{ demo: boolean; real: boolean; max_stake: string }>('/users/me/managed') })
  const realQ = useQuery({ queryKey: ['real'], queryFn: () => api<any>('/broker/binodex/real'), retry: false })
  const realAllowed = Boolean(realQ.data?.enabled && realQ.data?.allowed && realQ.data?.accepted)
  const [stake, setStake] = useState<string | null>(null)
  const save = useMutation({
    mutationFn: (body: { demo: boolean; real: boolean; max_stake: string }) => api('/users/me/managed', { method: 'PUT', body }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['managed'] }); showToast('Сохранено', 'ok') },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  if (!q.data) return <Skeleton className="h-40" />
  const d = q.data
  const limit = stake ?? d.max_stake
  const put = (patch: Partial<{ demo: boolean; real: boolean }>) => save.mutate({ demo: d.demo, real: d.real, max_stake: limit, ...patch })
  return (
    <Card className="space-y-4">
      <p className="text-[13px] leading-relaxed text-muted">
        Опытный трейдер BinoTrade может открывать сделки на твоём счёте Binodex — на разрешённых ниже счетах и не больше
        лимита на сделку. Включено по умолчанию. О каждой сделке придёт сообщение в боте, выключить можно в любой момент.
      </p>
      <Toggle checked={d.demo} onChange={(on) => put({ demo: on })} label="Разрешить на демо-счёте" />
      <Toggle checked={d.real && realAllowed} disabled={!realAllowed} onChange={async (on) => {
        if (on && !(await confirmDialog('Разрешить трейдеру сделки на реальном счёте? Сделки могут принести убыток.'))) return
        put({ real: on })
      }} label={<span>Разрешить на реальном счёте<span className="block text-[11.5px] text-muted">{realAllowed ? 'Реальные деньги: возможен убыток' : 'Заработает после того, как примешь условия реального счёта выше'}</span></span>} />
      <Field label="Лимит на одну сделку, USD">
        <div className="flex gap-2">
          <Input inputMode="decimal" value={limit} onChange={(e) => setStake(e.target.value.replace(',', '.'))} />
          <Button variant="secondary" onClick={() => put({})} loading={save.isPending} disabled={!(Number(limit) > 0)}>Сохранить</Button>
        </div>
      </Field>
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
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['me'] }); 
      showToast(r.kill_switch ? 'Личный стоп включён' : 'Личный стоп выключен', 'info') },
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
        {m.role !== 'USER' && <Link to="/admin" className="rounded-lg bg-accent-soft px-2 py-1 text-[12px] font-semibold text-accent"><Shield className="mr-1 inline h-3.5 w-3.5" />Админка</Link>}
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
        <Toggle checked={m.kill_switch} onChange={(on) => kill.mutate(on)} label={<span>Личный стоп торговли<span className="block text-[11.5px] text-muted">Запрещает любые сделки на моём счёте, в том числе от трейдера</span></span>} />
      </Card>

      <SectionTitle>Управление счётом трейдером</SectionTitle>
      <ManagedCard />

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
