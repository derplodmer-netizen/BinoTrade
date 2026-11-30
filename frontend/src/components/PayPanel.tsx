// Deposit / withdraw through the official Binodex Pay SDK (Broker API doc: "Компоненты SDK", recommended;
// the iframe widget is switched off on 1 January 2027, so fallback="iframe" is only a safety net).
// The session comes from our backend (user token stays on the server). Browser events are hints only:
// a credited deposit is confirmed by the server via GET /broker/user/payments/:id before any bonus.
import * as PaySdk from '@binopartner/pay-sdk/elements'
import '@binopartner/pay-sdk/elements.css'
import { useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import { useApp } from '../store/app'

const Pay = PaySdk as any

export default function PayPanel({ mode, clientId, platformUrl, onClose }: {
  mode: 'deposit' | 'withdraw'; clientId?: string; platformUrl?: string; onClose: () => void
}) {
  const qc = useQueryClient()
  const showToast = useApp((s) => s.showToast)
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
  return (
    <Pay.Root
      key={mode}
      mode={mode}
      createSession={({ mode: m }: { mode: string }) => api('/broker/binodex/widget-session', { body: { mode: m } })}
      locale="ru"
      fallback="iframe"
      clientId={clientId}
      platformUrl={platformUrl}
      appearance={{ theme: 'dark', skin: 'black', variables: { 'color-accent': '#E0823D', 'radius-md': '12px' } }}
      onOpenChange={(open: boolean) => !open && onClose()}
      onEvent={onEvent}
    >
      {mode === 'deposit' ? <Pay.DepositForm /> : <Pay.WithdrawForm />}
    </Pay.Root>
  )
}
