import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import App from '../App'
import { AuthProvider } from '../context/AuthContext'
import { FeaturesProvider } from '../context/FeaturesContext'
import { ThemeProvider } from '../context/ThemeContext'
import { dashboardService, featureService, investigationService, predictionService } from '../services'
import api from '../services/api'
import { getWorkspaceKey, isValidKey, saveAdminKey, setWorkspaceKey } from '../services/workspace'
import { formatDate } from '../components/investigation/format'
import { failure } from './fixtures'
import { challengeFor, challenges } from '../data/challenges'

function open(path, features) {
  if (features instanceof Error) vi.spyOn(featureService, 'get').mockRejectedValue(features)
  else vi.spyOn(featureService, 'get').mockResolvedValue({ data: features })
  render(
    <MemoryRouter initialEntries={[path]}>
      <ThemeProvider><AuthProvider><FeaturesProvider><App /></FeaturesProvider></AuthProvider></ThemeProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.restoreAllMocks()
  localStorage.clear()
  sessionStorage.clear()
  window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
})

describe('Workspace', () => {
  it('creates one strong key and refuses invalid ones', () => {
    const key = getWorkspaceKey()
    expect(isValidKey(key)).toBe(true)
    expect(key.length).toBe(43)
    expect(getWorkspaceKey()).toBe(key)
    expect(setWorkspaceKey()).not.toBe(key)
    expect(() => setWorkspaceKey('short')).toThrow()
  })

  it('sends the key with requests, and the admin key only where it can matter', async () => {
    saveAdminKey('admin-secret')
    const seen = {}
    const adapter = async (config) => { seen[config.url] = config.headers; return { data: {}, status: 200, headers: {}, config } }
    await api.get('/history', { adapter })
    await api.get('/admin/stats', { adapter })
    expect(seen['/history']['X-Workspace-Key']).toBe(getWorkspaceKey())
    expect(seen['/history']['X-Admin-Key']).toBe('admin-secret')
    expect(seen['/admin/stats']['X-Admin-Key']).toBe('admin-secret')
    await api.delete('/history/1', { adapter })
    await api.delete('/evidence/v2/investigations/x', { adapter })
    expect(seen['/history/1']['X-Admin-Key']).toBe('admin-secret')
    expect(seen['/evidence/v2/investigations/x']['X-Admin-Key']).toBeUndefined()
  })
})

describe('App', () => {
  it('starts an investigation from the home page', async () => {
    open('/', { investigations: true, radar: false })
    fireEvent.change(await screen.findByLabelText('Paste a claim, an article or a link'), { target: { value: 'https://news.example/a' } })
    fireEvent.click(screen.getByRole('button', { name: /start investigating/i }))
    // The home page has a field with the same text, so look for the one on the new page.
    expect(await screen.findByLabelText('Article link', { selector: 'input' })).toHaveValue('https://news.example/a')
  })

  it('offers the headline check when the server has no investigations', async () => {
    open('/investigate', failure(404, 'Not Found'))
    expect(await screen.findByText('Investigations are not switched on yet')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Evidence' })).toBeInTheDocument()
  })

  it('does not confuse an unreachable server with a missing feature', async () => {
    open('/investigate', new Error('offline'))
    expect(await screen.findByText('The server could not be reached')).toBeInTheDocument()
  })

  it('never shows a sign-in form that checks nothing', async () => {
    open('/login', { investigations: true })
    expect(await screen.findByRole('heading', { name: 'Your workspace' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /sign in/i })).not.toBeInTheDocument()
  })

  it('keeps investigation results apart from the style numbers', async () => {
    vi.spyOn(dashboardService, 'getStats').mockResolvedValue({ data: { total_predictions: 0 } })
    vi.spyOn(dashboardService, 'getCharts').mockResolvedValue({ data: {} })
    const item = { id: 'a', kind: 'investigation', verdict: 'REFUTED' }
    vi.spyOn(investigationService, 'list').mockResolvedValue({ data: [item, { ...item, id: 'b' }, { ...item, id: 'c', verdict: null }, { id: 'd', kind: 'comparison', verdict: null, title: 'One / Two' }] })
    open('/dashboard', { investigations: true })
    const summary = await screen.findByRole('region', { name: 'Investigations' })
    await waitFor(() => expect(summary).toHaveTextContent('Refuted 2'))
    expect(summary).toHaveTextContent('Not assessed 1')
    expect(screen.getByRole('link', { name: 'One / Two' })).toHaveAttribute('href', '/comparisons/d')
    expect(screen.queryByText('Fake News')).not.toBeInTheDocument()
  })

  it('filters the style history', async () => {
    const record = (id, prediction) => ({ id, prediction, news_text: `Text ${id}`, confidence: 0.9, created_at: '2026-12-26T10:00:00+00:00' })
    vi.spyOn(predictionService, 'getHistory').mockResolvedValue({ data: { items: [record(1, 'FAKE'), record(2, 'REAL')] } })
    open('/history', { investigations: true })
    expect(await screen.findByText(/Text 1/)).toBeInTheDocument()
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'real' } })
    expect(screen.getByText(/Text 2/)).toBeInTheDocument()
    expect(screen.queryByText(/Text 1/)).not.toBeInTheDocument()
  })

  it('asks for the admin key', async () => {
    open('/admin', { investigations: true })
    expect(await screen.findByLabelText('Admin key')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Admin' })).not.toBeInTheDocument()
  })
})

describe('Challenge', () => {
  it('shows the evidence only after a guess', async () => {
    const today = challengeFor(new Date())
    open('/', { investigations: true, radar: false })
    expect(await screen.findByText(today.claim)).toBeInTheDocument()
    expect(screen.queryByText(`“${today.quote}”`)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: today.answer === 'REFUTED' ? 'They contradict it' : 'They support it' }))
    expect(screen.getByText('You were right.')).toBeInTheDocument()
    expect(screen.getByText(`“${today.quote}”`)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: new RegExp(today.publisher) })).toHaveAttribute('href', today.url)
  })

  it('changes every day and has a source for each item', () => {
    const days = challenges.map((_, index) => challengeFor(new Date(2026, 11, 1 + index)))
    expect(new Set(days).size).toBe(challenges.length)
    challenges.forEach((item) => expect([item.url.startsWith('https://'), !!item.quote, !!item.publication_date]).toEqual([true, true, true]))
  })
})

describe('Dates', () => {
  it('never guesses and never moves a date to another day', () => {
    expect(formatDate(null)).toBe('Date unknown')
    expect(formatDate('2026-03-08')).toBe(new Date(2026, 2, 8).toLocaleDateString(undefined, { dateStyle: 'medium' }))
  })
})
