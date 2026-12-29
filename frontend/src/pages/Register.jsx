import { Link } from 'react-router-dom'
import AccountForm from '../components/common/AccountForm'
import { useAuth } from '../context/AuthContext'

export default function Register() {
  const { register } = useAuth()
  return (
    <AccountForm isNew title="Create an account" intro="Keep your investigations and open them in any browser. Everything you have done here moves into the account." action="Create account" onSubmit={register} welcome="Your account is ready">
      Already have an account? <Link to="/login" className="font-semibold underline">Sign in</Link>.
    </AccountForm>
  )
}
