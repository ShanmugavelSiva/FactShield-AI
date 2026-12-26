import { useState } from 'react'
import { Copy, Eye, EyeOff, KeyRound, Save } from 'lucide-react'
import toast from 'react-hot-toast'
import Card from '../components/common/Card'
import { useAuth } from '../context/AuthContext'
import { isValidKey } from '../services/workspace'

export default function Profile() {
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
        <p className="mt-2 text-slate-600 dark:text-slate-400">FactShield AI has no accounts or passwords. Your work belongs to a private key that this browser created.</p>
      </div>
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
