import { useState, type FormEvent } from 'react'
import { ArrowDownUp, ArrowRight, Bell, CalendarDays, ChevronRight, CircleCheck, Download, Ellipsis, History, LogOut, Mail, Plus, Search, Settings, Smartphone, Star, Trash2, Users, Wallet } from 'lucide-react'
import { ApiError, api, download, params, post, type Account, type Channel, type Collection, type Notice, type Template, type TemplateDraft, type Transfer, type User } from './api'
import { amountLabel, BalanceCard, Empty, ErrorNote, fullDate, initials, Loading, Modal, money, moneyInput, PageTitle, Pager, parseMoney, roles, Status, TransferList, useResource } from './ui'

type AccountsData = { data?: Collection<Account>; error?: unknown; loading: boolean }
type Update = (message: string) => void

export function Dashboard({ user, accounts, revision, onSelect, wholeRubles }: { user: User; accounts: AccountsData; revision: number; onSelect: (id: string) => void; wholeRubles: boolean }) {
  const client = user.role === 'client'
  const history = useResource<Collection<Transfer>>('/history?size=5', revision)
  const myAccounts = accounts.data?.items.filter(account => account.status !== 'CLOSED') ?? []
  const total = myAccounts.reduce((sum, account) => sum + account.available, 0)
  const name = user.name.trim().split(/\s+/)[0]

  return <>
    <PageTitle title={client ? `Добро пожаловать, ${name}!` : 'Обзор банка'} description={client ? 'Ваши счета и последние операции' : `Рабочее место · ${roles[user.role]}`}>
      <a href={client ? '#transfers' : '#customers'} className="btn btn-primary">{client ? <ArrowDownUp size={19} /> : <Users size={19} />}{client ? 'Новый перевод' : 'Клиенты банка'}</a>
    </PageTitle>
    {client ? <>
      <section className="dashboard-accounts" aria-label="Счета">
        <div className="section-heading"><div><h2>Мои счета</h2>{accounts.data && <span className="heading-count">{myAccounts.length}</span>}</div><a href="#accounts" className="text-button">Все счета <ChevronRight size={17} /></a></div>
        <ErrorNote error={accounts.error} />
        {accounts.loading && !accounts.data ? <Loading /> : <div className="cards-grid">
          {myAccounts.slice(0, 3).map((account, index) => <BalanceCard key={account.id} account={account} index={index} wholeRubles={wholeRubles} />)}
          {myAccounts.length < 3 && <a className="new-card" href="#accounts"><span><Plus size={22} /></span>Открыть счёт</a>}
        </div>}
      </section>
      <div className="dashboard-lower">
        <HistoryPreview history={history} user={user} accounts={accounts.data?.items ?? []} onSelect={onSelect} />
        <aside className="dashboard-side">
          <section className="panel total-panel"><span className="feature-icon"><Wallet size={21} /></span><div><h2>Всего доступно</h2><strong>{accounts.data ? <>{amountLabel(total)} <small>₽</small></> : '—'}</strong></div></section>
          <section className="panel shortcuts"><h2>Быстрые действия</h2>
            <a href="#templates"><span><Star size={18} /></span><strong>Шаблоны переводов</strong><ChevronRight size={17} /></a>
            <a href="#transfers"><span><CalendarDays size={18} /></span><strong>Проверить переводы</strong><ChevronRight size={17} /></a>
            <a href="#notifications"><span><Bell size={18} /></span><strong>Уведомления</strong><ChevronRight size={17} /></a>
          </section>
        </aside>
      </div>
    </> : <>
      <div className="cards-grid staff-shortcuts">
        <a href="#customers" className="panel staff-link"><span className="feature-icon"><Users size={22} /></span><strong>Клиенты</strong><small>Профили и лимиты</small><ArrowRight size={20} /></a>
        <a href="#accounts" className="panel staff-link"><span className="feature-icon"><Wallet size={22} /></span><strong>Счета</strong><small>Балансы и статусы</small><ArrowRight size={20} /></a>
        <a href="#transfers" className="panel staff-link"><span className="feature-icon"><ArrowDownUp size={22} /></span><strong>Переводы</strong><small>Поиск и детали</small><ArrowRight size={20} /></a>
      </div>
      <HistoryPreview history={history} user={user} accounts={[]} onSelect={onSelect} />
    </>}
  </>
}

function HistoryPreview({ history, user, accounts, onSelect }: {
  history: { data?: Collection<Transfer>; loading: boolean; error?: unknown }; user: User; accounts: Account[]; onSelect: (id: string) => void
}) {
  return <section className="panel history-preview">
    <div className="panel-head"><div><h2>Последние операции</h2><p>Проведённые переводы</p></div><a className="text-button" href="#history">Вся история <ChevronRight size={17} /></a></div>
    <ErrorNote error={history.error} />
    {history.loading && !history.data ? <Loading /> : history.data && (history.data.items.length ?
      <TransferList items={history.data.items} user={user} accounts={accounts} onSelect={onSelect} showStatus={false} /> :
      <Empty icon={History} title="Операций пока нет">Здесь появятся выполненные переводы.</Empty>)}
  </section>
}

export function Accounts({ user, accounts, revision, updated }: { user: User; accounts: AccountsData; revision: number; updated: Update }) {
  const client = user.role === 'client'
  const [owner, setOwner] = useState(() => new URLSearchParams(location.hash.split('?')[1]).get('owner') ?? '')
  const staffAccounts = useResource<Collection<Account>>(client ? null : `/accounts${params({ owner: owner.trim() })}`, revision)
  const items = client ? accounts : staffAccounts
  const [modal, setModal] = useState<{ action: 'open' | 'close' | 'block' | 'unblock'; account?: Account } | null>(null)
  const [title, setTitle] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const actionNames = { open: 'Открыть счёт', close: 'Закрыть счёт', block: 'Заблокировать счёт', unblock: 'Разблокировать счёт' }
  const actionDone = { open: 'Счёт открыт', close: 'Счёт закрыт', block: 'Счёт заблокирован', unblock: 'Счёт разблокирован' }

  function show(action: NonNullable<typeof modal>['action'], account?: Account) {
    setError(null)
    setTitle('')
    setModal({ action, account })
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!modal) return
    if (modal.action === 'open' && !title.trim()) {
      setError(new Error('Укажите название счёта.'))
      return
    }
    setError(null)
    setBusy(true)
    try {
      if (modal.action === 'open') await post('/accounts', { title: title.trim() })
      else await post(`/accounts/${encodeURIComponent(modal.account!.id)}/${modal.action}`)
      updated(actionDone[modal.action])
      setModal(null)
    } catch (error) {
      setError(error)
    } finally {
      setBusy(false)
    }
  }

  return <>
    <PageTitle title="Счета" description={client ? 'Доступные остатки, резервы и управление счетами' : 'Управление статусами счетов клиентов'}>
      {client && <button className="btn btn-primary" type="button" onClick={() => show('open')}><Plus size={19} /> Открыть счёт</button>}
    </PageTitle>
    {!client && <section className="panel filter-panel"><label>Логин владельца<span className="input-icon"><Search size={18} /><input type="search" name="owner" placeholder="Например, alice" value={owner} onChange={event => setOwner(event.target.value)} /></span></label></section>}
    <ErrorNote error={items.error} />
    {items.loading && !items.data ? <Loading /> : items.data && (items.data.items.length ? <div className="cards-grid account-grid">
      {items.data.items.map((account, index) => <section key={account.id} className="panel account-tile" data-testid="account-tile" data-account-id={account.id}>
        <BalanceCard account={account} index={index} />
        <div className="account-tile-body">
          <div className="account-status-line"><Status value={account.status} />{!client && <code>{account.owner}</code>}</div>
          <dl className="data-list"><div><dt>Баланс</dt><dd>{money(account.balance)}</dd></div><div><dt>В резерве</dt><dd>{money(account.reserved)}</dd></div></dl>
          {(client ? account.status === 'ACTIVE' : account.status !== 'CLOSED') && (client ?
            <button type="button" className="btn btn-outline full-button" onClick={() => show('close', account)}>Закрыть счёт</button> :
            <button type="button" className="btn btn-outline full-button" onClick={() => show(account.status === 'BLOCKED' ? 'unblock' : 'block', account)}>{actionNames[account.status === 'BLOCKED' ? 'unblock' : 'block']}</button>)}
        </div>
      </section>)}
    </div> : <section className="panel"><Empty icon={Wallet} title="Счета не найдены">{client && 'Откройте счёт, чтобы пользоваться переводами.'}</Empty></section>)}
    {modal && <Modal title={actionNames[modal.action]} onClose={() => { if (!busy) setModal(null) }}>
      <form className="form-stack" onSubmit={submit}>
        {modal.action === 'open' ? <label>Название счёта<input name="title" autoFocus required value={title} onChange={event => setTitle(event.target.value)} placeholder="Например, На поездку" /></label> :
          <p className="modal-copy">{modal.account?.title} · {modal.account?.id}{modal.action === 'close' && <small>Закрыть можно счёт с нулевым балансом и без резервов.</small>}</p>}
        <ErrorNote error={error} />
        <div className="form-actions"><button type="button" className="btn btn-soft" disabled={busy} onClick={() => setModal(null)}>Назад</button><button type="submit" className={`btn ${modal.action === 'close' || modal.action === 'block' ? 'btn-danger' : 'btn-primary'}`} disabled={busy}>{actionNames[modal.action]}</button></div>
      </form>
    </Modal>}
  </>
}

const historyInitial = { q: '', status: '', from_date: '', to_date: '', min_amount: '', max_amount: '', sort: 'newest' }

export function HistoryPage({ user, accounts, revision, onSelect, version }: { user: User; accounts: Account[]; revision: number; onSelect: (id: string) => void; version?: string }) {
  const [draft, setDraft] = useState(historyInitial)
  const [filters, setFilters] = useState({})
  const [page, setPage] = useState(1)
  const [busy, setBusy] = useState(false)
  const [filterError, setFilterError] = useState<unknown>(null)
  const [exportError, setExportError] = useState<unknown>(null)
  const [retry, setRetry] = useState(0)
  const size = 10
  const history = useResource<Collection<Transfer>>(`/history${params({ ...filters, page, size })}`, revision + retry)

  function setField(key: keyof typeof historyInitial, value: string) {
    setDraft(previous => ({ ...previous, [key]: value }))
  }

  function apply(event: FormEvent) {
    event.preventDefault()
    const min = draft.min_amount ? parseMoney(draft.min_amount) : undefined
    const max = draft.max_amount ? parseMoney(draft.max_amount) : undefined
    if (min === null || max === null || (min !== undefined && max !== undefined && min > max)) {
      setFilterError(new Error('Проверьте диапазон сумм. Укажите рубли и до двух знаков после запятой.'))
      return
    }
    setFilterError(null)
    if (version !== 'ui') setPage(1)
    setFilters({ ...draft, q: draft.q.trim(), min_amount: min, max_amount: max })
  }

  function reset() {
    setDraft(historyInitial)
    setFilters({})
    setPage(1)
    setFilterError(null)
  }

  async function exportHistory() {
    setBusy(true)
    setExportError(null)
    try {
      await download(`/history.csv${params(filters)}`, 'D-Bank-history.csv')
    } catch (error) {
      setExportError(error)
    } finally {
      setBusy(false)
    }
  }

  return <>
    <PageTitle title="История операций" description="Проведённые переводы, поиск по операциям и выгрузка">
      <button className="btn btn-outline" type="button" disabled={busy} onClick={() => void exportHistory()}><Download size={18} /> Скачать CSV</button>
    </PageTitle>
    <ErrorNote error={exportError} />
    <form className={`panel history-filters${version === 'web' ? ' history-filters-wide' : ''}`} aria-label="Фильтры истории" onSubmit={apply}>
      <div className="filter-fields">
        <label className="history-search">Поиск<span className="input-icon"><Search size={17} /><input type="search" name="q" placeholder="ID перевода или счёт получателя" value={draft.q} onChange={event => setField('q', event.target.value)} /></span></label>
        <label>Статус<select name="status" value={draft.status} onChange={event => setField('status', event.target.value)}><option value="">Все статусы</option><option value="COMPLETED">Выполнен</option></select></label>
        <label>Сортировка<select name="sort" value={draft.sort} onChange={event => setField('sort', event.target.value)}><option value="newest">Сначала новые</option><option value="oldest">Сначала старые</option></select></label>
        <label>Дата с<input type="date" name="from_date" max={draft.to_date || undefined} value={draft.from_date} onChange={event => setField('from_date', event.target.value)} /></label>
        <label>Дата по<input type="date" name="to_date" min={draft.from_date || undefined} value={draft.to_date} onChange={event => setField('to_date', event.target.value)} /></label>
        <label>Сумма от, ₽<input inputMode="decimal" name="min_amount" placeholder="0,00" value={draft.min_amount} onChange={event => setField('min_amount', event.target.value)} /></label>
        <label>Сумма до, ₽<input inputMode="decimal" name="max_amount" placeholder="0,00" value={draft.max_amount} onChange={event => setField('max_amount', event.target.value)} /></label>
      </div>
      <ErrorNote error={filterError} />
      <div className="form-actions"><button type="button" className="btn btn-soft" onClick={reset}>Сбросить</button><button type="submit" className="btn btn-primary">Применить фильтры</button></div>
    </form>
    <section className="panel history-panel">
      <div className="panel-head"><div><h2>Операции</h2>{history.data && <p>Найдено: {history.data.total}</p>}</div></div>
      <ErrorNote error={history.error} />
      {history.error instanceof ApiError && history.error.status === 503 && <div className="panel-head"><button type="button" className="btn btn-soft" onClick={() => setRetry(previous => previous + 1)}>Повторить</button></div>}
      {history.loading && !history.data ? <Loading /> : history.data && (history.data.items.length ? <TransferList items={history.data.items} user={user} accounts={accounts} onSelect={onSelect} /> : <Empty icon={History} title="Операции не найдены" />)}
      {history.data && <Pager page={page} size={size} total={history.data.total} onPage={setPage} />}
    </section>
  </>
}

export function Templates({ revision, updated, onUse, version }: { revision: number; updated: Update; onUse: (template: Template) => void; version?: string }) {
  const [favorite, setFavorite] = useState(false)
  const [search, setSearch] = useState('')
  const [sort, setSort] = useState('newest')
  const [page, setPage] = useState(1)
  const [editor, setEditor] = useState<Template | 'new' | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [working, setWorking] = useState('')
  const size = 9
  const displayAllFavorites = version === 'rc4' || version === 'rc5'
  const templates = useResource<Collection<Template>>(`/templates${params({ q: search.trim(), favorite: favorite && !displayAllFavorites ? true : undefined, sort, page, size })}`, revision)

  async function toggle(item: Template) {
    setError(null)
    setWorking(item.id)
    try {
      const { id, ...fields } = item
      await api(`/templates/${encodeURIComponent(id)}`, { method: 'PUT', body: { ...fields, favorite: !item.favorite } })
      if (favorite && item.favorite && templates.data?.items.length === 1 && page > 1) setPage(page - 1)
      updated(item.favorite ? 'Шаблон убран из избранных' : 'Шаблон добавлен в избранные')
    } catch (error) {
      setError(error)
    } finally {
      setWorking('')
    }
  }

  return <>
    <PageTitle title="Шаблоны" description="Сохранённые реквизиты для регулярных переводов">
      <button className="btn btn-primary" type="button" onClick={() => setEditor('new')}><Plus size={19} /> Создать шаблон</button>
    </PageTitle>
    <div className="tabs" aria-label="Виды шаблонов"><button type="button" className={!favorite ? 'selected' : ''} aria-pressed={!favorite} onClick={() => { setFavorite(false); setPage(1) }}>Все шаблоны</button><button type="button" className={favorite ? 'selected' : ''} aria-pressed={favorite} onClick={() => { setFavorite(true); setPage(1) }}><Star size={17} /> Избранные</button></div>
    <section className="panel filter-panel template-filters">
      <label>Поиск<span className="input-icon"><Search size={18} /><input type="search" name="q" placeholder="Название шаблона" value={search} onChange={event => { setSearch(event.target.value); setPage(1) }} /></span></label>
      <label>Сортировка<select name="sort" value={sort} onChange={event => { setSort(event.target.value); setPage(1) }}><option value="newest">Сначала новые</option><option value="name">По названию</option></select></label>
    </section>
    <ErrorNote error={error || templates.error} />
    {templates.loading && !templates.data ? <Loading /> : templates.data && (templates.data.items.length ? <>
      <div className="cards-grid template-grid">{templates.data.items.map(item => <article key={item.id} className="panel template-card" data-testid="template-card" data-template-id={item.id}>
        <div className="template-card-top"><span className="feature-icon"><ArrowDownUp size={21} /></span><div>
          <button type="button" className={`icon-btn favorite-btn ${item.favorite ? 'is-favorite' : ''}`} aria-pressed={item.favorite} aria-label={item.favorite ? 'Убрать из избранных' : 'Добавить в избранные'} disabled={Boolean(working)} onClick={() => void toggle(item)}><Star size={19} /></button>
          <button type="button" className="icon-btn" aria-label={`Редактировать шаблон «${item.name}»`} onClick={() => setEditor(item)}><Ellipsis size={22} /></button>
        </div></div>
        <h2>{item.name}</h2><p>{item.recipient}</p><strong className="template-amount">{money(item.amount)}</strong>
        <button type="button" className="btn btn-soft" onClick={() => onUse(item)}>Перевести <ArrowRight size={16} /></button>
      </article>)}</div>
      <Pager page={page} size={size} total={templates.data.total} onPage={setPage} />
    </> : <section className="panel"><Empty icon={Star} title={favorite ? 'Нет избранных шаблонов' : 'Шаблоны не найдены'}>{favorite ? 'Отметьте нужный шаблон звёздочкой.' : 'Создайте шаблон или измените поиск.'}</Empty></section>)}
    {editor && <TemplateEditor item={editor === 'new' ? null : editor} close={() => setEditor(null)} updated={message => {
      if (message === 'Шаблон удалён' && templates.data?.items.length === 1 && page > 1) setPage(page - 1)
      updated(message)
    }} />}
  </>
}

function TemplateEditor({ item, close, updated }: { item: Template | null; close: () => void; updated: Update }) {
  const [name, setName] = useState(item?.name ?? '')
  const [recipient, setRecipient] = useState(item?.recipient ?? '')
  const [amount, setAmount] = useState(item ? moneyInput(item.amount) : '')
  const [favorite, setFavorite] = useState(item?.favorite ?? false)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)

  async function save(event: FormEvent) {
    event.preventDefault()
    const kopeks = parseMoney(amount)
    if (!name.trim() || !recipient.trim() || !kopeks) {
      setError(new Error('Укажите название, получателя и положительную сумму в рублях.'))
      return
    }
    setBusy(true)
    setError(null)
    try {
      const draft: TemplateDraft = { name: name.trim(), recipient: recipient.trim(), amount: kopeks, favorite }
      if (item) await api(`/templates/${encodeURIComponent(item.id)}`, { method: 'PUT', body: { ...draft, version: item.version } })
      else await post('/templates', draft)
      updated(item ? 'Шаблон обновлён' : 'Шаблон создан')
      close()
    } catch (error) {
      setError(error)
    } finally {
      setBusy(false)
    }
  }

  async function remove() {
    if (!item) return
    setBusy(true)
    setError(null)
    try {
      await api(`/templates/${encodeURIComponent(item.id)}`, { method: 'DELETE' })
      updated('Шаблон удалён')
      close()
    } catch (error) {
      setError(error)
    } finally {
      setBusy(false)
    }
  }

  return <Modal title={deleting ? 'Удалить шаблон?' : item ? 'Редактировать шаблон' : 'Новый шаблон'} onClose={() => { if (!busy) close() }}>
    {deleting ? <><p className="modal-copy">Шаблон «{item?.name}» будет удалён.</p><ErrorNote error={error} /><div className="form-actions"><button type="button" className="btn btn-soft" disabled={busy} onClick={() => setDeleting(false)}>Назад</button><button type="button" className="btn btn-danger" disabled={busy} onClick={() => void remove()}>Удалить</button></div></> :
      <form className="form-stack" onSubmit={save}>
        <label>Название шаблона<input name="name" required placeholder="Например, На поездку" value={name} onChange={event => setName(event.target.value)} /></label>
        <label>Счёт или телефон получателя<input name="recipient" required placeholder="Например, B или +79000000002" value={recipient} onChange={event => setRecipient(event.target.value)} /></label>
        <label>Сумма, ₽<input name="amount" required inputMode="decimal" placeholder="0,00" value={amount} onChange={event => setAmount(event.target.value)} /></label>
        <label className="check-label"><input type="checkbox" name="favorite" checked={favorite} onChange={event => setFavorite(event.target.checked)} /> Добавить в избранные</label>
        <ErrorNote error={error} />
        <div className="form-actions">{item && <button type="button" className="text-button text-danger" disabled={busy} onClick={() => { setError(null); setDeleting(true) }}><Trash2 size={17} /> Удалить</button>}<button type="submit" className="btn btn-primary" disabled={busy}>Сохранить шаблон</button></div>
      </form>}
  </Modal>
}

export function Notifications({ revision, onSelect }: { revision: number; onSelect: (id: string) => void }) {
  const notices = useResource<Collection<Notice>>('/notifications', revision)
  return <>
    <PageTitle title="Уведомления" description="Сообщения банка о выполненных и отменённых переводах">
      <a className="btn btn-outline" href="#settings"><Settings size={19} /> Настроить</a>
    </PageTitle>
    <section className="panel notification-panel"><ErrorNote error={notices.error} />
      {notices.loading && !notices.data ? <Loading /> : notices.data && (notices.data.items.length ? <ul className="transactions">
        {notices.data.items.map(notice => <li key={notice.id} data-testid="notification"><button className="transaction" type="button" onClick={() => onSelect(notice.transfer_id)}>
          <span className="transaction-icon internal">{notice.channel === 'email' ? <Mail size={20} /> : <Smartphone size={20} />}</span>
          <span className="transaction-description"><strong>{notice.message}</strong><small>{notice.channel === 'email' ? 'Email' : 'SMS'} · {fullDate(notice.created_at)}</small></span><ChevronRight size={18} />
        </button></li>)}
      </ul> : <Empty icon={Bell} title="Новых уведомлений нет">Сообщения о переводах появятся здесь.</Empty>)}
    </section>
  </>
}

export function SettingsPage({ user, updated, onLogout }: { user: User; updated: Update; onLogout: () => void }) {
  const [draftChannels, setDraftChannels] = useState<Channel[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const channels = draftChannels ?? user.channels ?? []

  function toggle(channel: Channel) {
    setDraftChannels(channels.includes(channel) ? channels.filter(value => value !== channel) : [...channels, channel])
  }

  async function save(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const result = await api<User>('/me', { method: 'PATCH', body: { channels } })
      setDraftChannels(result.channels)
      updated('Настройки уведомлений сохранены')
    } catch (error) {
      setError(error)
    } finally {
      setBusy(false)
    }
  }

  return <>
    <PageTitle title="Настройки" description="Профиль и способы получения уведомлений" />
    <div className="settings-grid">
      <section className="panel form-panel">
        <div className="form-panel-title"><span className="avatar avatar-large">{initials(user.name)}</span><div><h2>{user.name}</h2><p>{roles[user.role]}</p></div></div>
        <dl className="data-list"><div><dt>Логин</dt><dd>{user.login}</dd></div><div><dt>Телефон</dt><dd>{user.phone || '—'}</dd></div><div><dt>Роль</dt><dd>{roles[user.role]}</dd></div></dl>
        <button className="btn btn-outline" type="button" onClick={onLogout}><LogOut size={18} /> Выйти из аккаунта</button>
      </section>
      {user.role === 'client' && <section className="panel form-panel">
        <div className="form-panel-title"><span className="feature-icon"><Bell size={23} /></span><div><h2>Каналы уведомлений</h2><p>Выберите, как банк будет отправлять сообщения</p></div></div>
        <form className="form-stack" onSubmit={save}>
          <label className="check-label settings-channel"><Mail size={23} /><span><strong>Email</strong><small>Письма об операциях</small></span><input type="checkbox" name="email" checked={channels.includes('email')} onChange={() => toggle('email')} /></label>
          <label className="check-label settings-channel"><Smartphone size={23} /><span><strong>SMS</strong><small>Сообщения на телефон</small></span><input type="checkbox" name="sms" checked={channels.includes('sms')} onChange={() => toggle('sms')} /></label>
          <ErrorNote error={error} />
          <button className="btn btn-primary" type="submit" disabled={busy}><CircleCheck size={18} /> Сохранить настройки</button>
        </form>
      </section>}
    </div>
  </>
}
