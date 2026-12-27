import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'

/** The token from a link in an e-mail. It is taken out of the address, so that it does not stay in the browser history. */
export default function useLinkToken() {
  const { hash, pathname } = useLocation()
  const navigate = useNavigate()
  const [token] = useState(() => new URLSearchParams(hash.slice(1)).get('token') || '')
  useEffect(() => { if (hash) navigate(pathname, { replace: true }) }, [hash, pathname, navigate])
  return token
}
