// Signal Mode = signal only: direction, entry window and close time. The user opens the trade on Binodex by hand;
// after the close the server grades the signal on the broker's own candles (WIN / LOSS / DRAW).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownRight, ArrowUpRight, ChevronDown, ExternalLink, Radar, RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, errorText } from '../lib/api'
import { expiryLabel, price, RISK_LABEL } from '../lib/format'
import { useNow } from '../lib/hooks'
import { haptic, openExternal } from '../lib/telegram'
import { useApp } from '../store/app'
import { Badge, Button, Card, Notice } from './ui'
import { thinkThen, ThinkingCard } from './Thinking'

const OPTION_STEPS = ['Загружаем свежие котировки', 'Определяем структуру рынка', 'Ищем имбалансы и уровни', 'Сверяем индикаторы', 'Выбираем направление и вход']

type Signal = {
  id: string; symbol: string; is_otc: boolean; direction: 'up' | 'down'; price: string; timeframe: string
  expiry_sec: number; payout: number | null; risk: 'LOW' | 'MEDIUM' | 'HIGH'; basis: string; summary: string
  created_at: string; enter_by: string; close_at: string; result: 'WIN' | 'LOSS' | 'DRAW' | null
  close_price: number | null; link: string | null
}
type SignalResp = { signal: Signal | null; reasons: Record<string, string[]>; receivedAt?: number }

// The countdown runs on the phone's own clock from the moment the signal arrived: a phone clock that is a few
// seconds off (or a slow network) must not eat the entry window.
function timeline(sig: Signal, receivedAt: number) {
  const t0 = new Date(sig.created_at).getTime()
  return {
    start: receivedAt,
    enterBy: receivedAt + (new Date(sig.enter_by).getTime() - t0),
    closeAt: receivedAt + (new Date(sig.close_at).getTime() - t0),
  }
}
const localHms = (ms: number) => new Date(ms).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' })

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
          <circle cx="38" cy="38" r={r} fill="none" stroke="rgba(255,255,255,0.07)" strokeWidth="4" />
          <circle cx="38" cy="38" r={r} fill="none" stroke={color} strokeWidth="4" strokeLinecap="round"
            strokeDasharray={c} strokeDashoffset={c * (1 - frac)} style={{ transition: 'stroke-dashoffset .25s linear' }} />
        </svg>
        <span className="absolute inset-0 flex items-center justify-center text-[20px] font-bold tabular-nums">{left}</span>
      </div>
      <span className="mt-1 text-[11px] font-semibold text-muted">{label}</span>
    </div>
  )
}

// Drawn plus / minus badge with a soft glow (instead of an emoji, which looks different on every phone).
export function ResultMark({ win }: { win: boolean }) {
  const c = win ? '#7FB896' : '#D7766C'
  return (
    <div className="relative mx-auto h-16 w-16">
      <div className="absolute inset-0 rounded-full blur-xl" style={{ background: c, opacity: 0.45 }} />
      <svg viewBox="0 0 64 64" className="relative h-16 w-16" aria-label={win ? 'плюс' : 'минус'}>
        <defs>
          <linearGradient id={`rm-${win}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor={win ? '#9CCDB0' : '#E5948B'} />
            <stop offset="1" stopColor={c} />
          </linearGradient>
        </defs>
        <circle cx="32" cy="32" r="27" fill={`url(#rm-${win})`} />
        <circle cx="32" cy="32" r="27" fill="none" stroke="#fff" strokeOpacity="0.25" strokeWidth="1" />
        <path d={win ? 'M32 20v24M20 32h24' : 'M20 32h24'} stroke="#0F1410" strokeWidth="5.5" strokeLinecap="round" />
      </svg>
    </div>
  )
}

function Row({ k, v, cls = '' }: { k: string; v: string; cls?: string }) {
  return (
    <div className="flex items-center justify-between py-2.5">
      <span className="text-[13.5px] text-muted">{k}</span>
      <span className={`text-[15px] font-semibold tabular-nums ${cls}`}>{v}</span>
    </div>
  )
}

function Ticket({ sig, now, receivedAt, onRepeat, repeating }: { sig: Signal; now: number; receivedAt: number; onRepeat: () => void; repeating: boolean }) {
  const [open, setOpen] = useState(true)
  const up = sig.direction === 'up'
  const { start: t0, enterBy, closeAt } = timeline(sig, receivedAt)
  const phase = sig.result ? 'done' : now < enterBy ? 'entry' : now < closeAt ? 'running' : 'grading'
  const ring = phase === 'entry'
    ? <Ring left={Math.ceil((enterBy - now) / 1000)} total={Math.round((enterBy - t0) / 1000)} color="#C9A86A" label="успей войти" />
    : phase === 'running'
      ? <Ring left={Math.ceil((closeAt - now) / 1000)} total={sig.expiry_sec} color={up ? '#7FB896' : '#D7766C'} label="до закрытия" />
      : null
  const res = sig.result
  return (
    <Card tone="hero" className="overflow-hidden !p-0">
      <div className={`h-1 ${up ? 'bg-profit' : 'bg-loss'}`} />
      <div className="space-y-4 p-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="text-[16px] font-semibold">{sig.symbol.replace(/ OTC$/, '')}</span>
          {sig.is_otc && <Badge className="bg-white/[0.06] text-muted">OTC</Badge>}
        </div>
        <Badge className={RISK_LABEL[sig.risk].cls}>{RISK_LABEL[sig.risk].text}</Badge>
      </div>

      <div className="flex items-center gap-4">
        <div className={`flex h-14 w-14 shrink-0 items-center justify-center rounded-xl ${up ? 'bg-profit/15 text-profit' : 'bg-loss/15 text-loss'}`}>
          {up ? <ArrowUpRight className="h-8 w-8" strokeWidth={2.5} /> : <ArrowDownRight className="h-8 w-8" strokeWidth={2.5} />}
        </div>
        <div className="min-w-0 flex-1">
          <div className={`text-[34px] font-bold leading-none tracking-[-0.02em] ${up ? 'text-profit' : 'text-loss'}`}>{up ? 'Вверх' : 'Вниз'}</div>
          <div className="mt-1.5 text-[13px] text-muted">сделка на {expiryLabel(sig.expiry_sec)}</div>
        </div>
        {ring}
      </div>

      {res && (
        <div className={`relative overflow-hidden rounded-2xl px-4 pb-4 pt-5 text-center ${res === 'WIN'
          ? 'bg-profit/[0.10] text-profit shadow-[inset_0_0_0_1px_rgba(127,184,150,0.45),0_0_36px_-6px_rgba(127,184,150,0.55)]'
          : res === 'LOSS'
            ? 'bg-loss/[0.10] text-loss shadow-[inset_0_0_0_1px_rgba(215,118,108,0.45),0_0_36px_-6px_rgba(215,118,108,0.55)]'
            : 'bg-white/[0.05] text-muted shadow-[inset_0_0_0_1px_rgba(255,255,255,0.08)]'}`}>
          <div className={`pointer-events-none absolute -top-10 left-1/2 h-24 w-48 -translate-x-1/2 rounded-full blur-3xl ${res === 'WIN' ? 'bg-profit/30' : res === 'LOSS' ? 'bg-loss/30' : 'bg-transparent'}`} />
          {res !== 'DRAW' && <ResultMark win={res === 'WIN'} />}
          <div className="relative mt-3 text-[24px] font-bold">{res === 'WIN' ? 'Сигнал в плюс' : res === 'LOSS' ? 'Сигнал в минус' : 'Без изменений'}</div>
          <div className="relative mt-1 text-[13px] font-medium opacity-80">цена закрытия {price(sig.close_price)}</div>
          <Button full variant="secondary" className="relative mt-4" onClick={onRepeat} loading={repeating}>
            <RefreshCw className="h-4 w-4" /> Повторный анализ
          </Button>
        </div>
      )}
      {phase === 'grading' && <Notice>Сделка закрылась, сверяем цену закрытия по котировкам Binodex…</Notice>}

      <div className="divide-y divide-white/[0.06] border-y border-white/[0.06]">
        <Row k="Цена входа" v={price(sig.price)} />
        <Row k="Войти до" v={localHms(enterBy)} cls={phase === 'entry' ? 'text-accent' : ''} />
        <Row k="Закрытие" v={localHms(closeAt)} />
        <Row k="Выплата" v={sig.payout !== null ? `${sig.payout}%` : '—'} cls="text-profit" />
      </div>

      {phase === 'entry' && sig.link && (
        <Button full onClick={() => openExternal(sig.link!)}><ExternalLink className="h-4 w-4" /> Открыть сделку в Binodex</Button>
      )}
      {phase === 'entry' && !sig.link && (
        <p className="text-center text-[12.5px] text-muted">Открой {sig.symbol} в Binodex и поставь сделку {up ? 'вверх' : 'вниз'} на {expiryLabel(sig.expiry_sec)}.</p>
      )}
      {phase === 'running' && <p className="text-center text-[12.5px] text-muted">Не успел войти? Пропусти этот сигнал и возьми следующий.</p>}

      <button onClick={() => setOpen(!open)} className="flex items-center gap-1 text-[12.5px] font-semibold text-accent">
        Почему этот сигнал <ChevronDown className={`h-4 w-4 transition ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && (
        <div className="space-y-2 rounded-xl bg-white/[0.04] p-3 text-[12.5px] leading-relaxed text-muted">
          <p className="text-ink/85">{sig.basis}</p>
          <p>{sig.summary}</p>
        </div>
      )}
      </div>
    </Card>
  )
}

// Track record of the user's own graded signals: the headline of the Options screen.
export function SignalStats() {
  const h = useQuery({ queryKey: ['signal-history'], queryFn: () => api<{ items: Signal[] }>('/signals/history?limit=100') })
  const items = (h.data?.items ?? []).filter((s) => s.result)
  const wins = items.filter((s) => s.result === 'WIN').length
  const losses = items.filter((s) => s.result === 'LOSS').length
  const rate = wins + losses ? Math.round((100 * wins) / (wins + losses)) : null
  const recent = items.slice(0, 30).reverse()
  return (
    <section className="pt-1">
      <div className="flex items-end justify-between">
        <div>
          <div className="text-[13px] font-medium text-muted">Точность моих сигналов</div>
          <div className="mt-1 text-[44px] font-bold leading-none tracking-[-0.03em]">{rate === null ? '—' : `${rate}%`}</div>
        </div>
        <div className="flex gap-5 pb-1 text-right">
          <div><div className="text-[20px] font-bold leading-none text-profit">{wins}</div><div className="mt-1 text-[12px] text-muted">зашли</div></div>
          <div><div className="text-[20px] font-bold leading-none text-loss">{losses}</div><div className="mt-1 text-[12px] text-muted">нет</div></div>
        </div>
      </div>
      <div className="mt-4 flex h-1.5 gap-[3px]" aria-label="Последние сигналы">
        {recent.length === 0
          ? <div className="flex-1 rounded-full bg-card2" />
          : recent.map((s) => (
            <span key={s.id} title={`${s.symbol} ${hms(s.created_at)}`}
              className={`flex-1 rounded-full ${s.result === 'WIN' ? 'bg-profit' : s.result === 'LOSS' ? 'bg-loss' : 'bg-muted/40'}`} />
          ))}
      </div>
      {recent.length === 0 && <p className="mt-2 text-[12.5px] text-muted">Здесь появятся результаты твоих сигналов.</p>}
    </section>
  )
}

export function SignalPanel({ assetId, expiry, enabled, cost, market }: { assetId: number | null; expiry: number; enabled: boolean; cost: number; market?: 'otc' | 'official' }) {
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const [resp, setResp] = useState<SignalResp | null>(null)
  const now = useNow(250)

  const request = useMutation({
    mutationFn: () => thinkThen(() => api<SignalResp>('/signals/options', { body: { asset_id: assetId, expiry_sec: expiry, market } })),
    onSuccess: (d) => { setResp({ ...d, receivedAt: Date.now() }); if (d.signal) { haptic('medium'); qc.invalidateQueries({ queryKey: ['me'] }) } },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  const sig = resp?.signal ?? null
  const closeAt = sig ? timeline(sig, resp?.receivedAt ?? Date.now()).closeAt : 0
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
      <Button full variant={busy ? 'secondary' : 'primary'} onClick={() => request.mutate()} loading={request.isPending} disabled={busy}>
        {!request.isPending && <Radar className="h-4 w-4" />} {request.isPending ? 'Анализируем…' : busy ? 'Сигнал в работе' : sig ? 'Следующий сигнал' : 'Получить сигнал'}
      </Button>
      <div className="text-center text-[12px] text-muted">{cost > 0 ? `Сигнал — ${cost} ток., если сигнала нет — бесплатно` : 'Сигналы бесплатные'}</div>

      {request.isPending && <ThinkingCard steps={OPTION_STEPS} />}
      {!request.isPending && resp && !sig && (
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

      {sig && !request.isPending && <Ticket sig={sig} now={now} receivedAt={resp?.receivedAt ?? Date.now()} onRepeat={() => request.mutate()} repeating={request.isPending} />}
      <p className="px-1 text-center text-[11px] text-muted">Анализ сигналов строится на индикаторном движении.</p>
    </div>
  )
}
