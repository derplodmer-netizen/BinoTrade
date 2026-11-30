import { useQuery } from '@tanstack/react-query'
import { Radar } from 'lucide-react'
import { useState } from 'react'
import { api } from '../lib/api'
import { Badge, Empty, ErrorState, Segmented, Skeleton } from './ui'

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

export function AssetPicker({ expiry, selected, onSelect, allowScanner = true }: {
  expiry: number
  selected: number | null            // null = scanner
  onSelect: (id: number | null, asset?: Asset) => void
  allowScanner?: boolean
}) {
  const [group, setGroup] = useState<'all' | 'otc' | 'official' | 'crypto'>('all')
  const q = useAssets(expiry)
  if (q.isLoading) return <Skeleton className="h-40" />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const items = (q.data?.items ?? []).filter((a) =>
    group === 'all' ? true : group === 'otc' ? a.is_otc : group === 'official' ? !a.is_otc : a.type === 'cryptocurrency')
  return (
    <div className="space-y-2">
      <Segmented value={group} onChange={setGroup} options={[
        { value: 'all', label: 'Все' }, { value: 'otc', label: 'OTC' }, { value: 'official', label: 'Official' },
        { value: 'crypto', label: 'Crypto' }]} />
      <div className="max-h-72 space-y-1 overflow-y-auto rounded-xl2 border border-line bg-card p-1">
        {allowScanner && (
          <button onClick={() => onSelect(null)} className={`flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left ${selected === null ? 'bg-accent-soft' : ''}`}>
            <span className="flex items-center gap-2 text-[14px] font-semibold"><Radar className="h-4 w-4 text-accent" /> Автоматический сканер</span>
            <span className="text-[12px] text-muted">лучшая выплата + сигнал</span>
          </button>
        )}
        {items.length === 0 && <Empty title="Нет активов" text={`Нет инструментов с выплатой от ${q.data?.min_payout}%`} />}
        {items.map((a) => (
          <button
            key={a.asset_id}
            disabled={!a.payout}
            onClick={() => onSelect(a.asset_id, a)}
            className={`flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left ${selected === a.asset_id ? 'bg-accent-soft' : ''}`}
          >
            <span className="flex items-center gap-2">
              <span className="text-[14px] font-semibold">{a.symbol}</span>
              <Badge className={a.is_otc ? 'bg-card2 text-muted' : 'bg-profit/10 text-profit'}>{a.is_otc ? 'OTC' : 'OFFICIAL'}</Badge>
            </span>
            <span className="text-right">
              <span className="font-mono text-[14px] font-semibold text-profit">{a.payout !== null ? `${a.payout}%` : '—'}</span>
              {!a.tradable && a.reason && <span className="block text-[10.5px] text-muted">{REASONS[a.reason] ?? a.reason}</span>}
            </span>
          </button>
        ))}
      </div>
    </div>
  )
}
