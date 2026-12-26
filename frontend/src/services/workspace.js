// The workspace key is the only thing that gives access to a visitor's records.
const KEY = 'factshield_workspace'
const NAME = 'factshield_name'
const ADMIN = 'factshield_admin_key'
const VALID = /^[A-Za-z0-9_-]{32,128}$/
let fallback = null

function newKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(32))
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

export const isValidKey = (key) => VALID.test(key)

export function getWorkspaceKey() {
  try {
    const saved = localStorage.getItem(KEY)
    if (saved && isValidKey(saved)) return saved
    const created = fallback || newKey()
    localStorage.setItem(KEY, created)
    return created
  } catch {
    // Storage is blocked: keep one key for this visit.
    fallback = fallback || newKey()
    return fallback
  }
}

export function setWorkspaceKey(key = newKey()) {
  if (!isValidKey(key)) throw new Error('This is not a valid workspace key.')
  fallback = key
  try { localStorage.setItem(KEY, key) } catch { /* used for this visit only */ }
  return key
}

export const getDisplayName = () => { try { return localStorage.getItem(NAME) || '' } catch { return '' } }
export const saveDisplayName = (name) => { try { localStorage.setItem(NAME, name) } catch { /* not kept */ } }

// The admin key lasts until the tab is closed.
export const getAdminKey = () => { try { return sessionStorage.getItem(ADMIN) || '' } catch { return '' } }
export const saveAdminKey = (key) => { try { sessionStorage.setItem(ADMIN, key) } catch { /* not kept */ } }
