import clsx from 'clsx'
import Card from '../common/Card'
import VerdictPill from '../common/VerdictPill'
import EvidenceQuote, { PublisherLink, stances } from './Evidence'
import { extraction, formatDate } from './format'

/** How many publishers count. Only `publisher_check` knows who was read in full. */
function Publishers({ claim }) {
  const check = claim.publisher_check
  if (!check) {
    // An older report, or a claim that was not settled. `publishers` includes headlines.
    if (!(claim.publishers > 0)) return null
    return <p className="mt-2 text-xs text-slate-600 dark:text-slate-400">Publishers cited for or against this claim: {claim.publishers}. This may include some known only by a headline.</p>
  }
  return (
    <div className="mt-2 text-xs leading-5 text-slate-600 dark:text-slate-400">
      <p>Separate publishers with a full article behind this result: {check.full_articles.length}{check.full_articles.length > 0 && ` (${check.full_articles.join(', ')})`}</p>
      {check.headline_only.length > 0 && <p>Headline-only sources, not counted: {check.headline_only.length} ({check.headline_only.join(', ')})</p>}
      <p>Confirmation by {check.required} publishers: {check.passed ? 'established' : 'not established'}</p>
    </div>
  )
}

function ClaimCard({ claim, number }) {
  return (
    <Card className="break-inside-avoid-page">
      <article aria-label={`Claim: ${claim.text}`}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <h3 className="min-w-0 flex-1 basis-64 break-words text-lg font-semibold">
            <span className="text-slate-500 dark:text-slate-400">{number}.</span> {claim.text}
          </h3>
          <VerdictPill verdict={claim.verdict} />
        </div>
        <p className="mt-3 break-words text-sm leading-6 text-slate-700 dark:text-slate-200">{claim.explanation}</p>
        <Publishers claim={claim} />
        {stances.map(({ key, title }) => {
          const items = claim.evidence.filter((item) => item.stance === key)
          if (items.length === 0) return null
          return (
            <section key={key} className="mt-5">
              <h4 className="text-sm font-semibold">{title} ({items.length})</h4>
              <ul className="mt-2 space-y-4">
                {items.map((item) => <li key={item.evidence_id}><EvidenceQuote item={item} /></li>)}
              </ul>
            </section>
          )
        })}
        {claim.limitations.length > 0 && (
          <section className="mt-5 rounded-xl bg-slate-50 p-4 dark:bg-slate-800/60">
            <h4 className="text-sm font-semibold">Keep in mind</h4>
            <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-slate-700 dark:text-slate-300">
              {claim.limitations.map((note) => <li key={note}>{note}</li>)}
            </ul>
          </section>
        )}
      </article>
    </Card>
  )
}

function Timeline({ timeline, sources }) {
  const undated = sources.filter((source) => timeline.undated.includes(source.source_id))
  if (timeline.entries.length === 0 && undated.length === 0) return null
  return (
    <Card>
      <h2 className="text-lg font-bold">Timeline</h2>
      <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">Publication dates, and full dates written in the quoted evidence.</p>
      <ol className="mt-4 space-y-4 border-l-2 border-slate-200 pl-5 dark:border-slate-700">
        {timeline.entries.map((entry) => (
          <li key={`${entry.kind}-${entry.date}-${entry.source_id}-${entry.text}`} className="relative text-sm">
            <span aria-hidden="true" className={clsx('absolute -left-[27px] top-1.5 h-3 w-3 rounded-full border-2 border-white dark:border-slate-900', entry.kind === 'PUBLISHED' ? 'bg-brand-600' : 'bg-amber-500')} />
            <p className="font-semibold">
              <time dateTime={entry.date}>{formatDate(entry.date)}</time>
              <span className="ml-2 text-xs font-normal text-slate-600 dark:text-slate-400">{entry.kind === 'PUBLISHED' ? 'Report published' : 'Date mentioned in a report'}</span>
            </p>
            <p className="mt-0.5 break-words">{entry.text}</p>
            <p className="text-xs"><PublisherLink url={entry.url}>{entry.publisher || 'Open source'}</PublisherLink></p>
          </li>
        ))}
      </ol>
      {undated.length > 0 && (
        <p className="mt-4 text-sm text-slate-600 dark:text-slate-400">
          Date unknown: {undated.map((source) => source.publisher || source.title || 'unnamed source').join(', ')}
        </p>
      )}
    </Card>
  )
}

export function SourceList({ sources, selected, onSelect }) {
  if (sources.length === 0) return <p className="mt-2 text-sm text-slate-600 dark:text-slate-400">No usable news source was found.</p>
  return (
    <ul className="mt-4 grid gap-3 sm:grid-cols-2">
      {sources.map((source) => {
        const status = extraction[source.extraction_status]
        return (
          <li key={source.source_id} className="flex flex-col rounded-xl border border-slate-200 p-4 text-sm dark:border-slate-700">
            <p className="font-semibold">[{source.source_id}] {source.publisher || 'Unknown publisher'}</p>
            <p className="mt-1 flex-1"><PublisherLink url={source.url}>{source.title || 'Open source'}</PublisherLink></p>
            <p className="mt-2 text-xs text-slate-600 dark:text-slate-400">
              {formatDate(source.publication_date)}{source.date_from === 'feed' && ' (from the news feed)'}
            </p>
            <p className={clsx('mt-1 text-xs font-medium', status?.good ? 'text-emerald-700 dark:text-emerald-300' : 'text-amber-800 dark:text-amber-300')}>{status?.label || 'Unknown'}</p>
            {source.same_text_as && <p className="mt-1 text-xs font-medium text-amber-800 dark:text-amber-300">Repeats {source.same_text_as}, so it is not counted as a separate source</p>}
            {onSelect && status?.good && (
              <label className="mt-3 flex items-center gap-2 text-xs print:hidden">
                <input type="checkbox" checked={selected.includes(source.url)} disabled={!selected.includes(source.url) && selected.length === 2} onChange={() => onSelect(source.url)} />
                Select to compare
              </label>
            )}
          </li>
        )
      })}
    </ul>
  )
}

/** The report itself. The private page, the shared page and the printed PDF all use it. */
export default function ReportView({ item, sourceActions, selected, onSelect }) {
  const { report, submission, timeline } = item
  return (
    <div className="space-y-6">
      <Card>
        <VerdictPill verdict={report.verdict} />
        <h1 className="mt-3 break-words text-2xl font-bold">{item.title}</h1>
        <p className="mt-2 text-sm leading-6 text-slate-700 dark:text-slate-200">{report.explanation}</p>
        {submission.url && (
          <p className="mt-3 text-sm">
            Submitted article: <PublisherLink url={submission.url}>{submission.publisher || submission.url}</PublisherLink> · {formatDate(submission.publication_date)}
          </p>
        )}
        <p className="mt-3 hidden whitespace-pre-wrap break-words text-sm print:block">Submitted text: {submission.text}</p>
        <details className="mt-3 text-sm print:hidden">
          <summary className="cursor-pointer font-medium">What was submitted</summary>
          <p className="mt-2 max-h-60 overflow-y-auto whitespace-pre-wrap break-words text-slate-700 dark:text-slate-300">{submission.text}</p>
          {submission.shortened && <p className="mt-2 text-xs text-slate-600 dark:text-slate-400">The article is longer. Only this part was split into claims.</p>}
        </details>
        <p className="mt-4 text-xs leading-5 text-slate-600 dark:text-slate-400">{report.note} Checked {new Date(report.checked_at).toLocaleString()}.</p>
      </Card>

      {report.claims.map((claim, index) => <ClaimCard key={claim.id} claim={claim} number={index + 1} />)}

      {report.skipped_claims?.length > 0 && (
        <Card>
          <h2 className="text-lg font-bold">Not checked</h2>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">The AI also listed these claims, but they could not be matched with your text.</p>
          <ul className="mt-3 list-disc space-y-1 pl-5 text-sm">{report.skipped_claims.map((claim) => <li key={claim} className="break-words">{claim}</li>)}</ul>
        </Card>
      )}

      <Card>
        <h2 className="text-lg font-bold">Sources ({report.sources.length})</h2>
        {(report.semantic_search === 'UNAVAILABLE' || report.semantic_search === 'PARTIAL') && (
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">Passages were {report.semantic_search === 'PARTIAL' ? 'partly' : 'only'} matched by keywords, because search by meaning was not available. Relevant passages with other words may be missing.</p>
        )}
        <SourceList sources={report.sources} selected={selected} onSelect={onSelect} />
        {sourceActions}
      </Card>

      <Timeline timeline={timeline} sources={report.sources} />
    </div>
  )
}
