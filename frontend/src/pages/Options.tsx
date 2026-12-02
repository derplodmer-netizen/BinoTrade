import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { AccountBar } from '../components/AccountBar'
import { type Asset, AssetPicker } from '../components/AssetPicker'
import { AutoTradeGuide, AutoTradePanel } from '../components/AutoTradePanel'
import { BrokerLink } from '../components/BrokerLink'
import { CandleChart, type CandleRow } from '../components/Chart'
import { BrandMark } from '../components/Brand'
import { SignalPanel, SignalStats } from '../components/SignalPanel'
import { Badge, Card, Disabled, ErrorState, Loading, SectionTitle, Segmented } from '../components/ui'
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
    <div className="grid grid-cols-2 gap-2.5">
      {options.map((e) => {
        const active = e === value
        const off = isDisabled(e)
        return (
          <button key={e} disabled={off} onClick={() => onChange(e)} aria-pressed={active}
            className={`h-12 rounded-[14px] text-[16px] font-bold transition disabled:opacity-30 ${active
              ? 'bg-accent-soft text-accent shadow-[inset_0_0_0_1.5px_rgba(91,146,255,0.9)]'
              : 'border border-white/[0.08] bg-card/80 text-ink/80 hover:text-ink'}`}>
            {expiryCode(e)}
          </button>
        )
      })}
    </div>
  )
}

export default function OptionsPage() {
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
      <Card tone="hero" className="space-y-4 p-5">
        <div className="flex items-center gap-3">
          <BrandMark size={40} />
          <div>
            <h1 className="text-[22px] font-extrabold leading-tight tracking-tight">Сигналы на опционы</h1>
            <p className="text-[13px] text-muted">Направление, время входа и закрытия. Сделку открываешь сам.</p>
          </div>
        </div>
        <SignalStats />
      </Card>
      {needLink && <BrokerLink compact />}

      <Segmented value={mode} onChange={setMode} options={[
        { value: 'signal', label: 'Сигналы' }, { value: 'auto', label: 'Автоторговля' }]} />
      {mode === 'auto' && <AccountBar me={m} />}
      {mode === 'auto' && <AutoTradeGuide />}

      <SectionTitle right={<span className="text-[11px] text-muted">выплата от {c.min_payout}%</span>}>Пара</SectionTitle>
      <AssetPicker expiry={exp} selected={assetId} onSelect={(id, a) => { setAssetId(id); setAsset(a ?? null) }} />
      {asset && assetId !== null && <AssetChart asset={asset} />}

      <SectionTitle>Время сделки</SectionTitle>
      <ExpiryGrid value={exp} onChange={setExpiry} options={c.expiries}
        isDisabled={(e) => (asset ? e < asset.min_expiry || e > asset.max_expiry : false)} />

      <SectionTitle>{mode === 'signal' ? 'Сигнал' : 'Автоторговля'}</SectionTitle>
      {mode === 'signal'
        ? <SignalPanel assetId={assetId} expiry={exp} enabled={c.signal_mode} cost={m.app.features.signal_token_cost} />
        : <AutoTradePanel cfg={c} assetId={assetId} expiry={exp} enabled={c.auto_trading} killSwitch={m.kill_switch} />}
    </div>
  )
}
