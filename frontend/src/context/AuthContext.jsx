import { Fragment, createContext, useCallback, useContext, useEffect, useState } from 'react'
import toast from 'react-hot-toast'
import { accountService } from '../services'
import {
  USER, dropOldSession, getAdminKey, getDisplayName, getUser, getWorkspaceKey, hasOpenLogout, saveAdminKey, saveDisplayName, saveOpenLogout,
  saveUser, setWorkspaceKey,
} from '../services/workspace'

// Every browser has a private workspace, opened by a random key. An account is optional: it takes
// over the workspace, and a session then replaces the key.
const AuthContext = createContext(null)
const NO_COOKIE = 'Your browser did not keep the sign-in cookie, so you are not signed in here. Allow cookies for this site and sign in again.'

export function AuthProvider({ children }) {
  const [name, setName] = useState(getDisplayName)
  const [workspaceKey, setKey] = useState(getWorkspaceKey)
  const [username, setUsername] = useState(getUser)
  const [visit, setVisit] = useState(0)
  const [isAdmin, setIsAdmin] = useState(() => !!getAdminKey())

  const rename = useCallback((value) => { saveDisplayName(value); setName(value) }, [])
  // Without an argument this starts a new, empty workspace.
  const openWorkspace = useCallback((key) => setKey(setWorkspaceKey(key)), [])
  const setAdminKey = useCallback((key) => { saveAdminKey(key); setIsAdmin(!!key) }, [])

  const enter = useCallback(async ({ data }) => {
    saveOpenLogout(false)
    // Browsers drop the cookie without a word, for example when the server is on another site.
    const kept = await accountService.session()
    if (kept.data.username !== data.username) throw Object.assign(new Error(NO_COOKIE), { code: 'NO_COOKIE' })
    saveUser(data.username)
    setUsername(data.username)
  }, [])
  const leave = useCallback(() => { saveUser(''); setUsername('') }, [])

  const login = useCallback(async (user, password) => enter(await accountService.login(user, password)), [enter])
  const register = useCallback(async (user, password) => {
    const reply = await accountService.register(user, password)
    // The account owns the old workspace now. After signing out, this browser starts with an empty one.
    openWorkspace()
    await enter(reply)
  }, [enter, openWorkspace])
  const changePassword = useCallback(async (old, next) => enter(await accountService.changePassword(old, next)), [enter])
  const deleteAccount = useCallback(async (password) => { await accountService.remove(password); leave() }, [leave])
  // Signing out here must work even if the server cannot be reached. Only the server can remove the cookie, so it is asked again later.
  const logout = useCallback(async () => {
    saveOpenLogout(true)
    leave()
    await accountService.logout()
    saveOpenLogout(false)
  }, [leave])

  useEffect(() => {
    if (dropOldSession()) toast('Signing in is safer now. Please sign in once more.')
    if (hasOpenLogout()) {
      accountService.logout().then(() => saveOpenLogout(false)).catch(() => {})
    } else if (getUser()) {
      // The session may have ended since the last visit. If the server cannot be asked, nothing changes.
      accountService.session().then(({ data }) => {
        if (!data.username) window.dispatchEvent(new Event('factshield:signed-out'))
        else { saveUser(data.username); setUsername(data.username) }
      }).catch(() => {})
    }
  }, [])

  useEffect(() => {
    const ended = () => { leave(); toast.error('You were signed out. Please sign in again.') }
    // Another tab signed in or out.
    const changed = (event) => {
      if (event.key !== USER) return
      setUsername(event.newValue || '')
      if (event.oldValue) setVisit((value) => value + 1)
    }
    window.addEventListener('factshield:signed-out', ended)
    window.addEventListener('storage', changed)
    return () => {
      window.removeEventListener('factshield:signed-out', ended)
      window.removeEventListener('storage', changed)
    }
  }, [leave])

  return (
    <AuthContext.Provider value={{
      name, rename, workspaceKey, openWorkspace, isAdmin, setAdminKey, username, login, register, logout, changePassword, deleteAccount,
    }}>
      {/* A new key opens every page again, so no private text stays on the screen after signing out in another tab. */}
      <Fragment key={visit}>{children}</Fragment>
    </AuthContext.Provider>
  )
}

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}
