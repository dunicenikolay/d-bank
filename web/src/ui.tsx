import { useEffect, useRef, useState, type ReactNode } from 'react'
import { AlertCircle, ArrowDownLeft, ArrowLeftRight, ArrowUpRight, ChevronLeft, ChevronRight, Landmark, LoaderCircle, X, type LucideIcon } from 'lucide-react'
import { api, ApiError, type Account, type Transfer, type TransferStatus, type User } from './api'

const rubles = new Intl.NumberFormat('ru-RU', { currency: 'RUB', style: 'currency' })
const decimal = new Intl.NumberFormat('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
export const money = (kopeks: number) => rubles.format(kopeks / 100)
export const amountLabel = (kopeks: number) => decimal.format(kopeks / 100)
export const moneyInput = (kopeks: number) => String(kopeks / 100).replace('.', ',')
export function parseMoney(value: string) {
  const normalized = value.replace(/\s/g, '').replace(',', '.')
  if (!/^\d+(?:\.\d{1,2})?$/.test(normalized)) return null
  const [whole, fraction = ''] = normalized.split('.')
  const result = Number(whole) * 100 + Number(fraction.padEnd(2, '0'))
  return Number.isSafeInteger(result) ? result : null
}
export const shortDate = (value: string) => new Date(value).toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' })
export const fullDate = (value: string) => new Date(value).toLocaleString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' })

export const statuses: Record<TransferStatus, string> = {
  PENDING_CONFIRMATION: 'Ждёт подтверждения', RESERVED: 'Запланирован', COMPLETED: 'Выполнен',
  FAILED: 'Не выполнен', EXPIRED: 'Истёк', CANCELLED: 'Отменён', REJECTED: 'Отклонён',
}
export const accountStatuses = { ACTIVE: 'Активен', BLOCKED: 'Заблокирован', CLOSED: 'Закрыт' }
export const roles = { client: 'Клиент', operator: 'Оператор', admin: 'Администратор' }

export const initials = (name: string) => name.trim().split(/\s+/).slice(0, 2).map(word => word[0]).join('').toUpperCase()

export function useResource<T>(path: string | null, revision = 0, base = false) {
  const [entry, setEntry] = useState<{ path: string | null; data?: T; error?: unknown; loading: boolean }>({ path: null, loading: true })
  useEffect(() => {
    if (!path) return
    const controller = new AbortController()
    setEntry(previous => ({ path, data: previous.path === path ? previous.data : undefined, loading: true }))
    api<T>(path, { signal: controller.signal, base }).then(
      data => { if (!controller.signal.aborted) setEntry({ path, data, loading: false }) },
      error => { if (!controller.signal.aborted) setEntry(previous => ({ ...previous, error, loading: false })) },
    )
    return () => controller.abort()
  }, [path, revision, base])
  if (entry.path !== path) return { loading: Boolean(path), data: undefined, error: undefined }
  return entry
}

export function Brand({ light = false }: { light?: boolean }) {
  return <span className={`brand${light ? ' brand-light' : ''}`}>
    <svg aria-hidden="true" width="38" height="38" viewBox="0 0 48 48"><rect width="48" height="48" rx="14" fill="currentColor"/><path d="M12 14h13l11 10-11 10H12l11-10-11-10Z" className="brand-fold"/><path d="m12 14 11 10-11 10V14Z" className="brand-facet"/></svg>
    <span>D<span className="brand-hyphen">-</span>Bank</span>
  </span>
}

export function BalanceCard({ account, index = 0, wholeRubles = false }: { account: Account; index?: number; wholeRubles?: boolean }) {
  const available = wholeRubles ? Math.trunc(account.available / 100) * 100 : account.available
  return <article className={`balance-card balance-card-${index % 2}`} data-testid="account-card">
    <div className="card-art" aria-hidden="true"><i /><i /><i /><i /><i /></div>
    <div className="balance-card-top"><span><span className="card-icon"><Landmark size={17} /></span>{account.title}</span><span className="card-id">{account.id}</span></div>
    <div className="balance-card-bottom"><span>Доступный остаток</span><strong>{amountLabel(available)} <small>₽</small></strong></div>
  </article>
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null
  return <div className="error-note" role="alert">
    <AlertCircle size={19} aria-hidden="true" />
    <div>{error instanceof Error ? error.message : 'Операцию не удалось выполнить.'}
      {error instanceof ApiError && error.trace && <small>Trace ID <code>{error.trace}</code></small>}
    </div>
  </div>
}

export function Empty({ icon: Icon = ArrowLeftRight, title, children }: { icon?: LucideIcon; title: string; children?: ReactNode }) {
  return <div className="empty"><span className="empty-icon"><Icon size={22} aria-hidden="true" /></span><strong>{title}</strong>{children && <div>{children}</div>}</div>
}

export function Loading() {
  return <div className="loading" role="status"><LoaderCircle size={19} className="spinner" /> Загрузка…</div>
}

export function PageTitle({ title, description, children }: { title: string; description?: string; children?: ReactNode }) {
  return <header className="page-title"><div><h1>{title}</h1>{description && <p>{description}</p>}</div>{children}</header>
}

export function Status({ value }: { value: TransferStatus | Account['status'] }) {
  const state = value === 'COMPLETED' || value === 'ACTIVE' ? 'positive' : value === 'RESERVED' ? 'info' :
    value === 'PENDING_CONFIRMATION' ? 'warning' : value === 'FAILED' || value === 'REJECTED' || value === 'BLOCKED' ? 'negative' : 'neutral'
  return <span className={`status status-${state}`}><i aria-hidden="true" />{value in statuses ? statuses[value as TransferStatus] : accountStatuses[value as Account['status']]}</span>
}

export function Pager({ page, size, total, onPage }: { page: number; size: number; total: number; onPage: (page: number) => void }) {
  const last = Math.max(1, Math.ceil(total / size))
  if (last < 2 && page < 2) return null
  return <div className="pager">
    <span>Страница {page} из {last}</span><div>
      <button className="icon-btn" type="button" aria-label="Предыдущая страница" onClick={() => onPage(page - 1)} disabled={page <= 1}><ChevronLeft size={18} /></button>
      <button className="icon-btn" type="button" aria-label="Следующая страница" onClick={() => onPage(page + 1)} disabled={page >= last}><ChevronRight size={18} /></button>
    </div>
  </div>
}

export function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { dialog.current?.showModal() }, [])
  return <dialog ref={dialog} onCancel={event => { event.preventDefault(); onClose() }} aria-label={title} className="modal">
    <header className="modal-head"><h2>{title}</h2><button className="icon-btn" type="button" aria-label="Закрыть окно" onClick={onClose}><X size={20} /></button></header>
    {children}
  </dialog>
}

export function transferView(transfer: Transfer, accounts: Account[], user: User) {
  const ownSender = accounts.find(account => account.id === transfer.sender)
  const ownRecipient = accounts.find(account => account.id === transfer.recipient)
  const incoming = user.role === 'client' && !ownSender && Boolean(ownRecipient)
  const own = user.role === 'client' && Boolean(ownSender && ownRecipient)
  const direction = incoming ? 'incoming' : own ? 'internal' : 'outgoing'
  const title = incoming ? `Перевод от ${transfer.sender}` : own ? 'Между своими счетами' : `Перевод на ${transfer.recipient}`
  const note = own ? `${ownSender?.title} → ${ownRecipient?.title}` : `${transfer.sender} → ${transfer.recipient}`
  const Icon = incoming ? ArrowDownLeft : own ? ArrowLeftRight : ArrowUpRight
  return { direction, title, note, Icon, amount: `${incoming ? '+' : own ? '' : '−'}${money(transfer.amount)}` }
}

export function TransferList({ items, accounts, user, onSelect, showStatus = true }: {
  items: Transfer[]; accounts: Account[]; user: User; onSelect: (id: string) => void; showStatus?: boolean
}) {
  return <ul className="transactions">
    {items.map(item => {
      const view = transferView(item, accounts, user)
      return <li key={item.id}>
        <button type="button" className="transaction" onClick={() => onSelect(item.id)} data-testid="transaction-row" data-transfer-id={item.id}>
          <span className={`transaction-icon ${view.direction}`}><view.Icon size={20} aria-hidden="true" /></span>
          <span className="transaction-description"><strong>{view.title}</strong><small>{view.note} <span>·</span> {shortDate(item.created_at)}</small></span>
          {showStatus && <Status value={item.status} />}
          <span className={`transaction-amount ${view.direction}`}>{view.amount}</span>
          <ChevronRight className="transaction-chevron" size={17} aria-hidden="true" />
        </button>
      </li>
    })}
  </ul>
}
