import api from './api'
import { USE_SESSION } from './workspace'

export const predictionService = {
  predict: (newsText) => api.post('/predict', { news_text: newsText }),
  predictUrl: (url) => api.post('/predict/url', { url }),
  getHistory: (params) => api.get('/history', { params }),
  getHistoryById: (id) => api.get(`/history/${id}`),
  deleteHistory: (id) => api.delete(`/history/${id}`),
}

// Articles are fetched and then read by the AI.
const LONG = { timeout: 300000 }

export const verificationService = {
  // With full articles this can take minutes.
  verify: (claim) => api.post('/verify', { claim }, LONG),
  getHistory: (params) => api.get('/verify/history', { params }),
}

export const evidenceService = {
  // Several searches and two AI calls run per investigation, so allow more than the default 30s.
  investigate: (text) => api.post('/evidence/investigate', { text }, { timeout: 120000 }),
}

export const investigationService = {
  // Runs on the server in the background, so no request stays open for minutes.
  start: (submission) => api.post('/evidence/v2/jobs', submission),
  job: (id) => api.get(`/evidence/v2/jobs/${id}`),
  list: () => api.get('/evidence/v2/investigations', { params: { limit: 100 } }),
  get: (id) => api.get(`/evidence/v2/investigations/${id}`),
  remove: (id) => api.delete(`/evidence/v2/investigations/${id}`),
  report: (id) => api.get(`/evidence/v2/investigations/${id}/report`, { responseType: 'text' }),
  messages: (id) => api.get(`/evidence/v2/investigations/${id}/messages`),
  ask: (id, question) => api.post(`/evidence/v2/investigations/${id}/messages`, { question }, { timeout: 90000 }),
  // Finds passages without the AI service, so it also works when that is unavailable.
  passages: (id, query) => api.get(`/evidence/v2/investigations/${id}/evidence`, { params: { query } }),
  share: (id) => api.post(`/evidence/v2/investigations/${id}/share`),
  stopSharing: (id) => api.delete(`/evidence/v2/investigations/${id}/share`),
  shared: (token) => api.get(`/evidence/v2/shared/${token}`),
}

export const comparisonService = {
  create: (urlA, urlB) => api.post('/evidence/v2/comparisons', { url_a: urlA, url_b: urlB }, LONG),
  get: (id) => api.get(`/evidence/v2/comparisons/${id}`),
  report: (id) => api.get(`/evidence/v2/comparisons/${id}/report`, { responseType: 'text' }),
  share: (id) => api.post(`/evidence/v2/comparisons/${id}/share`),
  stopSharing: (id) => api.delete(`/evidence/v2/comparisons/${id}/share`),
  shared: (token) => api.get(`/evidence/v2/shared/comparisons/${token}`),
}

export const featureService = {
  get: () => api.get('/features'),
  radar: () => api.get('/evidence/v2/radar'),
}

const AS_SESSION = { headers: { 'X-Workspace-Key': USE_SESSION } }

export const accountService = {
  register: (username, password) => api.post('/auth/register', { username, password }),
  login: (username, password) => api.post('/auth/login', { username, password }),
  // Also used after this page has already forgotten the user, so it always names the session.
  logout: () => api.post('/auth/logout', null, AS_SESSION),
  session: () => api.get('/auth/session', AS_SESSION),
  changePassword: (password, newPassword) => api.post('/auth/password', { password, new_password: newPassword }),
  remove: (password) => api.post('/auth/delete', { password }),
  email: () => api.get('/auth/email'),
  addEmail: (password, email) => api.post('/auth/email', { password, email }),
  confirmEmail: (token) => api.post('/auth/email/confirm', { token }),
  removeEmail: (password) => api.post('/auth/email/remove', { password }),
  forgot: (username) => api.post('/auth/forgot', { username }),
  reset: (token, newPassword) => api.post('/auth/reset', { token, new_password: newPassword }),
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
