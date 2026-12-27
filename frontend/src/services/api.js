import axios from 'axios'
import API_BASE from '../config/api'
import { getAccessKey, getAdminKey, getUser, USE_SESSION } from './workspace'

const api = axios.create({
  baseURL: API_BASE,
  headers: { 'Content-Type': 'application/json' },
  timeout: 30000,
})

api.interceptors.request.use((config) => {
  const account = config.url?.startsWith('/auth/')
  config.headers['X-Workspace-Key'] ??= getAccessKey()
  // The sign-in cookie goes only where it is needed. The server ignores it without the header above.
  config.withCredentials = account || config.headers['X-Workspace-Key'] === USE_SESSION
  // Old history records belong to nobody, so seeing or deleting them can need the admin key.
  const admin = ['/admin', '/history', '/verify/history', '/dashboard'].some((path) => config.url?.startsWith(path))
  if (admin && getAdminKey()) config.headers['X-Admin-Key'] = getAdminKey()
  return config
})

// The server ended the session: it expired, or the password was changed somewhere else.
api.interceptors.response.use(undefined, (error) => {
  const used = error.config?.headers?.['X-Workspace-Key'] === USE_SESSION
  if (error.response?.status === 401 && used && getUser()) window.dispatchEvent(new Event('factshield:signed-out'))
  return Promise.reject(error)
})

export function errorMessage(error, fallback = 'Something went wrong. Please try again.') {
  const detail = error.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg.replace(/^Value error, /, '')
  if (error.code === 'ECONNABORTED') return 'This took too long. Please try again, or use a shorter text.'
  if (error.code === 'NO_COOKIE') return error.message
  if (!error.response) return 'The server could not be reached. Check your connection and try again.'
  return fallback
}

export default api
