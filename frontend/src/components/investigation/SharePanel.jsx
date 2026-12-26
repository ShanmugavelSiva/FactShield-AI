import { useState } from 'react'
import { Copy, Download, Link2, Printer } from 'lucide-react'
import toast from 'react-hot-toast'
import { investigationService } from '../../services'
import { errorMessage } from '../../services/api'
import { download } from './format'

export default function SharePanel({ id }) {
  const [confirming, setConfirming] = useState(false)
  const [link, setLink] = useState(null)
  const [busy, setBusy] = useState(false)

  const run = async (action) => {
    setBusy(true)
    try { await action() } catch (error) { toast.error(errorMessage(error)) } finally { setBusy(false) }
  }
  const create = () => run(async () => {
    const { data } = await investigationService.share(id)
    setLink({ url: `${window.location.origin}/shared/${data.token}`, expires: data.expires_at })
    setConfirming(false)
  })
  const stop = () => run(async () => {
    await investigationService.stopSharing(id)
    setLink(null)
    setConfirming(false)
    toast.success('The shared link no longer works')
  })
  const save = () => run(async () => {
    const { data } = await investigationService.report(id)
    download(data, 'factshield-report.md', 'text/markdown')
  })
  const copy = async () => {
    try { await navigator.clipboard.writeText(link.url); toast.success('Link copied') } catch { toast.error('Copy the link by hand') }
  }

  return (
    <div className="print:hidden">
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn-secondary px-4 py-2" onClick={() => window.print()}><Printer className="h-4 w-4" /> Print or save as PDF</button>
        <button type="button" className="btn-secondary px-4 py-2" disabled={busy} onClick={save}><Download className="h-4 w-4" /> Download</button>
        <button type="button" className="btn-secondary px-4 py-2" aria-expanded={confirming} onClick={() => setConfirming(!confirming)}><Link2 className="h-4 w-4" /> Share</button>
      </div>
      {confirming && (
        <div className="card mt-3 text-sm">
          <p className="font-semibold">Share this report with a public link?</p>
          <p className="mt-1 text-slate-700 dark:text-slate-300">Anyone with the link can read the report, including the text you submitted. Your questions and other investigations stay private. The link works for 30 days, and replaces any earlier link.</p>
          <div className="mt-4 flex flex-wrap gap-2">
            <button type="button" className="btn-primary" disabled={busy} onClick={create}>Create public link</button>
            <button type="button" className="btn-secondary" disabled={busy} onClick={stop}>Stop sharing</button>
          </div>
        </div>
      )}
      {link && (
        <div className="card mt-3 text-sm">
          <label htmlFor="share-link" className="font-semibold">Public link, valid until {new Date(link.expires).toLocaleDateString()}</label>
          <div className="mt-2 flex gap-2">
            <input id="share-link" readOnly className="input-field" value={link.url} onFocus={(event) => event.target.select()} />
            <button type="button" className="btn-secondary px-3" onClick={copy} aria-label="Copy link"><Copy className="h-4 w-4" /></button>
          </div>
          <p className="mt-2 text-xs text-slate-600 dark:text-slate-400">Copy it now. It is not shown again.</p>
        </div>
      )}
    </div>
  )
}
