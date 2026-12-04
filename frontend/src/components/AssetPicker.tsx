import { useQuery } from '@tanstack/react-query'
import { Radar } from 'lucide-react'
import { useState } from 'react'
import { api } from '../lib/api'
import { Badge, Empty, ErrorState, Skeleton } from './ui'

export type Asset = {
  asset_id: number
  symbol: string
  type: string
  is_otc: boolean
  payout: number | null
  open: boolean
  tradable: boolean
  reason: string | null
  min_expiry: number
  max_expiry: number
}

const REASONS: Record<string, string> = {
  payout: 'выплата ниже порога', closed: 'рынок закрыт', expiry: 'экспирация недоступна', not_otc: 'только сигналы',
  disabled: 'отключён', stale_catalog: 'каталог обновляется', account_disabled: 'отключён для аккаунта',
}

export function useAssets(expiry: number) {
  return useQuery({
    queryKey: ['assets', expiry],
    queryFn: () => api<{ items: Asset[]; min_payout: number }>(`/market/assets?expiry=${expiry}&only_eligible=true`),
    refetchInterval: 60_000,
  })
}

export function AssetPicker({ expiry, selected, onSelect, allowScanner = true, market }: {
  expiry: number
  selected: number | null            // null = scanner
  onSelect: (id: number | null, asset?: Asset) => void
  allowScanner?: boolean
  market?: 'otc' | 'official'        // opened from a home tile: the list is fixed to that market
}) {
  const [group, setGroup] = useState<'all' | 'otc' | 'official' | 'crypto'>(market ?? 'all')
  const q = useAssets(expiry)
  if (q.isLoading) return <Skeleton className="h-40" />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const items = (q.data?.items ?? []).filter((a) =>
    group === 'all' ? true : group === 'otc' ? a.is_otc : group === 'official' ? !a.is_otc : a.type === 'cryptocurrency')
  return (
    <div className="space-y-2.5">
      {!market && <div className="flex gap-1.5">
        {([['all', 'Все'], ['otc', 'OTC'], ['official', 'Биржевые'], ['crypto', 'Крипто']] as const).map(([v, l]) => (
          <button key={v} onClick={() => setGroup(v)}
            className={`h-8 rounded-full px-3.5 text-[13px] font-medium transition-colors ${group === v ? 'bg-ink text-bg' : 'bg-card text-muted shadow-[inset_0_0_0_1px_rgba(255,255,255,0.06)] hover:text-ink'}`}>
            {l}
          </button>
        ))}
      </div>}
      <div className="max-h-72 divide-y divide-white/[0.05] overflow-y-auto rounded-2xl border border-white/[0.06] bg-card">
        {allowScanner && (
          <button onClick={() => onSelect(null)} className={`relative flex w-full items-center gap-3 px-4 py-3 text-left transition-colors ${selected === null ? 'bg-accent-soft' : 'hover:bg-white/[0.02]'}`}>
            {selected === null && <span className="absolute inset-y-2 left-0 w-[3px] rounded-r bg-accent" />}
            <Radar className="h-[18px] w-[18px] text-accent" />
            <span className="flex-1">
              <span className="block text-[14.5px] font-semibold">Автовыбор пары</span>
              <span className="block text-[12px] text-muted">сканер найдёт лучшую выплату с сигналом</span>
            </span>
          </button>
        )}
        {items.length === 0 && <Empty title="Нет активов" text={`Нет инструментов с выплатой от ${q.data?.min_payout}%`} />}
        {items.map((a) => (
          <button
            key={a.asset_id}
            disabled={!a.payout}
            onClick={() => onSelect(a.asset_id, a)}
            className={`relative flex w-full items-center justify-between px-4 py-3 text-left transition-colors disabled:opacity-40 ${selected === a.asset_id ? 'bg-accent-soft' : 'hover:bg-white/[0.02]'}`}
          >
            {selected === a.asset_id && <span className="absolute inset-y-2 left-0 w-[3px] rounded-r bg-accent" />}
            <span className="flex items-center gap-2">
              <span className="text-[14.5px] font-semibold">{a.symbol.replace(/ OTC$/, '')}</span>
              {a.is_otc && !market && <Badge className="bg-white/[0.06] text-muted">OTC</Badge>}
            </span>
            <span className="text-right">
              <span className="text-[14.5px] font-semibold tabular-nums text-profit">{a.payout !== null ? `${a.payout}%` : '—'}</span>
              {!a.tradable && a.reason && <span className="block text-[10.5px] text-muted">{REASONS[a.reason] ?? a.reason}</span>}
            </span>
          </button>
        ))}
      </div>
    </div>
  )
}
