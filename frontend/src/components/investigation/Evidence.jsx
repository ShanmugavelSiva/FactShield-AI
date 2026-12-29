import clsx from 'clsx'
import { ExternalLink } from 'lucide-react'
import { formatDate } from './format'

export const stances = [
  { key: 'supports', title: 'Supporting evidence', label: 'Supports', border: 'border-emerald-500', text: 'text-emerald-700 dark:text-emerald-300' },
  { key: 'contradicts', title: 'Contradicting evidence', label: 'Contradicts', border: 'border-red-500', text: 'text-red-700 dark:text-red-300' },
  { key: 'context', title: 'Related context', label: 'Context', border: 'border-slate-400', text: 'text-slate-600 dark:text-slate-300' },
]

export function PublisherLink({ url, children }) {
  return (
    <a href={url} target="_blank" rel="noopener noreferrer" className="break-words font-medium text-brand-700 underline dark:text-brand-300">
      {children}<ExternalLink className="ml-1 inline h-3 w-3" aria-label="(opens in a new tab)" />
    </a>
  )
}

/** One sentence exactly as the publisher wrote it, with where it comes from. */
export default function EvidenceQuote({ item, showStance = false }) {
  const stance = stances.find(({ key }) => key === item.stance)
  // Explanations name sources as [S1].
  const label = (item.source_id || item.ref_id || '').match(/^S\d+/)?.[0]
  return (
    <figure className={clsx('border-l-4 pl-4', stance?.border || 'border-slate-400')}>
      {showStance && stance && <p className={clsx('text-xs font-semibold', stance.text)}>{stance.label}</p>}
      {item.context_before && <p className="break-words text-xs leading-5 text-slate-500 dark:text-slate-400">…{item.context_before}</p>}
      <blockquote className="break-words text-sm leading-6">“{item.quote ?? item.text}”</blockquote>
      <figcaption className="mt-1 text-xs text-slate-600 dark:text-slate-400">
        {label && `[${label}] `}<PublisherLink url={item.url}>{item.publisher || 'Open source'}</PublisherLink>
        {' · '}{formatDate(item.publication_date)}{item.kind === 'HEADLINE' && ` · ${item.origin || 'headline'}`}
      </figcaption>
    </figure>
  )
}
