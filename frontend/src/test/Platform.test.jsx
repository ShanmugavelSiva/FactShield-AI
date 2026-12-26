import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import App from '../App'
import { AuthProvider } from '../context/AuthContext'
import { FeaturesProvider } from '../context/FeaturesContext'
import { ThemeProvider } from '../context/ThemeContext'
import { featureService } from '../services'
import api from '../services/api'
import { getWorkspaceKey, isValidKey, saveAdminKey, setWorkspaceKey } from '../services/workspace'
import { formatDate } from '../components/investigation/format'
import { failure } from './fixtures'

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
  window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} })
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

  it('sends the key with requests, and the admin key only to admin pages', async () => {
    saveAdminKey('admin-secret')
    const seen = {}
    const adapter = async (config) => { seen[config.url] = config.headers; return { data: {}, status: 200, headers: {}, config } }
    await api.get('/history', { adapter })
    await api.get('/admin/stats', { adapter })
    expect(seen['/history']['X-Workspace-Key']).toBe(getWorkspaceKey())
    expect(seen['/history']['X-Admin-Key']).toBeUndefined()
    expect(seen['/admin/stats']['X-Admin-Key']).toBe('admin-secret')
  })
})

describe('App', () => {
  it('starts an investigation from the home page', async () => {
    open('/', { investigations: true, radar: false })
    fireEvent.change(await screen.findByLabelText('Paste a claim, an article or a link'), { target: { value: 'https://news.example/a' } })
    fireEvent.click(screen.getByRole('button', { name: /start investigating/i }))
    expect(await screen.findByDisplayValue('https://news.example/a')).toBeInTheDocument()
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

  it('asks for the admin key', async () => {
    open('/admin', { investigations: true })
    expect(await screen.findByLabelText('Admin key')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Admin' })).not.toBeInTheDocument()
  })
})

describe('Dates', () => {
  it('never guesses and never moves a date to another day', () => {
    expect(formatDate(null)).toBe('Date unknown')
    expect(formatDate('2026-03-08')).toBe(new Date(2026, 2, 8).toLocaleDateString(undefined, { dateStyle: 'medium' }))
  })
})
