import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Search, ShieldCheck } from 'lucide-react'
import Card from '../components/common/Card'
import ErrorNotice from '../components/common/ErrorNotice'
import LoadingSpinner from '../components/common/LoadingSpinner'
import VerdictPill from '../components/common/VerdictPill'
import EvidenceQuote, { stances } from '../components/investigation/Evidence'
import { useFeatures } from '../context/FeaturesContext'
import { verificationService } from '../services'
import { errorMessage } from '../services/api'

const MAX_CHARS = 2000

function CheckedClaim({ claim, origin }) {
  return (
    <Card>
      <article aria-label={`Claim: ${claim.text}`}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <h3 className="min-w-0 flex-1 basis-64 break-words text-lg font-semibold">{claim.text}</h3>
          <VerdictPill verdict={claim.result} />
        </div>
        <p className="mt-3 break-words text-sm leading-6 text-slate-700 dark:text-slate-200">{claim.explanation}</p>
        {claim.conflicting_evidence && <p className="mt-2 text-sm font-medium text-amber-700 dark:text-amber-300">Sources conflict on this claim.</p>}
        {stances.map(({ key, title }) => {
          const items = claim.evidence.filter((item) => item.stance === key)
          if (items.length === 0) return null
          return (
            <section key={key} className="mt-5">
              <h4 className="text-sm font-semibold">{title} ({items.length})</h4>
              <ul className="mt-2 space-y-4">
                {items.map((item) => (
                  <li key={`${item.url}-${item.quote}`}>
                    <EvidenceQuote item={{ ...item, kind: item.from_article ? 'ARTICLE_SENTENCE' : 'HEADLINE', origin }} />
                    {item.title && item.title !== item.quote && <p className="mt-1 break-words pl-5 text-xs text-slate-600 dark:text-slate-400">{item.title}</p>}
                  </li>
                ))}
              </ul>
            </section>
          )
        })}
        {claim.limitations.length > 0 && (
          <ul className="mt-5 list-disc space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-400">
            {claim.limitations.map((text) => <li key={text}>{text}</li>)}
          </ul>
        )}
      </article>
    </Card>
  )
}

export default function FactVerification() {
  const features = useFeatures()
  const [claim, setClaim] = useState('')
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')

  const submit = async (event) => {
    event.preventDefault()
    setResult(null)
    if (!claim.trim()) { setError('Enter a claim first.'); return }
    setError('')
    setLoading(true)
    try { setResult((await verificationService.verify(claim.trim())).data) } catch (err) { setError(errorMessage(err, 'The claim was not checked. Please try again.')) }
    setLoading(false)
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-3xl font-bold"><ShieldCheck className="h-8 w-8 text-brand-600" aria-hidden="true" /> Quick check</h1>
        <p className="mt-2 text-slate-600 dark:text-slate-400">
          Check one statement against what publishers wrote. In English or Tamil.
          {features?.investigations && <> To keep a report and ask questions about it, use <Link to="/investigate" className="font-medium underline">Investigate</Link>.</>}
        </p>
      </div>
      <Card>
        <form onSubmit={submit} noValidate>
          <label htmlFor="verify-claim" className="mb-2 block text-sm font-medium">Claim</label>
          <textarea id="verify-claim" className="input-field min-h-[110px] resize-y" maxLength={MAX_CHARS} disabled={loading} value={claim} onChange={(event) => { setClaim(event.target.value); setError('') }} />
          <button type="submit" disabled={loading} className="btn-primary mt-4"><Search className="h-4 w-4" aria-hidden="true" /> Check the claim</button>
        </form>
      </Card>
      {loading && (
        <div role="status" className="card flex items-center gap-3 text-sm text-slate-600 dark:text-slate-300"><LoadingSpinner size="sm" /> Searching for reports and comparing them with the claim. This can take a few minutes.</div>
      )}
      {error && <ErrorNotice title={claim.trim() ? 'No result' : undefined}>{error}</ErrorNotice>}
      {result && (
        <section aria-label="Result" className="space-y-6">
          <Card>
            <div className="flex flex-wrap items-center gap-3"><h2 className="text-xl font-bold">Result</h2><VerdictPill verdict={result.result} /></div>
            <p className="mt-2 break-words text-sm leading-6 text-slate-700 dark:text-slate-200">{result.explanation}</p>
            <p className="mt-3 text-sm text-slate-600 dark:text-slate-400">
              {result.evidence_scope === 'full_articles' ? 'Based on full articles where the publisher allows reading them, and on headlines.' : 'Based only on headlines and short snippets. The full articles were not read.'}
            </p>
            {result.skipped_claims.length > 0 && (
              <div className="mt-3 text-sm">
                <p className="font-medium">Not checked:</p>
                <ul className="list-disc pl-5">{result.skipped_claims.map((text) => <li key={text} className="break-words">{text}</li>)}</ul>
              </div>
            )}
            <p className="mt-3 text-xs text-slate-500 dark:text-slate-400">{result.note}</p>
          </Card>
          {result.claims.map((item, index) => <CheckedClaim key={`${index}-${item.text}`} claim={item} origin={result.evidence_scope === 'full_articles' ? 'headline' : 'headline or snippet'} />)}
        </section>
      )}
    </div>
  )
}
