import { Suspense, lazy } from 'react'
import { Route, Routes } from 'react-router-dom'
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
const SharedComparison = lazy(() => import('./pages/SharedComparison'))
const AnalyzeNews = lazy(() => import('./pages/AnalyzeNews'))
const EvidenceExplorer = lazy(() => import('./pages/EvidenceExplorer'))
const Dashboard = lazy(() => import('./pages/Dashboard'))
const Summarizer = lazy(() => import('./pages/Summarizer'))
const PredictionHistory = lazy(() => import('./pages/PredictionHistory'))
const Login = lazy(() => import('./pages/Login'))
const Register = lazy(() => import('./pages/Register'))
const ForgotPassword = lazy(() => import('./pages/ForgotPassword'))
const ResetPassword = lazy(() => import('./pages/ResetPassword'))
const ConfirmEmail = lazy(() => import('./pages/ConfirmEmail'))
const FactVerification = lazy(() => import('./pages/FactVerification'))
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
          <Route path="shared/comparisons/:token" element={<SharedComparison />} />
          <Route path="analyze" element={<AnalyzeNews />} />
          <Route path="evidence" element={<EvidenceExplorer />} />
          <Route path="dashboard" element={<Dashboard />} />
          <Route path="summarize" element={<Summarizer />} />
          <Route path="history" element={<PredictionHistory />} />
          <Route path="profile" element={<Profile />} />
          <Route path="admin" element={<AdminDashboard />} />
          <Route path="login" element={<Login />} />
          <Route path="register" element={<Register />} />
          <Route path="forgot-password" element={<ForgotPassword />} />
          <Route path="reset-password" element={<ResetPassword />} />
          <Route path="confirm-email" element={<ConfirmEmail />} />
          <Route path="verify" element={<FactVerification />} />
          <Route path="*" element={<div className="card text-center"><h1 className="text-xl font-bold">Page not found</h1></div>} />
        </Route>
      </Routes>
    </Suspense>
  )
}
