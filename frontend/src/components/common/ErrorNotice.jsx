export default function ErrorNotice({ title, children, onRetry }) {
  return (
    <div role="alert" className="rounded-2xl border border-red-300 bg-red-50 p-4 text-sm text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
      {title && <p className="font-semibold">{title}</p>}
      <p className={title ? 'mt-1' : ''}>{children}</p>
      {onRetry && <button type="button" onClick={onRetry} className="mt-3 font-semibold underline">Try again</button>}
    </div>
  )
}
