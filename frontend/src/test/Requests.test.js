import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import api from '../services/api'
import { comparisonService, investigationService, verificationService } from '../services'

// A repeated request can use the Gemini quota again, so only the visitor may repeat one.
describe('Requests that use Gemini', () => {
  const original = api.defaults.adapter
  let sent
  beforeEach(() => { sent = [] })
  afterEach(() => { api.defaults.adapter = original })

  const calls = {
    investigation: () => investigationService.start({ text: 'claim' }),
    verification: () => verificationService.verify('claim'),
    question: () => investigationService.ask('inv_1', 'why?'),
    comparison: () => comparisonService.create('https://a.example', 'https://b.example'),
  }
  const failures = {
    'an outage': { response: { status: 503, headers: { 'retry-after': '1' }, data: {} } },
    'a rate limit': { response: { status: 429, headers: {}, data: {} } },
    'a timeout': { code: 'ECONNABORTED' },
    'a lost connection': { code: 'ERR_NETWORK' },
  }
  for (const [name, call] of Object.entries(calls)) {
    for (const [reason, failure] of Object.entries(failures)) {
      it(`sends the ${name} once after ${reason}`, async () => {
        api.defaults.adapter = (config) => { sent.push(config.url); return Promise.reject(Object.assign(new Error('failed'), { config }, failure)) }
        await expect(call()).rejects.toThrow('failed')
        expect(sent).toHaveLength(1)
      })
    }
  }
})
