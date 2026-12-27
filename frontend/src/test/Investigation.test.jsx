import { beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import Investigate from '../pages/Investigate'
import InvestigationDetail from '../pages/InvestigationDetail'
import Investigations from '../pages/Investigations'
import Compare from '../pages/Compare'
import SharedComparison from '../pages/SharedComparison'
import SharedReport from '../pages/SharedReport'
import { comparisonService, investigationService } from '../services'
import { failure, investigation, quote, source } from './fixtures'

vi.mock('../services', () => ({
  investigationService: Object.fromEntries(
    ['start', 'job', 'list', 'get', 'remove', 'report', 'messages', 'ask', 'passages', 'share', 'stopSharing', 'shared'].map((name) => [name, vi.fn()]),
  ),
  comparisonService: Object.fromEntries(['create', 'get', 'report', 'share', 'stopSharing', 'shared'].map((name) => [name, vi.fn()])),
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
        <Route path="/shared/comparisons/:token" element={<SharedComparison />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.resetAllMocks()
  sessionStorage.clear()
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
    expect(investigationService.start).not.toHaveBeenCalled()
  })

  const job = (status, more) => ({ data: { id: 'job_1', status, stage: 'SEARCHING', result_id: null, error: null, ...more } })

  it('sends a claim, shows how far it is, and opens the result', async () => {
    investigationService.start.mockResolvedValue(job('QUEUED', { stage: 'WAITING' }))
    let finish
    investigationService.job.mockResolvedValueOnce(job('RUNNING')).mockReturnValue(new Promise((resolve) => { finish = resolve }))
    investigationService.get.mockResolvedValue({ data: investigation() })
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      open('/investigate', { text: ' India won ' })
      submit()
      expect(investigationService.start).toHaveBeenCalledWith({ text: 'India won' })
      expect(screen.getByRole('button', { name: 'Investigate' })).toBeDisabled()
      expect(await screen.findByText(/Searching for reports/)).toBeInTheDocument()
      await vi.advanceTimersByTimeAsync(2100)
      finish(job('DONE', { result_id: 'inv_1' }))
      expect(await screen.findByRole('heading', { name: 'India won the cup' })).toBeInTheDocument()
    } finally { vi.useRealTimers() }
    expect(investigationService.start).toHaveBeenCalledTimes(1)
    expect(sessionStorage.getItem('factshield_job')).toBeNull()
  })

  it('sends a link and keeps it when the server refuses', async () => {
    investigationService.start.mockRejectedValue(failure(429, 'Your earlier investigations are still running. Please wait for them.'))
    open('/investigate', { url: 'https://news.example/a' })
    submit()
    expect(investigationService.start).toHaveBeenCalledWith({ url: 'https://news.example/a' })
    expect(await screen.findByText(/earlier investigations are still running/)).toBeInTheDocument()
    expect(screen.getByDisplayValue('https://news.example/a')).toBeEnabled()
    expect(investigationService.job).not.toHaveBeenCalled()
  })

  it('explains a failed investigation and shows no verdict', async () => {
    investigationService.start.mockResolvedValue(job('QUEUED'))
    investigationService.job.mockResolvedValue(job('FAILED', { error: 'The publisher does not allow this page to be read automatically.' }))
    open('/investigate', { url: 'https://news.example/a' })
    submit()
    expect(await screen.findByText(/does not allow this page/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Investigate' })).toBeEnabled()
    expect(screen.queryByText(/unverified/i)).not.toBeInTheDocument()
    expect(sessionStorage.getItem('factshield_job')).toBeNull()
  })

  it('continues after a reload and a short loss of connection', async () => {
    sessionStorage.setItem('factshield_job', 'job_1')
    investigationService.job.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(job('DONE', { result_id: 'inv_1' }))
    investigationService.get.mockResolvedValue({ data: investigation() })
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      open('/investigate')
      expect(screen.getByText(/Investigating…/)).toBeInTheDocument()
      await vi.advanceTimersByTimeAsync(2100)
      expect(await screen.findByRole('heading', { name: 'India won the cup' })).toBeInTheDocument()
    } finally { vi.useRealTimers() }
    expect(investigationService.job).toHaveBeenCalledWith('job_1')
    expect(investigationService.start).not.toHaveBeenCalled()
  })

  it('gives up on a job that does not exist any more', async () => {
    sessionStorage.setItem('factshield_job', 'job_1')
    investigationService.job.mockRejectedValue(failure(404, 'This job does not exist in your workspace, or it ended long ago.'))
    open('/investigate')
    expect(await screen.findByText(/ended long ago/)).toBeInTheDocument()
    expect(sessionStorage.getItem('factshield_job')).toBeNull()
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

describe('Limits of the evidence', () => {
  it('points out copies and keyword-only search', async () => {
    const item = investigation()
    item.report.semantic_search = 'UNAVAILABLE'
    item.report.sources[1].same_text_as = 'S1'
    item.report.claims[0].publishers = 1
    investigationService.get.mockResolvedValue({ data: item })
    open('/investigations/inv_1')
    expect(await screen.findByText(/only matched by keywords/)).toBeInTheDocument()
    expect(screen.getByText('Repeats S1, so it is not counted as a separate source')).toBeInTheDocument()
    // This report has no publisher_check, so the page does not claim that anyone was read in full.
    expect(screen.getByText(/Publishers cited for or against this claim: 1\. This may include/)).toBeInTheDocument()
    expect(screen.queryByText(/with a full article/)).not.toBeInTheDocument()
  })

  it('says nothing when both searches worked', async () => {
    const item = investigation()
    item.report.semantic_search = 'OK'
    investigationService.get.mockResolvedValue({ data: item })
    open('/investigations/inv_1')
    expect(await screen.findByText('Sources (3)')).toBeInTheDocument()
    expect(screen.queryByText(/matched by keywords/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Publishers cited/)).not.toBeInTheDocument()
  })
})

describe('Publisher count', () => {
  const show = async (check, publishers = 3) => {
    const item = investigation()
    Object.assign(item.report.claims[0], { publishers, publisher_check: check })
    investigationService.get.mockResolvedValue({ data: item })
    open('/investigations/inv_1')
    await screen.findByText('Sources (3)')
  }
  const count = (text) => expect(screen.getByText(text)).toBeInTheDocument()

  it('confirms only three full articles', async () => {
    await show({ required: 3, passed: true, full_articles: ['One', 'Two', 'Three'], headline_only: [] })
    count('Separate publishers with a full article behind this result: 3 (One, Two, Three)')
    count('Confirmation by 3 publishers: established')
    expect(screen.queryByText(/Headline-only/)).not.toBeInTheDocument()
  })

  it('does not count headlines', async () => {
    await show({ required: 3, passed: false, full_articles: ['NASA'], headline_only: ['IMDb', 'Yahoo'] })
    count('Separate publishers with a full article behind this result: 1 (NASA)')
    count('Headline-only sources, not counted: 2 (IMDb, Yahoo)')
    count('Confirmation by 3 publishers: not established')
  })

  it('shows what the server counted for one publisher twice, and for copies', async () => {
    // Three sources are listed. The server found one publisher among them.
    await show({ required: 3, passed: false, full_articles: ['BBC'], headline_only: [] }, 1)
    count('Separate publishers with a full article behind this result: 1 (BBC)')
    count('Confirmation by 3 publishers: not established')
  })

  it('says so if no full article supports the result', async () => {
    await show({ required: 3, passed: false, full_articles: [], headline_only: ['IMDb'] }, 1)
    count('Separate publishers with a full article behind this result: 0')
  })

  it('makes no guess for older and unsettled reports', async () => {
    for (const check of [undefined, null]) {
      await show(check, 2)
      count(/Publishers cited for or against this claim: 2\. This may include some known only by a headline/)
      expect(screen.queryByText(/Confirmation by/)).not.toBeInTheDocument()
      cleanup()
    }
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

describe('When the AI is unavailable', () => {
  const failing = async () => {
    investigationService.get.mockResolvedValue({ data: investigation() })
    investigationService.ask.mockRejectedValue(failure(503, 'Gemini is temporarily unavailable.'))
    open('/investigations/inv_1')
    fireEvent.click(await screen.findByRole('button', { name: 'Why was this claim marked UNVERIFIED?' }))
    return screen.findByRole('button', { name: 'Show related passages without AI' })
  }

  it('offers the publishers’ sentences, clearly not as an answer', async () => {
    investigationService.passages.mockResolvedValue({ data: [
      { ref_id: 'S1-0', kind: 'HEADLINE', text: 'A headline.', publisher: 'Paper 1', url: 'https://paper1.example/a' },
      { ref_id: 'S1-7', kind: 'ARTICLE_SENTENCE', text: 'The stadium was full.', publisher: 'Paper 1', url: 'https://paper1.example/a' },
    ] })
    const button = await failing()
    expect(investigationService.passages).not.toHaveBeenCalled()
    fireEvent.click(button)
    expect(await screen.findByText('“The stadium was full.”')).toBeInTheDocument()
    expect(investigationService.passages).toHaveBeenCalledWith('inv_1', 'Why was this claim marked UNVERIFIED?')
    expect(screen.getByText('Related passages, not an answer')).toBeInTheDocument()
    expect(screen.queryByText('“A headline.”')).not.toBeInTheDocument()
  })

  it('says so when nothing is found or the search fails', async () => {
    investigationService.passages.mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ data: [] })
    const button = await failing()
    fireEvent.click(button)
    expect(await screen.findByText('The passages could not be loaded.')).toBeInTheDocument()
    fireEvent.click(button)
    expect(await screen.findByText(/No readable article passage/)).toBeInTheDocument()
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

  it('can be downloaded, and says so if that fails', async () => {
    comparisonService.get.mockResolvedValue({ data: result })
    comparisonService.report.mockResolvedValueOnce({ data: '# Comparison' }).mockRejectedValueOnce({ response: { data: { detail: 'Not found.' } } })
    URL.createObjectURL = vi.fn(() => 'blob:x')
    URL.revokeObjectURL = vi.fn()
    open('/comparisons/cmp_1')
    const button = await screen.findByRole('button', { name: 'Download' })
    fireEvent.click(button)
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledTimes(1))
    expect(comparisonService.report).toHaveBeenCalledWith('cmp_1')
    await waitFor(() => expect(button).toBeEnabled())
    fireEvent.click(button)
    await waitFor(() => expect(comparisonService.report).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(button).toBeEnabled())
    expect(URL.createObjectURL).toHaveBeenCalledTimes(1)
  })

  it('is shared only after consent, and can be withdrawn', async () => {
    comparisonService.get.mockResolvedValue({ data: result })
    comparisonService.share.mockResolvedValue({ data: { token: 'abc', expires_at: '2027-01-25T00:00:00+00:00' } })
    comparisonService.stopSharing.mockResolvedValue({})
    open('/comparisons/cmp_1')
    fireEvent.click(await screen.findByRole('button', { name: 'Share' }))
    expect(screen.getByText(/Anyone with the link can read the comparison/)).toBeInTheDocument()
    expect(comparisonService.share).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Create public link' }))
    expect(await screen.findByDisplayValue(/\/shared\/comparisons\/abc$/)).toBeInTheDocument()
    expect(comparisonService.share).toHaveBeenCalledWith('cmp_1')
    fireEvent.click(screen.getByRole('button', { name: 'Share' }))
    fireEvent.click(screen.getByRole('button', { name: 'Stop sharing' }))
    await waitFor(() => expect(screen.queryByLabelText(/Public link/)).not.toBeInTheDocument())
    expect(comparisonService.stopSharing).toHaveBeenCalledWith('cmp_1')
    expect(investigationService.share).not.toHaveBeenCalled()
  })

  it('is read-only for others, and an expired link is explained', async () => {
    comparisonService.shared.mockResolvedValueOnce({ data: { ...result, id: undefined } })
    open('/shared/comparisons/abc')
    expect(await screen.findByRole('heading', { name: 'Contradictions' })).toBeInTheDocument()
    expect(comparisonService.shared).toHaveBeenCalledWith('abc')
    for (const name of ['Share', 'Download', 'Compare']) expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    expect(comparisonService.get).not.toHaveBeenCalled()
    comparisonService.shared.mockRejectedValue(failure(404, 'This link does not exist or has expired.'))
    open('/shared/comparisons/old')
    expect(await screen.findByText('This link does not exist or has expired.')).toBeInTheDocument()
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
