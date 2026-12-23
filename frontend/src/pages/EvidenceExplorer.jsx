import { useState } from 'react'
import { useLocation } from 'react-router-dom'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import { AlertTriangle, CheckCircle2, CircleHelp, ExternalLink, Search, XCircle } from 'lucide-react'

import Card from '../components/common/Card'
import LoadingSpinner from '../components/common/LoadingSpinner'
import { evidenceService } from '../services'

const MAX_CHARS = 8000

const verdicts = {
  SUPPORTED: { label: 'Supported', icon: CheckCircle2, className: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-200' },
  REFUTED: { label: 'Refuted', icon: XCircle, className: 'bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200' },
  MISLEADING: { label: 'Misleading', icon: AlertTriangle, className: 'bg-amber-100 text-amber-800 dark:bg-amber-900 dark:text-amber-200' },
  UNVERIFIED: { label: 'Unverified', icon: CircleHelp, className: 'bg-slate-200 text-slate-800 dark:bg-slate-700 dark:text-slate-200' },
}

const stances = [
  { key: 'supports', title: 'Supporting evidence', border: 'border-emerald-500' },
  { key: 'contradicts', title: 'Contradicting evidence', border: 'border-red-500' },
  { key: 'context', title: 'Related context', border: 'border-slate-400' },
]

function formatDate(value) {
  if (!value) return 'Publication date unavailable'
  return `Published ${new Date(value).toLocaleDateString(undefined, { dateStyle: 'medium' })}`
}

function errorMessage(error) {
  const detail = error.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg
  if (error.code === 'ECONNABORTED') return 'The investigation took too long. Try a shorter text.'
  return 'The investigation failed. Please try again.'
}

function VerdictPill({ verdict }) {
  const { label, icon: Icon, className } = verdicts[verdict] || verdicts.UNVERIFIED
  return (
    <span className={clsx('inline-flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1 text-xs font-bold', className)}>
      <Icon className="h-3.5 w-3.5" aria-hidden="true" /> {label}
    </span>
  )
}

function SourceLink({ source }) {
  return (
    <div className="text-sm">
      <a href={source.url} target="_blank" rel="noopener noreferrer" className="break-words font-medium text-brand-700 underline dark:text-brand-300">
        [{source.id}] {source.title}
        <ExternalLink className="ml-1 inline h-3.5 w-3.5" aria-label="(opens in a new tab)" />
      </a>
      <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
        {source.publisher} · {formatDate(source.published_at)}
      </p>
    </div>
  )
}

function ClaimCard({ claim, sourcesById }) {
  return (
    <Card>
      <article aria-label={`Claim: ${claim.text}`}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <h3 className="min-w-0 flex-1 basis-64 break-words text-lg font-semibold">{claim.text}</h3>
          <VerdictPill verdict={claim.verdict} />
        </div>
        {claim.excerpt !== claim.text && (
          <p className="mt-1 break-words text-sm text-slate-500 dark:text-slate-400">From your text: “{claim.excerpt}”</p>
        )}

        <p className="mt-4 text-sm font-semibold">Why this verdict</p>
        <p className="mt-1 text-sm leading-6 text-slate-700 dark:text-slate-200">{claim.explanation}</p>
        {claim.conflicting_evidence && (
          <p className="mt-2 text-sm font-medium text-amber-700 dark:text-amber-300">Sources conflict on this claim.</p>
        )}

        {stances.map(({ key, title, border }) => {
          const items = claim.evidence.filter((item) => item.stance === key)
          if (items.length === 0) return null
          return (
            <section key={key} className="mt-5">
              <h4 className="text-sm font-semibold">{title} ({items.length})</h4>
              <ul className="mt-2 space-y-4">
                {items.map((item) => (
                  <li key={`${item.source_id}-${item.quote}`} className={clsx('border-l-4 pl-4', border)}>
                    <blockquote className="mb-2 break-words text-sm leading-6">“{item.quote}”</blockquote>
                    <SourceLink source={sourcesById[item.source_id]} />
                  </li>
                ))}
              </ul>
            </section>
          )
        })}

        {claim.search_queries.length > 0 && (
          <details className="mt-5 text-sm text-slate-500 dark:text-slate-400">
            <summary className="cursor-pointer">Search queries used ({claim.search_queries.length})</summary>
            <ul className="mt-2 list-disc space-y-1 pl-5">
              {claim.search_queries.map((query) => <li key={query} className="break-words">{query}</li>)}
            </ul>
          </details>
        )}
      </article>
    </Card>
  )
}

function InvestigationResult({ result }) {
  const sourcesById = Object.fromEntries(result.sources.map((source) => [source.id, source]))
  const quoted = new Set(result.claims.flatMap((claim) => claim.evidence.map((item) => item.source_id)))
  const unquoted = result.sources.filter((source) => !quoted.has(source.id))

  return (
    <div className="space-y-6">
      <Card>
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-xl font-bold">Overall finding</h2>
          <VerdictPill verdict={result.verdict} />
        </div>
        <p className="mt-2 text-sm leading-6 text-slate-700 dark:text-slate-200">{result.explanation}</p>
        <p className="mt-3 text-xs leading-5 text-slate-500 dark:text-slate-400">
          {result.note} Checked {new Date(result.checked_at).toLocaleString()}.
        </p>
      </Card>

      {result.claims.map((claim) => <ClaimCard key={claim.id} claim={claim} sourcesById={sourcesById} />)}

      {unquoted.length > 0 && (
        <Card>
          <h2 className="font-semibold">Also retrieved, not used as evidence ({unquoted.length})</h2>
          <ul className="mt-3 space-y-3">
            {unquoted.map((source) => <li key={source.id}><SourceLink source={source} /></li>)}
          </ul>
        </Card>
      )}
    </div>
  )
}

export default function EvidenceExplorer() {
  const location = useLocation()
  const [text, setText] = useState(() => String(location.state?.text || '').slice(0, MAX_CHARS))
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')

  const handleSubmit = async (event) => {
    event.preventDefault()
    if (!text.trim()) {
      toast.error('Please enter a claim or article')
      return
    }
    setLoading(true)
    setResult(null)
    setError('')
    try {
      const { data } = await evidenceService.investigate(text.trim())
      setResult(data)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div>
        <h1 className="text-3xl font-bold">Evidence Explorer</h1>
        <p className="mt-1 text-slate-500 dark:text-slate-400">Break a story into claims and see what the reporting says about each one.</p>
      </div>

      <Card>
        <form onSubmit={handleSubmit}>
          <label htmlFor="evidence-text" className="mb-2 block text-sm font-medium">Claim or article text</label>
          <textarea
            id="evidence-text"
            className="input-field min-h-[160px] resize-y"
            placeholder="Paste a claim or a news article..."
            maxLength={MAX_CHARS}
            value={text}
            disabled={loading}
            onChange={(event) => setText(event.target.value)}
          />
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">Up to 5 main claims are checked per investigation.</p>
          <button type="submit" disabled={loading} className="btn-primary mt-4">
            <Search className="h-4 w-4" /> Investigate claims
          </button>
        </form>
      </Card>

      {loading && (
        <Card className="flex items-center gap-3 text-sm text-slate-600 dark:text-slate-300">
          <LoadingSpinner size="sm" /> Extracting claims and searching news sources. This can take up to a minute.
        </Card>
      )}
      {error && (
        <div role="alert" className="card text-sm text-red-700 dark:text-red-300">{error}</div>
      )}
      {result && <InvestigationResult result={result} />}
    </div>
  )
}
