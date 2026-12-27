import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowRight, CalendarClock, GitCompare, MessageCircleQuestion, Quote, Scale, Search, Share2 } from 'lucide-react'
import EvidenceQuote, { PublisherLink } from '../components/investigation/Evidence'
import { formatDate } from '../components/investigation/format'
import Challenge from '../components/common/Challenge'
import VerdictPill from '../components/common/VerdictPill'
import { useFeatures } from '../context/FeaturesContext'
import { featureService } from '../services'

const features = [
  { icon: Quote, title: 'The exact words', text: 'Every quote is copied from the publisher and links to the original article.' },
  { icon: Scale, title: 'Both sides', text: 'Supporting and contradicting evidence stay separate. If sources conflict, you see it.' },
  { icon: MessageCircleQuestion, title: 'Ask follow-up questions', text: 'Answers use only the evidence that was found, and say so when it is not enough.' },
  { icon: GitCompare, title: 'Compare two reports', text: 'Find shared facts, contradictions and context that one article leaves out.' },
  { icon: CalendarClock, title: 'Follow the dates', text: 'A timeline puts reports in order. Unknown dates stay unknown.' },
  { icon: Share2, title: 'Take it with you', text: 'Save a report as a PDF, or share it by link when you choose to.' },
]
const steps = ['We split your text into separate claims.', 'We find news reports and read the articles that allow it.', 'You get a verdict for each claim, with the sentences behind it.']
// Copied from the article itself. Check the page again before changing a word.
const example = {
  quote: '5G technology does not cause or spread coronavirus', stance: 'contradicts', publisher: 'UNICEF Montenegro',
  publication_date: '2021-07-12', url: 'https://www.unicef.org/montenegro/en/stories/5g-technology-does-not-cause-or-spread-coronavirus',
}

function Radar() {
  const [items, setItems] = useState([])
  useEffect(() => {
    let active = true
    featureService.radar().then(({ data }) => active && setItems(data.items)).catch(() => {})
    return () => { active = false }
  }, [])
  if (items.length === 0) return null
  return (
    <section className="mx-auto max-w-6xl px-4 pb-16 sm:px-6 lg:px-8">
      <h2 className="text-2xl font-bold">Latest fact-checks in the news</h2>
      <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">Headlines from Google News. They are not ranked by popularity and not checked by us.</p>
      <ul className="mt-5 grid gap-3 sm:grid-cols-2">
        {items.map((item) => (
          <li key={item.url} className="card p-4 text-sm">
            <PublisherLink url={item.url}>{item.title}</PublisherLink>
            <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">{item.publisher} · {formatDate(item.publication_date)}</p>
            <Link to="/investigate" state={{ text: item.title }} className="mt-2 inline-block text-xs font-semibold underline">Investigate this headline</Link>
          </li>
        ))}
      </ul>
    </section>
  )
}

export default function Home() {
  const [text, setText] = useState('')
  const navigate = useNavigate()
  const available = useFeatures()
  const target = available && !available.investigations ? '/evidence' : '/investigate'

  return (
    <>
      <section className="mx-auto grid max-w-6xl items-center gap-12 px-4 py-14 sm:px-6 lg:grid-cols-2 lg:px-8 lg:py-20">
        <div>
          <h1 className="text-4xl font-extrabold tracking-tight sm:text-5xl">Don’t just ask if it’s fake. <span className="gradient-text">See the evidence.</span></h1>
          <p className="mt-5 max-w-xl text-lg text-slate-700 dark:text-slate-300">FactShield AI investigates news stories in English and Tamil. It shows what publishers actually wrote about each claim, for and against.</p>
          <form className="mt-8" onSubmit={(event) => { event.preventDefault(); const value = text.trim(); navigate(target, { state: /^https?:\/\/\S+$/i.test(value) && target === '/investigate' ? { url: value } : { text: value } }) }}>
            <label htmlFor="home-story" className="mb-2 block text-sm font-medium">Paste a claim, an article or a link</label>
            <textarea id="home-story" rows={3} maxLength={8000} className="input-field resize-none text-base" value={text} onChange={(event) => setText(event.target.value)} />
            <button type="submit" className="btn-primary mt-3 w-full px-7 py-3 text-base sm:w-auto"><Search className="h-5 w-5" aria-hidden="true" /> Start investigating</button>
          </form>
          <p className="mt-3 text-sm text-slate-600 dark:text-slate-400">No account needed.{available?.accounts && <> <Link to="/register" className="font-medium underline">Create one</Link> to open your work in any browser.</>}</p>
        </div>
        <figure className="card p-6 sm:p-8">
          <figcaption className="text-sm text-slate-600 dark:text-slate-400">Example of a claim and its evidence</figcaption>
          <div className="mt-3 flex flex-wrap items-start justify-between gap-3">
            <p className="text-lg font-semibold">5G mobile networks spread COVID-19.</p><VerdictPill verdict="REFUTED" />
          </div>
          <div className="mt-5"><EvidenceQuote item={example} showStance /></div>
        </figure>
      </section>

      <section className="border-y border-slate-200 bg-white py-14 dark:border-slate-800 dark:bg-slate-900">
        <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
          <h2 className="text-2xl font-bold">How an investigation works</h2>
          <ol className="mt-6 grid gap-6 sm:grid-cols-3">
            {steps.map((step, index) => <li key={step} className="flex gap-3"><span aria-hidden="true" className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-brand-600 text-sm font-bold text-white">{index + 1}</span><p className="pt-1">{step}</p></li>)}
          </ol>
        </div>
      </section>

      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <h2 className="text-2xl font-bold">What you can do with the evidence</h2>
        <ul className="mt-8 grid gap-x-10 gap-y-8 sm:grid-cols-2 lg:grid-cols-3">
          {features.map(({ icon: Icon, title, text: description }) => (
            <li key={title}><Icon className="h-6 w-6 text-brand-600 dark:text-brand-400" aria-hidden="true" /><h3 className="mt-3 font-semibold">{title}</h3><p className="mt-1 text-sm leading-6 text-slate-700 dark:text-slate-300">{description}</p></li>
          ))}
        </ul>
        <div className="mt-12 rounded-2xl bg-slate-100 p-6 dark:bg-slate-900">
          <h2 className="font-semibold">What it cannot do</h2>
          <p className="mt-1 max-w-3xl text-sm leading-6 text-slate-700 dark:text-slate-300">AI chooses and interprets the evidence, so it can be wrong. Some publishers cannot be read, and new events may have no reports yet. “Unverified” means the evidence is not enough, not that a claim is false. Open the sources before you rely on a result.</p>
          <Link to={target} className="mt-4 inline-flex items-center gap-1 font-semibold text-brand-700 dark:text-brand-300">Investigate a story <ArrowRight className="h-4 w-4" aria-hidden="true" /></Link>
        </div>
      </section>
      <Challenge target={target} />
      {available?.radar && <Radar />}
    </>
  )
}
