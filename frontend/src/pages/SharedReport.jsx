import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import ErrorNotice from '../components/common/ErrorNotice'
import { CardSkeleton } from '../components/common/Skeleton'
import ReportView from '../components/investigation/ReportView'
import { investigationService } from '../services'
import { errorMessage } from '../services/api'

export default function SharedReport() {
  const { token } = useParams()
  const [item, setItem] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    investigationService.shared(token)
      .then(({ data }) => active && setItem(data))
      .catch((err) => active && setError(errorMessage(err)))
    return () => { active = false }
  }, [token])

  return (
    <div className="mx-auto max-w-4xl space-y-4">
      <p className="text-sm text-slate-600 dark:text-slate-400">Shared FactShield AI report</p>
      {error && <ErrorNotice title="This report is not available">{error}</ErrorNotice>}
      {!item && !error && <CardSkeleton />}
      {item && <ReportView item={item} />}
    </div>
  )
}
