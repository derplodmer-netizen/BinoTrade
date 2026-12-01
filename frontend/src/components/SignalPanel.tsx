import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownRight, ArrowUpRight, ChevronDown, ExternalLink, Sparkles } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, ApiError, errorText } from '../lib/api'
import { expiryLabel, money, pnlClass, price, RISK_LABEL } from '../lib/format'
import { useNow } from '../lib/hooks'
import { haptic, openExternal } from '../lib/telegram'
import { useApp } from '../store/app'
import { Badge, Button, Card, Field, Input, Notice } from './ui'

type Signal = {
  id: string; symbol: string; is_otc: boolean; direction: 'up' | 'down'; price: string; timeframe: string
  expiry_sec: number; payout: number | null; risk: 'LOW' | 'MEDIUM' | 'HIGH'; basis: string; summary: string
  analysis: Record<string, any> | null; status: string; created_at: string; expires_at: string; seconds_left: number
}
type SignalResp = { signal: Signal | null; reasons: Record<string, string[]> }
type Accepted = { signal: Signal; order_id: number | null; manual_link: string | null }

function OrderStatus({ orderId }: { orderId: number }) {
  const qc = useQueryClient()
  const q = useQuery({
    queryKey: ['order', orderId],
    queryFn: () => api<any>(`/signals/orders/${orderId}`),
    refetchInterval: (query) => {
      const d = query.state.data
      if (!d) return 1000
      if (d.status === 'failed') return false
      if (d.trade && d.trade.result !== 'pending') return false
      return d.trade ? 3000 : 1000
    },
  })
  const d = q.data
  useEffect(() => {
    if (d?.trade?.result && d.trade.result !== 'pending') {
      qc.invalidateQueries({ queryKey: ['balance'] })
      haptic(d.trade.result === 'win' ? 'success' : 'warning')
    }
  }, [d?.trade?.result, qc])
  if (!d) return <Notice>Отправляем заявку брокеру…</Notice>
  if (d.status === 'failed') return <Notice kind="danger">Сделка не открыта: {d.error ?? 'отклонено'}. Токены возвращены.</Notice>
  if (!d.trade) return <Notice>Заявка: {d.status === 'pending' ? 'в очереди' : d.status === 'sent' ? 'отправлена' : d.status}…</Notice>
  const r = d.trade.result
  return (
    <Card className="space-y-1">
      <div className="text-[13px] text-muted">Сделка открыта: {d.symbol} {d.direction.toUpperCase()} {money(d.stake)}</div>
      {r === 'pending' ? (
        <div className="text-[14px]">Ожидаем экспирацию… результат придёт от брокера</div>
      ) : (
        <div className={`font-mono text-[20px] font-bold ${pnlClass(d.trade.pnl)}`}>
          {r === 'win' ? 'WIN' : r === 'loss' ? 'LOSS' : 'REFUND'} {money(d.trade.pnl, true)}
        </div>
      )}
    </Card>
  )
}

// The decision window as a draining ring: the signal is bound to a quote and goes stale fast.
function CountdownRing({ left, total, label }: { left: number; total: number; label: string }) {
  const r = 26
  const c = 2 * Math.PI * r
  const frac = Math.max(0, Math.min(1, left / total))
  const urgent = left > 0 && left <= 3
  return (
    <div className="ml-auto flex flex-col items-center">
      <div className="relative h-16 w-16">
        <svg viewBox="0 0 64 64" className="h-16 w-16 -rotate-90">
          <circle cx="32" cy="32" r={r} fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="5" />
          <circle cx="32" cy="32" r={r} fill="none" stroke={urgent ? '#EF6B65' : '#E8893F'} strokeWidth="5" strokeLinecap="round"
            strokeDasharray={c} strokeDashoffset={c * (1 - frac)} style={{ transition: 'stroke-dashoffset .25s linear' }} />
        </svg>
        <span className="absolute inset-0 flex items-center justify-center text-[18px] font-extrabold text-ink">{left}</span>
      </div>
      <span className="mt-1 text-[11px] font-semibold text-ink/60">{label}</span>
    </div>
  )
}

export function SignalPanel({ assetId, expiry, enabled, cost }: { assetId: number | null; expiry: number; enabled: boolean; cost: number }) {
  const qc = useQueryClient()
  const account = useApp((s) => s.account)
  const showToast = useApp((s) => s.showToast)
  const [resp, setResp] = useState<SignalResp | null>(null)
  const [accepted, setAccepted] = useState<Accepted | null>(null)
  const [stake, setStake] = useState('1')
  const [open, setOpen] = useState(false)
  const now = useNow(250)

  const request = useMutation({
    mutationFn: () => api<SignalResp>('/signals/options', { body: { asset_id: assetId, expiry_sec: expiry } }),
    onSuccess: (d) => { setResp(d); setAccepted(null); if (d.signal) haptic('medium') },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  const sig = resp?.signal ?? null
  const left = sig ? Math.max(0, Math.ceil((new Date(sig.expires_at).getTime() - now) / 1000)) : 0
  const windowSec = sig ? Math.max(1, Math.round((new Date(sig.expires_at).getTime() - new Date(sig.created_at).getTime()) / 1000)) : 10
  const expired = Boolean(sig && left === 0 && !accepted)

  const decide = useMutation({
    mutationFn: (action: 'accept' | 'reject' | 'manual') =>
      action === 'reject'
        ? api<{ signal: Signal }>(`/signals/${sig!.id}/reject`, { method: 'POST' })
        : api<Accepted>(`/signals/${sig!.id}/accept`, {
            body: action === 'manual' ? { account: null, stake: Number(stake) || null } : { account, stake: Number(stake) },
          }),
    onSuccess: (d: any, action) => {
      qc.invalidateQueries({ queryKey: ['me'] })
      if (action === 'reject') { setResp(null); return }
      setAccepted(d)
      haptic('success')
      if (action === 'manual' && d.manual_link) openExternal(d.manual_link)
    },
    onError: (e) => {
      showToast(errorText(e), 'error')
      if (e instanceof ApiError && (e.code === 'expired' || e.code === 'bad_state')) setResp(null)
    },
  })

  if (!enabled) return <Notice kind="warn">Signal Mode отключён администратором.</Notice>

  return (
    <div className="space-y-3">
      <Button full onClick={() => request.mutate()} loading={request.isPending} disabled={Boolean(sig && !expired && !accepted)}>
        <Sparkles className="h-4 w-4" /> {sig && !expired && !accepted ? `Сигнал активен · ${left} с` : 'Проанализировать рынок'}
      </Button>
      <div className="text-center text-[11.5px] text-muted">Анализ бесплатный · принятие сигнала — {cost} ток.</div>

      {resp && !sig && (
        <Card>
          <div className="font-semibold">Сигнала нет</div>
          <div className="mt-1 text-[13px] text-muted">Условия стратегии сейчас не выполнены — это нормально. Причины:</div>
          <ul className="mt-2 space-y-1.5 text-[12.5px]">
            {Object.entries(resp.reasons).map(([sym, rs]) => (
              <li key={sym}><span className="font-semibold">{sym}:</span> <span className="text-muted">{rs.join('; ')}</span></li>
            ))}
          </ul>
        </Card>
      )}

      {sig && (
        <Card className={`space-y-3 ${expired ? 'opacity-50' : ''}`}>
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <span className="text-[17px] font-bold">{sig.symbol}</span>
              <Badge className="bg-card2 text-muted">{sig.is_otc ? 'OTC' : 'OFFICIAL'}</Badge>
            </div>
            <Badge className={RISK_LABEL[sig.risk].cls}>{RISK_LABEL[sig.risk].text}</Badge>
          </div>
          <div className={`relative flex items-center gap-4 overflow-hidden rounded-[16px] px-4 py-4
            ${sig.direction === 'up' ? 'bg-gradient-to-br from-profit/20 to-profit/5 text-profit' : 'bg-gradient-to-br from-loss/20 to-loss/5 text-loss'}`}>
            {sig.direction === 'up' ? <ArrowUpRight className="h-12 w-12" strokeWidth={2.5} /> : <ArrowDownRight className="h-12 w-12" strokeWidth={2.5} />}
            <div>
              <div className="text-[34px] font-extrabold leading-none tracking-tight">{sig.direction === 'up' ? 'UP' : 'DOWN'}</div>
              <div className="mt-1 text-[12.5px] font-semibold text-ink/70">на {expiryLabel(sig.expiry_sec)}, анализ {sig.timeframe}</div>
            </div>
            <CountdownRing left={accepted ? 0 : left} total={windowSec} label={expired ? 'истёк' : accepted ? 'принят' : 'на решение'} />
          </div>
          <div className="grid grid-cols-3 gap-2 text-center">
            <div><div className="text-[11px] text-muted">Цена</div><div className="font-mono text-[14px]">{price(sig.price)}</div></div>
            <div><div className="text-[11px] text-muted">Выплата</div><div className="font-mono text-[14px] text-profit">{sig.payout !== null ? `${sig.payout}%` : '—'}</div></div>
            <div><div className="text-[11px] text-muted">Сформирован</div><div className="font-mono text-[14px]">{new Date(sig.created_at).toLocaleTimeString('ru-RU')}</div></div>
          </div>
          <p className="text-[13px] leading-snug text-muted">{sig.summary}</p>
          <button onClick={() => setOpen(!open)} className="flex items-center gap-1 text-[12.5px] font-semibold text-accent">
            Основание сигнала <ChevronDown className={`h-4 w-4 transition ${open ? 'rotate-180' : ''}`} />
          </button>
          {open && <div className="rounded-lg bg-card2 p-3 font-mono text-[11.5px] leading-relaxed text-muted">{sig.basis}</div>}

          {!accepted && !expired && (
            <>
              <Field label="Сумма сделки, USD">
                <Input inputMode="decimal" value={stake} onChange={(e) => setStake(e.target.value.replace(',', '.'))} />
              </Field>
              <div className="grid grid-cols-2 gap-2">
                <Button variant="secondary" onClick={() => decide.mutate('reject')} disabled={decide.isPending}>Отклонить</Button>
                <Button variant={sig.direction === 'up' ? 'up' : 'down'} loading={decide.isPending} disabled={!account}
                  onClick={() => decide.mutate('accept')}>
                  Исполнить {account ? account.toUpperCase() : ''}
                </Button>
              </div>
              <Button variant="ghost" full onClick={() => decide.mutate('manual')} disabled={decide.isPending}>
                <ExternalLink className="h-4 w-4" /> Принять и открыть в Binodex вручную
              </Button>
            </>
          )}
          {expired && <Notice>Время на решение истекло. Цена изменилась — запроси новый анализ.</Notice>}
        </Card>
      )}

      {accepted?.order_id && <OrderStatus orderId={accepted.order_id} />}
      {accepted && !accepted.order_id && (
        <Notice>{accepted.manual_link ? 'Сигнал принят. Сделка открыта в Binodex — подтверди её на платформе.'
          : 'Сигнал принят. Исполни сделку вручную на платформе брокера.'}</Notice>
      )}
      <p className="px-1 text-center text-[11px] text-muted">Сигналы основаны на индикаторах прошлого движения и не гарантируют результат.</p>
    </div>
  )
}
