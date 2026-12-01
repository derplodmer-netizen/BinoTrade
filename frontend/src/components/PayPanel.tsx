// Deposit / withdraw through the official Binodex Pay SDK (Broker API doc: "Компоненты SDK", recommended;
// the iframe widget is switched off on 1 January 2027, so fallback="iframe" is only a safety net).
// The session comes from our backend (user token stays on the server). Browser events are hints only:
// a credited deposit is confirmed by the server via GET /broker/user/payments/:id before any bonus.
import * as PaySdk from '@binopartner/pay-sdk/elements'
import '@binopartner/pay-sdk/elements.css'
import { useQueryClient } from '@tanstack/react-query'
import { Component, type ReactNode, useState } from 'react'
import { api, errorText } from '../lib/api'
import { openExternal } from '../lib/telegram'
import { useApp } from '../store/app'
import { Button, Notice } from './ui'

const Pay = PaySdk as any

// The Binodex cashier on its own site: always works, even when the embedded form cannot start
// (domain not in the client's origins, SDK error, Telegram webview limits).
export function cashierUrl(platformUrl: string | undefined, mode: 'deposit' | 'withdraw') {
  const base = (platformUrl || 'https://binodex.app').replace(/\/$/, '')
  return mode === 'deposit' ? `${base}/?deposit=crypto` : base
}

function Fallback({ mode, platformUrl, reason }: { mode: 'deposit' | 'withdraw'; platformUrl?: string; reason?: string }) {
  return (
    <div className="space-y-3 p-4">
      {reason && <Notice kind="warn">{reason}</Notice>}
      <Button full onClick={() => openExternal(cashierUrl(platformUrl, mode))}>
        {mode === 'deposit' ? 'Пополнить на сайте Binodex' : 'Вывести на сайте Binodex'}
      </Button>
      <p className="text-center text-[12px] text-muted">Войди в тот же аккаунт Binodex, что подключён к BinoTrade.</p>
    </div>
  )
}

class SdkBoundary extends Component<{ children: ReactNode; fallback: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() { return this.state.failed ? this.props.fallback : this.props.children }
}

export default function PayPanel({ mode, clientId, platformUrl, onClose }: {
  mode: 'deposit' | 'withdraw'; clientId?: string; platformUrl?: string; onClose: () => void
}) {
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
  const [failure, setFailure] = useState<string | null>(null)
  const createSession = async ({ mode: m }: { mode: string }) => {
    try {
      return await api('/broker/binodex/widget-session', { body: { mode: m } })
    } catch (e) {
      setFailure(errorText(e))
      throw e
    }
  }
  const onEvent = async (event: any) => {
    if (event?.type === 'deposit.credited' && typeof event.paymentId === 'number') {
      try {
        const r = await api<{ confirmed: boolean; tokens_credited: number }>('/broker/binodex/deposit-confirm', { body: { payment_id: event.paymentId } })
        if (r.confirmed) showToast(r.tokens_credited ? `Пополнение подтверждено, +${r.tokens_credited} ток.` : 'Пополнение подтверждено', 'ok')
      } catch {
        /* the deposit itself is fine; the bonus check can be retried later */
      }
      qc.invalidateQueries({ queryKey: ['balance'] })
      qc.invalidateQueries({ queryKey: ['me'] })
    }
    if (event?.type === 'withdrawal.status') qc.invalidateQueries({ queryKey: ['balance'] })
  }
  if (failure) return <Fallback mode={mode} platformUrl={platformUrl} reason={`Встроенная касса не открылась: ${failure}`} />
  return (
    <SdkBoundary fallback={<Fallback mode={mode} platformUrl={platformUrl} reason="Встроенная касса не открылась." />}>
    <Pay.Root
      key={mode}
      mode={mode}
      createSession={createSession}
      locale="ru"
      fallback="iframe"
      clientId={clientId}
      platformUrl={platformUrl}
      appearance={{ theme: 'dark', skin: 'black', variables: { 'color-accent': '#3D7BFF', 'radius-md': '12px' } }}
      onOpenChange={(open: boolean) => !open && onClose()}
      onEvent={onEvent}
    >
      {mode === 'deposit' ? <Pay.DepositForm /> : <Pay.WithdrawForm />}
    </Pay.Root>
    </SdkBoundary>
  )
}
