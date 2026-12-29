import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import App from '../App'
import { AuthProvider } from '../context/AuthContext'
import { FeaturesProvider } from '../context/FeaturesContext'
import { ThemeProvider } from '../context/ThemeContext'
import { accountService, featureService, investigationService } from '../services'
import api from '../services/api'
import { getUser, getWorkspaceKey, hasOpenLogout, saveOpenLogout, saveUser } from '../services/workspace'
import { failure } from './fixtures'

const on = { investigations: true, accounts: true, password_reset: true }
const account = { username: 'Kavi', expires_at: '2027-01-25T00:00:00+00:00' }
const offline = Object.assign(new Error('Network Error'), { isAxiosError: true })
const LINK = 'a'.repeat(43)

function open(path, features = on) {
  vi.spyOn(featureService, 'get').mockResolvedValue({ data: features })
  return render(
    <MemoryRouter initialEntries={[path]}>
      <ThemeProvider><AuthProvider><FeaturesProvider><App /></FeaturesProvider></AuthProvider></ThemeProvider>
    </MemoryRouter>,
  )
}
const fill = (label, value) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const press = (name) => fireEvent.click(screen.getByRole('button', { name }))
const signedInAs = (username) => vi.spyOn(accountService, 'session').mockResolvedValue({ data: { username } })
const headersOf = async (path) => {
  let sent
  await api.get(path, { adapter: async (config) => { sent = config; return { data: {}, status: 200, headers: {}, config } } })
  return [sent.headers['X-Workspace-Key'], sent.withCredentials]
}

beforeEach(() => {
  vi.restoreAllMocks()
  localStorage.clear()
  sessionStorage.clear()
  window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
})

describe('Signing in', () => {
  it('creates an account and drops the old key', async () => {
    const before = getWorkspaceKey()
    const register = vi.spyOn(accountService, 'register').mockResolvedValue({ data: account })
    signedInAs('Kavi')
    vi.spyOn(investigationService, 'list').mockResolvedValue({ data: [] })
    open('/register')
    await screen.findByRole('heading', { name: 'Create an account' })
    fill('User name', 'Kavi'); fill('Password', 'river stone 42'); fill('Repeat the password', 'river stone 43')
    press('Create account')
    expect(await screen.findByText('The two passwords are not the same.')).toBeInTheDocument()
    expect(register).not.toHaveBeenCalled()
    fill('Repeat the password', 'river stone 42')
    press('Create account')
    expect(await screen.findByRole('heading', { name: 'My investigations' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Kavi' })).toBeInTheDocument()
    expect(getUser()).toBe('Kavi')
    expect(getWorkspaceKey()).not.toBe(before)
    expect(JSON.stringify({ ...localStorage })).not.toContain('river stone')
  })

  it('keeps nothing that opens the account where a script could read it', async () => {
    // Even if a server sent the token in its reply, the page would not keep it.
    vi.spyOn(accountService, 'login').mockResolvedValue({ data: { ...account, token: `fs-session-${'t'.repeat(43)}` } })
    signedInAs('Kavi')
    vi.spyOn(investigationService, 'list').mockResolvedValue({ data: [] })
    open('/login')
    await screen.findByRole('heading', { name: 'Sign in' })
    fill('User name', 'Kavi'); fill('Password', 'river stone 42')
    press('Sign in')
    await screen.findByRole('heading', { name: 'My investigations' })
    expect(JSON.stringify([{ ...localStorage }, { ...sessionStorage }, document.cookie])).not.toMatch(/fs-session|ttt/)
    expect(await headersOf('/history')).toEqual(['session', true])
  })

  it('sends no cookie for a visitor without an account', async () => {
    expect(await headersOf('/history')).toEqual([getWorkspaceKey(), false])
    expect(await headersOf('/auth/session')).toEqual([getWorkspaceKey(), true])
  })

  it('shows why signing in failed', async () => {
    vi.spyOn(accountService, 'login').mockRejectedValue(failure(403, 'The user name or password is not correct.'))
    open('/login')
    await screen.findByRole('heading', { name: 'Sign in' })
    fill('User name', 'Kavi'); fill('Password', 'wrong')
    press('Sign in')
    expect(await screen.findByText('The user name or password is not correct.')).toBeInTheDocument()
    expect(getUser()).toBe('')
  })

  it('says so when the browser did not keep the cookie', async () => {
    vi.spyOn(accountService, 'login').mockResolvedValue({ data: account })
    signedInAs(null)
    open('/login')
    await screen.findByRole('heading', { name: 'Sign in' })
    fill('User name', 'Kavi'); fill('Password', 'river stone 42')
    press('Sign in')
    expect(await screen.findByText(/did not keep the sign-in cookie/)).toBeInTheDocument()
    expect(getUser()).toBe('')
  })

  it('removes a token that an earlier version kept', async () => {
    localStorage.setItem('factshield_session', JSON.stringify({ username: 'Kavi', token: `fs-session-${'t'.repeat(43)}` }))
    open('/profile')
    expect(await screen.findByRole('heading', { name: 'Your workspace' })).toBeInTheDocument()
    expect(localStorage.getItem('factshield_session')).toBeNull()
  })
})

describe('The end of a session', () => {
  const page = async () => {
    saveUser('Kavi')
    vi.spyOn(accountService, 'email').mockResolvedValue({ data: { email: null } })
    open('/profile')
    await screen.findByRole('heading', { name: 'Your account' })
  }
  const signedOut = async () => {
    expect(await screen.findByRole('heading', { name: 'Your workspace' })).toBeInTheDocument()
    expect(getUser()).toBe('')
  }

  it('signs out here even if the server cannot be reached, and tells it later', async () => {
    const key = getWorkspaceKey()
    signedInAs('Kavi')
    const logout = vi.spyOn(accountService, 'logout').mockRejectedValue(offline)
    await page()
    press('Sign out')
    await signedOut()
    expect([getWorkspaceKey(), hasOpenLogout()]).toEqual([key, true])
    logout.mockResolvedValue({})
    open('/profile')
    await waitFor(() => expect(hasOpenLogout()).toBe(false))
    expect(logout).toHaveBeenCalledTimes(2)
  })

  it('signs in again without ending the new session because of an old sign-out', async () => {
    vi.spyOn(accountService, 'logout').mockRejectedValue(offline)
    vi.spyOn(accountService, 'login').mockResolvedValue({ data: account })
    signedInAs('Kavi')
    vi.spyOn(investigationService, 'list').mockResolvedValue({ data: [] })
    saveOpenLogout(true)
    open('/login')
    await screen.findByRole('heading', { name: 'Sign in' })
    fill('User name', 'Kavi'); fill('Password', 'river stone 42')
    press('Sign in')
    await screen.findByRole('heading', { name: 'My investigations' })
    expect(hasOpenLogout()).toBe(false)
  })

  it('happens when the server refuses it, but not for other errors', async () => {
    signedInAs('Kavi')
    await page()
    const reply = (status) => (config) => Promise.reject(Object.assign(new Error('x'), { config, response: { status } }))
    await api.get('/history', { adapter: reply(403) }).catch(() => {})
    expect(getUser()).toBe('Kavi')
    await act(() => api.get('/history', { adapter: reply(401) }).catch(() => {}))
    await signedOut()
  })

  it('is noticed when the page is opened', async () => {
    saveUser('Kavi')
    signedInAs(null)
    open('/profile')
    await signedOut()
  })

  it('is not assumed when the server cannot be asked', async () => {
    vi.spyOn(accountService, 'session').mockRejectedValue(offline)
    await page()
    expect(getUser()).toBe('Kavi')
  })

  it('in another tab closes the private pages here', async () => {
    signedInAs('Kavi')
    await page()
    localStorage.removeItem('factshield_user')
    act(() => { window.dispatchEvent(new StorageEvent('storage', { key: 'factshield_user', oldValue: 'Kavi', newValue: null })) })
    await signedOut()
  })
})

describe('A forgotten password', () => {
  it('is offered only by a server that can send e-mail', async () => {
    const first = open('/login')
    expect(await screen.findByRole('link', { name: 'Forgot your password?' })).toHaveAttribute('href', '/forgot-password')
    first.unmount()
    const second = open('/login', { ...on, password_reset: false })
    await screen.findByRole('heading', { name: 'Sign in' })
    expect(screen.queryByRole('link', { name: 'Forgot your password?' })).not.toBeInTheDocument()
    second.unmount()
    open('/forgot-password', { ...on, password_reset: false })
    expect(await screen.findByText(/cannot send e-mail/)).toBeInTheDocument()
  })

  it('shows the same reply of the server for every name', async () => {
    const detail = 'If this account has a confirmed e-mail address, a link is on its way.'
    const forgot = vi.spyOn(accountService, 'forgot').mockResolvedValue({ data: { detail } })
    open('/forgot-password')
    await screen.findByLabelText('User name')
    fill('User name', ' Kavi ')
    press('Send the link')
    expect(await screen.findByText(detail)).toBeInTheDocument()
    expect(forgot).toHaveBeenCalledWith('Kavi')
  })

  it('is replaced with the token of the link, which is stored nowhere', async () => {
    const reset = vi.spyOn(accountService, 'reset').mockRejectedValueOnce(failure(400, 'This link is not valid any more.')).mockResolvedValue({})
    open(`/reset-password#token=${LINK}`)
    await screen.findByLabelText('New password')
    fill('New password', 'river stone 42'); fill('Repeat the password', 'other stone 42')
    press('Save the password')
    expect(await screen.findByText('The two passwords are not the same.')).toBeInTheDocument()
    expect(reset).not.toHaveBeenCalled()
    fill('Repeat the password', 'river stone 42')
    press('Save the password')
    expect(await screen.findByText('This link is not valid any more.')).toBeInTheDocument()
    press('Save the password')
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(reset).toHaveBeenLastCalledWith(LINK, 'river stone 42')
    expect(JSON.stringify([{ ...localStorage }, { ...sessionStorage }])).not.toContain(LINK)
  })

  it('needs a complete link', async () => {
    open('/reset-password')
    expect(await screen.findByText(/not complete/)).toBeInTheDocument()
    expect(screen.queryByLabelText('New password')).not.toBeInTheDocument()
  })
})

describe('The recovery address', () => {
  it('is confirmed only by a click', async () => {
    const confirm = vi.spyOn(accountService, 'confirmEmail').mockResolvedValue({ data: { detail: 'Your address is confirmed.' } })
    open(`/confirm-email#token=${LINK}`)
    await screen.findByRole('button', { name: 'Confirm this address' })
    expect(confirm).not.toHaveBeenCalled()
    press('Confirm this address')
    expect(await screen.findByText(/Your address is confirmed\./)).toBeInTheDocument()
    expect(confirm).toHaveBeenCalledWith(LINK)
  })

  it('can be added and removed with the password', async () => {
    saveUser('Kavi')
    signedInAs('Kavi')
    vi.spyOn(accountService, 'email').mockResolvedValue({ data: { email: 'kavi@mail.example' } })
    const add = vi.spyOn(accountService, 'addEmail').mockResolvedValue({ data: { detail: 'Open the link in the message.' } })
    const remove = vi.spyOn(accountService, 'removeEmail').mockResolvedValue({})
    open('/profile')
    expect(await screen.findByText('kavi@mail.example')).toBeInTheDocument()
    fill('E-mail address', 'new@mail.example'); fill('Your password for this change', 'river stone 42')
    press('Send a confirmation link')
    expect(await screen.findByText('Open the link in the message.')).toBeInTheDocument()
    expect(add).toHaveBeenCalledWith('river stone 42', 'new@mail.example')
    expect(screen.getByLabelText('Your password for this change')).toHaveValue('')
    fill('Your password for this change', 'river stone 42')
    press('Remove the address')
    expect(await screen.findByText('The address was removed.')).toBeInTheDocument()
    expect(remove).toHaveBeenCalledWith('river stone 42')
    expect(screen.queryByText('kavi@mail.example')).not.toBeInTheDocument()
  })
})
