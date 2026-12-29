import { LOCAL_APIS } from './src/config/local.js'

const PROXY = '/api'

// The policy of the built page. It names the backend of this build, so that a script which somehow got
// into the page could not be loaded from, or send data to, any other address. vercel.json adds the
// rules that only work as headers. The animation and message libraries write <style> elements, so
// styles cannot be limited further.
export function contentPolicy(api) {
  // With /api the backend is reached through this website itself, see api/proxy.js.
  const connect = api === PROXY ? '' : ` ${(api ? [new URL(api).origin] : LOCAL_APIS).join(' ')}`
  return [
    "default-src 'none'", "script-src 'self'", "style-src 'self' 'unsafe-inline'", "font-src 'self'", "img-src 'self' data:",
    `connect-src 'self'${connect}`, "manifest-src 'self'", "base-uri 'none'", "form-action 'self'",
  ].join('; ')
}

function isPublic(address) {
  try {
    const { protocol, hostname } = new URL(address)
    return protocol === 'https:' && !['localhost', '127.0.0.1', '[::1]'].includes(hostname)
  } catch {
    return false
  }
}

/** Vercel serves over https, where a missing or insecure backend address gives a page that cannot work. */
export function checkBackend(api, env) {
  if (!env.VERCEL) return
  if (api === PROXY) {
    if (!isPublic(env.FACTSHIELD_BACKEND_URL)) throw new Error('With VITE_API_BASE_URL=/api, set FACTSHIELD_BACKEND_URL to the https:// address of the backend in the Vercel project.')
    if ((env.FACTSHIELD_PROXY_SECRET || '').length < 32) throw new Error('With VITE_API_BASE_URL=/api, set FACTSHIELD_PROXY_SECRET to at least 32 random characters, the same as in the backend.')
  } else if (!isPublic(api)) {
    throw new Error('Set VITE_API_BASE_URL to /api, or to the https:// address of the backend, in the Vercel project.')
  }
}
