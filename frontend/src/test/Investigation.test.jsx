import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import Investigate from '../pages/Investigate'
import InvestigationDetail from '../pages/InvestigationDetail'
import Investigations from '../pages/Investigations'
import Compare from '../pages/Compare'
import SharedReport from '../pages/SharedReport'
import { comparisonService, investigationService } from '../services'
import { failure, investigation, quote, source } from './fixtures'

vi.mock('../services', () => ({
  investigationService: Object.fromEntries(
    ['create', 'list', 'get', 'remove', 'report', 'messages', 'ask', 'share', 'stopSharing', 'shared'].map((name) => [name, vi.fn()]),
  ),
  comparisonService: { create: vi.fn(), get: vi.fn() },
}))

const answer = {
  id: 'm1', asked_at: '', question: 'Who won?', status: 'ANSWERED', removed: 1, note: '1 statement(s) could not be matched to the evidence and were removed.',
  points: [{ text: 'One paper says India won.', references: [
    { ref_id: 'S1-1', kind: 'ARTICLE_SENTENCE', text: 'India won.', stance: 'supports', publisher: 'Paper 1', url: 'https://paper1.example/a', publication_date: '2026-03-08' },
    { ref_id: 'C1', kind: 'ASSESSMENT', text: 'Claim: India won. Result: UNVERIFIED.' },
  ] }],
}

function open(path, state) {
  render(
    <MemoryRouter initialEntries={[{ pathname: path, state }]}>
      <Routes>
        <Route path="/investigate" element={<Investigate />} />
        <Route path="/investigations" element={<Investigations />} />
        <Route path="/investigations/:id" element={<InvestigationDetail />} />
        <Route path="/compare" element={<Compare />} />
        <Route path="/comparisons/:id" element={<Compare />} />
        <Route path="/shared/:token" element={<SharedReport />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.resetAllMocks()
  investigationService.messages.mockResolvedValue({ data: [] })
})

describe('Investigate', () => {
  const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Investigate' }))

  it('explains empty and incomplete input without a request', () => {
    open('/investigate')
    submit()
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a claim or an article first.')
    fireEvent.click(screen.getByRole('button', { name: 'Article link' }))
    fireEvent.change(screen.getByLabelText('Article link', { selector: 'input' }), { target: { value: 'news.example/a' } })
    submit()
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a complete link')
    expect(investigationService.create).not.toHaveBeenCalled()
  })

  it('sends a claim and opens the result', async () => {
    let finish
    investigationService.create.mockReturnValue(new Promise((resolve) => { finish = resolve }))
    open('/investigate', { text: ' India won ' })
    submit()
    expect(investigationService.create).toHaveBeenCalledWith({ text: 'India won' })
    expect(screen.getByText(/Investigating…/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Investigate' })).toBeDisabled()
    finish({ data: investigation() })
    expect(await screen.findByRole('heading', { name: 'India won the cup' })).toBeInTheDocument()
    expect(investigationService.get).not.toHaveBeenCalled()
  })

  it('sends a link and keeps it when the server refuses', async () => {
    investigationService.create.mockRejectedValue(failure(422, 'The publisher does not allow this page to be read automatically.'))
    open('/investigate', { url: 'https://news.example/a' })
    submit()
    expect(investigationService.create).toHaveBeenCalledWith({ url: 'https://news.example/a' })
    expect(await screen.findByText(/does not allow this page/)).toBeInTheDocument()
    expect(screen.getByDisplayValue('https://news.example/a')).toBeEnabled()
  })
})

describe('Investigation result', () => {
  it('shows both sides, limits, reading status, dates and publisher links', async () => {
    investigationService.get.mockResolvedValue({ data: investigation() })
    open('/investigations/inv_1')
    const article = await screen.findByRole('article', { name: 'Claim: Claim C1' })
    expect(within(article).getByText('Supporting evidence (1)')).toBeInTheDocument()
    expect(within(article).getByText('“India lost.”')).toBeInTheDocument()
    expect(within(article).getByText('Sources conflict.')).toBeInTheDocument()
    expect(within(article).getByText(/^\[S2\]/)).toBeInTheDocument()
    expect(within(article).getByRole('link', { name: /Paper 2/ })).toHaveAttribute('href', 'https://paper2.example/a')
    expect(screen.getByText('Publisher does not allow automatic reading')).toBeInTheDocument()
    expect(screen.getByText('Date unknown: Paper 3')).toBeInTheDocument()
    expect(screen.getByText(/did not influence the verdict/)).toBeInTheDocument()
  })

  it('does not call a claim unverified when nothing was assessed', async () => {
    const item = investigation()
    item.report.verdict = null
    item.report.claims[0].verdict = null
    investigationService.get.mockResolvedValue({ data: item })
    open('/investigations/inv_1')
    expect(await screen.findAllByText('Not assessed')).toHaveLength(2)
    expect(screen.queryByText('Unverified')).not.toBeInTheDocument()
  })

  it('lets two readable sources be compared', async () => {
    investigationService.get.mockResolvedValue({ data: investigation() })
    open('/investigations/inv_1')
    const boxes = await screen.findAllByRole('checkbox', { name: 'Select to compare' })
    expect(boxes).toHaveLength(2)
    boxes.forEach((box) => fireEvent.click(box))
    fireEvent.click(screen.getByRole('link', { name: 'Compare these two reports' }))
    expect(screen.getByLabelText('Link of article B')).toHaveValue('https://paper2.example/a')
  })

  it('shares only after consent', async () => {
    investigationService.get.mockResolvedValue({ data: investigation() })
    investigationService.share.mockResolvedValue({ data: { token: 'abc', expires_at: '2027-01-25T00:00:00+00:00' } })
    open('/investigations/inv_1')
    fireEvent.click(await screen.findByRole('button', { name: 'Share' }))
    expect(investigationService.share).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Create public link' }))
    expect(await screen.findByDisplayValue(/\/shared\/abc$/)).toBeInTheDocument()
  })
})

describe('Evidence questions', () => {
  it('answers with the exact passage and says what was removed', async () => {
    investigationService.get.mockResolvedValue({ data: investigation() })
    investigationService.ask.mockResolvedValue({ data: answer })
    open('/investigations/inv_1')
    expect(await screen.findByText(/No questions yet/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Why was this claim marked UNVERIFIED?' }))
    expect(investigationService.ask).toHaveBeenCalledWith('inv_1', 'Why was this claim marked UNVERIFIED?')
    const chat = within(screen.getByRole('region', { name: 'Ask about the evidence' }))
    expect(await chat.findByText('One paper says India won.')).toBeInTheDocument()
    expect(chat.getByText('“India won.”')).toBeInTheDocument()
    expect(chat.getByRole('link', { name: /Paper 1/ })).toHaveAttribute('href', 'https://paper1.example/a')
    expect(chat.getByText('From the result of this investigation')).toBeInTheDocument()
    expect(chat.getByText(/could not be matched/)).toBeInTheDocument()
  })

  it('restores the conversation and keeps a question that failed', async () => {
    investigationService.get.mockResolvedValue({ data: investigation() })
    investigationService.messages.mockResolvedValue({ data: [answer] })
    investigationService.ask.mockRejectedValue(failure(503, "Gemini's request limit was reached."))
    open('/investigations/inv_1')
    expect(await screen.findByText('One paper says India won.')).toBeInTheDocument()
    const box = screen.getByLabelText('Your question')
    fireEvent.change(box, { target: { value: 'And the other?' } })
    fireEvent.keyDown(box, { key: 'Enter' })
    expect(await screen.findByText("Gemini's request limit was reached.")).toBeInTheDocument()
    await waitFor(() => expect(box).toHaveValue('And the other?'))
  })
})

describe('Investigation list', () => {
  const item = { id: 'inv_1', kind: 'investigation', created_at: '2026-12-26T10:00:00+00:00', title: 'India won', verdict: 'SUPPORTED', claims: 1, sources: 3, shared: false }

  it('lists, filters and deletes after confirmation', async () => {
    investigationService.list.mockResolvedValue({ data: [item, { ...item, id: 'cmp_1', kind: 'comparison', title: 'Two papers', verdict: null }] })
    investigationService.remove.mockResolvedValue({})
    open('/investigations')
    expect(await screen.findByRole('link', { name: 'Two papers' })).toHaveAttribute('href', '/comparisons/cmp_1')
    expect(screen.getByText(/1 claim · 3 sources/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Delete India won' }))
    expect(investigationService.remove).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Delete for good' }))
    await waitFor(() => expect(screen.queryByRole('link', { name: 'India won' })).not.toBeInTheDocument())
  })

  it('has an empty state and an error state', async () => {
    investigationService.list.mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ data: [] })
    open('/investigations')
    expect(await screen.findByRole('alert')).toHaveTextContent('The server could not be reached')
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Nothing here yet')).toBeInTheDocument()
  })
})

describe('Comparison', () => {
  const reference = (id, text) => ({ ...quote(id, null, text), quote: undefined, text, ref_id: id })
  const result = {
    id: 'cmp_1', title: 'A / B', status: 'COMPARED', explanation: 'Both articles report the same event.', same_event: true,
    a: source('S1'), b: source('S2'), limitations: ['A date is unknown.'],
    points: [
      { kind: 'CONTRADICTION', summary: 'The crowd size differs.', a: [reference('A-2', 'It was 90,000.')], b: [reference('B-2', 'It was 75,000.')] },
      { kind: 'ONLY_B', summary: 'Tickets were sold out.', a: [], b: [reference('B-3', 'No tickets were left.')] },
    ],
    entities: [{ name: 'Rohit Sharma', kind: 'person', in_a: true, in_b: false }, { name: 'India', kind: 'place', in_a: true, in_b: true }],
  }

  it('shows differences with sentences from both articles', async () => {
    comparisonService.create.mockResolvedValue({ data: result })
    open('/compare', { a: 'https://a.example', b: 'https://b.example' })
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))
    expect(await screen.findByRole('heading', { name: 'Contradictions' })).toBeInTheDocument()
    expect(screen.getByText('“It was 90,000.”')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Only in article B' })).toBeInTheDocument()
    expect(screen.getByText('Only in A:').parentElement).toHaveTextContent('Rohit Sharma')
    expect(comparisonService.get).not.toHaveBeenCalled()
  })

  it('needs two different links', () => {
    open('/compare', { a: 'https://a.example', b: 'https://a.example' })
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Enter two different articles.')
    expect(comparisonService.create).not.toHaveBeenCalled()
  })
})

describe('Shared report', () => {
  it('is read-only', async () => {
    investigationService.shared.mockResolvedValue({ data: investigation() })
    open('/shared/token')
    expect(await screen.findByRole('heading', { name: 'India won the cup' })).toBeInTheDocument()
    expect(screen.queryByText('Ask about the evidence')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Share' })).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
  })
})
