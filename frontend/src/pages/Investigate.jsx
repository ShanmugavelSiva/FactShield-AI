import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import clsx from 'clsx'
import { FileText, Link as LinkIcon, Search } from 'lucide-react'
import Card from '../components/common/Card'
import ErrorNotice from '../components/common/ErrorNotice'
import LoadingSpinner from '../components/common/LoadingSpinner'
import { investigationService } from '../services'
import { errorMessage } from '../services/api'

const MAX_CHARS = 8000
const modes = [
  { key: 'text', label: 'Claim or article text', icon: FileText },
  { key: 'url', label: 'Article link', icon: LinkIcon },
]
const examples = ['5G towers spread COVID-19.', 'இந்தியா 2026 ஆண்கள் டி20 உலகக் கோப்பையை வென்றது.']

const stages = {
  WAITING: 'Waiting for a free place',
  READING_SUBMISSION: 'Reading the submitted article',
  FINDING_CLAIMS: 'Finding the claims',
  SEARCHING: 'Searching for reports',
  READING_ARTICLES: 'Reading the articles that allow it',
  ASSESSING: 'Comparing the evidence with each claim',
}
const POLL_MS = 2000
const MAX_FAILED_POLLS = 15
// Remembered for this tab, so that a reload or another page does not lose a running investigation.
const JOB = 'factshield_job'
const savedJob = () => { try { return sessionStorage.getItem(JOB) } catch { return null } }
const saveJob = (id) => { try { if (id) sessionStorage.setItem(JOB, id); else sessionStorage.removeItem(JOB) } catch { /* not kept */ } }

function isWebAddress(value) {
  try { return ['http:', 'https:'].includes(new URL(value).protocol) } catch { return false }
}

export default function Investigate() {
  const { state } = useLocation()
  const navigate = useNavigate()
  const [mode, setMode] = useState(state?.url ? 'url' : 'text')
  const [text, setText] = useState(() => String(state?.text || '').slice(0, MAX_CHARS))
  const [url, setUrl] = useState(() => String(state?.url || ''))
  const [job, setJob] = useState(() => (state?.text || state?.url ? null : savedJob()))
  const [stage, setStage] = useState('WAITING')
  const [loading, setLoading] = useState(!!job)
  const [seconds, setSeconds] = useState(0)
  const [error, setError] = useState('')
  const [invalid, setInvalid] = useState('')

  useEffect(() => {
    if (!loading) return undefined
    setSeconds(0)
    const timer = setInterval(() => setSeconds((value) => value + 1), 1000)
    return () => clearInterval(timer)
  }, [loading])

  useEffect(() => {
    if (!job) return undefined
    let active = true
    let timer
    let failed = 0
    const end = (message) => {
      saveJob(null)
      setJob(null)
      setLoading(false)
      setError(message)
    }
    const check = async () => {
      try {
        const { data } = await investigationService.job(job)
        if (!active) return
        failed = 0
        setStage(data.stage)
        if (data.status === 'DONE') {
          saveJob(null)
          navigate(`/investigations/${data.result_id}`, { replace: true })
          return
        }
        if (data.status === 'FAILED') { end(data.error || 'The investigation failed. Please try again.'); return }
      } catch (err) {
        if (!active) return
        failed += 1
        // The investigation goes on without this page, so a short loss of connection is not its end.
        const refused = [401, 403, 404].includes(err.response?.status)
        if (refused || failed >= MAX_FAILED_POLLS) { end(errorMessage(err)); return }
      }
      timer = setTimeout(check, POLL_MS)
    }
    check()
    return () => { active = false; clearTimeout(timer) }
  }, [job, navigate])

  const submit = async (event) => {
    event.preventDefault()
    const value = (mode === 'text' ? text : url).trim()
    const problem = !value
      ? (mode === 'text' ? 'Enter a claim or an article first.' : 'Enter the link of an article first.')
      : mode === 'url' && !isWebAddress(value) ? 'Enter a complete link that starts with https:// or http://.' : ''
    setInvalid(problem)
    setError('')
    if (problem) return
    setLoading(true)
    try {
      const { data } = await investigationService.start({ [mode]: value })
      saveJob(data.id)
      setStage(data.stage)
      setJob(data.id)
    } catch (err) {
      setError(errorMessage(err, 'The investigation failed. Please try again.'))
      setLoading(false)
    }
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h1 className="text-3xl font-bold">Investigate a story</h1>
        <p className="mt-2 text-slate-600 dark:text-slate-400">See what publishers actually wrote about each claim, for and against. Works in English and Tamil.</p>
      </div>
      <Card>
        <form onSubmit={submit} noValidate>
          <div className="mb-4 flex flex-wrap gap-2" role="group" aria-label="What do you want to check?">
            {modes.map(({ key, label, icon: Icon }) => (
              <button
                key={key} type="button" aria-pressed={mode === key} disabled={loading}
                onClick={() => { setMode(key); setInvalid(''); setError('') }}
                className={clsx('inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-medium transition', mode === key ? 'bg-brand-600 text-white' : 'bg-slate-100 hover:bg-slate-200 dark:bg-slate-800 dark:hover:bg-slate-700')}
              >
                <Icon className="h-4 w-4" aria-hidden="true" /> {label}
              </button>
            ))}
          </div>
          {mode === 'text' ? (
            <>
              <label htmlFor="story-text" className="mb-2 block text-sm font-medium">Claim or article text</label>
              <textarea
                id="story-text" className="input-field min-h-[160px] resize-y" maxLength={MAX_CHARS} disabled={loading} value={text}
                aria-invalid={!!invalid} aria-describedby="story-help" onChange={(event) => { setText(event.target.value); setInvalid('') }}
              />
            </>
          ) : (
            <>
              <label htmlFor="story-url" className="mb-2 block text-sm font-medium">Article link</label>
              <input
                id="story-url" type="url" inputMode="url" className="input-field" placeholder="https://" disabled={loading} value={url}
                aria-invalid={!!invalid} aria-describedby="story-help" onChange={(event) => { setUrl(event.target.value); setInvalid('') }}
              />
            </>
          )}
          <p id="story-help" className={clsx('mt-2 text-sm', invalid ? 'font-medium text-red-700 dark:text-red-300' : 'text-slate-600 dark:text-slate-400')} role={invalid ? 'alert' : undefined}>
            {invalid || (mode === 'text' ? 'Up to 5 main claims are checked.' : 'The article is split into claims. It is not used as evidence for itself.')}
          </p>
          <button type="submit" disabled={loading} className="btn-primary mt-4 w-full py-3 sm:w-auto"><Search className="h-4 w-4" aria-hidden="true" /> Investigate</button>
        </form>
        {mode === 'text' && !text && !loading && (
          <div className="mt-5 border-t border-slate-200 pt-4 dark:border-slate-800">
            <p className="text-sm font-medium">Or try an example</p>
            <div className="mt-2 flex flex-wrap gap-2">
              {examples.map((item) => (
                <button key={item} type="button" onClick={() => setText(item)} className="rounded-xl border border-slate-300 px-3 py-1.5 text-left text-sm hover:border-brand-500 dark:border-slate-700">{item}</button>
              ))}
            </div>
          </div>
        )}
      </Card>
      {loading && (
        <Card role="status">
          <p className="flex items-center gap-3 font-medium"><LoadingSpinner size="sm" /> Investigating… {seconds}s</p>
          <p className="mt-2 text-sm text-slate-600 dark:text-slate-400">{stages[stage] || 'Working'}. This can take a few minutes. You can leave this page: the result will be in <Link to="/investigations" className="font-medium underline">My investigations</Link>.</p>
        </Card>
      )}
      {error && <ErrorNotice title="The investigation could not be completed">{error}</ErrorNotice>}
    </div>
  )
}
