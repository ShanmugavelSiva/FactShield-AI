import { useState } from 'react'
import { Link } from 'react-router-dom'
import ErrorNotice from '../components/common/ErrorNotice'
import LoadingSpinner from '../components/common/LoadingSpinner'
import { useFeatures } from '../context/FeaturesContext'
import { accountService } from '../services'
import { errorMessage } from '../services/api'

export default function ForgotPassword() {
  const features = useFeatures()
  const [username, setUsername] = useState('')
  const [sent, setSent] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const submit = async (event) => {
    event.preventDefault()
    if (!username.trim()) { setError('Enter your user name.'); return }
    setError('')
    setLoading(true)
    try { setSent((await accountService.forgot(username.trim())).data.detail) } catch (err) { setError(errorMessage(err)) }
    setLoading(false)
  }

  if (!features) return <div className="flex min-h-[50vh] items-center justify-center"><LoadingSpinner size="lg" /></div>
  return (
    <div className="card mx-auto w-full max-w-md">
      <h1 className="text-2xl font-bold">Reset your password</h1>
      {!features.password_reset ? <p className="mt-3 text-sm">This server cannot send e-mail, so a password cannot be reset here.</p> : sent ? (
        <div role="status" className="mt-3 space-y-2 text-sm">
          <p>{sent}</p>
          <p>The link works once and for 30 minutes. Look in the spam folder too.</p>
        </div>
      ) : (
        <form onSubmit={submit} noValidate className="mt-3 space-y-4">
          <p className="text-sm text-slate-600 dark:text-slate-400">We send a link to the e-mail address that you confirmed for your account. Without one, the password cannot be reset.</p>
          <div>
            <label htmlFor="forgot-name" className="mb-1.5 block text-sm font-medium">User name</label>
            <input id="forgot-name" className="input-field" autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={32} disabled={loading} value={username} onChange={(event) => setUsername(event.target.value)} />
          </div>
          {error && <ErrorNotice>{error}</ErrorNotice>}
          <button type="submit" className="btn-primary w-full py-3" disabled={loading}>{loading ? <LoadingSpinner size="sm" /> : 'Send the link'}</button>
        </form>
      )}
      <p className="mt-6 text-sm"><Link to="/login" className="font-semibold underline">Back to sign in</Link></p>
    </div>
  )
}
