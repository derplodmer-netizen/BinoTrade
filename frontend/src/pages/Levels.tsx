// FUTURES and FOREX: pair list, chart and a signal with entry, stop-loss and take-profit. No horizon to pick: the
// engine chooses the setup and the trade runs until the take-profit or the stop-loss.
// The user opens the position on Binodex himself; the result is graded on the same quotes after the fact.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownRight, ArrowUpRight, ChevronDown, ChevronLeft, ExternalLink, Radar, RefreshCw, Search } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { CandleChart, type CandleRow } from '../components/Chart'
import { ResultMark } from '../components/SignalPanel'
import { thinkThen, ThinkingCard } from '../components/Thinking'
import { Badge, Button, Card, ErrorState, Input, Loading, Notice, SectionTitle } from '../components/ui'
import { api, errorText } from '../lib/api'
import { price, RISK_LABEL } from '../lib/format'
import { useMe } from '../lib/hooks'
import { haptic, openExternal } from '../lib/telegram'
import { useApp } from '../store/app'

type Market = 'futures' | 'forex'
type Pair = { asset_id: number; symbol: string; type?: string; open: boolean; max_leverage?: number | null }
type LSignal = {
  id: string; market: Market; asset_id: number; symbol: string; direction: 'long' | 'short'; entry: string; stop_loss: string; take_profit: string
  horizon?: string | null; profile?: 'intraday' | 'swing' | null; eta_min?: number | null; timeframe: string; risk: 'LOW' | 'MEDIUM' | 'HIGH'; strength: number | null; basis: string; summary: string
  created_at: string; close_at: string; result: 'WIN' | 'LOSS' | 'DRAW' | null; close_price: number | null
  exit_reason: 'tp' | 'sl' | 'time' | null; link: string | null; forex?: ForexSpec | null; futures?: FuturesSpec | null
}
type FuturesSpec = { max_leverage: number | null; tick_size: string | number | null; sl_pct: number; tp_pct: number }
type ForexSpec = {
  pip_size: number | null; contract_size: number | null; min_volume: number | null; max_volume: number | null
  volume_step: number | null; max_leverage: number | null; swap_long: number | null; swap_short: number | null
  commission_per_lot: number | null; usd_rate: number | null; sl_pips: number | null; tp_pips: number | null; quote?: string | null
}
type Resp = { signal: LSignal | null; reasons: Record<string, string[]> }

const META: Record<Market, { code: string; title: string; up: string; down: string }> = {
  futures: { code: 'FUTURES', title: 'Фьючерсы с плечом', up: 'LONG', down: 'SHORT' },
  forex: { code: 'FOREX', title: 'Валютные пары', up: 'BUY', down: 'SELL' },
}
const plural = (n: number) => {
  const d = n % 10, h = n % 100
  return `${n} ${d === 1 && h !== 11 ? 'пара' : d >= 2 && d <= 4 && (h < 12 || h > 14) ? 'пары' : 'пар'}`
}
const STEPS: Record<Market, string[]> = {
  futures: ['Загружаем котировки 5m, 15m и 1h', 'Определяем структуру рынка', 'Ищем имбалансы и уровни', 'Сверяем импульс и средние', 'Ставим стоп и тейк'],
  forex: ['Загружаем котировки 5m, 15m и 1h', 'Определяем структуру рынка', 'Ищем имбалансы и уровни', 'Сверяем импульс и средние', 'Считаем стоп и тейк в пунктах'],
}

function eta(min: number) {
  const h = Math.floor(min / 60), m = min % 60
  return h ? `${h} ч${m ? ` ${m} мин` : ''}` : `${m} мин`
}

function Row({ k, v, cls = '' }: { k: string; v: string; cls?: string }) {
  return (
    <div className="flex items-center justify-between py-2.5">
      <span className="text-[13.5px] text-muted">{k}</span>
      <span className={`text-[15px] font-semibold tabular-nums ${cls}`}>{v}</span>
    </div>
  )
}

const LEVERAGES = [1, 10, 50, 100, 500, 1000, 2000, 5000]
const usd = (v: number) => `${v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USD`

// Position size the way the platform's forex ticket counts it: lots from the risk on the stop-loss, then margin
// (volume x contract x price x usd_rate / leverage), pip value, swaps and commission from the instrument's terms.
function PositionCalc({ sig, f }: { sig: LSignal; f: ForexSpec }) {
  const bal = useQuery({ queryKey: ['balance'], queryFn: () => api<any>('/broker/balance'), retry: false })
  const balance = Number(bal.data?.real?.available) > 0 ? Number(bal.data.real.available) : Number(bal.data?.demo?.available ?? 0)
  const maxLev = f.max_leverage ?? 5000
  const [lev, setLev] = useState(Math.min(100, maxLev))
  const [riskPct, setRiskPct] = useState(1)
  const [dep, setDep] = useState<string | null>(null)
  const deposit = Number(dep ?? (balance ? balance.toFixed(2) : '1000'))
  if (!f.pip_size || !f.contract_size || !f.usd_rate || !f.sl_pips) {
    return <Notice>Для расчёта объёма не хватает условий инструмента. Открой калькулятор риска на Binodex.</Notice>
  }
  const entry = Number(sig.entry)
  const pipPerLot = f.contract_size * f.pip_size * f.usd_rate
  const step = f.volume_step || 0.01
  const raw = (deposit * riskPct / 100) / (f.sl_pips * pipPerLot)
  let lots = Math.floor(raw / step) * step
  lots = Math.min(Math.max(lots, 0), f.max_volume ?? lots)
  const tooSmall = lots < (f.min_volume ?? step)
  if (tooSmall) lots = f.min_volume ?? step
  lots = Number(lots.toFixed(2))
  const notional = lots * f.contract_size * entry * f.usd_rate
  const margin = notional / lev
  const pip = lots * pipPerLot
  const long = sig.direction === 'long'
  const swap = lots * ((long ? f.swap_long : f.swap_short) ?? 0)
  const fee = lots * (f.commission_per_lot ?? 0) * 2
  return (
    <div className="space-y-3 rounded-2xl border border-white/[0.07] p-3.5">
      <div className="text-[14px] font-semibold">Расчёт позиции</div>
      <div>
        <div className="mb-1.5 text-[12px] text-muted">Плечо счёта</div>
        <div className="flex flex-wrap gap-1.5">
          {LEVERAGES.filter((l) => l <= maxLev).map((l) => (
            <button key={l} onClick={() => setLev(l)} className={`h-8 rounded-full px-3 text-[12.5px] font-semibold ${lev === l ? 'bg-accent text-[#16120B]' : 'bg-card2 text-muted'}`}>1:{l}</button>
          ))}
        </div>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <div>
          <div className="mb-1.5 text-[12px] text-muted">Риск на сделку</div>
          <div className="flex gap-1">
            {[0.5, 1, 2, 5].map((r) => (
              <button key={r} onClick={() => setRiskPct(r)} className={`h-8 flex-1 rounded-lg text-[12.5px] font-semibold ${riskPct === r ? 'bg-accent-soft text-accent shadow-[inset_0_0_0_1px_rgba(201,168,106,0.6)]' : 'bg-card2 text-muted'}`}>{r}%</button>
            ))}
          </div>
        </div>
        <div>
          <div className="mb-1.5 text-[12px] text-muted">Депозит, USD</div>
          <Input className="h-8 text-[13px]" inputMode="decimal" value={dep ?? (balance ? balance.toFixed(2) : '1000')} onChange={(e) => setDep(e.target.value.replace(',', '.'))} />
        </div>
      </div>
      <div className="divide-y divide-white/[0.05] text-[13px]">
        {([
          ['Объём, лоты', lots.toFixed(2), 'text-accent'],
          ['Риск по стопу', `${usd(f.sl_pips * pip)} · ${f.sl_pips} п.`, 'text-loss'],
          ['Прибыль по тейку', `${usd((f.tp_pips ?? 0) * pip)} · ${f.tp_pips ?? '—'} п.`, 'text-profit'],
          ['Объём позиции', usd(notional), ''],
          ['Маржа', usd(margin), margin > deposit ? 'text-loss' : ''],
          ['Стоимость пункта', usd(pip), ''],
          [`Своп за ночь, ${long ? 'Buy' : 'Sell'}`, usd(swap), ''],
          ['Комиссия', usd(fee), ''],
        ] as [string, string, string][]).map(([k, v, cls]) => (
          <div key={k} className="flex justify-between py-1.5"><span className="text-muted">{k}</span><span className={`font-semibold tabular-nums ${cls}`}>{v}</span></div>
        ))}
      </div>
      {tooSmall && <p className="text-[12px] text-loss">При таком риске объём меньше минимального ({f.min_volume ?? step} лота) — минимальный лот рискует больше {riskPct}%.</p>}
      {margin > deposit && <p className="text-[12px] text-loss">Маржи не хватает: увеличь плечо или уменьши риск.</p>}
      <p className="text-[11.5px] text-muted">Цена входа — середина между Bid и Ask. На Binodex Buy исполняется по Ask, Sell по Bid, разница — спред.</p>
    </div>
  )
}

// Futures ticket terms: margin mode, leverage, size in USDT (collateral). Position = collateral x leverage; PnL at
// the levels = position x move; liquidation (isolated) is roughly a 1/leverage move against the entry.
function FuturesCalc({ sig, f }: { sig: LSignal; f: FuturesSpec }) {
  const bal = useQuery({ queryKey: ['balance'], queryFn: () => api<any>('/broker/balance'), retry: false })
  const funds = Number(bal.data?.real?.available) > 0 ? Number(bal.data.real.available) : Number(bal.data?.demo?.available ?? 0)
  const maxLev = f.max_leverage ?? 100
  const safeLev = Math.max(1, Math.floor(100 / (f.sl_pct * 1.5)))     // liquidation at least 1.5x further than the stop
  const levOptions = Array.from(new Set([2, 3, 5, 10, 20, 50, 100, maxLev].filter((l) => l <= maxLev))).sort((a, b) => a - b)
  const [mode, setMode] = useState<'isolated' | 'cross'>('isolated')
  const [lev, setLev] = useState(Math.min(Math.max(2, Math.min(safeLev, 10)), maxLev))
  const [share, setShare] = useState(10)
  const [amount, setAmount] = useState<string | null>(null)
  const collateral = Number(amount ?? (funds ? (funds * share / 100).toFixed(2) : '10'))
  const entry = Number(sig.entry)
  const long = sig.direction === 'long'
  const size = collateral * lev
  const coins = size / entry
  const lossAtSl = size * f.sl_pct / 100
  const gainAtTp = size * f.tp_pct / 100
  const liq = long ? entry * (1 - 1 / lev) : entry * (1 + 1 / lev)
  const liqBeforeStop = mode === 'isolated' && (100 / lev) <= f.sl_pct
  const usdt = (v: number) => `${v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USDT`
  return (
    <div className="space-y-3 rounded-2xl border border-white/[0.07] p-3.5">
      <div className="text-[14px] font-semibold">Расчёт позиции</div>
      <div className="flex rounded-xl bg-card2 p-[3px]">
        {([['isolated', 'Изолированная'], ['cross', 'Кросс']] as const).map(([k, l]) => (
          <button key={k} onClick={() => setMode(k)} className={`h-8 flex-1 rounded-[9px] text-[12.5px] font-semibold ${mode === k ? 'bg-[#2E2C29] text-ink' : 'text-muted'}`}>{l}</button>
        ))}
      </div>
      <div>
        <div className="mb-1.5 flex justify-between text-[12px] text-muted"><span>Плечо</span><span>безопасно до {Math.min(safeLev, maxLev)}x</span></div>
        <div className="flex flex-wrap gap-1.5">
          {levOptions.map((l) => (
            <button key={l} onClick={() => setLev(l)} className={`h-8 rounded-full px-3 text-[12.5px] font-semibold ${lev === l ? 'bg-accent text-[#16120B]' : l > safeLev ? 'bg-card2 text-loss/80' : 'bg-card2 text-muted'}`}>{l}x</button>
          ))}
        </div>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <div>
          <div className="mb-1.5 text-[12px] text-muted">Доля средств</div>
          <div className="flex gap-1">
            {[5, 10, 25, 50].map((p) => (
              <button key={p} onClick={() => { setShare(p); setAmount(null) }} className={`h-8 flex-1 rounded-lg text-[12px] font-semibold ${share === p && amount === null ? 'bg-accent-soft text-accent shadow-[inset_0_0_0_1px_rgba(201,168,106,0.6)]' : 'bg-card2 text-muted'}`}>{p}%</button>
            ))}
          </div>
        </div>
        <div>
          <div className="mb-1.5 text-[12px] text-muted">Размер, USDT</div>
          <Input className="h-8 text-[13px]" inputMode="decimal" value={amount ?? (funds ? (funds * share / 100).toFixed(2) : '10')} onChange={(e) => setAmount(e.target.value.replace(',', '.'))} />
        </div>
      </div>
      <div className="divide-y divide-white/[0.05] text-[13px]">
        {([
          ['Ваши средства', usdt(funds), ''],
          ['С учётом плеча', `${usdt(size)} · ${coins.toPrecision(4)} ${sig.symbol}`, 'text-accent'],
          ['Убыток по стопу', `${usdt(lossAtSl)} · ${(lossAtSl / (collateral || 1) * 100).toFixed(1)}% маржи`, 'text-loss'],
          ['Прибыль по тейку', `${usdt(gainAtTp)} · ${(gainAtTp / (collateral || 1) * 100).toFixed(1)}% маржи`, 'text-profit'],
          ['Ликвидация', mode === 'isolated' ? `≈ ${price(liq)}` : 'зависит от всего баланса', liqBeforeStop ? 'text-loss' : ''],
        ] as [string, string, string][]).map(([k, v, cls]) => (
          <div key={k} className="flex justify-between gap-3 py-1.5"><span className="text-muted">{k}</span><span className={`text-right font-semibold tabular-nums ${cls}`}>{v}</span></div>
        ))}
      </div>
      {liqBeforeStop && <p className="text-[12px] text-loss">С плечом {lev}x позицию ликвидирует раньше, чем сработает стоп. Уменьши плечо до {Math.min(safeLev, maxLev)}x или ниже.</p>}
      {collateral > funds && funds > 0 && <p className="text-[12px] text-loss">Размер больше доступных средств.</p>}
      <p className="text-[11.5px] text-muted">На Binodex поставь тот же режим маржи и плечо, размер в USDT и TP/SL из сигнала. Ликвидация показана примерно, без учёта комиссий и фандинга.</p>
    </div>
  )
}

function Ticket({ sig, market, onRepeat, repeating }: { sig: LSignal; market: Market; onRepeat: () => void; repeating: boolean }) {
  const [open, setOpen] = useState(true)
  const long = sig.direction === 'long'
  const m = META[market]
  const res = sig.result
  const pct = (a: string, b: string) => `${(((Number(b) - Number(a)) / Number(a)) * 100).toFixed(2)}%`
  return (
    <Card tone="hero" className="overflow-hidden !p-0">
      <div className={`h-1 ${long ? 'bg-profit' : 'bg-loss'}`} />
      <div className="space-y-4 p-4">
        <div className="flex items-center justify-between">
          <span className="text-[16px] font-semibold">{sig.symbol}</span>
          <Badge className={RISK_LABEL[sig.risk].cls}>{RISK_LABEL[sig.risk].text}</Badge>
        </div>
        <div className="flex items-center gap-4">
          <div className={`flex h-14 w-14 shrink-0 items-center justify-center rounded-xl ${long ? 'bg-profit/15 text-profit' : 'bg-loss/15 text-loss'}`}>
            {long ? <ArrowUpRight className="h-8 w-8" strokeWidth={2.5} /> : <ArrowDownRight className="h-8 w-8" strokeWidth={2.5} />}
          </div>
          <div>
            <div className={`text-[34px] font-bold leading-none tracking-[-0.02em] ${long ? 'text-profit' : 'text-loss'}`}>{long ? m.up : m.down}</div>
            <div className="mt-1.5 text-[13px] text-muted">до тейка или стопа{sig.strength ? `, сила ${sig.strength}/100` : ''}</div>
          </div>
        </div>

        {res && (
          <div className={`relative overflow-hidden rounded-2xl px-4 pb-4 pt-5 text-center ${res === 'WIN'
            ? 'bg-profit/[0.10] text-profit shadow-[inset_0_0_0_1px_rgba(127,184,150,0.45),0_0_36px_-6px_rgba(127,184,150,0.55)]'
            : res === 'LOSS'
              ? 'bg-loss/[0.10] text-loss shadow-[inset_0_0_0_1px_rgba(215,118,108,0.45),0_0_36px_-6px_rgba(215,118,108,0.55)]'
              : 'bg-white/[0.05] text-muted'}`}>
            {res !== 'DRAW' && <ResultMark win={res === 'WIN'} />}
            <div className="relative mt-3 text-[24px] font-bold">{res === 'WIN' ? 'Сигнал в плюс' : res === 'LOSS' ? 'Сигнал в минус' : 'Без изменений'}</div>
            <div className="relative mt-1 text-[13px] font-medium opacity-80">
              {sig.exit_reason === 'tp' ? 'цена дошла до тейка' : sig.exit_reason === 'sl' ? 'цена дошла до стопа' : 'закрыто по времени: ни тейк, ни стоп не сработали за сутки'} · {price(sig.close_price)}
            </div>
            <Button full variant="secondary" className="relative mt-4" onClick={onRepeat} loading={repeating}>
              <RefreshCw className="h-4 w-4" /> Повторный анализ
            </Button>
          </div>
        )}

        <div className="divide-y divide-white/[0.06] border-y border-white/[0.06]">
          <Row k="Вход" v={price(sig.entry)} cls="text-accent" />
          <Row k="Тейк-профит" v={`${price(sig.take_profit)}  (${pct(sig.entry, sig.take_profit)})`} cls="text-profit" />
          <Row k="Стоп-лосс" v={`${price(sig.stop_loss)}  (${pct(sig.entry, sig.stop_loss)})`} cls="text-loss" />
          {sig.eta_min ? <Row k="Ориентир по времени" v={`≈ ${eta(sig.eta_min)}`} /> : null}
        </div>

        {market === 'forex' && sig.forex && !res && <PositionCalc sig={sig} f={sig.forex} />}
        {market === 'futures' && sig.futures && !res && <FuturesCalc sig={sig} f={sig.futures} />}
        {!res && sig.link && <Button full onClick={() => openExternal(sig.link!)}><ExternalLink className="h-4 w-4" /> Открыть Binodex</Button>}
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

export default function LevelsPage() {
  const params = useParams()
  const navigate = useNavigate()
  const market: Market = params.market === 'forex' ? 'forex' : 'futures'
  const m = META[market]
  const me = useMe()
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const [assetId, setAssetId] = useState<number | null>(null)
  const [filter, setFilter] = useState('')
  const [resp, setResp] = useState<Resp | null>(null)
  useEffect(() => { setAssetId(null); setResp(null) }, [market])

  const list = useQuery({ queryKey: ['levels-pairs', market], queryFn: () => api<{ items: Pair[] }>(`/markets/${market}/pairs`) })
  const pairs = useMemo(() => (list.data?.items ?? []).filter((p) => p.symbol.toLowerCase().includes(filter.trim().toLowerCase())), [list.data, filter])
  const chartPair = resp?.signal?.asset_id ?? assetId
  const chartTf = resp?.signal?.profile === 'swing' ? '15m' : '5m'
  const chart = useQuery({
    queryKey: ['levels-candles', market, chartPair, chartTf], enabled: chartPair != null,
    queryFn: () => api<{ candles: CandleRow[] }>(`/markets/${market}/candles?asset_id=${chartPair}&tf=${chartTf}`),
    refetchInterval: 30_000,
  })

  const request = useMutation({
    mutationFn: () => thinkThen(() => api<Resp>('/signals/levels', { body: { market, asset_id: assetId } })),
    onSuccess: (d) => { setResp(d); if (d.signal) { haptic('medium'); qc.invalidateQueries({ queryKey: ['me'] }) } },
    onError: (e) => showToast(errorText(e), 'error'),
  })
  const sig = resp?.signal ?? null
  // until it is graded, ask the server every 20 s (take-profit can come long before the horizon ends)
  const graded = useQuery({
    queryKey: ['level-signal', sig?.id], enabled: Boolean(sig && !sig.result),
    queryFn: () => api<{ signal: LSignal }>(`/signals/item/${sig!.id}`), refetchInterval: 20_000,
  })
  useEffect(() => {
    const g = graded.data?.signal
    if (g?.result && resp?.signal && !resp.signal.result) {
      setResp({ ...resp, signal: g }); haptic(g.result === 'WIN' ? 'success' : 'warning')
      qc.invalidateQueries({ queryKey: ['signal-history'] })
    }
  }, [graded.data, resp, qc])

  if (!me.data) return <Loading />
  const cost = me.data.app.features.signal_token_cost
  const levels = sig ? { entry: Number(sig.entry), stop: Number(sig.stop_loss), take: Number(sig.take_profit) } : null

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3 pt-1">
        <button onClick={() => navigate('/')} aria-label="К рынкам"
          className="flex h-9 w-9 items-center justify-center rounded-full bg-card2 text-muted shadow-[inset_0_0_0_1px_rgba(255,255,255,0.06)] hover:text-ink">
          <ChevronLeft className="h-5 w-5" />
        </button>
        <div>
          <div className="text-[20px] font-bold leading-none tracking-[-0.01em]">{m.code}</div>
          <div className="mt-1 text-[12.5px] text-muted">{m.title}</div>
        </div>
        <div className="ml-auto flex rounded-full bg-card p-[3px] shadow-[inset_0_0_0_1px_rgba(255,255,255,0.06)]">
          {(['futures', 'forex'] as const).map((k) => (
            <button key={k} onClick={() => navigate(`/markets/${k}`)}
              className={`h-7 rounded-full px-3 text-[12px] font-semibold transition-colors ${market === k ? 'bg-[#262524] text-ink' : 'text-muted'}`}>
              {META[k].code}
            </button>
          ))}
        </div>
      </div>

      {chartPair != null && (
        <Card className="p-2">
          {chart.isLoading ? <Loading /> : <CandleChart candles={chart.data?.candles ?? []} height={170} levels={levels} />}
        </Card>
      )}

      <SectionTitle right={<span className="text-[12px] text-muted">{list.data ? plural(list.data.items.length) : ''}</span>}>Пара</SectionTitle>
      <div className="relative">
        <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
        <Input className="pl-10" placeholder="Поиск пары" value={filter} onChange={(e) => setFilter(e.target.value)} />
      </div>
      {list.isLoading ? <Loading /> : list.isError ? <ErrorState error={list.error} /> : (
        <div className="max-h-72 divide-y divide-white/[0.05] overflow-y-auto rounded-2xl border border-white/[0.06] bg-card">
          {!filter && (
            <button onClick={() => setAssetId(null)} className={`relative flex w-full items-center gap-3 px-4 py-3 text-left ${assetId === null ? 'bg-accent-soft' : ''}`}>
              {assetId === null && <span className="absolute inset-y-2 left-0 w-[3px] rounded-r bg-accent" />}
              <Radar className="h-[18px] w-[18px] text-accent" />
              <span><span className="block text-[14.5px] font-semibold">Автовыбор пары</span>
                <span className="block text-[12px] text-muted">найдём самый сильный сигнал среди ликвидных пар</span></span>
            </button>
          )}
          {pairs.map((p) => (
            <button key={p.asset_id} disabled={!p.open} onClick={() => setAssetId(p.asset_id)}
              className={`relative flex w-full items-center justify-between px-4 py-3 text-left disabled:opacity-35 ${assetId === p.asset_id ? 'bg-accent-soft' : ''}`}>
              {assetId === p.asset_id && <span className="absolute inset-y-2 left-0 w-[3px] rounded-r bg-accent" />}
              <span className="text-[14.5px] font-semibold">{p.symbol}</span>
              <span className="text-[12.5px] text-muted">{!p.open ? 'закрыт' : p.max_leverage ? `плечо до ${p.max_leverage}x` : ''}</span>
            </button>
          ))}
        </div>
      )}

      <SectionTitle>Сигнал</SectionTitle>
      <Button full variant={sig && !sig.result ? 'secondary' : 'primary'} onClick={() => request.mutate()} loading={request.isPending}
        disabled={Boolean(sig && !sig.result)}>
        {!request.isPending && <Radar className="h-4 w-4" />} {request.isPending ? 'Анализируем…' : sig && !sig.result ? 'Сигнал в работе' : sig ? 'Следующий сигнал' : 'Получить сигнал'}
      </Button>
      <div className="text-center text-[12px] text-muted">{cost > 0 ? `Сигнал — ${cost} ток., если сигнала нет — бесплатно` : 'Сигналы бесплатные'}</div>

      {request.isPending && <ThinkingCard steps={STEPS[market]} />}
      {!request.isPending && resp && !sig && (
        <Card>
          <div className="text-[15px] font-bold">Сейчас уверенного сигнала нет</div>
          <div className="mt-1 text-[13px] text-muted">Попробуй позже или выбери другую пару.</div>
          <ul className="mt-2 space-y-1.5 text-[12.5px]">
            {Object.entries(resp.reasons).slice(0, 5).map(([s, rs]) => <li key={s}><span className="font-semibold">{s}:</span> <span className="text-muted">{rs[0]}</span></li>)}
          </ul>
        </Card>
      )}
      {sig && !request.isPending && <Ticket sig={sig} market={market} onRepeat={() => request.mutate()} repeating={request.isPending} />}
      <p className="px-1 text-center text-[11px] text-muted">
        {market === 'futures' ? 'Торговля с плечом может быстро привести к потере всей маржи. ' : ''}Сигналы строятся по индикаторам прошлого движения и не гарантируют результат.
      </p>
    </div>
  )
}
