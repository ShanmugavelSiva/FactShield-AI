// This key gives access to a visitor's records. With an account, a session takes its place.
const KEY = 'factshield_workspace'
export const USER = 'factshield_user'
const OLD_SESSION = 'factshield_session'
const OPEN_LOGOUT = 'factshield_open_logout'
const NAME = 'factshield_name'
const ADMIN = 'factshield_admin_key'
const VALID = /^[A-Za-z0-9_-]{32,128}$/
let fallback = null
let memoryUser = ''

function newKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(32))
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

export const isValidKey = (key) => VALID.test(key)

const read = (key) => { try { return localStorage.getItem(key) || '' } catch { return '' } }
const write = (key, value) => { try { if (value) localStorage.setItem(key, value); else localStorage.removeItem(key) } catch { /* not kept */ } }

/** Who is signed in. The session itself is in a cookie that no script can read, so this is only a name to show. */
export function getUser() {
  // Only blocked storage may fall back to the memory: another tab can have signed out.
  try { return localStorage.getItem(USER) || '' } catch { return memoryUser }
}
export function saveUser(username) {
  memoryUser = username
  write(USER, username)
}

/** Earlier versions kept the session token here, where any script could read it. Returns whether there was one. */
export function dropOldSession() {
  const found = !!read(OLD_SESSION)
  write(OLD_SESSION, '')
  return found
}

// Set when the server could not be told about a sign-out, so that its session is ended on the next visit.
export const hasOpenLogout = () => read(OPEN_LOGOUT) === '1'
export const saveOpenLogout = (open) => write(OPEN_LOGOUT, open ? '1' : '')

export const USE_SESSION = 'session'
export const getAccessKey = () => (getUser() ? USE_SESSION : getWorkspaceKey())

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
