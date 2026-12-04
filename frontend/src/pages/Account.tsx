import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownToLine, Copy, Share2, Zap } from 'lucide-react'
import { useState } from 'react'
import { Button, Card, Empty, ErrorState, Loading, Notice, SectionTitle, Segmented, Stat } from '../components/ui'
import { api, errorText } from '../lib/api'
import { dateTime, money, pnlClass } from '../lib/format'
import { openExternal, openTelegram } from '../lib/telegram'
import { useApp } from '../store/app'

const KIND: Record<string, string> = {
  welcome: 'Приветственный бонус', referral: 'Реферальный бонус', admin_credit: 'Начисление администрации',
  admin_debit: 'Списание администрации', promo: 'Акция', deposit: 'Бонус за депозит', spend: 'Оплата функции',
  refund: 'Возврат', action: 'Бонус за действие',
}

// How deposits turn into tokens: the same formula the server applies (services/misc.deposit_tokens).
// Deposits are made on the Binodex site; the server reads the account's payments summary and credits tokens for
// every deposit made after linking, by its amount (DEPOSIT_TOKEN_TIERS).
type Tier = { min: number; max: number | null; tokens: number; popular: boolean; welcome?: boolean }
const n = (v: number) => v.toLocaleString('ru-RU')

function TierRow({ t }: { t: Tier }) {
  const range = t.max === null ? `$${n(t.min)}+` : `$${n(t.min)} – $${n(t.max)}`
  return (
    <div className={`flex items-center justify-between rounded-2xl px-4 py-3.5 ${t.popular
      ? 'bg-gradient-to-b from-[#272219] to-[#191714] shadow-[0_0_0_1px_rgba(201,168,106,0.65),0_10px_30px_-12px_rgba(201,168,106,0.3)]'
      : 'border border-white/[0.06] bg-card'}`}>
      <div>
        {t.popular && (
          <span className="mb-2 inline-flex items-center gap-1 rounded-full bg-accent px-2.5 py-1 text-[10.5px] font-bold uppercase tracking-[0.08em] text-[#16120B]">
            <Zap className="h-3 w-3 fill-[#16120B] text-[#16120B]" /> Популярный
          </span>
        )}
        <div className="text-[15.5px] font-semibold tabular-nums">{range} <span className="font-normal text-muted">депозит</span></div>
        {t.welcome && <div className="mt-0.5 text-[12px] text-accent">приветственный бонус, один раз</div>}
      </div>
      <div className="flex items-center gap-1.5 text-[16.5px] font-bold tabular-nums">
        <Zap className="h-4 w-4 fill-accent text-accent" /> {n(t.tokens)}
      </div>
    </div>
  )
}

function DepositTokens({ tiers, onDeposit, onCheck, checking }: { tiers: Tier[]; onDeposit: () => void; onCheck: () => void; checking: boolean }) {
  return (
    <div className="space-y-2.5 pt-4">
      <div className="px-0.5 pb-1">
        <div className="text-[18px] font-bold">Токены за депозит</div>
        <p className="mt-1 text-[13px] leading-relaxed text-muted">Пополняешь реальный счёт Binodex — получаешь токены. Чем больше депозит, тем больше токенов.</p>
      </div>
      {tiers.length === 0 ? <Notice>Сейчас токены за депозит не начисляются.</Notice> : tiers.map((t) => <TierRow key={t.min} t={t} />)}
      <p className="px-1 text-[12px] leading-relaxed text-muted">
        Токены начисляются за каждый депозит отдельно, по его сумме, один раз — за пополнения, сделанные после подключения аккаунта к BinoTrade. Депозит меньше ${tiers[0]?.min ?? 10} токенов не даёт.
      </p>
      <div className="grid grid-cols-2 gap-2">
        <Button onClick={onDeposit}><ArrowDownToLine className="h-4 w-4" /> Пополнить</Button>
        <Button variant="secondary" onClick={onCheck} loading={checking}>Проверить</Button>
      </div>
      <p className="px-1 text-[11px] text-muted">Пополнение открывается на сайте Binodex — войди в тот же аккаунт. Токены — внутренняя единица BinoTrade для оплаты сигналов и автоторговли, их нельзя вывести или обменять.</p>
    </div>
  )
}

export function TokensPage() {
  const [kind, setKind] = useState<string>('')
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const status = useQuery({ queryKey: ['broker-status'], queryFn: () => api<any>('/broker/status') })
  const q = useQuery({ queryKey: ['tokens', kind], queryFn: () => api<any>(`/tokens${kind ? `?kind=${kind}` : ''}`) })
  // reading the balance makes the server re-count deposits and credit the bonus for new ones
  const check = useMutation({
    mutationFn: async () => {
      const before = q.data?.balance ?? 0
      await api('/broker/balance')
      const after = await api<any>('/tokens')
      return after.balance - before
    },
    onSuccess: (delta) => {
      qc.invalidateQueries({ queryKey: ['tokens'] }); qc.invalidateQueries({ queryKey: ['me'] })
      showToast(delta > 0 ? `Депозит найден, +${delta} ток.` : 'Новых депозитов пока нет. Если только что пополнил — проверь через минуту', delta > 0 ? 'ok' : 'info')
    },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const d = q.data
  return (
    <div className="space-y-3">
      <section className="pt-1">
        <div className="text-[13px] font-medium text-muted">Мои токены</div>
        <div className="mt-1 flex items-center gap-2 text-[44px] font-bold leading-none tracking-[-0.03em]">
          <Zap className="h-8 w-8 fill-accent text-accent" /> {d.balance.toLocaleString('ru-RU')}
        </div>
        <div className="mt-3 flex gap-4 text-[13px] text-muted">
          <span>Сигнал — <b className="font-semibold text-ink">{d.prices.signal}</b></span>
          <span>Сессия автоторговли — <b className="font-semibold text-ink">{d.prices.auto_trade_session}</b></span>
        </div>
      </section>
      <DepositTokens tiers={d.deposit?.tiers ?? []} checking={check.isPending}
        onDeposit={() => openExternal(`${(status.data?.platform_url || 'https://binodex.app').replace(/\/$/, '')}/?deposit=crypto`)}
        onCheck={() => check.mutate()} />
      <SectionTitle>История</SectionTitle>
      <Segmented value={kind} onChange={setKind} options={[
        { value: '', label: 'Все' }, { value: 'spend', label: 'Списания' }, { value: 'refund', label: 'Возвраты' }, { value: 'referral', label: 'Бонусы' }]} />
      {d.items.length === 0 ? <Empty title="Операций нет" /> : (
        <Card className="divide-y divide-line py-1">
          {d.items.map((r: any) => (
            <div key={r.id} className="flex items-center justify-between py-2.5">
              <div>
                <div className="text-[14px]">{KIND[r.kind] ?? r.kind}</div>
                <div className="text-[11.5px] text-muted">{dateTime(r.at)}{r.reason && ` · ${r.reason}`}</div>
              </div>
              <div className={`font-mono font-semibold ${r.delta > 0 ? 'text-profit' : 'text-loss'}`}>{r.delta > 0 ? '+' : ''}{r.delta}</div>
            </div>
          ))}
        </Card>
      )}
    </div>
  )
}

export function ReferralsPage() {
  const showToast = useApp((s) => s.showToast)
  const q = useQuery({ queryKey: ['referrals'], queryFn: () => api<any>('/referrals') })
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const d = q.data
  const copy = async () => { try { await navigator.clipboard.writeText(d.link); showToast('Ссылка скопирована', 'ok') } catch { showToast(d.link, 'info') } }
  return (
    <div className="space-y-3">
      <Card className="space-y-3">
        <div className="text-[16px] font-bold">Пригласи друзей</div>
        <p className="text-[13px] text-muted">{d.enabled ? `+${d.bonus} ток. за каждого друга. ${d.condition}.` : 'Реферальная программа временно отключена.'}</p>
        {d.link && (
          <>
            <div className="truncate rounded-lg bg-card2 px-3 py-2.5 font-mono text-[12px]">{d.link}</div>
            <div className="grid grid-cols-2 gap-2">
              <Button variant="secondary" onClick={copy}><Copy className="h-4 w-4" /> Копировать</Button>
              <Button onClick={() => openTelegram(`https://t.me/share/url?url=${encodeURIComponent(d.link)}`)}><Share2 className="h-4 w-4" /> Поделиться</Button>
            </div>
          </>
        )}
      </Card>
      <div className="grid grid-cols-3 gap-2">
        <Card><Stat label="Приглашено" value={d.invited} /></Card>
        <Card><Stat label="С бонусом" value={d.qualified} /></Card>
        <Card><Stat label="Получено" value={d.earned} className="text-accent" /></Card>
      </div>
      <SectionTitle>История бонусов</SectionTitle>
      {d.history.length === 0 ? <Empty title="Пока пусто" /> : (
        <Card className="divide-y divide-line py-1">
          {d.history.map((h: any, i: number) => (
            <div key={i} className="flex justify-between py-2.5 text-[13px]"><span className="text-muted">{dateTime(h.at)}</span><span className="font-mono text-profit">+{h.amount}</span></div>
          ))}
        </Card>
      )}
    </div>
  )
}

function Block({ b }: { b: any }) {
  return (
    <div className="grid grid-cols-3 gap-3">
      <Stat label="Сделок" value={b.trades} />
      <Stat label="Win rate" value={b.win_rate !== null ? `${b.win_rate}%` : '—'} />
      <Stat label="Результат" value={money(b.pnl, true)} className={pnlClass(b.pnl)} />
      <Stat label="Win / Loss" value={`${b.wins} / ${b.losses}`} />
      <Stat label="Ср. ставка" value={money(b.avg_stake)} />
      <Stat label="Макс. убыток" value={money(b.max_loss)} className="text-loss" />
    </div>
  )
}

export function StatsPage() {
  const [acc, setAcc] = useState<'demo' | 'real' | 'mock' | 'signals'>('demo')
  const [period, setPeriod] = useState<'total' | 'day' | 'week' | 'month'>('total')
  const q = useQuery({ queryKey: ['stats'], queryFn: () => api<any>('/statistics') })
  const sessions = useQuery({ queryKey: ['stat-sessions'], queryFn: () => api<any>('/statistics/sessions') })
  const trades = useQuery({ queryKey: ['stat-trades', acc], queryFn: () => api<any>(`/statistics/trades${acc !== 'signals' ? `?account=${acc}` : ''}`) })
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const d = q.data
  const list = (trades.data?.items ?? []).filter((t: any) => (acc === 'signals' ? t.source === 'signal' : true))
  return (
    <div className="space-y-3">
      <Segmented value={acc} onChange={setAcc} options={[
        { value: 'demo', label: 'Демо' }, { value: 'real', label: 'Реальный' }, { value: 'mock', label: 'Тест' }, { value: 'signals', label: 'Сигналы' }]} />
      {acc === 'signals' ? (
        <Card className="space-y-3">
          <Block b={d.signals.executed} />
          <div className="text-[12px] text-muted">Сигналы: {Object.entries(d.signals.by_status).map(([k, v]) => `${k} ${v}`).join(' · ') || 'нет'}</div>
        </Card>
      ) : (
        <>
          <Segmented value={period} onChange={setPeriod} options={[
            { value: 'total', label: 'Всё' }, { value: 'day', label: 'День' }, { value: 'week', label: 'Неделя' }, { value: 'month', label: 'Месяц' }]} />
          <Card><Block b={d[acc][period]} /></Card>
          <p className="px-1 text-[11px] text-muted">Только подтверждённые брокером результаты. Демо, реальный и тестовый счёт считаются отдельно.</p>
        </>
      )}
      <SectionTitle>Сессии автоторговли</SectionTitle>
      {(sessions.data?.items ?? []).filter((s: any) => acc === 'signals' || s.account === acc).slice(0, 15).map((s: any) => (
        <Card key={s.id} className="flex items-center justify-between py-3">
          <div><div className="text-[14px]">#{s.id} · {s.wins}W / {s.losses}L</div><div className="text-[11.5px] text-muted">{dateTime(s.started_at)} · {s.stop_text ?? s.status}</div></div>
          <div className={`font-mono font-semibold ${pnlClass(s.pnl)}`}>{money(s.pnl, true)}</div>
        </Card>
      ))}
      <SectionTitle>История сделок</SectionTitle>
      {list.length === 0 ? <Empty title="Сделок нет" /> : (
        <Card className="divide-y divide-line py-1">
          {list.slice(0, 50).map((t: any) => (
            <div key={t.id} className="flex items-center justify-between py-2.5">
              <div><div className="text-[14px]">{t.symbol} <span className={t.direction === 'up' ? 'text-profit' : 'text-loss'}>{t.direction === 'up' ? 'вверх' : 'вниз'}</span></div>
                <div className="text-[11.5px] text-muted">{dateTime(t.opened_at)} · {money(t.stake)} · {t.source === 'signal' ? 'сигнал' : 'авто'}</div></div>
              <div className="text-right"><div className={`font-mono font-semibold ${pnlClass(t.pnl)}`}>{t.result === 'pending' ? '…' : money(t.pnl, true)}</div>
                <div className="text-[11px] text-muted">{t.result === 'WIN' ? 'плюс' : t.result === 'LOSS' ? 'минус' : t.result}</div></div>
            </div>
          ))}
        </Card>
      )}
    </div>
  )
}
