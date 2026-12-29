import { useEffect, useRef, useState } from 'react'
import { MessageCircleQuestion, Send } from 'lucide-react'
import LoadingSpinner from '../common/LoadingSpinner'
import ErrorNotice from '../common/ErrorNotice'
import EvidenceQuote from './Evidence'
import { investigationService } from '../../services'
import { errorMessage } from '../../services/api'

const MAX_QUESTION = 500

function References({ items }) {
  return (
    <ul className="mt-2 space-y-3">
      {items.map((item) => (
        <li key={item.ref_id}>
          {item.kind === 'ARTICLE_SENTENCE' || item.kind === 'HEADLINE' ? <EvidenceQuote item={item} showStance /> : (
            <details className="text-xs text-slate-600 dark:text-slate-400">
              <summary className="cursor-pointer">{item.kind === 'SOURCE' ? `About the source: ${item.publisher || 'unknown publisher'}` : 'From the result of this investigation'}</summary>
              <p className="mt-1 break-words pl-4">{item.text}</p>
            </details>
          )}
        </li>
      ))}
    </ul>
  )
}

// Every headline is always in the reply, so only sentences from articles count as a match.
const sentences = (items) => items.filter((item) => item.kind === 'ARTICLE_SENTENCE')

/** Shown when the AI cannot answer: the publishers' own sentences, without any interpretation. */
function Passages({ investigationId, question }) {
  const [items, setItems] = useState(null)
  const [state, setState] = useState('idle')

  const find = async () => {
    setState('loading')
    try {
      const { data } = await investigationService.passages(investigationId, question)
      setItems(sentences(data))
      setState('done')
    } catch {
      setState('failed')
    }
  }

  if (state === 'done') {
    return (
      <div className="mt-4 rounded-2xl bg-slate-100 px-4 py-3 text-sm dark:bg-slate-800">
        <p className="font-semibold">Related passages, not an answer</p>
        {items.length === 0
          ? <p className="mt-1">No readable article passage was found for this question.</p>
          : <div className="max-h-80 overflow-y-auto"><References items={items} /></div>}
      </div>
    )
  }
  return (
    <div className="mt-3 text-sm">
      <button type="button" disabled={state === 'loading'} onClick={find} className="font-semibold underline">Show related passages without AI</button>
      {state === 'failed' && <p role="alert" className="mt-1">The passages could not be loaded.</p>}
    </div>
  )
}

function Answer({ exchange }) {
  return (
    <li className="space-y-3">
      <p className="ml-8 break-words rounded-2xl rounded-br-sm bg-brand-600 px-4 py-2.5 text-sm text-white">
        <span className="sr-only">You asked: </span>{exchange.question}
      </p>
      <div className="mr-2 space-y-4 rounded-2xl rounded-bl-sm bg-slate-100 px-4 py-3 text-sm dark:bg-slate-800">
        {exchange.points.map((point, index) => (
          <div key={index}>
            <p className="break-words leading-6">{point.text}</p>
            <References items={point.references} />
          </div>
        ))}
        {exchange.note && <p className="text-slate-700 dark:text-slate-300">{exchange.note}</p>}
      </div>
    </li>
  )
}

export default function EvidenceChat({ investigationId, suggestions = [] }) {
  const [exchanges, setExchanges] = useState(null)
  const [question, setQuestion] = useState('')
  const [pending, setPending] = useState('')
  const [error, setError] = useState('')
  const [failed, setFailed] = useState('')
  const [historyError, setHistoryError] = useState('')
  const listRef = useRef(null)

  useEffect(() => {
    let active = true
    setExchanges(null)
    setHistoryError('')
    investigationService.messages(investigationId)
      .then(({ data }) => active && setExchanges(data))
      .catch((err) => {
        if (!active) return
        setExchanges([])
        setHistoryError(errorMessage(err, 'Earlier questions could not be loaded.'))
      })
    return () => { active = false }
  }, [investigationId])

  useEffect(() => {
    const list = listRef.current
    if (list) list.scrollTop = list.scrollHeight
  }, [exchanges, pending])

  const ask = async (text) => {
    const asked = text.trim()
    if (!asked || pending) return
    setPending(asked)
    setError('')
    try {
      const { data } = await investigationService.ask(investigationId, asked)
      setExchanges((previous) => [...(previous || []), data])
      setQuestion('')
    } catch (err) {
      // The question stays in the box, so it can be sent again.
      setQuestion(asked)
      setFailed(asked)
      setError(errorMessage(err, 'Your question could not be answered.'))
    } finally {
      setPending('')
    }
  }

  const asked = new Set((exchanges || []).map((item) => item.question))
  const open = suggestions.filter((item) => !asked.has(item))

  return (
    <section id="questions" aria-label="Ask about the evidence" className="card scroll-mt-24 flex flex-col p-4 sm:p-5 lg:max-h-[calc(100vh-7rem)]">
      <h2 className="flex items-center gap-2 text-lg font-bold"><MessageCircleQuestion className="h-5 w-5 text-brand-600" aria-hidden="true" /> Ask about the evidence</h2>
      <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">Answers use only the sources of this investigation.</p>

      <div ref={listRef} className="mt-4 min-h-0 flex-1 overflow-y-auto" aria-live="polite">
        {exchanges === null && <LoadingSpinner size="sm" />}
        {historyError && <ErrorNotice>{historyError}</ErrorNotice>}
        {exchanges?.length === 0 && !pending && !historyError && (
          <p className="text-sm text-slate-600 dark:text-slate-400">No questions yet. Pick one below or write your own.</p>
        )}
        <ul className="space-y-5">
          {exchanges?.map((item) => <Answer key={item.id} exchange={item} />)}
          {pending && (
            <li className="space-y-3">
              <p className="ml-8 break-words rounded-2xl rounded-br-sm bg-brand-600 px-4 py-2.5 text-sm text-white">{pending}</p>
              <p className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-400"><LoadingSpinner size="sm" /> Looking through the evidence…</p>
            </li>
          )}
        </ul>
      </div>

      {error && <div className="mt-4"><ErrorNotice>{error}</ErrorNotice><Passages key={failed} investigationId={investigationId} question={failed} /></div>}
      {open.length > 0 && !pending && (
        <ul className="mt-4 flex flex-wrap gap-2" aria-label="Suggested questions">
          {open.slice(0, 4).map((item) => (
            <li key={item}>
              <button type="button" onClick={() => ask(item)} className="rounded-xl border border-slate-300 px-3 py-1.5 text-left text-xs font-medium hover:border-brand-500 hover:text-brand-700 dark:border-slate-700 dark:hover:text-brand-300">{item}</button>
            </li>
          ))}
        </ul>
      )}
      <form className="mt-4 flex items-end gap-2" onSubmit={(event) => { event.preventDefault(); ask(question) }}>
        <label htmlFor="evidence-question" className="sr-only">Your question</label>
        <textarea
          id="evidence-question" rows={2} maxLength={MAX_QUESTION} className="input-field resize-none" placeholder="Ask in English or Tamil"
          value={question} disabled={!!pending} onChange={(event) => setQuestion(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); ask(question) }
          }}
        />
        <button type="submit" disabled={!!pending || !question.trim()} className="btn-primary px-3" aria-label="Send question"><Send className="h-4 w-4" /></button>
      </form>
    </section>
  )
}
