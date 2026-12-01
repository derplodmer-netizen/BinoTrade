// Signal Mode = signal only: direction, entry window and close time. The user opens the trade on Binodex by hand;
// after the close the server grades the signal on the broker's own candles (WIN / LOSS / DRAW).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownRight, ArrowUpRight, ChevronDown, ExternalLink, Radar } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, errorText } from '../lib/api'
import { expiryLabel, price, RISK_LABEL } from '../lib/format'
import { useNow } from '../lib/hooks'
import { haptic, openExternal } from '../lib/telegram'
import { useApp } from '../store/app'
import { Badge, Button, Card, Notice } from './ui'

type Signal = {
  id: string; symbol: string; is_otc: boolean; direction: 'up' | 'down'; price: string; timeframe: string
  expiry_sec: number; payout: number | null; risk: 'LOW' | 'MEDIUM' | 'HIGH'; basis: string; summary: string
  created_at: string; enter_by: string; close_at: string; result: 'WIN' | 'LOSS' | 'DRAW' | null
  close_price: number | null; link: string | null
}
type SignalResp = { signal: Signal | null; reasons: Record<string, string[]> }

const hms = (iso: string) => new Date(iso).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' })

// Draining ring: how long is left in the current phase (entry window, then the position until close).
function Ring({ left, total, color, label }: { left: number; total: number; color: string; label: string }) {
  const r = 30
  const c = 2 * Math.PI * r
  const frac = Math.max(0, Math.min(1, left / Math.max(1, total)))
  return (
    <div className="flex flex-col items-center">
      <div className="relative h-[76px] w-[76px]">
        <svg viewBox="0 0 76 76" className="h-full w-full -rotate-90">
          <circle cx="38" cy="38" r={r} fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="6" />
          <circle cx="38" cy="38" r={r} fill="none" stroke={color} strokeWidth="6" strokeLinecap="round"
            strokeDasharray={c} strokeDashoffset={c * (1 - frac)} style={{ transition: 'stroke-dashoffset .25s linear', filter: `drop-shadow(0 0 6px ${color})` }} />
        </svg>
        <span className="absolute inset-0 flex items-center justify-center text-[20px] font-extrabold">{left}</span>
      </div>
      <span className="mt-1 text-[11px] font-semibold text-muted">{label}</span>
    </div>
  )
}

function Row({ k, v, cls = '' }: { k: string; v: string; cls?: string }) {
  return (
    <div className="flex items-center justify-between py-2.5">
      <span className="text-[13px] text-muted">{k}</span>
      <span className={`text-[15px] font-bold ${cls}`}>{v}</span>
    </div>
  )
}

function Ticket({ sig, now }: { sig: Signal; now: number }) {
  const [open, setOpen] = useState(false)
  const up = sig.direction === 'up'
  const t0 = new Date(sig.created_at).getTime()
  const enterBy = new Date(sig.enter_by).getTime()
  const closeAt = new Date(sig.close_at).getTime()
  const phase = sig.result ? 'done' : now < enterBy ? 'entry' : now < closeAt ? 'running' : 'grading'
  const ring = phase === 'entry'
    ? <Ring left={Math.ceil((enterBy - now) / 1000)} total={Math.round((enterBy - t0) / 1000)} color="#5B92FF" label="успей войти" />
    : phase === 'running'
      ? <Ring left={Math.ceil((closeAt - now) / 1000)} total={sig.expiry_sec} color={up ? '#3DDC97' : '#FF5C6C'} label="до закрытия" />
      : null
  const res = sig.result
  return (
    <Card tone="hero" className="space-y-4 p-5">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="text-[18px] font-extrabold">{sig.symbol}</span>
          {sig.is_otc && <Badge className="bg-card2 text-muted">OTC</Badge>}
        </div>
        <Badge className={RISK_LABEL[sig.risk].cls}>{RISK_LABEL[sig.risk].text}</Badge>
      </div>

      <div className={`flex items-center gap-4 rounded-[18px] p-4 ${up ? 'bg-gradient-to-br from-profit/25 to-profit/5' : 'bg-gradient-to-br from-loss/25 to-loss/5'}`}>
        <div className={`flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl ${up ? 'bg-profit text-[#03140C]' : 'bg-loss text-white'}`}
          style={{ boxShadow: `0 0 28px -4px ${up ? '#3DDC97' : '#FF5C6C'}` }}>
          {up ? <ArrowUpRight className="h-9 w-9" strokeWidth={2.75} /> : <ArrowDownRight className="h-9 w-9" strokeWidth={2.75} />}
        </div>
        <div className="min-w-0 flex-1">
          <div className={`text-[32px] font-extrabold leading-none tracking-tight ${up ? 'text-profit' : 'text-loss'}`}>{up ? 'Вверх' : 'Вниз'}</div>
          <div className="mt-1.5 text-[13px] font-semibold text-ink/75">сделка на {expiryLabel(sig.expiry_sec)}</div>
        </div>
        {ring}
      </div>

      {res && (
        <div className={`rounded-[16px] px-4 py-3 text-center ${res === 'WIN' ? 'bg-profit/15 text-profit' : res === 'LOSS' ? 'bg-loss/15 text-loss' : 'bg-card2 text-muted'}`}>
          <div className="text-[22px] font-extrabold">{res === 'WIN' ? 'Сигнал зашёл' : res === 'LOSS' ? 'Сигнал не зашёл' : 'Цена не изменилась'}</div>
          <div className="mt-0.5 text-[12.5px] font-semibold opacity-80">цена закрытия {price(sig.close_price)}</div>
        </div>
      )}
      {phase === 'grading' && <Notice>Сделка закрылась, сверяем цену закрытия по котировкам Binodex…</Notice>}

      <div className="divide-y divide-white/[0.06] rounded-[16px] bg-bg/40 px-4">
        <Row k="Цена входа" v={price(sig.price)} />
        <Row k="Войти до" v={hms(sig.enter_by)} cls={phase === 'entry' ? 'text-accent' : ''} />
        <Row k="Закрытие" v={hms(sig.close_at)} />
        <Row k="Выплата" v={sig.payout !== null ? `${sig.payout}%` : '—'} cls="text-profit" />
      </div>

      {phase === 'entry' && sig.link && (
        <Button full onClick={() => openExternal(sig.link!)}><ExternalLink className="h-4 w-4" /> Открыть {sig.symbol} в Binodex</Button>
      )}
      {phase === 'entry' && !sig.link && (
        <p className="text-center text-[12.5px] text-muted">Открой {sig.symbol} в Binodex и поставь сделку {up ? 'вверх' : 'вниз'} на {expiryLabel(sig.expiry_sec)}.</p>
      )}
      {phase === 'running' && <p className="text-center text-[12.5px] text-muted">Не успел войти? Пропусти этот сигнал и возьми следующий.</p>}

      <button onClick={() => setOpen(!open)} className="flex items-center gap-1 text-[12.5px] font-semibold text-accent">
        Почему этот сигнал <ChevronDown className={`h-4 w-4 transition ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && (
        <div className="space-y-2 rounded-[14px] bg-card2 p-3 text-[12.5px] leading-relaxed text-muted">
          <p className="text-ink/85">{sig.summary}</p>
          <p>{sig.basis}</p>
        </div>
      )}
    </Card>
  )
}

// Track record of the user's own graded signals: the headline numbers of the screen.
export function SignalStats() {
  const h = useQuery({ queryKey: ['signal-history'], queryFn: () => api<{ items: Signal[] }>('/signals/history?limit=100') })
  const items = (h.data?.items ?? []).filter((s) => s.result)
  const wins = items.filter((s) => s.result === 'WIN').length
  const losses = items.filter((s) => s.result === 'LOSS').length
  const rate = wins + losses ? Math.round((100 * wins) / (wins + losses)) : null
  const chip = (v: string, k: string, cls: string) => (
    <div className="rounded-[16px] border border-white/[0.07] bg-bg/50 px-2 py-3 text-center">
      <div className={`text-[22px] font-extrabold leading-none ${cls}`}>{v}</div>
      <div className="mt-1.5 text-[11.5px] font-semibold text-muted">{k}</div>
    </div>
  )
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-3 gap-2">
        {chip(String(wins), 'зашли', 'text-profit')}
        {chip(String(losses), 'не зашли', 'text-loss')}
        {chip(rate === null ? '—' : `${rate}%`, 'точность', 'text-accent')}
      </div>
      {items.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {items.slice(0, 24).map((s) => (
            <span key={s.id} title={`${s.symbol} ${hms(s.created_at)}`}
              className={`h-2 w-5 rounded-full ${s.result === 'WIN' ? 'bg-profit' : s.result === 'LOSS' ? 'bg-loss' : 'bg-muted/40'}`} />
          ))}
        </div>
      )}
    </div>
  )
}

export function SignalPanel({ assetId, expiry, enabled, cost }: { assetId: number | null; expiry: number; enabled: boolean; cost: number }) {
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const [resp, setResp] = useState<SignalResp | null>(null)
  const now = useNow(250)

  const request = useMutation({
    mutationFn: () => api<SignalResp>('/signals/options', { body: { asset_id: assetId, expiry_sec: expiry } }),
    onSuccess: (d) => { setResp(d); if (d.signal) { haptic('medium'); qc.invalidateQueries({ queryKey: ['me'] }) } },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  const sig = resp?.signal ?? null
  const closeAt = sig ? new Date(sig.close_at).getTime() : 0
  const waitingResult = Boolean(sig && !sig.result && now >= closeAt)

  // after the close, ask the server for the graded result until it arrives
  const graded = useQuery({
    queryKey: ['signal', sig?.id],
    queryFn: () => api<{ signal: Signal }>(`/signals/item/${sig!.id}`),
    enabled: waitingResult,
    refetchInterval: (q) => (q.state.data?.signal.result ? false : 2500),
  })
  useEffect(() => {
    const g = graded.data?.signal
    if (g?.result && resp?.signal && !resp.signal.result) {
      setResp({ ...resp, signal: g })
      haptic(g.result === 'WIN' ? 'success' : 'warning')
      qc.invalidateQueries({ queryKey: ['signal-history'] })
    }
  }, [graded.data, resp, qc])

  if (!enabled) return <Notice kind="warn">Сигналы временно отключены администратором.</Notice>
  const busy = Boolean(sig && !sig.result && now < closeAt)

  return (
    <div className="space-y-3">
      <Button full onClick={() => request.mutate()} loading={request.isPending} disabled={busy}>
        <Radar className="h-4 w-4" /> {busy ? 'Сигнал в работе' : sig ? 'Следующий сигнал' : 'Получить сигнал'}
      </Button>
      <div className="text-center text-[11.5px] text-muted">{cost > 0 ? `Сигнал — ${cost} ток., если сигнала нет — бесплатно` : 'Сигналы бесплатные'}</div>

      {resp && !sig && (
        <Card>
          <div className="text-[15px] font-bold">Сейчас уверенного сигнала нет</div>
          <div className="mt-1 text-[13px] text-muted">Попробуй через минуту или выбери другую пару. Что видит анализ:</div>
          <ul className="mt-2 space-y-1.5 text-[12.5px]">
            {Object.entries(resp.reasons).slice(0, 5).map(([sym, rs]) => (
              <li key={sym}><span className="font-semibold">{sym}:</span> <span className="text-muted">{rs[0]}</span></li>
            ))}
          </ul>
        </Card>
      )}

      {sig && <Ticket sig={sig} now={now} />}
      <p className="px-1 text-center text-[11px] text-muted">Сигналы строятся по индикаторам прошлого движения и не гарантируют результат.</p>
    </div>
  )
}
