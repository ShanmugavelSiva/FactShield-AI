import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import EvidenceExplorer from '../pages/EvidenceExplorer'
import { evidenceService } from '../services'

vi.mock('../services', () => ({ evidenceService: { investigate: vi.fn() } }))

const source = (id, title) => ({
  id, title, publisher: 'Example Times', url: `https://example.com/${id}`,
  published_at: '2026-12-14T12:00:00+00:00', retrieved_at: '2026-12-23T12:00:00+00:00',
  snippet: '', query_used: 'bridge',
})

const claim = (id, verdict, evidence = [], extra = {}) => ({
  id, verdict, evidence, text: `Claim ${id}`, excerpt: `Claim ${id}`, explanation: `Reason ${id}`,
  conflicting_evidence: false, search_status: 'RESULTS_FOUND', search_queries: ['bridge'], ...extra,
})

const investigation = (claims, sources = []) => ({
  verdict: 'MISLEADING', explanation: 'Summary of claims.', claims, sources,
  search_status: 'RESULTS_FOUND', evidence_scope: 'headline_and_snippet',
  checked_at: '2026-12-23T12:00:00+00:00', note: 'Preliminary.',
})

function renderPage(text = 'Some story') {
  render(
    <MemoryRouter initialEntries={[{ pathname: '/evidence', state: { text } }]}>
      <EvidenceExplorer />
    </MemoryRouter>,
  )
}

const submit = () => fireEvent.click(screen.getByRole('button', { name: /investigate claims/i }))

describe('EvidenceExplorer', () => {
  beforeEach(() => vi.clearAllMocks())

  it('prefills text from the analyze page without spending a request', () => {
    renderPage('Handed over text')
    expect(screen.getByLabelText(/claim or article text/i)).toHaveValue('Handed over text')
    expect(evidenceService.investigate).not.toHaveBeenCalled()
  })

  it('shows every verdict with its quotes and sources', async () => {
    evidenceService.investigate.mockResolvedValue({
      data: investigation([
        claim('C1', 'SUPPORTED', [{ source_id: 'E1', stance: 'supports', quote: 'bridge reopens' }]),
        claim('C2', 'REFUTED', [{ source_id: 'E2', stance: 'contradicts', quote: 'cost was higher' }]),
        claim('C3', 'MISLEADING', [
          { source_id: 'E1', stance: 'supports', quote: 'one lane open' },
          { source_id: 'E2', stance: 'contradicts', quote: 'other lanes shut' },
        ], { conflicting_evidence: true }),
        claim('C4', 'UNVERIFIED'),
      ], [source('E1', 'First report'), source('E2', 'Second report'), source('E3', 'Unused report')]),
    })
    renderPage()
    submit()

    const card = async (id) => within(await screen.findByRole('article', { name: `Claim: Claim ${id}` }))
    const supported = await card('C1')
    expect(supported.getByText('Supported')).toBeInTheDocument()
    expect(supported.getByText('“bridge reopens”')).toBeInTheDocument()
    expect(supported.getByRole('link', { name: /First report/ })).toHaveAttribute('href', 'https://example.com/E1')
    expect(supported.getByText(/Example Times · Published .*2026/)).toBeInTheDocument()

    const refuted = await card('C2')
    expect(refuted.getByText('Refuted')).toBeInTheDocument()
    expect(refuted.getByText('Contradicting evidence (1)')).toBeInTheDocument()

    const misleading = await card('C3')
    expect(misleading.getByText('Misleading')).toBeInTheDocument()
    expect(misleading.getByText(/sources conflict/i)).toBeInTheDocument()

    const unverified = await card('C4')
    expect(unverified.getByText('Unverified')).toBeInTheDocument()
    expect(unverified.queryByRole('link')).not.toBeInTheDocument()

    expect(screen.getByText(/not used as evidence \(1\)/i)).toBeInTheDocument()
  })

  it('shows server errors and no result', async () => {
    evidenceService.investigate.mockRejectedValue({ response: { data: { detail: 'Not configured.' } } })
    renderPage()
    submit()
    expect(await screen.findByRole('alert')).toHaveTextContent('Not configured.')
    expect(screen.queryByText('Overall finding')).not.toBeInTheDocument()
  })
})
