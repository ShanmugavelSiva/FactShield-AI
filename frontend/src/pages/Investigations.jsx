import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { GitCompare, Search, Trash2 } from 'lucide-react'
import toast from 'react-hot-toast'
import ErrorNotice from '../components/common/ErrorNotice'
import { TableSkeleton } from '../components/common/Skeleton'
import VerdictPill from '../components/common/VerdictPill'
import { formatDate } from '../components/investigation/format'
import { investigationService } from '../services'
import { errorMessage } from '../services/api'

const count = (number, word) => `${number} ${word}${number === 1 ? '' : 's'}`

export default function Investigations() {
  const [items, setItems] = useState(null)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [confirming, setConfirming] = useState(null)

  const load = () => {
    setError('')
    investigationService.list().then(({ data }) => setItems(data)).catch((err) => setError(errorMessage(err)))
  }
  useEffect(load, [])

  const remove = async (id) => {
    try {
      await investigationService.remove(id)
      setItems((all) => all.filter((item) => item.id !== id))
      toast.success('Deleted')
    } catch (err) {
      toast.error(errorMessage(err))
    }
    setConfirming(null)
  }

  const shown = (items || []).filter((item) => item.title.toLowerCase().includes(search.trim().toLowerCase()))

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-3xl font-bold">My investigations</h1>
          <p className="mt-1 text-slate-600 dark:text-slate-400">Only this workspace can see them. They are kept for up to 90 days.</p>
        </div>
        <Link to="/investigate" className="btn-primary"><Search className="h-4 w-4" aria-hidden="true" /> New investigation</Link>
      </div>
      {error && <ErrorNotice title="Your investigations could not be loaded" onRetry={load}>{error}</ErrorNotice>}
      {!items && !error && <TableSkeleton rows={4} />}
      {items?.length === 0 && (
        <div className="card text-center">
          <h2 className="font-semibold">Nothing here yet</h2>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">Your investigations and comparisons are saved here.</p>
        </div>
      )}
      {items?.length > 0 && (
        <>
          <input type="search" className="input-field" aria-label="Search by title" placeholder="Search by title" value={search} onChange={(event) => setSearch(event.target.value)} />
          {shown.length === 0 && <p className="text-sm text-slate-600 dark:text-slate-400">No title matches your search.</p>}
          <ul className="space-y-3">
            {shown.map((item) => (
              <li key={item.id} className="card flex flex-wrap items-center gap-4 p-4">
                <div className="min-w-0 flex-1 basis-60">
                  <Link to={item.kind === 'comparison' ? `/comparisons/${item.id}` : `/investigations/${item.id}`} className="break-words font-semibold hover:text-brand-700 dark:hover:text-brand-300">{item.title}</Link>
                  <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
                    {formatDate(item.created_at)}
                    {item.kind === 'investigation' && ` · ${count(item.claims, 'claim')} · ${count(item.sources, 'source')}`}
                    {item.shared && ' · shared by link'}
                  </p>
                </div>
                {item.kind === 'comparison'
                  ? <span className="inline-flex items-center gap-1.5 text-xs font-bold text-brand-700 dark:text-brand-300"><GitCompare className="h-3.5 w-3.5" aria-hidden="true" /> Comparison</span>
                  : <VerdictPill verdict={item.verdict} />}
                {confirming === item.id ? (
                  <span className="flex gap-2 text-sm">
                    <button type="button" className="font-semibold text-red-700 dark:text-red-300" onClick={() => remove(item.id)}>Delete for good</button>
                    <button type="button" onClick={() => setConfirming(null)}>Keep</button>
                  </span>
                ) : (
                  <button type="button" className="rounded-lg p-2 text-slate-500 hover:text-red-600" aria-label={`Delete ${item.title}`} onClick={() => setConfirming(item.id)}><Trash2 className="h-4 w-4" /></button>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}
