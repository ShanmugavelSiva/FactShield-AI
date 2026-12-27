import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import toast from 'react-hot-toast'
import ErrorNotice from '../components/common/ErrorNotice'
import LoadingSpinner from '../components/common/LoadingSpinner'
import useLinkToken from '../components/common/useLinkToken'
import { accountService } from '../services'
import { errorMessage } from '../services/api'

export default function ResetPassword() {
  const token = useLinkToken()
  const navigate = useNavigate()
  const [form, setForm] = useState({ password: '', repeat: '' })
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const submit = async (event) => {
    event.preventDefault()
    if (form.password.length < 10) { setError('Use at least 10 characters.'); return }
    if (form.password !== form.repeat) { setError('The two passwords are not the same.'); return }
    setError('')
    setLoading(true)
    try {
      await accountService.reset(token, form.password)
      toast.success('Password changed. Sign in with the new one.')
      navigate('/login', { replace: true })
    } catch (err) {
      setError(errorMessage(err))
      setLoading(false)
    }
  }
  const field = (key, label) => (
    <div>
      <label htmlFor={`reset-${key}`} className="mb-1.5 block text-sm font-medium">{label}</label>
      <input id={`reset-${key}`} type="password" autoComplete="new-password" maxLength={128} className="input-field" disabled={loading} value={form[key]} onChange={(event) => setForm({ ...form, [key]: event.target.value })} />
    </div>
  )

  return (
    <div className="card mx-auto w-full max-w-md">
      <h1 className="text-2xl font-bold">Choose a new password</h1>
      {token ? (
        <form onSubmit={submit} noValidate className="mt-4 space-y-4">
          <p className="text-sm text-slate-600 dark:text-slate-400">Use at least 10 characters. This signs you out in every browser.</p>
          {field('password', 'New password')}
          {field('repeat', 'Repeat the password')}
          {error && <ErrorNotice>{error}</ErrorNotice>}
          <button type="submit" className="btn-primary w-full py-3" disabled={loading}>{loading ? <LoadingSpinner size="sm" /> : 'Save the password'}</button>
        </form>
      ) : <p className="mt-3 text-sm">This link is not complete. Open it from the message again.</p>}
      <p className="mt-6 text-sm"><Link to="/forgot-password" className="font-semibold underline">Ask for a new link</Link></p>
    </div>
  )
}
