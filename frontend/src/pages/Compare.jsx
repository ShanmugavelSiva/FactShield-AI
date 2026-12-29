import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { GitCompare } from 'lucide-react'
import Card from '../components/common/Card'
import ErrorNotice from '../components/common/ErrorNotice'
import LoadingSpinner from '../components/common/LoadingSpinner'
import { CardSkeleton } from '../components/common/Skeleton'
import EvidenceQuote, { PublisherLink } from '../components/investigation/Evidence'
import { extraction, formatDate } from '../components/investigation/format'
import SharePanel from '../components/investigation/SharePanel'
import { comparisonService } from '../services'
import { errorMessage } from '../services/api'

const groups = [
  { kind: 'CONTRADICTION', title: 'Contradictions', help: 'Both cannot be true about the same thing.' },
  { kind: 'COMMON', title: 'What both report' },
  { kind: 'DIFFERENT_TIME', title: 'Different moments', help: 'The reports describe different points in time, so they do not contradict each other.' },
  { kind: 'DIFFERENT_EMPHASIS', title: 'Different emphasis' },
  { kind: 'ONLY_A', title: 'Only in article A' },
  { kind: 'ONLY_B', title: 'Only in article B' },
]

function ArticleCard({ label, source }) {
  const status = extraction[source.extraction_status]
  return (
    <Card>
      <p className="text-sm font-semibold text-slate-600 dark:text-slate-400">Article {label}</p>
      <h2 className="mt-1 break-words font-semibold"><PublisherLink url={source.url}>{source.title || source.url}</PublisherLink></h2>
      <p className="mt-2 text-sm text-slate-700 dark:text-slate-300">{source.publisher || 'Unknown publisher'} · {formatDate(source.publication_date)}</p>
      {!status?.good && <p className="mt-1 text-sm font-medium text-amber-800 dark:text-amber-300">{status?.label}</p>}
    </Card>
  )
}

function Side({ label, items }) {
  if (items.length === 0) return null
  return (
    <div className="min-w-0 space-y-3">
      <p className="text-xs font-semibold text-slate-600 dark:text-slate-400">Article {label}</p>
      {items.map((item) => <EvidenceQuote key={item.ref_id} item={item} />)}
    </div>
  )
}

export function ComparisonResult({ result }) {
  const names = { both: result.entities.filter((item) => item.in_a && item.in_b), a: result.entities.filter((item) => !item.in_b), b: result.entities.filter((item) => !item.in_a) }
  return (
    <div className="space-y-6">
      <div className="grid gap-4 sm:grid-cols-2"><ArticleCard label="A" source={result.a} /><ArticleCard label="B" source={result.b} /></div>
      <Card>
        <h2 className="text-lg font-bold">Overview</h2>
        <p className="mt-1 text-sm leading-6">{result.explanation}</p>
        {result.limitations.length > 0 && <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-slate-700 dark:text-slate-300">{result.limitations.map((note) => <li key={note}>{note}</li>)}</ul>}
      </Card>
      {groups.map(({ kind, title, help }) => {
        const points = result.points.filter((point) => point.kind === kind)
        if (points.length === 0) return null
        return (
          <Card key={kind}>
            <h2 className="text-lg font-bold">{title}</h2>
            {help && <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">{help}</p>}
            <ul className="mt-4 space-y-6">
              {points.map((point) => (
                <li key={point.summary}>
                  <p className="break-words font-medium">{point.summary}</p>
                  <div className="mt-3 grid gap-4 sm:grid-cols-2"><Side label="A" items={point.a} /><Side label="B" items={point.b} /></div>
                </li>
              ))}
            </ul>
          </Card>
        )
      })}
      {result.entities.length > 0 && (
        <Card>
          <h2 className="text-lg font-bold">People, places and organisations</h2>
          <dl className="mt-3 space-y-2 text-sm">
            {[['In both', names.both], ['Only in A', names.a], ['Only in B', names.b]].map(([label, items]) => items.length > 0 && (
              <div key={label}><dt className="inline font-semibold">{label}: </dt><dd className="inline break-words">{items.map((item) => item.name).join(', ')}</dd></div>
            ))}
          </dl>
        </Card>
      )}
    </div>
  )
}

export default function Compare() {
  const { id } = useParams()
  const { state } = useLocation()
  const navigate = useNavigate()
  const [urls, setUrls] = useState({ a: state?.a || '', b: state?.b || '' })
  const [result, setResult] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!id) { setResult(null); return undefined }
    if (result?.id === id) return undefined
    let active = true
    setError('')
    comparisonService.get(id)
      .then(({ data }) => { if (active) { setResult(data); setUrls({ a: data.a.url, b: data.b.url }) } })
      .catch((err) => active && setError(errorMessage(err)))
    return () => { active = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id])

  const submit = async (event) => {
    event.preventDefault()
    const [a, b] = [urls.a.trim(), urls.b.trim()]
    if (!a || !b) { setError('Enter the links of two articles.'); return }
    if (a === b) { setError('Enter two different articles.'); return }
    setLoading(true)
    setError('')
    setResult(null)
    try {
      const { data } = await comparisonService.create(a, b)
      setResult(data)
      navigate(`/comparisons/${data.id}`, { replace: true })
    } catch (err) {
      setError(errorMessage(err, 'The comparison failed. Please try again.'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <h1 className="text-3xl font-bold">Compare two articles</h1>
        <p className="mt-2 text-slate-600 dark:text-slate-400">See what both report, where they contradict each other and what one leaves out.</p>
      </div>
      <Card className="print:hidden">
        <form onSubmit={submit} noValidate className="grid gap-4 sm:grid-cols-2">
          {['a', 'b'].map((side) => (
            <div key={side}>
              <label htmlFor={`url-${side}`} className="mb-2 block text-sm font-medium">Link of article {side.toUpperCase()}</label>
              <input id={`url-${side}`} type="url" className="input-field" placeholder="https://" disabled={loading} value={urls[side]} onChange={(event) => setUrls({ ...urls, [side]: event.target.value })} />
            </div>
          ))}
          <div className="sm:col-span-2"><button type="submit" className="btn-primary" disabled={loading}><GitCompare className="h-4 w-4" aria-hidden="true" /> Compare</button></div>
        </form>
      </Card>
      {loading && <Card role="status" className="flex items-center gap-3 text-sm"><LoadingSpinner size="sm" /> Reading and comparing both articles. This can take a minute.</Card>}
      {error && <ErrorNotice>{error}</ErrorNotice>}
      {id && !result && !error && !loading && <CardSkeleton />}
      {result && <SharePanel key={result.id} id={result.id} kind="comparison" />}
      {result && <ComparisonResult result={result} />}
      {!id && !result && !loading && <p className="text-sm text-slate-600 dark:text-slate-400">You can also select two sources inside an <Link to="/investigations" className="font-medium underline">investigation</Link>.</p>}
    </div>
  )
}
