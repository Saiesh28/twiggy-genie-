import { useState, type FormEvent } from 'react'
import { getErrorMessage, login, signup } from './api'
import type { AuthSession, Diet, Profile } from './types'

type AuthMode = 'login' | 'signup'

interface AuthScreenProps {
  onAuthenticated: (session: AuthSession) => Promise<void>
}

const cities = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune']

export default function AuthScreen({ onAuthenticated }: AuthScreenProps) {
  const [mode, setMode] = useState<AuthMode>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [diet, setDiet] = useState<Diet>('veg')
  const [allergens, setAllergens] = useState('')
  const [city, setCity] = useState('Bengaluru')
  const [budget, setBudget] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    setNotice('')
    try {
      let session: AuthSession
      if (mode === 'login') {
        session = await login(email.trim(), password)
      } else {
        const profile: Profile = {
          diet,
          allergens: allergens.split(',').map((value) => value.trim()).filter(Boolean),
          city,
          budget: budget ? Number(budget) : null,
        }
        session = await signup(email.trim(), password, profile)
      }
      if (!session.access_token) {
        setNotice('Your account is ready. Verify your email, then sign in to continue.')
        setMode('login')
        return
      }
      await onAuthenticated(session)
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="auth-shell">
      <section className="auth-story" aria-label="Twiggy Genie introduction">
        <div className="auth-brand"><span className="brand-mark">t</span><span>twiggy<span className="brand-light"> genie</span></span></div>
        <div className="story-copy">
          <span className="eyebrow light-eyebrow"><span className="sparkle">✦</span> YOUR PERSONAL FOOD ASSISTANT</span>
          <h1>Good food.<br /><em>Good energy.</em></h1>
          <p>Tell Genie what you’re in the mood for. Your preferences, cart and order stay in sync from the first idea to the front door.</p>
          <div className="story-orbit" aria-hidden="true">
            <span className="orbit-ring orbit-ring-one" />
            <span className="orbit-ring orbit-ring-two" />
            <span className="orbit-dot dot-one">✦</span>
            <span className="orbit-dot dot-two">✳</span>
            <span className="orbit-dot dot-three">✧</span>
            <div className="orbit-center"><span>t</span></div>
            <div className="orbit-label label-left">your taste</div>
            <div className="orbit-label label-right">your rules</div>
          </div>
        </div>
        <div className="story-foot"><span>Thoughtful choices, every time.</span><span>01 — 03</span></div>
      </section>

      <section className="auth-form-side">
        <div className="mobile-brand auth-brand"><span className="brand-mark">t</span><span>twiggy<span className="brand-light"> genie</span></span></div>
        <div className="auth-card">
          <div className="auth-heading">
            <span className="eyebrow">WELCOME TO YOUR TABLE</span>
            <h2>{mode === 'login' ? 'Sign in to Genie' : 'Create your account'}</h2>
            <p>{mode === 'login' ? 'Pick up where your cravings left off.' : 'A few details help Genie make better suggestions.'}</p>
          </div>

          <div className="auth-tabs" role="tablist" aria-label="Account access">
            <button type="button" className={mode === 'login' ? 'active' : ''} onClick={() => { setMode('login'); setError(''); setNotice('') }}>Sign in</button>
            <button type="button" className={mode === 'signup' ? 'active' : ''} onClick={() => { setMode('signup'); setError(''); setNotice('') }}>Create account</button>
          </div>

          <form className="auth-form" onSubmit={submit}>
            <label className="field-label" htmlFor="email">Email address</label>
            <input id="email" type="email" autoComplete="email" required value={email} onChange={(event) => setEmail(event.target.value)} placeholder="you@example.com" />

            <label className="field-label" htmlFor="password">Password</label>
            <input id="password" type="password" autoComplete={mode === 'login' ? 'current-password' : 'new-password'} minLength={10} required value={password} onChange={(event) => setPassword(event.target.value)} placeholder="At least 10 characters" />

            {mode === 'signup' && (
              <div className="signup-preferences">
                <div className="form-grid">
                  <div>
                    <label className="field-label" htmlFor="diet">Diet preference</label>
                    <select id="diet" value={diet} onChange={(event) => setDiet(event.target.value as Diet)}>
                      <option value="veg">Vegetarian</option>
                      <option value="nonveg">Non-vegetarian</option>
                      <option value="jain">Jain</option>
                      <option value="eggetarian">Eggetarian</option>
                    </select>
                  </div>
                  <div>
                    <label className="field-label" htmlFor="city">Delivery city</label>
                    <select id="city" value={city} onChange={(event) => setCity(event.target.value)}>
                      {cities.map((item) => <option key={item} value={item}>{item}</option>)}
                    </select>
                  </div>
                </div>
                <label className="field-label" htmlFor="allergens">Allergens <span className="field-optional">optional · comma separated</span></label>
                <input id="allergens" value={allergens} onChange={(event) => setAllergens(event.target.value)} placeholder="e.g. peanuts, dairy" />
                <label className="field-label" htmlFor="budget">Default order budget <span className="field-optional">optional · ₹</span></label>
                <input id="budget" type="number" min="1" max="100000" value={budget} onChange={(event) => setBudget(event.target.value)} placeholder="Set a comfortable limit" />
              </div>
            )}

            {error && <div className="form-alert error-alert" role="alert">{error}</div>}
            {notice && <div className="form-alert success-alert" role="status">{notice}</div>}

            <button className="button button-primary auth-submit" type="submit" disabled={busy}>
              {busy ? <><span className="spinner" /> Please wait…</> : <>{mode === 'login' ? 'Sign in' : 'Create my account'} <span aria-hidden="true">→</span></>}
            </button>
          </form>

          <div className="auth-security"><span className="security-icon">⌑</span><span>Your sign-in stays private. Your token is kept in memory for this session only.</span></div>
        </div>
        <footer className="auth-footer"><span>© Twiggy Genie</span><span>Made for the way you eat.</span></footer>
      </section>
    </main>
  )
}
