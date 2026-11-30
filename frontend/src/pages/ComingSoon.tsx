// FUTURES and FOREX: interface preview only. No quotes, signals or execution are simulated here;
// the sections connect in an update once the broker API for these markets is integrated.
import { useQuery } from '@tanstack/react-query'
import { Clock, Globe2, LineChart } from 'lucide-react'
import { Card, Loading } from '../components/ui'
import { api } from '../lib/api'

type Status = { title: string; message: string; planned: string[] }

function Placeholder({ label, w = 'w-full' }: { label: string; w?: string }) {
  return (
    <div className={w}>
      <div className="mb-1 text-[11px] text-muted">{label}</div>
      <div className="h-10 rounded-xl border border-dashed border-line bg-card2/50" />
    </div>
  )
}

export function ComingSoon({ market }: { market: 'futures' | 'forex' }) {
  const q = useQuery({ queryKey: ['status', market], queryFn: () => api<Status>(`/${market}/status`) })
  const Icon = market === 'futures' ? LineChart : Globe2
  if (q.isLoading) return <Loading />
  const s = q.data ?? { title: market === 'futures' ? 'Futures — скоро' : 'Forex — скоро',
    message: 'Раздел появится в ближайшем обновлении BinoTrade.', planned: [] }
  return (
    <div className="space-y-3">
      <Card className="relative overflow-hidden">
        <div className="absolute -right-6 -top-6 h-28 w-28 rounded-full bg-accent/10 blur-2xl" />
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-accent-soft"><Icon className="h-6 w-6 text-accent" /></div>
          <div>
            <div className="text-[18px] font-bold">{s.title}</div>
            <div className="flex items-center gap-1 text-[12px] text-accent"><Clock className="h-3.5 w-3.5" /> В скором обновлении</div>
          </div>
        </div>
        <p className="mt-3 text-[14px] text-muted">{s.message}</p>
        {s.planned.length > 0 && (
          <ul className="mt-3 space-y-1.5">
            {s.planned.map((p) => (
              <li key={p} className="flex items-center gap-2 text-[13.5px]"><span className="h-1.5 w-1.5 rounded-full bg-accent" />{p}</li>
            ))}
          </ul>
        )}
      </Card>

      {/* static preview of the future screen; nothing here is live data */}
      <div className="pointer-events-none select-none space-y-3 opacity-40" aria-hidden>
        <div className="flex gap-2">{['Инструмент', 'Timeframe'].map((l) => <Placeholder key={l} label={l} />)}</div>
        <div className="h-40 rounded-xl2 border border-dashed border-line bg-card/50" />
        <div className="grid grid-cols-3 gap-2">
          <Placeholder label="Entry" /><Placeholder label="Stop Loss" /><Placeholder label="Take Profit" />
        </div>
        <div className="grid grid-cols-2 gap-2">
          <Placeholder label={market === 'futures' ? 'Размер позиции' : 'Объём, лот'} /><Placeholder label="Риск на сделку" />
        </div>
        <div className="h-11 rounded-xl bg-card2" />
      </div>
      <p className="text-center text-[11.5px] text-muted">Предпросмотр интерфейса. Котировки и сделки в разделе появятся после обновления.</p>
    </div>
  )
}
