import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import App from '../App'
import { AuthProvider } from '../context/AuthContext'
import { FeaturesProvider } from '../context/FeaturesContext'
import { ThemeProvider } from '../context/ThemeContext'
import { featureService, verificationService } from '../services'
import { formatDate } from '../components/investigation/format'
import { failure } from './fixtures'

const quote = (stance, text, name, extra = {}) => ({ stance, quote: text, from_article: false, title: `${text} - ${name}`, publisher: name, url: `https://${name}.example/a`, publication_date: '2026-12-14', ...extra })
const reply = (result, evidence, extra = {}, claim = {}) => ({ data: {
  claim: 'The bridge opened.', result, explanation: 'Why.', search_status: 'RESULTS_FOUND', evidence_scope: 'headline_and_snippet', skipped_claims: [], created_at: '2026-12-27T00:00:00+00:00', note: 'Preliminary.',
  claims: [{ text: 'The bridge opened.', result, explanation: 'Because.', conflicting_evidence: false, evidence, limitations: [], full_article_publishers: [], ...claim }], ...extra,
} })

async function check(answer) {
  const verify = vi.spyOn(verificationService, 'verify')
  if (answer instanceof Error) verify.mockRejectedValue(answer)
  else verify.mockResolvedValue(answer)
  vi.spyOn(featureService, 'get').mockResolvedValue({ data: { investigations: true } })
  render(<MemoryRouter initialEntries={['/verify']}><ThemeProvider><AuthProvider><FeaturesProvider><App /></FeaturesProvider></AuthProvider></ThemeProvider></MemoryRouter>)
  fireEvent.change(await screen.findByLabelText('Claim'), { target: { value: ' The bridge opened. ' } })
  fireEvent.click(screen.getByRole('button', { name: 'Check the claim' }))
  return verify
}

beforeEach(() => {
  vi.restoreAllMocks()
  localStorage.clear()
  window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
})

describe('Quick check', () => {
  it('shows a result with the exact quote, its publisher, link and date', async () => {
    const verify = await check(reply('SUPPORTED', [quote('supports', 'பாலம் திறக்கப்பட்டது', 'one')]))
    const result = await screen.findByRole('region', { name: 'Result' })
    expect(verify).toHaveBeenCalledWith('The bridge opened.')
    expect(result).toHaveTextContent('Supported')
    expect(screen.getByText('“பாலம் திறக்கப்பட்டது”')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /one/ })).toHaveAttribute('href', 'https://one.example/a')
    expect(result).toHaveTextContent(`${formatDate('2026-12-14')} · headline or snippet`)
    expect(result).toHaveTextContent('The full articles were not read.')
  })

  it('shows both sides of a conflict, the limits and what was not checked', async () => {
    await check(reply('UNVERIFIED', [quote('supports', 'It opened.', 'one', { from_article: true }), quote('contradicts', 'It did not open.', 'two', { publication_date: null })],
      { evidence_scope: 'full_articles', skipped_claims: ['Something else.'] }, { conflicting_evidence: true, limitations: ['Sources conflict on it.'] }))
    const result = await screen.findByRole('region', { name: 'Result' })
    for (const text of ['Unverified', 'Sources conflict on this claim.', 'Supporting evidence (1)', 'Contradicting evidence (1)', 'Date unknown', 'Sources conflict on it.', 'Something else.', 'Based on full articles']) expect(result).toHaveTextContent(text)
    expect(result).not.toHaveTextContent('Supported')
  })

  it('shows an error, never a verdict, when nothing was checked', async () => {
    await check(failure(503, 'The AI service is busy. No claim was checked.'))
    expect(await screen.findByRole('alert')).toHaveTextContent('The AI service is busy. No claim was checked.')
    expect(screen.queryByRole('region', { name: 'Result' })).not.toBeInTheDocument()
    expect(screen.queryByText('Unverified')).not.toBeInTheDocument()
  })

  it('explains a timeout, and asks for a claim first', async () => {
    const verify = await check(Object.assign(new Error('timeout'), { code: 'ECONNABORTED' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This took too long.')
    fireEvent.change(screen.getByLabelText('Claim'), { target: { value: '  ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Check the claim' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a claim first.')
    expect(verify).toHaveBeenCalledTimes(1)
  })
})
