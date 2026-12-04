import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { ChevronLeft } from 'lucide-react'
import { useNavigate, useParams } from 'react-router-dom'
import { AccountBar } from '../components/AccountBar'
import { type Asset, AssetPicker } from '../components/AssetPicker'
import { AutoTradeGuide, AutoTradePanel } from '../components/AutoTradePanel'
import { BrokerLink } from '../components/BrokerLink'
import { CandleChart, type CandleRow } from '../components/Chart'
import { SignalPanel } from '../components/SignalPanel'
import { Badge, Card, Disabled, ErrorState, Loading, SectionTitle, Tabs } from '../components/ui'
import { api } from '../lib/api'
import { price } from '../lib/format'
import { useConfig, useMe } from '../lib/hooks'

function AssetChart({ asset }: { asset: Asset }) {
  const q = useQuery({
    queryKey: ['candles', asset.asset_id],
    queryFn: () => api<{ candles: CandleRow[] }>(`/market/candles?asset_id=${asset.asset_id}&interval=1m&limit=90`),
    refetchInterval: 5000,
  })
  const last = q.data?.candles[q.data.candles.length - 1]
  return (
    <Card className="p-3">
      <div className="mb-2 flex items-center justify-between px-1">
        <div className="flex items-center gap-2">
          <span className="font-semibold">{asset.symbol}</span>
          <Badge className="bg-card2 text-muted">{asset.is_otc ? 'OTC' : 'OFFICIAL'}</Badge>
          <span className="text-[12px] text-muted">1m</span>
        </div>
        <div className="text-right">
          <div className="font-mono text-[15px] font-semibold">{last ? price(last[4]) : '—'}</div>
          <div className="text-[11px] text-profit">выплата {asset.payout ?? '—'}%</div>
        </div>
      </div>
      {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : <CandleChart candles={q.data?.candles ?? []} />}
    </Card>
  )
}

// Expiry picker in the Binodex notation: S15, S30, M1 ... M15.
const expiryCode = (sec: number) => (sec < 60 ? `S${sec}` : sec % 3600 === 0 ? `H${sec / 3600}` : sec % 60 === 0 ? `M${sec / 60}` : `S${sec}`)

function ExpiryGrid({ value, onChange, options, isDisabled }: {
  value: number; onChange: (v: number) => void; options: number[]; isDisabled: (v: number) => boolean
}) {
  return (
    <div className="grid grid-cols-2 gap-2">
      {options.map((e) => {
        const active = e === value
        const off = isDisabled(e)
        return (
          <button key={e} disabled={off} onClick={() => onChange(e)} aria-pressed={active}
            className={`h-11 rounded-xl text-[15px] font-semibold tabular-nums transition-colors disabled:opacity-25 ${active
              ? 'bg-accent-soft text-accent shadow-[inset_0_0_0_1px_rgba(201,168,106,0.7)]'
              : 'bg-card text-ink/75 shadow-[inset_0_0_0_1px_rgba(255,255,255,0.06)] hover:text-ink'}`}>
            {expiryCode(e)}
          </button>
        )
      })}
    </div>
  )
}

const MARKETS = {
  otc: { code: 'OPTIONS', title: 'OTC рынок' },
  official: { code: 'FIN', title: 'Официальные котировки' },
} as const

export default function OptionsPage() {
  const params = useParams()
  const navigate = useNavigate()
  const market: 'otc' | 'official' = params.market === 'official' ? 'official' : 'otc'
  const me = useMe()
  const cfg = useConfig()
  const [mode, setMode] = useState<'signal' | 'auto'>('signal')
  const [expiry, setExpiry] = useState<number | null>(null)
  const [assetId, setAssetId] = useState<number | null>(null)
  const [asset, setAsset] = useState<Asset | null>(null)

  useEffect(() => {
    if (cfg.data && expiry === null) setExpiry(cfg.data.default_expiry)
  }, [cfg.data, expiry])

  if (me.isLoading || cfg.isLoading) return <Loading />
  if (me.isError) return <ErrorState error={me.error} onRetry={() => me.refetch()} />
  if (cfg.isError) return <ErrorState error={cfg.error} onRetry={() => cfg.refetch()} />
  const m = me.data!
  const c = cfg.data!
  const exp = expiry ?? c.default_expiry

  if (m.app.mode === 'none') {
    return <Disabled title="Торговля недоступна" text="Брокер ещё не подключён к серверу BinoTrade. Обучение и профиль работают." />
  }
  const needLink = m.app.mode === 'binodex' && (!m.broker.linked || m.broker.status === 'relink_required')

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3 pt-1">
        <button onClick={() => navigate('/')} aria-label="К рынкам"
          className="flex h-9 w-9 items-center justify-center rounded-full bg-card2 text-muted shadow-[inset_0_0_0_1px_rgba(255,255,255,0.06)] hover:text-ink">
          <ChevronLeft className="h-5 w-5" />
        </button>
        <div>
          <div className="text-[20px] font-bold leading-none tracking-[-0.01em]">{MARKETS[market].code}</div>
          <div className="mt-1 text-[12.5px] text-muted">{MARKETS[market].title}</div>
        </div>
        <div className="ml-auto flex rounded-full bg-card p-[3px] shadow-[inset_0_0_0_1px_rgba(255,255,255,0.06)]">
          {(['otc', 'official'] as const).map((k) => (
            <button key={k} onClick={() => { setAssetId(null); setAsset(null); navigate(`/signals/${k}`) }}
              className={`h-7 rounded-full px-3 text-[12px] font-semibold transition-colors ${market === k ? 'bg-[#262524] text-ink' : 'text-muted'}`}>
              {MARKETS[k].code}
            </button>
          ))}
        </div>
      </div>
      {needLink && <BrokerLink compact />}

      <div className="pt-3">
        <Tabs value={mode} onChange={setMode} options={[
          { value: 'signal', label: 'Сигналы' }, { value: 'auto', label: 'Автоторговля' }]} />
      </div>
      {mode === 'auto' && <AccountBar me={m} />}
      {mode === 'auto' && <AutoTradeGuide />}

      <SectionTitle right={<span className="text-[12px] text-muted">выплата от {c.min_payout}%</span>}>Пара</SectionTitle>
      <AssetPicker key={market} market={market} expiry={exp} selected={assetId} onSelect={(id, a) => { setAssetId(id); setAsset(a ?? null) }} />
      {asset && assetId !== null && <AssetChart asset={asset} />}

      <SectionTitle>Время сделки</SectionTitle>
      <ExpiryGrid value={exp} onChange={setExpiry} options={c.expiries}
        isDisabled={(e) => (asset ? e < asset.min_expiry || e > asset.max_expiry : false)} />

      <SectionTitle>{mode === 'signal' ? 'Сигнал' : 'Автоторговля'}</SectionTitle>
      {mode === 'signal'
        ? <SignalPanel market={market} assetId={assetId} expiry={exp} enabled={c.signal_mode} cost={m.app.features.signal_token_cost} />
        : <AutoTradePanel cfg={c} assetId={assetId} expiry={exp} enabled={c.auto_trading} killSwitch={m.kill_switch} />}
    </div>
  )
}
