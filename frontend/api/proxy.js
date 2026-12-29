import http from 'node:http'
import https from 'node:https'

// The pages and the API share one address, so the sign-in cookie works on a plain *.vercel.app address.
// vercel.json sends /api/<path> here, and this function passes it on to the backend. It keeps nothing.
//
//   FACTSHIELD_BACKEND_URL    https address of the backend
//   FACTSHIELD_PROXY_SECRET   the same random value as in the backend, which refuses everyone without it

const MAX_BODY = 1_000_000
const SECRET_LENGTH = 32
// Longer than a comparison of two articles or the start of a sleeping server, about a minute each.
const TIMEOUT = 110_000
const COOKIES = ['__Host-factshield_session']
const SENT = ['accept', 'content-type', 'origin', 'x-workspace-key', 'x-admin-key']
const RETURNED = ['content-type', 'content-disposition', 'cache-control', 'retry-after', 'set-cookie', 'x-content-type-options', 'referrer-policy', 'x-frame-options']
const METHODS = ['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE']

/** The path and query for the backend, or null. Everything is encoded again, so it cannot name another server. */
export function backendPath(address) {
  const url = new URL(address, 'http://page')
  const rewritten = url.searchParams.getAll('__path')
  url.searchParams.delete('__path')
  let parts
  try {
    parts = (rewritten.length ? rewritten.join('/') : decodeURIComponent(url.pathname.replace(/^\/api(\/|$)/, ''))).split('/')
  } catch {
    return null
  }
  if (parts.some((part) => part === '.' || part === '..' || part.includes('\\')) || parts.slice(0, -1).includes('')) return null
  const query = url.searchParams.toString()
  return `/${parts.map(encodeURIComponent).join('/')}${query ? `?${query}` : ''}`
}

/** Only the app's own cookie: Vercel's cookies for protected previews are none of the backend's business. */
export const ownCookies = (header = '') => header.split(';').map((item) => item.trim()).filter((item) => COOKIES.includes(item.split('=')[0])).join('; ')

function reply(response, status, detail) {
  if (response.headersSent) return response.destroy()
  response.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' })
  response.end(JSON.stringify({ detail }))
}

async function readBody(request) {
  const chunks = []
  let size = 0
  for await (const chunk of request) {
    size += chunk.length
    if (size > MAX_BODY) return null
    chunks.push(chunk)
  }
  return Buffer.concat(chunks)
}

/** `allowHttp` exists for the tests, which have a backend on this computer. */
export function createProxy(environment, { allowHttp = false, timeout = TIMEOUT } = {}) {
  return async function proxy(request, response) {
    const secret = environment.FACTSHIELD_PROXY_SECRET || ''
    let backend
    try {
      backend = new URL(environment.FACTSHIELD_BACKEND_URL)
    } catch {
      backend = null
    }
    if (!backend || (backend.protocol !== 'https:' && !allowHttp) || secret.length < SECRET_LENGTH) return reply(response, 503, 'This website is not connected to its server yet.')
    if (!METHODS.includes(request.method)) return reply(response, 405, 'Method not allowed.')
    const path = backendPath(request.url)
    if (!path) return reply(response, 404, 'Not Found')
    let body
    try {
      body = await readBody(request)
    } catch {
      return response.destroy()
    }
    if (!body) return reply(response, 413, 'The request is too large.')

    const headers = Object.fromEntries(SENT.filter((name) => request.headers[name]).map((name) => [name, request.headers[name]]))
    const cookie = ownCookies(request.headers.cookie)
    if (cookie) headers.cookie = cookie
    if (body.length || !['GET', 'HEAD'].includes(request.method)) headers['content-length'] = body.length
    headers['x-factshield-proxy'] = secret
    // Vercel writes this header itself and replaces whatever a visitor sent under its name.
    headers['x-factshield-client'] = request.headers['x-real-ip'] || ''

    return new Promise((done) => {
      const finish = (status, detail) => { reply(response, status, detail); done() }
      const target = `${backend.origin}${backend.pathname.replace(/\/+$/, '')}${path}`
      const call = (backend.protocol === 'https:' ? https : http).request(target, { method: request.method, headers }, (answer) => {
        // Never followed: a redirect would lead the browser, or the secret, to another address.
        if (answer.statusCode >= 300 && answer.statusCode < 400) { answer.resume(); clearTimeout(timer); return finish(502, 'The server gave an unexpected answer.') }
        response.writeHead(answer.statusCode, Object.fromEntries(RETURNED.filter((name) => answer.headers[name]).map((name) => [name, answer.headers[name]])))
        answer.pipe(response)
        answer.on('error', () => response.destroy())
        answer.on('close', () => { clearTimeout(timer); done() })
      })
      let late = false
      const timer = setTimeout(() => { late = true; call.destroy(new Error('timeout')) }, timeout)
      // The error text could name the backend, so only its kind is told.
      call.on('error', () => { clearTimeout(timer); finish(late ? 504 : 502, late ? 'The server took too long to answer. Please try again.' : 'The server could not be reached. Please try again in a minute.') })
      call.end(body)
    })
  }
}

export default createProxy(process.env)
