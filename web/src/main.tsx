import { useEffect, useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { ArrowDownUp, ArrowRight, ArrowUpRight, Bell, BookOpen, ChevronDown, ChevronRight, CircleHelp, Eye, EyeOff, FlaskConical, History, House, Landmark, LogOut, Settings, Shield, Star, Users, Wallet } from 'lucide-react'
import { labId, login, logout, session, subscribeSession, type Account, type Collection, type Health, type Session, type Template, type User } from './api'
import { Accounts, Dashboard, HistoryPage, Notifications, SettingsPage, Templates } from './pages'
import { TransferModal, Transfers } from './transfers'
import { Customers } from './customers'
import { Brand, ErrorNote, initials, Loading, roles, useResource } from './ui'
import './styles.css'
import './pages.css'

const clientPages = [
  { id: 'home', title: 'Главная', icon: House },
  { id: 'accounts', title: 'Счета', icon: Wallet },
  { id: 'transfers', title: 'Переводы', icon: ArrowDownUp },
  { id: 'history', title: 'История', icon: History },
  { id: 'templates', title: 'Шаблоны', icon: Star },
  { id: 'notifications', title: 'Уведомления', icon: Bell },
  { id: 'settings', title: 'Настройки', icon: Settings },
] as const

const staffPages = [
  { id: 'home', title: 'Обзор', icon: House },
  { id: 'customers', title: 'Клиенты', icon: Users },
  { id: 'accounts', title: 'Счета', icon: Wallet },
  { id: 'transfers', title: 'Переводы', icon: ArrowDownUp },
  { id: 'history', title: 'История', icon: History },
  { id: 'settings', title: 'Настройки', icon: Settings },
] as const

type Page = (typeof clientPages | typeof staffPages)[number]['id']
const labUrl = `/lab?lab_id=${encodeURIComponent(labId)}`

function activePage(user: User): Page {
  const view = location.hash.slice(1).split('?')[0]
  const menu = user.role === 'client' ? clientPages : staffPages
  return menu.find(item => item.id === view)?.id ?? 'home'
}

function Login() {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [visible, setVisible] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState<unknown>(null)

  async function signIn(loginName: string, value: string, source: string) {
    setError(null)
    setBusy(source)
    try {
      await login(loginName, value)
    } catch (error) {
      setError(error)
    } finally {
      setBusy('')
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    void signIn(username.trim(), password, 'manual')
  }

  return <main className="login-layout">
    <section className="login-story" aria-label="Учебный банк D-Bank">
      <Brand light />
      <div className="login-art" aria-hidden="true">
        <svg viewBox="0 0 640 520" fill="none">
          <defs>
            <linearGradient id="glass" x1="20" y1="30" x2="385" y2="255" gradientUnits="userSpaceOnUse"><stop stopColor="#C5D8FF" stopOpacity=".84"/><stop offset="1" stopColor="#5987FC" stopOpacity=".3"/></linearGradient>
            <linearGradient id="glass-front" x1="3" x2="390" y1="0" y2="274" gradientUnits="userSpaceOnUse"><stop stopColor="#F0F6FF"/><stop offset=".46" stopColor="#BBCFFF"/><stop offset="1" stopColor="#779EFF"/></linearGradient>
            <linearGradient id="rings" x1="320" y1="0" x2="320" y2="520" gradientUnits="userSpaceOnUse"><stop stopColor="#A8C2FF" stopOpacity=".18"/><stop offset=".5" stopColor="#A8C2FF" stopOpacity=".48"/><stop offset="1" stopColor="#A8C2FF" stopOpacity=".06"/></linearGradient>
            <clipPath id="card-edge"><rect width="352" height="218" rx="27"/></clipPath>
          </defs>
          <circle cx="318" cy="266" r="248" stroke="url(#rings)"/><circle cx="318" cy="266" r="205" stroke="url(#rings)"/><circle cx="318" cy="266" r="161" stroke="url(#rings)"/><circle cx="318" cy="266" r="117" stroke="url(#rings)"/>
          <path d="M66 265h504M318 18v498" stroke="#7199F4" strokeOpacity=".37" strokeDasharray="3 7"/>
          <circle cx="145" cy="137" r="5" fill="#91B4FF"/><circle cx="522" cy="282" r="4" fill="#C5DDFF"/><circle cx="249" cy="456" r="4" fill="#638FF9"/>
          <path d="M492 97v24m-12-12h24M104 363v16m-8-8h16" stroke="#D3E5FF" strokeOpacity=".72" strokeLinecap="round"/>
          <g transform="translate(207 114) rotate(13 173 109)">
            <rect width="347" height="219" rx="27" fill="url(#glass)" stroke="#BBCEFF" strokeOpacity=".8"/>
            <path d="M4 152h339v34H4z" fill="#ECF3FF" opacity=".34"/>
            <path d="M45 77h75l30-29" stroke="#DFEAFF" strokeOpacity=".56" strokeWidth="2"/>
            <circle cx="154" cy="45" r="5" fill="#E0EAFF"/>
          </g>
          <g transform="translate(104 190) rotate(-13 180 109)">
            <rect x="0" y="12" width="352" height="218" rx="27" fill="#101D7C" opacity=".64"/>
            <g clipPath="url(#card-edge)">
              <rect width="352" height="218" rx="27" fill="url(#glass-front)"/>
              <path d="M239-44C89 76 189 154 375 203M261-45C119 75 218 143 378 181M283-46C139 75 247 139 380 160M305-46C168 70 274 137 378 139M328-48C197 67 292 122 382 119M351-45C215 62 307 109 381 99M374-47C241 64 327 96 385 79" stroke="#4E75DF" strokeOpacity=".44" strokeWidth="1.5"/>
              <path d="M252-54C83 83 165 175 375 224" stroke="#EFF6FF" strokeOpacity=".75" strokeWidth="25"/>
              <path d="M257-54C93 85 169 169 379 222" stroke="#FFF" strokeOpacity=".55" strokeWidth="1.5"/>
            </g>
            <rect x="1" y="1" width="350" height="216" rx="26" stroke="#fff" strokeOpacity=".8"/>
            <rect x="30" y="29" width="34" height="34" rx="10" fill="#2149C0"/><path d="M38 39h10l8 7-8 7H38l8-7-8-7Z" fill="#fff"/><path d="m38 39 8 7-8 7V39Z" fill="#9eb7ff"/>
            <text x="74" y="53" fill="#152D7D" fontSize="21" fontWeight="750">D-Bank</text>
            <rect x="32" y="105" width="44" height="34" rx="7" fill="#CADAFF" stroke="#7296F0"/>
            <path d="M33 115h13m15 0h14m-42 14h13m15 0h14m-29-24v34m15-34v34" stroke="#7296F0"/>
            <path d="M88 115c4 3 4 9 0 12m6-16c7 5 7 15 0 20m6-25c10 8 10 23 0 30" stroke="#325AC4" strokeWidth="2" strokeLinecap="round"/>
            <circle cx="36" cy="175" r="3" fill="#304FA5"/><circle cx="47" cy="175" r="3" fill="#304FA5"/><circle cx="58" cy="175" r="3" fill="#304FA5"/><circle cx="69" cy="175" r="3" fill="#304FA5"/>
            <text x="85" y="181" fill="#253F8A" fontSize="17" fontWeight="650" letterSpacing="2">0001</text>
          </g>
        </svg>
      </div>
      <div className="login-story-copy"><div className="login-tag"><span /> УЧЕБНЫЙ БАНК</div><h2>Банковские операции<br />в учебной среде</h2><p>Открывайте счета, делайте переводы и проверяйте работу банка на демоданных.</p></div>
    </section>
    <section className="login-content">
      <div className="login-mobile-brand"><Brand /></div>
      <div className="login-panel">
        <div className="login-symbol"><Landmark size={24} strokeWidth={1.7} /></div>
        <h1>Вход в D‑Bank</h1>
        <p className="login-intro">Войдите под своей учётной записью или выберите готовый демопрофиль.</p>
        <form className="form-stack" onSubmit={submit}>
          <label htmlFor="login">Логин<input required name="login" id="login" autoComplete="username" placeholder="Например, alice" value={username} onChange={event => setUsername(event.target.value)} /></label>
          <label htmlFor="password">Пароль<span className="password-field"><input required name="password" id="password" autoComplete="current-password" placeholder="Введите пароль" type={visible ? 'text' : 'password'} value={password} onChange={event => setPassword(event.target.value)} /><button type="button" className="password-toggle" aria-label={visible ? 'Скрыть пароль' : 'Показать пароль'} onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={19} /> : <Eye size={19} />}</button></span></label>
          <ErrorNote error={error} />
          <button type="submit" className="btn btn-primary login-submit" disabled={Boolean(busy)}>{busy === 'manual' ? 'Вход…' : 'Войти'} <ArrowRight size={19} /></button>
        </form>
        <div className="demo-heading"><span />Демовход в один клик<span /></div>
        <div className="demo-users">
          {[{ login: 'alice', name: 'Анна Смирнова', role: 'Клиент', icon: null }, { login: 'bob', name: 'Борис Волков', role: 'Клиент', icon: null }, { login: 'operator', name: 'Оператор', role: 'Сотрудник банка', icon: BookOpen }, { login: 'admin', name: 'Администратор', role: 'Управление банком', icon: Shield }].map(profile =>
            <button type="button" key={profile.login} data-testid={`demo-${profile.login}`} className="demo-user" disabled={Boolean(busy)} onClick={() => void signIn(profile.login, 'demo1234', profile.login)}>
              <span className={`demo-avatar demo-avatar-${profile.login}`}>{profile.icon ? <profile.icon size={16} /> : initials(profile.name)}</span><span><strong>{profile.name}</strong><small>{busy === profile.login ? 'Вход…' : profile.role}</small></span><ChevronRight size={15} className="demo-arrow" />
            </button>
          )}
        </div>
      </div>
      <footer className="login-footer"><span>© D‑Bank · Учебная среда</span><a href={labUrl}><FlaskConical size={15} /> QA‑лаборатория <ArrowUpRight size={13} /></a></footer>
    </section>
  </main>
}

function useLiveUpdates(token: string, onUpdate: () => void) {
  useEffect(() => {
    let socket: WebSocket
    let retry = 0
    let stopped = false
    function connect() {
      const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:'
      socket = new WebSocket(`${scheme}//${location.host}/ws?lab_id=${encodeURIComponent(labId)}`)
      socket.addEventListener('open', () => socket.send(JSON.stringify({ token })))
      socket.addEventListener('message', event => {
        if (typeof event.data === 'string') {
          try {
            if (JSON.parse(event.data).type === 'refresh') onUpdate()
          } catch {
            // Other messages carry no updates for the client.
          }
        }
      })
      socket.addEventListener('close', () => {
        if (!stopped) retry = window.setTimeout(connect, 5000)
      })
    }
    connect()
    return () => { stopped = true; window.clearTimeout(retry); socket.close() }
  }, [token, onUpdate])
}

function Workspace({ value }: { value: Session }) {
  const [page, setPage] = useState(() => activePage(value.user))
  const [revision, setRevision] = useState(0)
  const [transferId, setTransferId] = useState<string | null>(null)
  const [template, setTemplate] = useState<Template | null>(null)
  const [toast, setToast] = useState('')
  const [menu, setMenu] = useState(false)
  const [leaving, setLeaving] = useState(false)
  const [refresh] = useState(() => () => setRevision(previous => previous + 1))
  const profile = useResource<User>('/me', revision)
  const { data: health } = useResource<Health>('/health', revision, true)
  const version = health?.version
  const user = profile.data ?? value.user
  const client = user.role === 'client'
  const pages = client ? clientPages : staffPages
  const accounts = useResource<Collection<Account>>(client ? '/accounts' : null, revision)
  const myAccounts = accounts.data?.items ?? []
  useLiveUpdates(value.access_token, refresh)

  useEffect(() => {
    function onNavigate() {
      setPage(activePage(user))
      setMenu(false)
      setTransferId(null)
      window.scrollTo(0, 0)
    }
    window.addEventListener('hashchange', onNavigate)
    return () => window.removeEventListener('hashchange', onNavigate)
  }, [user])

  useEffect(() => {
    if (!toast) return
    const timeout = window.setTimeout(() => setToast(''), 4200)
    return () => window.clearTimeout(timeout)
  }, [toast])

  function updated(message: string) {
    refresh()
    setToast(message)
  }

  function useTemplate(value: Template) {
    setTemplate(version === 'ui' ? { ...value, amount: 0 } : value)
    location.hash = 'transfers'
  }

  function exit() {
    setLeaving(true)
    void logout().catch(() => undefined)
  }

  return <div className="bank-layout">
    <a className="skip-link" href="#bank-main" onClick={event => { event.preventDefault(); document.getElementById('bank-main')?.focus() }}>К содержанию</a>
    <aside className="sidebar">
      <a href="#home" className="sidebar-logo" aria-label="D-Bank, главная"><Brand /></a>
      <div className="sidebar-caption">{client ? 'ЛИЧНЫЙ КАБИНЕТ' : 'РАБОЧЕЕ МЕСТО'}</div>
      <nav className="sidebar-nav" aria-label="Разделы банка">{pages.map(item =>
        <a href={`#${item.id}`} aria-current={page === item.id ? 'page' : undefined} key={item.id} data-testid={`nav-${item.id}`}><item.icon size={19} strokeWidth={1.9} aria-hidden="true" /><span>{item.title}</span></a>
      )}</nav>
      <div className="sidebar-footer">
        <a href={labUrl} className="sidebar-link"><FlaskConical size={18} strokeWidth={1.9} /> QA‑лаборатория <ArrowUpRight size={14} /></a>
        <div className="sidebar-environment"><span><i /> Учебная среда</span><small title={labId}>Среда {labId}</small></div>
      </div>
    </aside>
    <div className="bank-body">
      <header className="topbar">
        <div className="topbar-crumb"><span>D‑Bank</span><ChevronRight size={15} /> <strong>{pages.find(item => item.id === page)?.title}</strong></div>
        <a href="#home" className="topbar-brand" aria-label="D-Bank, главная"><Brand /></a>
        <div className="topbar-actions">
          {client && <a className="icon-btn topbar-notifications" href="#notifications" aria-label="Уведомления"><Bell size={20} strokeWidth={1.85} /></a>}
          <div className="user-area">
            <button type="button" aria-expanded={menu} className="current-user" onClick={() => setMenu(!menu)}><span className="avatar">{initials(user.name)}</span><span className="current-user-label"><strong>{user.name}</strong><small>{roles[user.role]}</small></span><ChevronDown size={16} className="user-chevron" /><span className="sr-only">Меню профиля</span></button>
            {menu && <div className="user-menu"><a href="#settings" onClick={() => setMenu(false)}><Settings size={17} /> Настройки</a><button type="button" onClick={exit} disabled={leaving}><LogOut size={17} /> Выйти</button></div>}
          </div>
        </div>
      </header>
      <main className="bank-main" id="bank-main" tabIndex={-1}>
        {page === 'home' && <Dashboard user={user} accounts={accounts} revision={revision} onSelect={setTransferId} wholeRubles={version === 'web'} />}
        {page === 'accounts' && <Accounts user={user} accounts={accounts} revision={revision} updated={updated} />}
        {page === 'customers' && !client && <Customers user={user} revision={revision} updated={updated} />}
        {page === 'transfers' && <Transfers user={user} accounts={myAccounts} accountsLoading={accounts.loading && !accounts.data} revision={revision} onSelect={setTransferId} updated={updated} template={template} clearTemplate={() => setTemplate(null)} />}
        {page === 'history' && <HistoryPage user={user} accounts={myAccounts} revision={revision} onSelect={setTransferId} version={version} />}
        {page === 'templates' && client && <Templates revision={revision} updated={updated} onUse={useTemplate} version={version} />}
        {page === 'notifications' && client && <Notifications revision={revision} onSelect={setTransferId} />}
        {page === 'settings' && (profile.data ? <SettingsPage user={profile.data} updated={updated} onLogout={exit} /> : profile.error ? <ErrorNote error={profile.error} /> : <Loading />)}
        <footer className="bank-footer"><span>© D‑Bank</span><a href={labUrl}><CircleHelp size={15} /> Учебная среда</a></footer>
      </main>
    </div>
    {transferId && <TransferModal key={transferId} id={transferId} user={user} accounts={myAccounts} revision={revision} close={() => setTransferId(null)} updated={updated} version={version} />}
    {toast && <div className="toast" role="status"><span>✓</span> {toast}</div>}
  </div>
}

function App() {
  const [value, setValue] = useState(session)
  useEffect(() => subscribeSession(current => {
    if (!current) location.hash = ''
    setValue(current)
  }), [])
  return value ? <Workspace value={value} key={value.user.login} /> : <Login />
}

createRoot(document.getElementById('root')!).render(<App />)
