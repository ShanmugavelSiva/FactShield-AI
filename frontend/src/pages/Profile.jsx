import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Copy, Eye, EyeOff, KeyRound, LogOut, Save } from 'lucide-react'
import toast from 'react-hot-toast'
import Card from '../components/common/Card'
import { useAuth } from '../context/AuthContext'
import { useFeatures } from '../context/FeaturesContext'
import { accountService } from '../services'
import { errorMessage } from '../services/api'
import { isValidKey } from '../services/workspace'

function Account() {
  const { username, logout, changePassword, deleteAccount } = useAuth()
  const [form, setForm] = useState({ old: '', next: '' })
  const [password, setPassword] = useState('')
  const [deleting, setDeleting] = useState(false)
  const [busy, setBusy] = useState(false)

  const run = async (event, action, done) => {
    event.preventDefault()
    setBusy(true)
    try { await action(); toast.success(done); setForm({ old: '', next: '' }) } catch (err) { toast.error(errorMessage(err)) }
    setBusy(false)
  }

  return (
    <>
      <Card className="flex flex-wrap items-center justify-between gap-3">
        <p>Signed in as <strong>{username}</strong></p>
        <button type="button" className="btn-secondary" onClick={() => logout().catch(() => toast('You are signed out here. The server could not be reached, so this browser tells it on your next visit.'))}><LogOut className="h-4 w-4" aria-hidden="true" /> Sign out</button>
      </Card>
      <Card>
        <h2 className="text-lg font-semibold">Change the password</h2>
        <p className="mt-1 text-sm text-slate-700 dark:text-slate-300">This signs you out in every other browser.</p>
        <form className="mt-3 space-y-3" onSubmit={(event) => run(event, () => changePassword(form.old, form.next), 'Password changed')}>
          <input type="text" autoComplete="username" value={username} readOnly hidden />
          <input type="password" autoComplete="current-password" className="input-field" aria-label="Current password" placeholder="Current password" value={form.old} onChange={(event) => setForm({ ...form, old: event.target.value })} />
          <input type="password" autoComplete="new-password" className="input-field" aria-label="New password" placeholder="New password, at least 10 characters" value={form.next} onChange={(event) => setForm({ ...form, next: event.target.value })} />
          <button type="submit" className="btn-primary" disabled={busy || !form.old || !form.next}>Change password</button>
        </form>
      </Card>
      <Card>
        <h2 className="text-lg font-semibold">Delete the account</h2>
        <p className="mt-1 text-sm text-slate-700 dark:text-slate-300">This deletes your investigations, conversations, shared links and history for good.</p>
        {deleting ? (
          <form className="mt-3 space-y-3" onSubmit={(event) => run(event, () => deleteAccount(password), 'Account deleted')}>
            <input type="password" autoComplete="current-password" className="input-field" aria-label="Password to confirm" placeholder="Your password" value={password} onChange={(event) => setPassword(event.target.value)} />
            <div className="flex gap-4 text-sm">
              <button type="submit" className="font-semibold text-red-700 disabled:opacity-50 dark:text-red-300" disabled={busy || !password}>Delete for good</button>
              <button type="button" onClick={() => { setDeleting(false); setPassword('') }}>Keep</button>
            </div>
          </form>
        ) : <button type="button" className="mt-3 text-sm font-medium underline" onClick={() => setDeleting(true)}>Delete my account</button>}
      </Card>
    </>
  )
}

/** The address is used only to reset a forgotten password. */
function RecoveryEmail() {
  const [email, setEmail] = useState(null)
  const [form, setForm] = useState({ email: '', password: '' })
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let active = true
    accountService.email().then(({ data }) => active && setEmail(data.email || '')).catch((err) => active && setError(errorMessage(err)))
    return () => { active = false }
  }, [])

  const run = async (event, action) => {
    event.preventDefault()
    setBusy(true)
    setNotice('')
    setError('')
    try { setNotice(await action()); setForm({ email: '', password: '' }) } catch (err) { setError(errorMessage(err)) }
    setBusy(false)
  }
  const add = async () => (await accountService.addEmail(form.password, form.email.trim())).data.detail
  const remove = async () => { await accountService.removeEmail(form.password); setEmail(''); return 'The address was removed.' }

  return (
    <Card>
      <h2 className="text-lg font-semibold">E-mail address for a forgotten password</h2>
      <p className="mt-1 break-words text-sm text-slate-700 dark:text-slate-300">
        {email ? <>Confirmed address: <strong>{email}</strong>. A new address replaces it once you confirm it.</> : 'Optional. Without a confirmed address, a forgotten password cannot be reset.'}
      </p>
      <form className="mt-3 space-y-3" onSubmit={(event) => run(event, add)}>
        <input type="email" autoComplete="email" maxLength={254} className="input-field" aria-label="E-mail address" placeholder="E-mail address" value={form.email} onChange={(event) => setForm({ ...form, email: event.target.value })} />
        <input type="password" autoComplete="current-password" className="input-field" aria-label="Your password for this change" placeholder="Your password" value={form.password} onChange={(event) => setForm({ ...form, password: event.target.value })} />
        <div className="flex flex-wrap items-center gap-4 text-sm">
          <button type="submit" className="btn-primary" disabled={busy || !form.email.trim() || !form.password}>Send a confirmation link</button>
          {email && <button type="button" className="font-medium underline disabled:opacity-50" disabled={busy || !form.password} onClick={(event) => run(event, remove)}>Remove the address</button>}
        </div>
      </form>
      {notice && <p role="status" className="mt-3 text-sm font-medium">{notice}</p>}
      {error && <p role="alert" className="mt-3 text-sm text-red-700 dark:text-red-300">{error}</p>}
    </Card>
  )
}

export default function Profile() {
  const features = useFeatures()
  const { username } = useAuth()
  if (!username) return <Workspace />
  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <h1 className="text-3xl font-bold">Your account</h1>
      <Account />
      {features?.password_reset && <RecoveryEmail />}
    </div>
  )
}

function Workspace() {
  const features = useFeatures()
  const { name, rename, workspaceKey, openWorkspace } = useAuth()
  const [form, setForm] = useState(name)
  const [visible, setVisible] = useState(false)
  const [other, setOther] = useState('')
  const [confirming, setConfirming] = useState(false)

  const copy = async () => {
    try { await navigator.clipboard.writeText(workspaceKey); toast.success('Key copied') } catch { setVisible(true); toast.error('Copy the key by hand') }
  }
  const open = (event) => {
    event.preventDefault()
    if (!isValidKey(other.trim())) { toast.error('This is not a valid workspace key.'); return }
    openWorkspace(other.trim())
    setOther('')
    toast.success('Workspace opened')
  }

  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <div>
        <h1 className="text-3xl font-bold">Your workspace</h1>
        <p className="mt-2 text-slate-600 dark:text-slate-400">You do not need an account. Your work belongs to a private key that this browser created.</p>
      </div>
      {features?.accounts && (
        <Card className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm">With an account you can open your work in any browser.</p>
          <span className="flex items-center gap-4 text-sm"><Link to="/login" className="font-semibold underline">Sign in</Link><Link to="/register" className="btn-primary">Create an account</Link></span>
        </Card>
      )}
      <Card>
        <h2 className="text-lg font-semibold">Display name</h2>
        <form className="mt-3 flex gap-2" onSubmit={(event) => { event.preventDefault(); rename(form.trim()); toast.success('Saved') }}>
          <input className="input-field" aria-label="Display name" maxLength={40} value={form} onChange={(event) => setForm(event.target.value)} />
          <button type="submit" className="btn-primary"><Save className="h-4 w-4" aria-hidden="true" /> Save</button>
        </form>
        <p className="mt-2 text-sm text-slate-600 dark:text-slate-400">Stored only in this browser.</p>
      </Card>
      <Card>
        <h2 className="flex items-center gap-2 text-lg font-semibold"><KeyRound className="h-5 w-5 text-brand-600" aria-hidden="true" /> Workspace key</h2>
        <p className="mt-1 text-sm text-slate-700 dark:text-slate-300">Save this key to open your work in another browser. Anyone who has it can read and delete your work, and it cannot be recovered if you lose it.</p>
        <div className="mt-3 flex gap-2">
          <input readOnly className="input-field font-mono" aria-label="Workspace key" type={visible ? 'text' : 'password'} autoComplete="off" value={workspaceKey} />
          <button type="button" className="btn-secondary px-3" onClick={() => setVisible(!visible)} aria-label={visible ? 'Hide key' : 'Show key'}>{visible ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}</button>
          <button type="button" className="btn-secondary px-3" onClick={copy} aria-label="Copy key"><Copy className="h-4 w-4" /></button>
        </div>
      </Card>
      <Card>
        <h2 className="text-lg font-semibold">Open another workspace</h2>
        <p className="mt-1 text-sm text-slate-700 dark:text-slate-300">Save your current key first. This browser remembers only one.</p>
        <form className="mt-3 flex gap-2" onSubmit={open}>
          <input className="input-field font-mono" aria-label="Key of the other workspace" autoComplete="off" value={other} onChange={(event) => setOther(event.target.value)} />
          <button type="submit" className="btn-primary" disabled={!other.trim()}>Open</button>
        </form>
        {confirming ? (
          <div className="mt-4 text-sm">
            <p className="font-medium">Without its key you cannot return to the current workspace.</p>
            <div className="mt-2 flex gap-4">
              <button type="button" className="font-semibold text-red-700 dark:text-red-300" onClick={() => { openWorkspace(); setConfirming(false); toast.success('New workspace started') }}>Start a new workspace</button>
              <button type="button" onClick={() => setConfirming(false)}>Cancel</button>
            </div>
          </div>
        ) : <button type="button" className="mt-4 text-sm font-medium underline" onClick={() => setConfirming(true)}>Start with an empty workspace</button>}
      </Card>
    </div>
  )
}
