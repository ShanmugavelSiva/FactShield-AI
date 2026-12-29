import clsx from 'clsx'
import { AlertTriangle, CheckCircle2, CircleHelp, CircleSlash, XCircle } from 'lucide-react'

const verdicts = {
  SUPPORTED: { label: 'Supported', icon: CheckCircle2, className: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-200' },
  REFUTED: { label: 'Refuted', icon: XCircle, className: 'bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200' },
  MISLEADING: { label: 'Misleading', icon: AlertTriangle, className: 'bg-amber-100 text-amber-900 dark:bg-amber-900 dark:text-amber-100' },
  UNVERIFIED: { label: 'Unverified', icon: CircleHelp, className: 'bg-slate-200 text-slate-800 dark:bg-slate-700 dark:text-slate-200' },
}
// Nothing was judged, for example because the AI service was down. That is not "unverified".
const none = { label: 'Not assessed', icon: CircleSlash, className: 'border border-slate-400 text-slate-700 dark:text-slate-300' }

export default function VerdictPill({ verdict }) {
  const { label, icon: Icon, className } = verdicts[verdict] || none
  return (
    <span className={clsx('inline-flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1 text-xs font-bold', className)}>
      <Icon className="h-3.5 w-3.5" aria-hidden="true" /> {label}
    </span>
  )
}
