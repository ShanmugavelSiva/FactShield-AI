import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import ErrorNotice from '../components/common/ErrorNotice'
import { CardSkeleton } from '../components/common/Skeleton'
import { comparisonService } from '../services'
import { errorMessage } from '../services/api'
import { ComparisonResult } from './Compare'

export default function SharedComparison() {
  const { token } = useParams()
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    comparisonService.shared(token)
      .then(({ data }) => active && setResult(data))
      .catch((err) => active && setError(errorMessage(err)))
    return () => { active = false }
  }, [token])

  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <p className="text-sm text-slate-600 dark:text-slate-400">Shared FactShield AI comparison</p>
      {error && <ErrorNotice title="This comparison is not available">{error}</ErrorNotice>}
      {!result && !error && <CardSkeleton />}
      {result && <><h1 className="break-words text-2xl font-bold">{result.title}</h1><ComparisonResult result={result} /></>}
    </div>
  )
}
