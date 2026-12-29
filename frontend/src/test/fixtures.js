export const quote = (id, stance, text, extra = {}) => ({
  evidence_id: id, source_id: id.split('-')[0], kind: 'ARTICLE_SENTENCE', quote: text, stance, publisher: `Paper ${id[1]}`,
  url: `https://paper${id[1]}.example/a`, publication_date: '2026-03-08', context_before: null, ...extra,
})

export const source = (id, extra = {}) => ({
  source_id: id, title: `Headline ${id}`, publisher: `Paper ${id[1]}`, url: `https://paper${id[1]}.example/a`,
  publication_date: '2026-03-08', date_from: 'page', extraction_status: 'FULL_ARTICLE', ...extra,
})

export const claim = (id, verdict, evidence = [], extra = {}) => ({
  id, text: `Claim ${id}`, excerpt: `Claim ${id}`, verdict, assessment_status: 'ASSESSED', explanation: `Reason ${id}`,
  conflicting_evidence: false, evidence, limitations: [], search_status: 'RESULTS_FOUND', search_queries: [], ...extra,
})

export const investigation = (extra = {}) => ({
  id: 'inv_1', created_at: '2026-12-26T10:00:00+00:00', title: 'India won the cup',
  submission: { kind: 'text', text: 'India won the cup in Ahmedabad.', shortened: false },
  report: {
    verdict: 'UNVERIFIED', explanation: '1 claim checked.', note: 'Preliminary.', checked_at: '2026-12-26T10:00:00+00:00',
    claims: [claim('C1', 'UNVERIFIED', [quote('S1-1', 'supports', 'India won.'), quote('S2-3', 'contradicts', 'India lost.')], {
      conflicting_evidence: true, limitations: ['Sources conflict.'],
    })],
    sources: [source('S1'), source('S2'), source('S3', { extraction_status: 'ACCESS_RESTRICTED', publication_date: null })],
  },
  timeline: {
    entries: [{ date: '2026-03-08', kind: 'PUBLISHED', source_id: 'S1', text: 'Headline S1', publisher: 'Paper 1', url: 'https://paper1.example/a' }],
    undated: ['S3'],
  },
  ml_signal: { prediction: 'FAKE', confidence: 0.91, explanation: 'Style.' },
  suggested_questions: ['Why was this claim marked UNVERIFIED?'],
  ...extra,
})

export const failure = (status, detail) => Object.assign(new Error('failed'), { response: { status, data: { detail } } })
