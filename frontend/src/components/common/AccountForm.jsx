import { useState } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import toast from 'react-hot-toast'
import { useAuth } from '../../context/AuthContext'
import { useFeatures } from '../../context/FeaturesContext'
import { errorMessage } from '../../services/api'
import ErrorNotice from './ErrorNotice'
import LoadingSpinner from './LoadingSpinner'

/** The form for signing in and for creating an account. */
export default function AccountForm({ title, intro, action, onSubmit, isNew, welcome, children }) {
  const features = useFeatures()
  const { username } = useAuth()
  const navigate = useNavigate()
  const [form, setForm] = useState({ username: '', password: '', repeat: '' })
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  if (!features) return <div className="flex min-h-[50vh] items-center justify-center"><LoadingSpinner size="lg" /></div>
  if (!features.accounts || (username && !loading)) return <Navigate to="/profile" replace />

  const submit = async (event) => {
    event.preventDefault()
    if (!form.username.trim() || !form.password) { setError('Enter a user name and a password.'); return }
    if (isNew && form.password !== form.repeat) { setError('The two passwords are not the same.'); return }
    setError('')
    setLoading(true)
    try {
      await onSubmit(form.username.trim(), form.password)
      toast.success(welcome)
      navigate('/investigations', { replace: true })
    } catch (err) {
      setError(errorMessage(err))
      setLoading(false)
    }
  }
  const field = (key, label, type, autoComplete) => (
    <div>
      <label htmlFor={`account-${key}`} className="mb-1.5 block text-sm font-medium">{label}</label>
      <input
        id={`account-${key}`} type={type} autoComplete={autoComplete} autoCapitalize="none" spellCheck={false} maxLength={type === 'text' ? 32 : 128}
        className="input-field" disabled={loading} value={form[key]} onChange={(event) => setForm({ ...form, [key]: event.target.value })}
      />
    </div>
  )

  return (
    <div className="card mx-auto w-full max-w-md">
      <h1 className="text-2xl font-bold">{title}</h1>
      <p className="mt-2 text-sm text-slate-600 dark:text-slate-400">{intro}</p>
      <form onSubmit={submit} noValidate className="mt-6 space-y-4">
        {field('username', 'User name', 'text', 'username')}
        {field('password', 'Password', 'password', isNew ? 'new-password' : 'current-password')}
        {isNew && field('repeat', 'Repeat the password', 'password', 'new-password')}
        {isNew && <p className="text-sm text-slate-600 dark:text-slate-400">Use at least 10 characters. {features.password_reset ? 'You can add an e-mail address on your account page later. Without one, a forgotten password cannot be reset.' : 'This server cannot send e-mail, so a forgotten password cannot be reset.'}</p>}
        {error && <ErrorNotice>{error}</ErrorNotice>}
        <button type="submit" disabled={loading} className="btn-primary w-full py-3">{loading ? <LoadingSpinner size="sm" /> : action}</button>
      </form>
      {!isNew && features.password_reset && <p className="mt-4 text-sm"><Link to="/forgot-password" className="font-semibold underline">Forgot your password?</Link></p>}
      <p className="mt-6 text-sm text-slate-600 dark:text-slate-400">{children}</p>
    </div>
  )
}
