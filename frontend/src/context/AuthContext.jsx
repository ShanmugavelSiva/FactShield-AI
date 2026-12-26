import { createContext, useCallback, useContext, useState } from 'react'
import {
  getAdminKey, getDisplayName, getWorkspaceKey, saveAdminKey, saveDisplayName, setWorkspaceKey,
} from '../services/workspace'

// There are no accounts. Every browser has a private workspace, opened by a random key.
const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const [name, setName] = useState(getDisplayName)
  const [workspaceKey, setKey] = useState(getWorkspaceKey)
  const [isAdmin, setIsAdmin] = useState(() => !!getAdminKey())

  const rename = useCallback((value) => { saveDisplayName(value); setName(value) }, [])
  // Without an argument this starts a new, empty workspace.
  const openWorkspace = useCallback((key) => setKey(setWorkspaceKey(key)), [])
  const setAdminKey = useCallback((key) => { saveAdminKey(key); setIsAdmin(!!key) }, [])

  return (
    <AuthContext.Provider value={{ name, rename, workspaceKey, openWorkspace, isAdmin, setAdminKey }}>
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}
