import { useState } from 'react'
import { Link } from 'react-router-dom'
import ErrorNotice from '../components/common/ErrorNotice'
import useLinkToken from '../components/common/useLinkToken'
import { accountService } from '../services'
import { errorMessage } from '../services/api'

/** Waits for a click, because mail programs open links by themselves to scan them. */
export default function ConfirmEmail() {
  const token = useLinkToken()
  const [done, setDone] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const confirm = async () => {
    setError('')
    setLoading(true)
    try { setDone((await accountService.confirmEmail(token)).data.detail) } catch (err) { setError(errorMessage(err)) }
    setLoading(false)
  }

  return (
    <div className="card mx-auto w-full max-w-md space-y-4">
      <h1 className="text-2xl font-bold">Confirm your e-mail address</h1>
      {done ? <p role="status" className="text-sm">{done} It can now be used to reset your password.</p> : token ? (
        <>
          <p className="text-sm">Confirm only if you added this address to your FactShield AI account yourself.</p>
          {error && <ErrorNotice>{error}</ErrorNotice>}
          <button type="button" className="btn-primary" disabled={loading} onClick={confirm}>Confirm this address</button>
        </>
      ) : <p className="text-sm">This link is not complete. Open it from the message again.</p>}
      <p className="text-sm"><Link to="/profile" className="font-semibold underline">Your account</Link></p>
    </div>
  )
}
