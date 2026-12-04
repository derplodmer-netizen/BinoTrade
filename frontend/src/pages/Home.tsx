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

type Market = { code: string; title: string; text: string; to: string; count?: number; soon?: boolean; spark: number[] }

// a small hand-drawn price line per tile, so each market has its own mark
function Spark({ points, muted }: { points: number[]; muted?: boolean }) {
  const w = 96, h = 36
  const max = Math.max(...points), min = Math.min(...points)
  const d = points.map((p, i) => `${i ? 'L' : 'M'}${(i / (points.length - 1)) * w},${h - ((p - min) / (max - min || 1)) * h}`).join(' ')
  return (
    <svg viewBox={`0 -2 ${w} ${h + 4}`} className="h-9 w-24" aria-hidden>
      <path d={d} fill="none" stroke={muted ? 'rgba(237,233,226,0.18)' : '#C9A86A'} strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

function Tile({ m, onOpen }: { m: Market; onOpen: () => void }) {
  return (
    <button onClick={onOpen}
      className={`group relative flex min-h-[176px] flex-col justify-between overflow-hidden rounded-2xl border p-4 text-left transition-colors active:scale-[0.985]
        ${m.soon ? 'border-white/[0.05] bg-card/60' : 'border-white/[0.08] bg-card hover:border-accent/40'}`}>
      <div className="flex items-start justify-between">
        <span className={`text-[11.5px] font-medium ${m.soon ? 'text-muted/70' : 'text-muted'}`}>
          {m.soon ? 'Скоро' : m.count !== undefined ? pairs(m.count) : 'Рынок'}
        </span>
        {!m.soon && <span className="mt-1 h-1.5 w-1.5 rounded-full bg-profit" aria-label="открыт" />}
      </div>
      <Spark points={m.spark} muted={m.soon} />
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
  const otc = items.filter((a) => a.is_otc && a.open).length
  const fin = items.filter((a) => !a.is_otc && a.open).length
  const markets: Market[] = [
    { code: 'OPTIONS', title: 'OTC рынок', text: '', to: '/signals/otc', count: assets.data ? otc : undefined, spark: [3, 4, 3.6, 5, 4.4, 6, 5.4, 7] },
    { code: 'FIN', title: 'Официальные котировки', text: '', to: '/signals/official', count: assets.data ? fin : undefined, spark: [5, 4.2, 4.8, 3.9, 5.6, 5.1, 6.4, 6] },
    { code: 'FOREX', title: 'Валютные пары', text: '', to: '/forex', soon: true, spark: [4, 4.6, 4.1, 4.9, 4.4, 5.2, 4.8, 5.4] },
    { code: 'FUTURES', title: 'Фьючерсы', text: '', to: '/futures', soon: true, spark: [6, 5.2, 5.6, 4.6, 5, 4.2, 4.6, 3.8] },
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
