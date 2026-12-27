import { useState } from 'react'
import { Link, NavLink } from 'react-router-dom'
import clsx from 'clsx'
import { Menu, Moon, Shield, Sun, User, X } from 'lucide-react'
import { useAuth } from '../../context/AuthContext'
import { useFeatures } from '../../context/FeaturesContext'
import { useTheme } from '../../context/ThemeContext'

const investigations = [
  { to: '/investigate', label: 'Investigate' },
  { to: '/investigations', label: 'My investigations' },
  { to: '/compare', label: 'Compare' },
]
const others = [
  { to: '/verify', label: 'Quick check' },
  { to: '/analyze', label: 'Style check' },
  { to: '/summarize', label: 'Summarize' },
  { to: '/history', label: 'History' },
  { to: '/dashboard', label: 'Dashboard' },
]

export default function Navbar() {
  const { name, isAdmin, username } = useAuth()
  const features = useFeatures()
  const { darkMode, toggleTheme } = useTheme()
  const [open, setOpen] = useState(false)
  const main = features && !features.investigations ? [{ to: '/evidence', label: 'Evidence' }] : investigations
  const links = [...main, ...others, ...(isAdmin ? [{ to: '/admin', label: 'Admin' }] : [])]
  const label = username || name || 'Workspace'
  const linkClass = ({ isActive }) => clsx('text-sm font-medium transition-colors hover:text-brand-600 dark:hover:text-brand-400', isActive ? 'text-brand-700 dark:text-brand-300' : 'text-slate-700 dark:text-slate-300')

  return (
    <header className="sticky top-0 z-50 border-b border-slate-200/80 bg-white/90 backdrop-blur-lg dark:border-slate-800 dark:bg-slate-950/90 print:hidden">
      <nav aria-label="Main" className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-4 py-4 sm:px-6 lg:px-8">
        <Link to="/" className="flex shrink-0 items-center gap-2">
          <Shield className="h-8 w-8 text-brand-600" aria-hidden="true" />
          <span className="text-xl font-bold">Fact<span className="gradient-text">Shield</span> AI</span>
        </Link>
        <div className="hidden items-center gap-5 xl:flex">
          {links.map(({ to, label }) => <NavLink key={to} to={to} end className={linkClass}>{label}</NavLink>)}
        </div>
        <div className="flex items-center gap-1">
          <button type="button" onClick={toggleTheme} className="rounded-lg p-2 text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800" aria-label={darkMode ? 'Use light colours' : 'Use dark colours'}>
            {darkMode ? <Sun className="h-5 w-5" /> : <Moon className="h-5 w-5" />}
          </button>
          <Link to="/profile" className="hidden items-center gap-2 rounded-lg px-3 py-2 text-sm hover:bg-slate-100 dark:hover:bg-slate-800 xl:flex"><User className="h-4 w-4" aria-hidden="true" /> <span className="max-w-32 truncate">{label}</span></Link>
          {features?.accounts && !username && <Link to="/login" className="hidden rounded-lg px-3 py-2 text-sm font-semibold text-brand-700 hover:bg-slate-100 dark:text-brand-300 dark:hover:bg-slate-800 xl:block">Sign in</Link>}
          <button type="button" className="rounded-lg p-2 xl:hidden" onClick={() => setOpen(!open)} aria-expanded={open} aria-label="Menu">{open ? <X className="h-6 w-6" /> : <Menu className="h-6 w-6" />}</button>
        </div>
      </nav>
      {open && (
        <div className="flex flex-col border-t border-slate-200 px-4 py-2 dark:border-slate-800 xl:hidden">
          {[...links, { to: '/profile', label }, ...(features?.accounts && !username ? [{ to: '/login', label: 'Sign in' }] : [])].map(({ to, label: text }) => <NavLink key={to} to={to} end onClick={() => setOpen(false)} className={(state) => clsx(linkClass(state), 'py-3')}>{text}</NavLink>)}
        </div>
      )}
    </header>
  )
}
