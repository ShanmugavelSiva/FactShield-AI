import { localApi } from './local'

// Set VITE_API_BASE_URL for every real server. Without it the app talks to a backend on this computer.
const API_BASE = (import.meta.env.VITE_API_BASE_URL || localApi(window.location.hostname)).replace(/\/+$/, '')

export default API_BASE
