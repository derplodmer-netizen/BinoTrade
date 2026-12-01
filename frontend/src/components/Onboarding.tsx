// Referral-only access: shown instead of the app until the server confirms that the linked Binodex account
// was registered through the partner link. The decision is made only on the server (GET /users/me -> access).
import { Check, ExternalLink, LifeBuoy } from 'lucide-react'
import type { ReactNode } from 'react'
import type { Me } from '../lib/hooks'
import { openExternal, openTelegram } from '../lib/telegram'
import { BrokerLink } from './BrokerLink'
import { BrandMark } from './Brand'
import { Button, Notice } from './ui'

function Step({ n, done, active, title, children }: { n: number; done?: boolean; active?: boolean; title: string; children?: ReactNode }) {
  return (
    <li className="relative pl-12">
      <span className={`absolute left-0 top-0 flex h-8 w-8 items-center justify-center rounded-full text-[14px] font-extrabold
        ${done ? 'bg-profit text-[#04170D]' : active ? 'bg-accent text-[#1A0F05] shadow-glow' : 'bg-card2 text-muted ring-1 ring-line'}`}>
        {done ? <Check className="h-4 w-4" strokeWidth={3} /> : n}
      </span>
      <div className={`pt-1 text-[15px] font-bold ${active || done ? 'text-ink' : 'text-muted'}`}>{title}</div>
      {children && <div className="mt-3">{children}</div>}
    </li>
  )
}

export function Onboarding({ me }: { me: Me }) {
  const a = me.access
  const linked = me.broker.linked
  return (
    <div className="space-y-6 pt-2">
      <div className="edge rounded-xl2 bg-gradient-to-b from-card2 to-card p-5 shadow-lift">
        <BrandMark size={44} />
        <h1 className="mt-4 text-[24px] font-extrabold leading-tight tracking-tight">Откроем доступ к {me.app.name}</h1>
        <p className="mt-2 text-[14px] leading-relaxed text-muted">
          Приложение работает с аккаунтами Binodex, созданными по нашей ссылке. Два шага, около двух минут.
        </p>
      </div>

      <ol className="relative space-y-7 before:absolute before:bottom-4 before:left-4 before:top-8 before:w-px before:bg-line">
        <Step n={1} active={!linked} done={linked && a.reason !== 'not_partner'} title="Зарегистрируйся в Binodex">
          {a.ref_link ? (
            <Button full variant={linked ? 'secondary' : 'primary'} onClick={() => openExternal(a.ref_link!)}>
              <ExternalLink className="h-4 w-4" /> Открыть регистрацию
            </Button>
          ) : (
            <Notice kind="warn">Ссылка регистрации ещё не настроена.</Notice>
          )}
          <p className="mt-2 text-[12.5px] text-muted">Новый e-mail можно зарегистрировать и на следующем шаге — по коду из письма.</p>
        </Step>
        <Step n={2} active title="Подключи аккаунт к BinoTrade">
          {a.reason === 'not_partner' && <div className="mb-3"><Notice kind="danger">{a.message}</Notice></div>}
          <BrokerLink compact flat />
        </Step>
      </ol>

      <Button variant="ghost" full onClick={() => openTelegram(`https://t.me/${me.app.support.replace('@', '')}`)}>
        <LifeBuoy className="h-4 w-4" /> Написать в поддержку
      </Button>
    </div>
  )
}
