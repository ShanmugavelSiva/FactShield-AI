import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { checkBackend, contentPolicy } from '../../content-policy.js'
import { localApi } from '../config/local'

const rules = (policy) => Object.fromEntries(policy.split('; ').map((rule) => { const [name, ...values] = rule.split(' '); return [name, values.join(' ')] }))

describe('Content-Security-Policy', () => {
  it('allows only own files and the backend of this build', () => {
    const policy = rules(contentPolicy('https://api.example.com/base/'))
    expect(policy['connect-src']).toBe("'self' https://api.example.com")
    expect(policy['script-src']).toBe("'self'")
    expect(policy['default-src']).toBe("'none'")
    expect(policy['base-uri']).toBe("'none'")
    expect(contentPolicy('https://api.example.com')).not.toMatch(/unsafe-eval|\*/)
  })

  it('uses the same local backend as the app when none is set', () => {
    expect(rules(contentPolicy(''))['connect-src']).toBe("'self' http://127.0.0.1:8000 http://localhost:8000")
    // The sign-in cookie needs the same host name for the page and the backend.
    expect([localApi('localhost'), localApi('127.0.0.1')]).toEqual(['http://localhost:8000', 'http://127.0.0.1:8000'])
  })

  it('is not built for Vercel without the https address of the backend', () => {
    for (const address of [undefined, '', 'http://api.example.com', 'http://localhost:8000', '/api']) {
      expect(() => checkBackend(address, { VERCEL: '1' })).toThrow('VITE_API_BASE_URL')
      expect(() => checkBackend(address, {})).not.toThrow()
    }
    expect(() => checkBackend('https://api.example.com', { VERCEL: '1' })).not.toThrow()
  })

  it('may be built for the proxy of the website, if that knows the backend', () => {
    const good = { VERCEL: '1', FACTSHIELD_BACKEND_URL: 'https://api.example.com', FACTSHIELD_PROXY_SECRET: 'x'.repeat(32) }
    expect(() => checkBackend('/api', good)).not.toThrow()
    for (const change of [{ FACTSHIELD_BACKEND_URL: 'http://api.example.com' }, { FACTSHIELD_BACKEND_URL: 'https://localhost:8000' }, { FACTSHIELD_PROXY_SECRET: 'short' }]) {
      expect(() => checkBackend('/api', { ...good, ...change })).toThrow(Object.keys(change)[0])
    }
    expect(rules(contentPolicy('/api'))['connect-src']).toBe("'self'")
  })

  it('sends /api to the proxy before every other path to the page', () => {
    const { rewrites, functions } = JSON.parse(readFileSync('vercel.json', 'utf8'))
    expect(rewrites.map(({ source }) => source)).toEqual(['/api/:path*', '/(.*)'])
    expect(functions['api/proxy.js'].maxDuration).toBeGreaterThan(110)
    expect(readFileSync('.vercelignore', 'utf8').split('\n')).toEqual(expect.arrayContaining(['/backend', '.env', '.env.*']))
  })

  it('comes with headers against framing and leaking addresses, and keeps the branch undeployed', () => {
    const config = JSON.parse(readFileSync('vercel.json', 'utf8'))
    const sent = Object.fromEntries(config.headers[0].headers.map(({ key, value }) => [key, value]))
    expect(sent).toMatchObject({ 'Content-Security-Policy': "frame-ancestors 'none'", 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY', 'Cross-Origin-Opener-Policy': 'same-origin' })
    expect(sent['Strict-Transport-Security']).toMatch(/^max-age=31536000$/)
    expect(sent['Permissions-Policy']).toContain('camera=()')
    expect(config.git.deploymentEnabled['phase-2-hybrid-rag']).toBe(false)
  })
})
