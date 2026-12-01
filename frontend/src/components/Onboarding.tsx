// Referral-only access: shown instead of the app until the server confirms that the linked Binodex account
// was registered through the partner link. The decision is made only on the server (GET /users/me -> access).
import { CheckCircle2, ExternalLink, LifeBuoy, UserPlus } from 'lucide-react'
import type { Me } from '../lib/hooks'
import { openExternal, openTelegram } from '../lib/telegram'
import { BrokerLink } from './BrokerLink'
import { Button, Card, Notice } from './ui'

export function Onboarding({ me }: { me: Me }) {
  const a = me.access
  const linked = me.broker.linked
  return (
    <div className="space-y-3">
      <Card className="space-y-2">
        <div className="flex items-center gap-2 text-[17px] font-bold"><UserPlus className="h-5 w-5 text-accent" /> Доступ к {me.app.name}</div>
        <p className="text-[13.5px] text-muted">
          {me.app.name} доступен пользователям, зарегистрированным в Binodex по нашей ссылке. Это займёт пару минут.
        </p>
      </Card>

      <Card className="space-y-3">
        <div className="flex items-center gap-2 font-semibold">
          <span className="flex h-6 w-6 items-center justify-center rounded-full bg-accent text-[12px] font-bold text-black">1</span>
          Зарегистрируйся в Binodex по ссылке
        </div>
        {a.ref_link ? (
          <Button full onClick={() => openExternal(a.ref_link!)}><ExternalLink className="h-4 w-4" /> Регистрация в Binodex</Button>
        ) : (
          <Notice kind="warn">Ссылка регистрации ещё не настроена администратором.</Notice>
        )}
        <p className="text-[11.5px] text-muted">Новый e-mail можно также зарегистрировать прямо на шаге 2 — по коду из письма он тоже засчитается.</p>
      </Card>

      <div className="flex items-center gap-2 px-1 font-semibold">
        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-accent text-[12px] font-bold text-black">2</span>
        Подключи этот аккаунт
        {linked && a.reason !== 'not_partner' && <CheckCircle2 className="h-4 w-4 text-profit" />}
      </div>
      {a.reason === 'not_partner' && <Notice kind="danger">{a.message}</Notice>}
      <BrokerLink compact />

      <Button variant="ghost" full onClick={() => openTelegram(`https://t.me/${me.app.support.replace('@', '')}`)}>
        <LifeBuoy className="h-4 w-4" /> Поддержка
      </Button>
    </div>
  )
}
