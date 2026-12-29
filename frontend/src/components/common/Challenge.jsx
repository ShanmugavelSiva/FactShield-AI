import { useState } from 'react'
import { Link } from 'react-router-dom'
import EvidenceQuote from '../investigation/Evidence'
import VerdictPill from './VerdictPill'
import { challengeFor } from '../../data/challenges'

/** One claim a day. The reader decides first, then sees what a publisher wrote. */
export default function Challenge({ target }) {
  const [item] = useState(() => challengeFor(new Date()))
  const [guess, setGuess] = useState('')
  return (
    <section aria-labelledby="challenge" className="mx-auto max-w-6xl px-4 pb-16 sm:px-6 lg:px-8">
      <div className="card p-6 sm:p-8">
        <h2 id="challenge" className="text-2xl font-bold">Today’s fact-check challenge</h2>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">What would a publisher’s own words say about this claim?</p>
        <p className="mt-5 break-words text-lg font-semibold">{item.claim}</p>
        {!guess ? (
          <div className="mt-4 flex flex-wrap gap-3">
            <button type="button" className="btn-secondary" onClick={() => setGuess('SUPPORTED')}>They support it</button>
            <button type="button" className="btn-secondary" onClick={() => setGuess('REFUTED')}>They contradict it</button>
          </div>
        ) : (
          <div className="mt-4 space-y-4" role="status">
            <p className="flex flex-wrap items-center gap-3"><span className="font-medium">{guess === item.answer ? 'You were right.' : 'Not this time.'}</span> <VerdictPill verdict={item.answer} /></p>
            <EvidenceQuote item={{ ...item, stance: item.answer === 'SUPPORTED' ? 'supports' : 'contradicts' }} showStance />
            <p className="text-sm text-slate-600 dark:text-slate-400">This is one report. <Link to={target} state={{ text: item.claim }} className="font-semibold underline">Investigate the claim yourself</Link>. A new challenge appears tomorrow.</p>
          </div>
        )}
      </div>
    </section>
  )
}
