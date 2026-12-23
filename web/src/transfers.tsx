import { useEffect, useState, type FormEvent } from 'react'
import { ArrowDownUp, ArrowLeft, ArrowLeftRight, ArrowRight, ArrowUpRight, CalendarClock, CalendarDays, CheckCircle2, Clock3, Download, KeyRound, Search, ShieldCheck, Wallet } from 'lucide-react'
import { api, download, params, post, type Account, type Collection, type Quote, type Template, type Transfer, type TransferDraft, type User } from './api'
import { Empty, ErrorNote, fullDate, Loading, Modal, money, moneyInput, PageTitle, Pager, parseMoney, Status, statuses, TransferList, useResource } from './ui'

type TransferProps = {
  user: User; accounts: Account[]; revision: number; onSelect: (id: string) => void; updated: (message: string) => void
  template: Template | null; clearTemplate: () => void; accountsLoading: boolean
}

export function Transfers(props: TransferProps) {
  const { user, accounts, revision, onSelect, template } = props
  const client = user.role === 'client'
  const [view, setView] = useState<'new' | 'scheduled' | 'all'>(client ? 'new' : 'all')
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [page, setPage] = useState(1)
  const size = 10
  const list = useResource<Collection<Transfer>>(view === 'new' ? null : `/transfers${params({ q: search.trim(), status: view === 'scheduled' ? 'RESERVED' : status, page, size })}`, revision)

  useEffect(() => {
    if (template) setView('new')
  }, [template])

  function navigate(next: typeof view) {
    setView(next)
    setPage(1)
  }

  return <>
    <PageTitle title="Переводы" description={client ? 'Переводы между своими счетами, по номеру счёта или телефона' : 'Состояние и детали переводов клиентов'} />
    <div className="tabs" aria-label="Виды переводов">
      {client && <button className={view === 'new' ? 'selected' : ''} type="button" aria-pressed={view === 'new'} onClick={() => navigate('new')}>Новый перевод</button>}
      <button className={view === 'scheduled' ? 'selected' : ''} type="button" aria-pressed={view === 'scheduled'} onClick={() => navigate('scheduled')}>Запланированные</button>
      <button className={view === 'all' ? 'selected' : ''} type="button" aria-pressed={view === 'all'} onClick={() => navigate('all')}>Все переводы</button>
    </div>
    {view === 'new' ? <TransferForm {...props} /> : <section className="panel" aria-label={view === 'scheduled' ? 'Запланированные переводы' : 'Список переводов'}>
      <div className="panel-head"><div><h2>{view === 'scheduled' ? 'Запланированные переводы' : 'Все переводы'}</h2><p>{view === 'scheduled' ? 'Переводы в ожидании даты исполнения' : 'Переводы с любым статусом, включая неподтверждённые'}</p></div></div>
      <div className="panel-filters">
        <label>Поиск<span className="input-icon"><Search size={18} /><input type="search" name="q" placeholder="ID перевода или счёт получателя" value={search} onChange={event => { setSearch(event.target.value); setPage(1) }} /></span></label>
        {view === 'all' && <label>Статус<select name="status" value={status} onChange={event => { setStatus(event.target.value); setPage(1) }}><option value="">Все статусы</option>{Object.entries(statuses).map(([key, title]) => <option key={key} value={key}>{title}</option>)}</select></label>}
      </div>
      <ErrorNote error={list.error} />
      {list.loading && !list.data ? <Loading /> : list.data && (list.data.items.length ?
        <TransferList items={list.data.items} user={user} accounts={accounts} onSelect={onSelect} /> :
        <Empty icon={view === 'scheduled' ? CalendarClock : ArrowLeftRight} title={view === 'scheduled' ? 'Нет запланированных переводов' : 'Переводы не найдены'} />)}
      {list.data && <Pager page={page} size={size} total={list.data.total} onPage={setPage} />}
    </section>}
  </>
}

function TransferForm({ accounts, accountsLoading, onSelect, updated, template, clearTemplate }: TransferProps) {
  const [sender, setSender] = useState('')
  const [recipient, setRecipient] = useState(template?.recipient ?? '')
  const [amount, setAmount] = useState(template ? moneyInput(template.amount) : '')
  const [useOwn, setUseOwn] = useState(false)
  const [schedule, setSchedule] = useState(false)
  const [scheduledAt, setScheduledAt] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [lastRequest, setLastRequest] = useState<{ draft: string; key: string } | null>(null)
  const [review, setReview] = useState<{ draft: TransferDraft; quote: Quote; key: string } | null>(null)
  const active = accounts.filter(account => account.status === 'ACTIVE')
  const chosenSender = active.find(account => account.id === sender) ?? active[0]
  const ownRecipients = active.filter(account => account.id !== chosenSender?.id)
  const effectiveRecipient = useOwn && !ownRecipients.some(account => account.id === recipient) ? '' : recipient

  useEffect(() => {
    if (!template) return
    setRecipient(template.recipient)
    setAmount(moneyInput(template.amount))
    setUseOwn(false)
    setReview(null)
    clearTemplate()
  }, [template, clearTemplate])

  async function getQuote(event: FormEvent) {
    event.preventDefault()
    const value = parseMoney(amount)
    if (!value) {
      setError(new Error('Укажите положительную сумму в рублях, до двух знаков после запятой.'))
      return
    }
    const date = schedule ? new Date(scheduledAt) : null
    if (date && Number.isNaN(date.getTime())) {
      setError(new Error('Укажите дату и время перевода.'))
      return
    }
    if (!chosenSender || !effectiveRecipient.trim()) return
    const draft: TransferDraft = { sender: chosenSender.id, recipient: effectiveRecipient.trim(), amount: value, scheduled_at: date?.toISOString() ?? null }
    setError(null)
    setBusy(true)
    try {
      const quote = await post<Quote>('/transfers/quote', draft)
      const serialized = JSON.stringify(draft)
      const key = lastRequest?.draft === serialized ? lastRequest.key : crypto.randomUUID()
      setLastRequest({ draft: serialized, key })
      setReview({ draft, quote, key })
    } catch (error) {
      setError(error)
    } finally {
      setBusy(false)
    }
  }

  async function createTransfer() {
    if (!review) return
    setError(null)
    setBusy(true)
    try {
      const transfer = await post<Transfer>('/transfers', review.draft, { 'Idempotency-Key': review.key })
      setReview(null)
      setLastRequest(null)
      setAmount('')
      setRecipient('')
      setSchedule(false)
      setScheduledAt('')
      updated(transfer.status === 'PENDING_CONFIRMATION' ? 'Перевод ожидает подтверждения' : 'Перевод создан')
      onSelect(transfer.id)
    } catch (error) {
      setError(error)
    } finally {
      setBusy(false)
    }
  }

  function setRecipientType(own: boolean) {
    setUseOwn(own)
    setRecipient('')
  }

  return <div className="form-grid">
    <section className="panel form-panel">
      <div className="form-panel-title"><span className="feature-icon">{review ? <ShieldCheck size={23} /> : <ArrowDownUp size={23} />}</span><div><h2>{review ? 'Проверьте перевод' : 'Данные перевода'}</h2><p>{review ? 'Комиссия уже рассчитана' : 'Укажите счёт, получателя и сумму'}</p></div></div>
      {review ? <>
        <dl className="data-list quote-lines">
          <div><dt>Счёт списания</dt><dd>{accounts.find(account => account.id === review.draft.sender)?.title ?? review.draft.sender}</dd></div>
          <div><dt>Получатель</dt><dd>{review.quote.name} · {review.quote.recipient}</dd></div>
          <div><dt>Сумма перевода</dt><dd>{money(review.quote.amount)}</dd></div>
          <div><dt>Комиссия</dt><dd>{money(review.quote.fee)}</dd></div>
          {review.draft.scheduled_at && <div><dt>Дата исполнения</dt><dd>{fullDate(review.draft.scheduled_at)}</dd></div>}
          <div className="data-total"><dt>Всего к списанию</dt><dd>{money(review.quote.total)}</dd></div>
        </dl>
        <ErrorNote error={error} />
        <div className="form-actions"><button type="button" className="btn btn-soft" disabled={busy} onClick={() => { setError(null); setReview(null) }}><ArrowLeft size={17} /> Назад</button><button type="button" className="btn btn-primary" disabled={busy} onClick={() => void createTransfer()} data-testid="create-transfer">{busy ? 'Создаём…' : 'Создать перевод'} <ArrowRight size={17} /></button></div>
      </> : accountsLoading ? <Loading /> : !chosenSender ? <Empty icon={Wallet} title="Нет доступных счетов"><a href="#accounts">Перейти к счетам</a></Empty> :
        <form className="form-stack" onSubmit={getQuote}>
          <div className="segmented" aria-label="Способ перевода"><button type="button" aria-pressed={!useOwn} className={!useOwn ? 'selected' : ''} onClick={() => setRecipientType(false)}><ArrowUpRight size={17} /> По реквизитам</button><button type="button" aria-pressed={useOwn} className={useOwn ? 'selected' : ''} onClick={() => setRecipientType(true)}><ArrowLeftRight size={17} /> Между своими</button></div>
          <label htmlFor="sender">Счёт списания<select required id="sender" name="sender" value={chosenSender.id} onChange={event => setSender(event.target.value)}>{active.map(account => <option key={account.id} value={account.id}>{account.title} · {account.id} — {money(account.available)}</option>)}</select></label>
          {useOwn ?
            <label htmlFor="recipient">Счёт зачисления<select required id="recipient" name="recipient" value={effectiveRecipient} onChange={event => setRecipient(event.target.value)}><option value="">Выберите свой счёт</option>{ownRecipients.map(account => <option key={account.id} value={account.id}>{account.title} · {account.id}</option>)}</select></label> :
            <label htmlFor="recipient">Счёт или телефон получателя<input id="recipient" name="recipient" required placeholder="Например, B или +79000000002" value={recipient} onChange={event => setRecipient(event.target.value)} /></label>}
          <label htmlFor="amount">Сумма перевода<span className="unit-input"><input id="amount" name="amount" inputMode="decimal" required placeholder="0,00" value={amount} onChange={event => setAmount(event.target.value)} /><span>₽</span></span></label>
          <label className="check-label schedule-control"><input name="schedule" type="checkbox" checked={schedule} onChange={event => setSchedule(event.target.checked)} /><span><strong>Запланировать перевод</strong><small>Укажите дату и время исполнения</small></span><CalendarDays size={20} /></label>
          {schedule && <label htmlFor="scheduled-at">Дата и время исполнения<input id="scheduled-at" name="scheduled_at" required type="datetime-local" value={scheduledAt} onChange={event => setScheduledAt(event.target.value)} /></label>}
          <ErrorNote error={error} />
          <button type="submit" className="btn btn-primary" disabled={busy} data-testid="quote-transfer">{busy ? 'Рассчитываем…' : 'Рассчитать и продолжить'} <ArrowRight size={18} /></button>
        </form>
      }
    </section>
    <aside className="transfer-guide"><div className="guide-head"><span className="feature-icon"><ShieldCheck size={22} /></span><h2>Как проходит перевод</h2></div>
      <div className="guide-item"><span><ArrowLeftRight size={18} /></span><div><strong>Проверка суммы</strong><p>Комиссия для перевода другому клиенту — 1%, минимум 1 ₽. Между своими счетами — 0 ₽.</p></div></div>
      <div className="guide-item"><span><KeyRound size={18} /></span><div><strong>Подтверждение кодом</strong><p>После создания перевода у вас есть 5 минут, чтобы ввести одноразовый код.</p></div></div>
      <div className="guide-item"><span><Clock3 size={18} /></span><div><strong>Перевод по расписанию</strong><p>Деньги резервируются при создании перевода. Запланированный перевод можно отменить до исполнения.</p></div></div>
    </aside>
  </div>
}

export function TransferModal({ id, user, accounts, revision, close, updated, version }: {
  id: string; user: User; accounts: Account[]; revision: number; close: () => void; updated: (message: string) => void; version?: string
}) {
  const path = `/transfers/${encodeURIComponent(id)}`
  const transfer = useResource<Transfer>(path, revision)
  const [code, setCode] = useState('')
  const [demoCode, setDemoCode] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState('')
  const [cancel, setCancel] = useState(false)
  const item = transfer.data
  const outgoing = user.role === 'client' && accounts.some(account => account.id === item?.sender)
  const pending = item?.status === 'PENDING_CONFIRMATION'
  const confirmable = outgoing && pending
  const cancellable = outgoing && (pending || item?.status === 'RESERVED')

  async function perform(action: 'demo' | 'confirm' | 'cancel' | 'receipt') {
    setError(null)
    setBusy(action)
    try {
      if (action === 'demo') {
        setDemoCode((await api<{ code: string }>(`${path}/demo-code`)).code)
      } else if (action === 'receipt') {
        await download(`${path}/receipt.pdf`, `D-Bank-${id}.pdf`)
      } else {
        const result = await post<Transfer>(`${path}/${action}`, action === 'confirm' ? { code } : {})
        setCancel(false)
        setCode('')
        setDemoCode('')
        updated(result.status === 'COMPLETED' ? 'Перевод выполнен' : result.status === 'RESERVED' ? 'Перевод запланирован' : 'Перевод отменён')
      }
    } catch (error) {
      setError(error)
    } finally {
      setBusy('')
    }
  }

  return <Modal title="Детали перевода" onClose={close}>
    <ErrorNote error={transfer.error} />
    {!item && transfer.loading && <Loading />}
    {item && <div className="transfer-details">
      <div className="detail-hero"><span className="feature-icon">{item.status === 'COMPLETED' ? <CheckCircle2 size={26} /> : <ArrowLeftRight size={26} />}</span><strong>{money(item.amount)}</strong><Status value={item.status} /></div>
      <dl className="data-list">
        <div><dt>Со счёта</dt><dd>{item.sender}</dd></div><div><dt>На счёт</dt><dd>{version === 'ui' && item.status === 'COMPLETED' ? item.sender : item.recipient}</dd></div><div><dt>Комиссия</dt><dd>{money(item.fee)}</dd></div>
        <div><dt>Создан</dt><dd>{fullDate(item.created_at)}</dd></div>
        {item.scheduled_at && <div><dt>Дата исполнения</dt><dd>{fullDate(item.scheduled_at)}</dd></div>}
        {pending && item.expires_at && <div><dt>Код действует до</dt><dd>{fullDate(item.expires_at)}</dd></div>}
        {item.reason && <div><dt>Причина</dt><dd>{item.reason}</dd></div>}
        <div><dt>ID перевода</dt><dd><code>{item.id}</code></dd></div>
        {item.trace_id && <div><dt>Trace ID</dt><dd><code>{item.trace_id}</code></dd></div>}
      </dl>
      {confirmable && !cancel && <form className="form-stack otp-form" onSubmit={event => { event.preventDefault(); void perform('confirm') }}>
        <label htmlFor="otp-code">Код подтверждения<input name="code" autoComplete="one-time-code" inputMode="numeric" id="otp-code" required pattern="[0-9]{6}" maxLength={6} placeholder="6 цифр" value={code} onChange={event => setCode(event.target.value)} /></label>
        {demoCode ? <div className="demo-code" role="status">Демокод <code>{demoCode}</code></div> :
          <button type="button" className="text-button" disabled={Boolean(busy)} onClick={() => void perform('demo')}><KeyRound size={17} /> Показать демо-код</button>}
        <button type="submit" className="btn btn-primary" disabled={Boolean(busy)}>Подтвердить перевод</button>
      </form>}
      <ErrorNote error={error} />
      {item.status === 'COMPLETED' && <button className="btn btn-soft full-button" type="button" disabled={Boolean(busy)} onClick={() => void perform('receipt')}><Download size={18} /> Скачать чек PDF</button>}
      {cancellable && (cancel ? <div className="cancel-box"><strong>Отменить перевод?</strong><p>Зарезервированные деньги снова будут доступны на счёте.</p><div className="form-actions"><button type="button" className="btn btn-soft" disabled={Boolean(busy)} onClick={() => setCancel(false)}>Назад</button><button type="button" className="btn btn-danger" disabled={Boolean(busy)} onClick={() => void perform('cancel')}>Да, отменить</button></div></div> :
        <button type="button" className="text-button text-danger" disabled={Boolean(busy)} onClick={() => { setError(null); setCancel(true) }}>Отменить перевод</button>)}
    </div>}
  </Modal>
}
