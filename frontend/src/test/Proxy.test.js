// @vitest-environment node
import http from 'node:http'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { backendPath, createProxy, ownCookies } from '../../api/proxy.js'

const SECRET = 's'.repeat(40)
const listen = (handler) => new Promise((done) => { const server = http.createServer(handler); server.listen(0, '127.0.0.1', () => done(server)) })
const port = (server) => server.address().port

let backend, website, seen, answer
beforeEach(async () => {
  seen = []
  answer = (request, response) => { response.writeHead(200, { 'Content-Type': 'application/json', Server: 'hidden', 'Set-Cookie': ['__Host-factshield_session=t; Secure; HttpOnly; Path=/; SameSite=Strict'], 'Retry-After': '5' }); response.end('{"ok":true}') }
  backend = await listen(async (request, response) => {
    let body = ''
    for await (const chunk of request) body += chunk
    seen.push({ method: request.method, url: request.url, headers: request.headers, body })
    answer(request, response)
  })
  website = await listen(createProxy({ FACTSHIELD_BACKEND_URL: `http://127.0.0.1:${port(backend)}`, FACTSHIELD_PROXY_SECRET: SECRET }, { allowHttp: true, timeout: 400 }))
})
afterEach(() => { for (const server of [website, backend]) { server.closeAllConnections(); server.close() } })
const ask = (path, options) => fetch(`http://127.0.0.1:${port(website)}${path}`, options)

describe('the way from the page to the backend', () => {
  it('carries a sign-in in both directions', async () => {
    const reply = await ask('/api/proxy?__path=auth/login', {
      method: 'POST', body: '{"a":"வணக்கம்"}',
      headers: { 'Content-Type': 'application/json', Origin: 'https://x.vercel.app', 'X-Workspace-Key': 'session', Cookie: '_vercel_jwt=private; __Host-factshield_session=t', 'X-Real-Ip': '203.0.113.9' },
    })
    expect([reply.status, await reply.json()]).toEqual([200, { ok: true }])
    expect(reply.headers.get('set-cookie')).toContain('__Host-factshield_session=t; Secure; HttpOnly')
    expect(reply.headers.get('retry-after')).toBe('5')
    expect(reply.headers.get('server')).toBeNull()
    expect(seen[0]).toMatchObject({ method: 'POST', url: '/auth/login', body: '{"a":"வணக்கம்"}' })
    expect(seen[0].headers).toMatchObject({ origin: 'https://x.vercel.app', 'x-workspace-key': 'session', cookie: '__Host-factshield_session=t', 'x-factshield-proxy': SECRET, 'x-factshield-client': '203.0.113.9' })
  })

  it('lets no visitor write the headers that the backend trusts', async () => {
    await ask('/api/features', { headers: { 'X-Factshield-Proxy': 'mine', 'X-Factshield-Client': '1.1.1.1', 'X-Forwarded-For': '1.1.1.1', 'X-Real-Ip': '203.0.113.9' } })
    expect(seen[0].headers).toMatchObject({ 'x-factshield-proxy': SECRET, 'x-factshield-client': '203.0.113.9' })
    expect(seen[0].headers['x-forwarded-for']).toBeUndefined()
  })

  it('keeps status codes and never follows a redirect', async () => {
    answer = (request, response) => { response.writeHead(422, { 'Content-Type': 'application/json' }); response.end('{"detail":"no"}') }
    expect((await ask('/api/verify')).status).toBe(422)
    answer = (request, response) => { response.writeHead(307, { Location: 'https://elsewhere.example/' }); response.end() }
    const reply = await ask('/api/verify', { redirect: 'manual' })
    expect([reply.status, reply.headers.get('location')]).toEqual([502, null])
  })

  it('tells an outage and a slow server apart, without naming the server', async () => {
    answer = () => {}
    expect((await ask('/api/verify')).status).toBe(504)
    backend.closeAllConnections()
    await new Promise((done) => backend.close(done))
    const reply = await ask('/api/verify')
    expect(reply.status).toBe(502)
    expect(await reply.text()).not.toMatch(/127\.0\.0\.1|ECONN/)
  })

  it('refuses large requests and unusual methods', async () => {
    expect((await ask('/api/verify', { method: 'POST', body: 'x'.repeat(1_000_001) })).status).toBe(413)
    expect((await ask('/api/verify', { method: 'OPTIONS' })).status).toBe(405)
    expect(seen).toEqual([])
  })

  it('does nothing until it is set up, and uses only https outside tests', async () => {
    for (const environment of [{}, { FACTSHIELD_BACKEND_URL: 'https://b.example' }, { FACTSHIELD_BACKEND_URL: 'https://b.example', FACTSHIELD_PROXY_SECRET: 'short' }, { FACTSHIELD_BACKEND_URL: `http://127.0.0.1:${port(backend)}`, FACTSHIELD_PROXY_SECRET: SECRET }]) {
      const server = await listen(createProxy(environment))
      const reply = await fetch(`http://127.0.0.1:${port(server)}/api/features`)
      expect(reply.status).toBe(503)
      server.close()
    }
    expect(seen).toEqual([])
  })
})

it('names only paths of the backend', () => {
  expect(backendPath('/api/proxy?__path=evidence/v2/jobs/a1&limit=5')).toBe('/evidence/v2/jobs/a1?limit=5')
  expect(backendPath('/api/evidence/v2/jobs?q=a%26b')).toBe('/evidence/v2/jobs?q=a%26b')
  expect(backendPath('/api/')).toBe('/')
  for (const path of ['../admin', '..%2Fadmin', '//evil.example/x', '/evil.example', 'a//b', 'a\\b']) expect(backendPath(`/api/proxy?__path=${path}`), path).toBeNull()
  expect(backendPath('/api/proxy?__path=@evil.example')).toBe('/%40evil.example')
  expect(ownCookies('a=1; __Host-factshield_session=x; __Host-factshield_session2=y')).toBe('__Host-factshield_session=x')
})
