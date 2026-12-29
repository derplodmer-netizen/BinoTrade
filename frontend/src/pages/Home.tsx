// Home: the four markets as tiles. Opening a tile leads to its pair list and signals; nothing else competes
// for attention on the first screen.
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import type { Asset } from '../components/AssetPicker'
import { SignalStats } from '../components/SignalPanel'
import { api } from '../lib/api'
import { useMe } from '../lib/hooks'
import { haptic } from '../lib/telegram'

const pairs = (n: number) => {
  const d = n % 10, h = n % 100
  return `${n} ${d === 1 && h !== 11 ? 'пара' : d >= 2 && d <= 4 && (h < 12 || h > 14) ? 'пары' : 'пар'}`
}

type Market = { code: string; title: string; to: string; count?: number; soon?: boolean; seed: number; drift: number }

// Mini candlestick chart per tile: deterministic candles from a seed, so each market has its own picture.
type Candle = { o: number; c: number; h: number; l: number }
function candles(seed: number, n: number, drift: number): Candle[] {
  let x = seed * 9301 + 49297
  const rnd = () => { x = (x * 9301 + 49297) % 233280; return x / 233280 }
  const out: Candle[] = []
  let p = 50
  for (let i = 0; i < n; i++) {
    const o = p
    const c = o + (rnd() - 0.5 + drift) * 9
    const h = Math.max(o, c) + rnd() * 4
    const l = Math.min(o, c) - rnd() * 4
    out.push({ o, c, h, l }); p = c
  }
  return out
}

function MiniCandles({ seed, drift, muted }: { seed: number; drift: number; muted?: boolean }) {
  const data = candles(seed, 8, drift)
  const w = 132, h = 64, gap = w / data.length, body = gap * 0.56
  const max = Math.max(...data.map((d) => d.h)), min = Math.min(...data.map((d) => d.l))
  const y = (v: number) => 2 + (1 - (v - min) / (max - min || 1)) * (h - 4)
  const UP = muted ? 'rgba(237,233,226,0.16)' : '#7FB896'
  const DOWN = muted ? 'rgba(237,233,226,0.10)' : '#D7766C'
  const id = `glow-${seed}`
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="h-[68px] w-full" aria-hidden>
      <defs>
        <filter id={id} x="-30%" y="-30%" width="160%" height="160%">
          <feGaussianBlur stdDeviation="3" result="b" />
          <feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge>
        </filter>
        <linearGradient id={`fade-${seed}`} x1="0" x2="1">
          <stop offset="0" stopColor="#fff" stopOpacity="0.35" /><stop offset="1" stopColor="#fff" stopOpacity="1" />
        </linearGradient>
        <mask id={`m-${seed}`}><rect width={w} height={h} fill={`url(#fade-${seed})`} /></mask>
      </defs>
      <g filter={muted ? undefined : `url(#${id})`} mask={`url(#m-${seed})`}>
        {data.map((d, i) => {
          const cx = gap * i + gap / 2
          const up = d.c >= d.o
          const col = up ? UP : DOWN
          const top = y(Math.max(d.o, d.c)), bot = y(Math.min(d.o, d.c))
          return (
            <g key={i}>
              <line x1={cx} x2={cx} y1={y(d.h)} y2={y(d.l)} stroke={col} strokeWidth="1.4" strokeLinecap="round" />
              <rect x={cx - body / 2} y={top} width={body} height={Math.max(1.5, bot - top)} rx="2" fill={col} />
            </g>
          )
        })}
      </g>
    </svg>
  )
}

function Tile({ m, onOpen }: { m: Market; onOpen: () => void }) {
  return (
    <button onClick={onOpen}
      className={`group relative flex min-h-[176px] flex-col justify-between overflow-hidden rounded-2xl border p-4 text-left transition-colors active:scale-[0.985]
        ${m.soon ? 'border-white/[0.05] bg-card/60' : 'border-white/[0.08] bg-card hover:border-accent/40'}`}>
      {!m.soon && <div className="pointer-events-none absolute -right-8 top-6 h-24 w-32 rounded-full bg-profit/10 blur-2xl" />}
      <div className="relative flex items-start justify-between">
        <span className={`text-[11.5px] font-medium ${m.soon ? 'text-muted/70' : 'text-muted'}`}>
          {m.soon ? 'Скоро' : m.count !== undefined ? pairs(m.count) : 'Рынок'}
        </span>
        {!m.soon && <span className="mt-1 h-1.5 w-1.5 rounded-full bg-profit" aria-label="открыт" />}
      </div>
      <MiniCandles seed={m.seed} drift={m.drift} muted={m.soon} />
      <div>
        <div className={`text-[22px] font-bold leading-none tracking-[-0.01em] ${m.soon ? 'text-ink/45' : 'text-ink'}`}>{m.code}</div>
        <div className={`mt-1.5 text-[12.5px] leading-snug ${m.soon ? 'text-muted/60' : 'text-muted'}`}>{m.title}</div>
      </div>
    </button>
  )
}

export default function HomePage() {
  const nav = useNavigate()
  const me = useMe()
  const assets = useQuery({ queryKey: ['assets', 60], queryFn: () => api<{ items: Asset[] }>('/market/assets?expiry=60&only_eligible=true') })
  const items = assets.data?.items ?? []
  const fut = useQuery({ queryKey: ['levels-pairs', 'futures'], queryFn: () => api<{ items: { open: boolean }[] }>('/markets/futures/pairs') })
  const fx = useQuery({ queryKey: ['levels-pairs', 'forex'], queryFn: () => api<{ items: { open: boolean }[] }>('/markets/forex/pairs') })
  const otc = items.filter((a) => a.is_otc && a.open).length
  const fin = items.filter((a) => !a.is_otc && a.open).length
  const markets: Market[] = [
    { code: 'OPTIONS', title: 'OTC рынок', to: '/signals/otc', count: assets.data ? otc : undefined, seed: 7, drift: 0.18 },
    { code: 'FIN', title: 'Официальные котировки', to: '/signals/official', count: assets.data ? fin : undefined, seed: 23, drift: 0.08 },
    { code: 'FOREX', title: 'Валютные пары', to: '/markets/forex', count: fx.data ? fx.data.items.filter((p) => p.open).length : undefined, seed: 41, drift: 0.05 },
    { code: 'FUTURES', title: 'Фьючерсы с плечом', to: '/markets/futures', count: fut.data ? fut.data.items.length : undefined, seed: 5, drift: -0.12 },
  ]
  const name = me.data?.first_name
  return (
    <div className="space-y-6">
      <div className="pt-2">
        <h1 className="text-[26px] font-bold leading-tight tracking-[-0.02em]">{name ? `${name}, выбери рынок` : 'Выбери рынок'}</h1>
        <p className="mt-1 text-[14px] text-muted">Откроется список пар и сигналы по ним.</p>
      </div>
      <div className="grid grid-cols-2 gap-3">
        {markets.map((m) => <Tile key={m.code} m={m} onOpen={() => { haptic('light'); nav(m.to) }} />)}
      </div>
      <div className="rounded-2xl border border-white/[0.06] bg-card p-4">
        <SignalStats />
      </div>
    </div>
  )
}
