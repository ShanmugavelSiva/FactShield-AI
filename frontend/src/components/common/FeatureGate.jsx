import { Link } from 'react-router-dom'
import { useFeatures } from '../../context/FeaturesContext'
import LoadingSpinner from './LoadingSpinner'
import ErrorNotice from './ErrorNotice'

export default function FeatureGate({ children }) {
  const features = useFeatures()
  if (!features) return <div className="flex min-h-[50vh] items-center justify-center"><LoadingSpinner size="lg" /></div>
  if (features.investigations) return children
  if (features.unreachable) {
    return <ErrorNotice title="The server could not be reached" onRetry={() => window.location.reload()}>Check your connection and try again.</ErrorNotice>
  }
  return (
    <div className="card mx-auto max-w-xl text-center">
      <h1 className="text-xl font-bold">Investigations are not switched on yet</h1>
      <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">This server does not offer full-article investigations. You can still check claims against news headlines.</p>
      <Link to="/evidence" className="btn-primary mt-5">Open Evidence Explorer</Link>
    </div>
  )
}
