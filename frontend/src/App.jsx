import { Suspense, lazy } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { DashboardLayout, MainLayout } from './components/layout/Layout'
import FeatureGate from './components/common/FeatureGate'
import LoadingSpinner from './components/common/LoadingSpinner'
import Home from './pages/Home'

// Pages are loaded when they are opened, so the first visit stays small.
const Investigate = lazy(() => import('./pages/Investigate'))
const InvestigationDetail = lazy(() => import('./pages/InvestigationDetail'))
const Investigations = lazy(() => import('./pages/Investigations'))
const Compare = lazy(() => import('./pages/Compare'))
const SharedReport = lazy(() => import('./pages/SharedReport'))
const AnalyzeNews = lazy(() => import('./pages/AnalyzeNews'))
const EvidenceExplorer = lazy(() => import('./pages/EvidenceExplorer'))
const Dashboard = lazy(() => import('./pages/Dashboard'))
const Summarizer = lazy(() => import('./pages/Summarizer'))
const PredictionHistory = lazy(() => import('./pages/PredictionHistory'))
const Profile = lazy(() => import('./pages/Profile'))
const AdminDashboard = lazy(() => import('./pages/AdminDashboard'))

const loading = <div className="flex min-h-[50vh] items-center justify-center"><LoadingSpinner size="lg" /></div>
const gated = (page) => <FeatureGate>{page}</FeatureGate>

export default function App() {
  return (
    <Suspense fallback={loading}>
      <Routes>
        <Route element={<MainLayout />}>
          <Route index element={<Home />} />
        </Route>

        <Route element={<DashboardLayout />}>
          <Route path="investigate" element={gated(<Investigate />)} />
          <Route path="investigations" element={gated(<Investigations />)} />
          <Route path="investigations/:id" element={gated(<InvestigationDetail />)} />
          <Route path="compare" element={gated(<Compare />)} />
          <Route path="comparisons/:id" element={gated(<Compare />)} />
          <Route path="shared/:token" element={<SharedReport />} />
          <Route path="analyze" element={<AnalyzeNews />} />
          <Route path="evidence" element={<EvidenceExplorer />} />
          <Route path="dashboard" element={<Dashboard />} />
          <Route path="summarize" element={<Summarizer />} />
          <Route path="history" element={<PredictionHistory />} />
          <Route path="profile" element={<Profile />} />
          <Route path="admin" element={<AdminDashboard />} />
          {/* Sign-in never checked a password, and "Verify Facts" never checked a fact. */}
          <Route path="login" element={<Navigate to="/profile" replace />} />
          <Route path="register" element={<Navigate to="/profile" replace />} />
          <Route path="verify" element={<Navigate to="/investigate" replace />} />
          <Route path="*" element={<div className="card text-center"><h1 className="text-xl font-bold">Page not found</h1></div>} />
        </Route>
      </Routes>
    </Suspense>
  )
}
