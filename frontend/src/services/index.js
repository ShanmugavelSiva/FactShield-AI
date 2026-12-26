import api from './api'

export const predictionService = {
  predict: (newsText) => api.post('/predict', { news_text: newsText }),
  predictUrl: (url) => api.post('/predict/url', { url }),
  getHistory: (params) => api.get('/history', { params }),
  getHistoryById: (id) => api.get(`/history/${id}`),
  deleteHistory: (id) => api.delete(`/history/${id}`),
}

export const verificationService = {
  verify: (claim) => api.post('/verify', { claim }),
  getHistory: (params) => api.get('/verify/history', { params }),
}

export const evidenceService = {
  // Several searches and two AI calls run per investigation, so allow more than the default 30s.
  investigate: (text) => api.post('/evidence/investigate', { text }, { timeout: 120000 }),
}

// Articles are fetched one after another, so an investigation can take a few minutes.
const LONG = { timeout: 300000 }

export const investigationService = {
  create: (submission) => api.post('/evidence/v2/investigate', submission, LONG),
  list: () => api.get('/evidence/v2/investigations', { params: { limit: 100 } }),
  get: (id) => api.get(`/evidence/v2/investigations/${id}`),
  remove: (id) => api.delete(`/evidence/v2/investigations/${id}`),
  report: (id) => api.get(`/evidence/v2/investigations/${id}/report`, { responseType: 'text' }),
  messages: (id) => api.get(`/evidence/v2/investigations/${id}/messages`),
  ask: (id, question) => api.post(`/evidence/v2/investigations/${id}/messages`, { question }, { timeout: 90000 }),
  share: (id) => api.post(`/evidence/v2/investigations/${id}/share`),
  stopSharing: (id) => api.delete(`/evidence/v2/investigations/${id}/share`),
  shared: (token) => api.get(`/evidence/v2/shared/${token}`),
}

export const comparisonService = {
  create: (urlA, urlB) => api.post('/evidence/v2/comparisons', { url_a: urlA, url_b: urlB }, LONG),
  get: (id) => api.get(`/evidence/v2/comparisons/${id}`),
}

export const featureService = {
  get: () => api.get('/features'),
  radar: () => api.get('/evidence/v2/radar'),
}

export const summarizerService = {
  summarize: (text) => api.post('/summarize', { text }),
}

export const dashboardService = {
  getStats: () => api.get('/dashboard/stats'),
  getCharts: () => api.get('/dashboard/charts'),
}

export const adminService = {
  getUsers: () => api.get('/admin/users'),
  getSystemStats: () => api.get('/admin/stats'),
  getActivityLogs: () => api.get('/admin/activity'),
}
