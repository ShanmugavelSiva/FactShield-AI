import { useEffect, useState } from 'react'
import { Link, useLocation, useParams } from 'react-router-dom'
import { ArrowLeft, GitCompare } from 'lucide-react'
import Card from '../components/common/Card'
import ErrorNotice from '../components/common/ErrorNotice'
import { CardSkeleton } from '../components/common/Skeleton'
import EvidenceChat from '../components/investigation/EvidenceChat'
import ReportView from '../components/investigation/ReportView'
import SharePanel from '../components/investigation/SharePanel'
import { investigationService } from '../services'
import { errorMessage } from '../services/api'

function MlSignal({ signal }) {
  const known = signal.prediction === 'FAKE' || signal.prediction === 'REAL'
  return (
    <Card className="print:hidden">
      <h2 className="font-semibold">Writing-style model (experimental)</h2>
      <p className="mt-1 text-sm text-slate-700 dark:text-slate-300">
        {known
          ? `The style resembles ${signal.prediction === 'FAKE' ? 'fake' : 'real'} news examples (${Math.round(signal.confidence * 100)}% model score). This says nothing about whether the claims are true, and it did not influence the verdict.`
          : `${signal.explanation} It did not influence the verdict.`}
      </p>
    </Card>
  )
}

export default function InvestigationDetail() {
  const { id } = useParams()
  const { state } = useLocation()
  const [item, setItem] = useState(state?.item?.id === id ? state.item : null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [selected, setSelected] = useState([])

  useEffect(() => {
    if (item?.id === id) return undefined
    let active = true
    setItem(null)
    setError('')
    setSelected([])
    investigationService.get(id)
      .then(({ data }) => active && setItem(data))
      .catch((err) => active && setError(errorMessage(err, 'The investigation could not be loaded.')))
    return () => { active = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, attempt])

  if (error) return <ErrorNotice title="Investigation not available" onRetry={() => setAttempt(attempt + 1)}>{error}</ErrorNotice>
  if (!item) return <CardSkeleton />

  const toggle = (url) => setSelected((urls) => (urls.includes(url) ? urls.filter((value) => value !== url) : [...urls, url]))
  const readable = item.report.sources.filter((source) => source.extraction_status === 'FULL_ARTICLE')

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 print:hidden">
        <Link to="/investigations" className="inline-flex items-center gap-1 text-sm font-medium text-brand-700 dark:text-brand-300"><ArrowLeft className="h-4 w-4" aria-hidden="true" /> My investigations</Link>
        <a href="#questions" className="text-sm font-medium text-brand-700 underline dark:text-brand-300 lg:hidden">Ask about the evidence</a>
        <SharePanel id={item.id} />
      </div>
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_24rem] print:block">
        <div className="min-w-0 space-y-6">
          <ReportView
            item={item} selected={selected} onSelect={readable.length > 1 ? toggle : undefined}
            sourceActions={readable.length > 1 && (
              <div className="mt-4 print:hidden">
                {selected.length === 2
                  ? <Link to="/compare" state={{ a: selected[0], b: selected[1] }} className="btn-primary"><GitCompare className="h-4 w-4" aria-hidden="true" /> Compare these two reports</Link>
                  : <p className="text-sm text-slate-600 dark:text-slate-400">Select two fully read articles to compare them.</p>}
              </div>
            )}
          />
          {item.ml_signal && <MlSignal signal={item.ml_signal} />}
        </div>
        <div className="min-w-0 lg:sticky lg:top-24 print:hidden"><EvidenceChat investigationId={item.id} suggestions={item.suggested_questions} /></div>
      </div>
    </div>
  )
}
