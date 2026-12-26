import axios from 'axios'
import API_BASE from '../config/api'
import { getAdminKey, getWorkspaceKey } from './workspace'

const api = axios.create({
  baseURL: API_BASE,
  headers: { 'Content-Type': 'application/json' },
  timeout: 30000,
})

api.interceptors.request.use((config) => {
  config.headers['X-Workspace-Key'] = getWorkspaceKey()
  if (config.url?.startsWith('/admin')) config.headers['X-Admin-Key'] = getAdminKey()
  return config
})

export function errorMessage(error, fallback = 'Something went wrong. Please try again.') {
  const detail = error.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg.replace(/^Value error, /, '')
  if (error.code === 'ECONNABORTED') return 'This took too long. Please try again, or use a shorter text.'
  if (!error.response) return 'The server could not be reached. Check your connection and try again.'
  return fallback
}

export default api
