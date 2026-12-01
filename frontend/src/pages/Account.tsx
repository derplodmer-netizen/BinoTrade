import { useQuery } from '@tanstack/react-query'
import { ArrowDownToLine, Copy, Share2 } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { useState } from 'react'
import { Button, Card, Empty, ErrorState, Loading, SectionTitle, Segmented, Stat } from '../components/ui'
import { api } from '../lib/api'
import { dateTime, money, pnlClass } from '../lib/format'
import { openTelegram } from '../lib/telegram'
import { useApp } from '../store/app'

const KIND: Record<string, string> = {
  welcome: 'Приветственный бонус', referral: 'Реферальный бонус', admin_credit: 'Начисление администрации',
  admin_debit: 'Списание администрации', promo: 'Акция', deposit: 'Бонус за депозит', spend: 'Оплата функции',
  refund: 'Возврат', action: 'Бонус за действие',
}

// How deposits turn into tokens: the same formula the server applies (services/misc.deposit_tokens).
function DepositTokens({ perUsd, flat, onDeposit }: { perUsd: number; flat: number; onDeposit: () => void }) {
  const off = perUsd <= 0 && flat <= 0
  const examples = [10, 50, 100, 500]
  return (
    <Card className="space-y-4">
      <div>
        <div className="text-[16px] font-bold">Токены за пополнение счёта</div>
        <p className="mt-1 text-[13px] leading-relaxed text-muted">
          {off ? 'Сейчас токены за пополнение не начисляются.'
            : `Пополняешь счёт Binodex через кассу в приложении — получаешь токены: ${perUsd > 0 ? `${perUsd} ток. за каждый полный $1` : ''}${perUsd > 0 && flat > 0 ? ' и ' : ''}${flat > 0 ? `${flat} ток. бонусом за каждое пополнение` : ''}.`}
        </p>
      </div>
      {!off && (
        <div className="overflow-hidden rounded-[14px] border border-white/[0.07]">
          <div className="grid grid-cols-2 bg-card2 px-4 py-2 text-[12px] font-semibold text-muted"><span>Пополнение</span><span className="text-right">Токены</span></div>
          {examples.map((usd) => (
            <div key={usd} className="grid grid-cols-2 border-t border-white/[0.05] px-4 py-2.5 text-[14px]">
              <span className="font-semibold">${usd}</span><span className="text-right font-extrabold text-accent">+{usd * perUsd + flat}</span>
            </div>
          ))}
        </div>
      )}
      <ol className="space-y-2 text-[13px] text-muted">
        <li><span className="font-bold text-ink">1.</span> Открой «Профиль» → «Пополнить» и внеси депозит в кассе Binodex.</li>
        <li><span className="font-bold text-ink">2.</span> Когда Binodex зачислит платёж, сервер проверит его и начислит токены. Обычно это занимает минуту.</li>
        <li><span className="font-bold text-ink">3.</span> Токены за один платёж начисляются один раз. Пополнения на сайте Binodex в обход приложения не учитываются.</li>
      </ol>
      <Button full onClick={onDeposit}><ArrowDownToLine className="h-4 w-4" /> Пополнить счёт</Button>
      <p className="text-[11px] text-muted">Токены — внутренняя единица BinoTrade для оплаты сигналов и автоторговли. Это не деньги и не криптовалюта: их нельзя вывести или обменять.</p>
    </Card>
  )
}

export function TokensPage() {
  const [kind, setKind] = useState<string>('')
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['tokens', kind], queryFn: () => api<any>(`/tokens${kind ? `?kind=${kind}` : ''}`) })
  if (q.isLoading) return <Loading />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const d = q.data
  return (
    <div className="space-y-3">
      <Card tone="hero" className="p-5">
        <div className="text-[13px] font-semibold text-muted">Мои токены</div>
        <div className="mt-1 text-[38px] font-extrabold leading-none tracking-tight">{d.balance}</div>
        <div className="mt-4 grid grid-cols-2 gap-2">
          <div className="rounded-[14px] bg-bg/50 px-3 py-2.5"><div className="text-[18px] font-extrabold">{d.prices.signal}</div><div className="text-[11.5px] text-muted">ток. за сигнал</div></div>
          <div className="rounded-[14px] bg-bg/50 px-3 py-2.5"><div className="text-[18px] font-extrabold">{d.prices.auto_trade_session}</div><div className="text-[11.5px] text-muted">ток. за сессию автоторговли</div></div>
        </div>
      </Card>
      <DepositTokens perUsd={d.deposit?.per_usd ?? 0} flat={d.deposit?.flat_bonus ?? 0} onDeposit={() => nav('/profile')} />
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
        { value: 'demo', label: 'DEMO' }, { value: 'real', label: 'REAL' }, { value: 'mock', label: 'MOCK' }, { value: 'signals', label: 'SIGNALS' }]} />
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
          <p className="px-1 text-[11px] text-muted">Только подтверждённые брокером результаты. DEMO, REAL и MOCK считаются отдельно.</p>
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
              <div><div className="text-[14px]">{t.symbol} <span className={t.direction === 'up' ? 'text-profit' : 'text-loss'}>{t.direction.toUpperCase()}</span></div>
                <div className="text-[11.5px] text-muted">{dateTime(t.opened_at)} · {money(t.stake)} · {t.source === 'signal' ? 'сигнал' : 'авто'}</div></div>
              <div className="text-right"><div className={`font-mono font-semibold ${pnlClass(t.pnl)}`}>{t.result === 'pending' ? '…' : money(t.pnl, true)}</div>
                <div className="text-[11px] uppercase text-muted">{t.result}</div></div>
            </div>
          ))}
        </Card>
      )}
    </div>
  )
}
