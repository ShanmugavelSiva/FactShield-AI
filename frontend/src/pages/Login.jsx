import { Link } from 'react-router-dom'
import AccountForm from '../components/common/AccountForm'
import { useAuth } from '../context/AuthContext'

export default function Login() {
  const { login } = useAuth()
  return (
    <AccountForm title="Sign in" intro="Open your investigations in this browser. Work you did here without an account stays in this browser and is back when you sign out." action="Sign in" onSubmit={login} welcome="You are signed in">
      No account yet? <Link to="/register" className="font-semibold underline">Create one</Link>. You can also use everything without an account.
    </AccountForm>
  )
}
