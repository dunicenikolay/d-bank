import { useState, type FormEvent } from 'react'
import { ArrowUpRight, Search, Shield, UserRound, Users, Wallet } from 'lucide-react'
import { api, params, post, type Collection, type Customer, type User } from './api'
import { Empty, ErrorNote, initials, Loading, Modal, money, moneyInput, PageTitle, parseMoney, Status, useResource } from './ui'

type Action = 'block' | 'unblock' | 'limits'
const actionLabels = { block: 'Заблокировать клиента', unblock: 'Разблокировать клиента', limits: 'Изменить лимиты' }

export function Customers({ user, revision, updated }: { user: User; revision: number; updated: (message: string) => void }) {
  const [search, setSearch] = useState('')
  const [modal, setModal] = useState<{ action: Action; customer: Customer } | null>(null)
  const customers = useResource<Collection<Customer>>(`/customers${params({ search: search.trim() })}`, revision)

  return <>
    <PageTitle title="Клиенты" description="Поиск клиентов, управление доступом и лимитами" />
    <section className="panel filter-panel"><label>Поиск клиента<span className="input-icon"><Search size={18} /><input type="search" name="search" placeholder="Имя, логин или телефон" value={search} onChange={event => setSearch(event.target.value)} /></span></label></section>
    <ErrorNote error={customers.error} />
    {customers.loading && !customers.data ? <Loading /> : customers.data && (customers.data.items.length ?
      <div className="cards-grid customer-grid">{customers.data.items.map(customer => <article key={customer.login} className="panel customer-card" data-testid="customer-card" data-customer-login={customer.login}>
        <div className="customer-top"><span className="avatar avatar-large">{initials(customer.name)}</span><Status value={customer.blocked ? 'BLOCKED' : 'ACTIVE'} /></div>
        <h2>{customer.name}</h2><p>{customer.login} <span>·</span> {customer.phone || '—'}</p>
        <dl className="data-list"><div><dt>На перевод</dt><dd>{money(customer.single_limit)}</dd></div><div><dt>На день</dt><dd>{money(customer.daily_limit)}</dd></div></dl>
        <a className="btn btn-soft full-button" href={`#accounts?owner=${encodeURIComponent(customer.login)}`}><Wallet size={17} /> Счета клиента <ArrowUpRight size={16} /></a>
        {user.role === 'admin' && <div className="customer-actions">
          <button type="button" className={`text-button${customer.blocked ? '' : ' text-danger'}`} onClick={() => setModal({ action: customer.blocked ? 'unblock' : 'block', customer })}>{customer.blocked ? 'Разблокировать' : 'Заблокировать'}</button>
          <button type="button" className="text-button" onClick={() => setModal({ action: 'limits', customer })}><Shield size={16} /> Лимиты</button>
        </div>}
      </article>)}</div> : <section className="panel"><Empty icon={Users} title="Клиенты не найдены" /></section>)}
    {modal && <CustomerEditor {...modal} updated={updated} close={() => setModal(null)} />}
  </>
}

function CustomerEditor({ action, customer, close, updated }: { action: Action; customer: Customer; close: () => void; updated: (message: string) => void }) {
  const [single, setSingle] = useState(moneyInput(customer.single_limit))
  const [daily, setDaily] = useState(moneyInput(customer.daily_limit))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)

  async function submit(event: FormEvent) {
    event.preventDefault()
    const base = `/customers/${encodeURIComponent(customer.login)}`
    setBusy(true)
    setError(null)
    try {
      if (action === 'limits') {
        const single_limit = parseMoney(single)
        const daily_limit = parseMoney(daily)
        if (single_limit === null || daily_limit === null) throw new Error('Укажите лимиты в рублях, до двух знаков после запятой.')
        await api(`${base}/limits`, { method: 'PATCH', body: { single_limit, daily_limit } })
      } else {
        await post(`${base}/${action}`)
      }
      updated(action === 'limits' ? 'Лимиты клиента обновлены' : action === 'block' ? 'Клиент заблокирован' : 'Клиент разблокирован')
      close()
    } catch (error) {
      setError(error)
    } finally {
      setBusy(false)
    }
  }

  return <Modal title={actionLabels[action]} onClose={() => { if (!busy) close() }}>
    <form className="form-stack" onSubmit={submit}>
      <div className="customer-dialog-name"><span className="feature-icon"><UserRound size={20} /></span><span><strong>{customer.name}</strong><small>{customer.login}</small></span></div>
      {action === 'limits' && <><label>Лимит на перевод, ₽<input name="single_limit" required inputMode="decimal" value={single} onChange={event => setSingle(event.target.value)} /></label><label>Лимит на день, ₽<input name="daily_limit" required inputMode="decimal" value={daily} onChange={event => setDaily(event.target.value)} /></label></>}
      <ErrorNote error={error} />
      <div className="form-actions"><button type="button" className="btn btn-soft" disabled={busy} onClick={close}>Назад</button><button type="submit" className={`btn ${action === 'block' ? 'btn-danger' : 'btn-primary'}`} disabled={busy}>{action === 'limits' ? 'Сохранить лимиты' : actionLabels[action]}</button></div>
    </form>
  </Modal>
}
