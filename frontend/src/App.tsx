import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import AuthScreen from './AuthScreen'
import {
  api,
  clearCart,
  followOrderEvents,
  getCart,
  getErrorMessage,
  getMenu,
  getOrder,
  getProfile,
  listOrders,
  logout,
  mutateCart,
  placeOrder,
  previewOrder,
  searchRestaurants,
  setAccessToken,
  streamGenie,
} from './api'
import type {
  AuthSession,
  Cart,
  CartLine,
  GenieResponse,
  Menu,
  MenuItem,
  OrderEvent,
  OrderPreview,
  OrderSummary,
  PendingApproval,
  Profile,
  Restaurant,
  ToolTrace,
  View,
} from './types'
import './App.css'

type MessageRole = 'user' | 'assistant'
interface ChatMessage { id: string; role: MessageRole; text: string; traces: ToolTrace[]; streaming?: boolean }
interface ActivePreview {
  data: OrderPreview
  source: 'genie' | 'checkout'
  approval: PendingApproval | null
  allowUnverifiedAllergens: boolean
}

const emptyCart: Cart = { cart_id: null, restaurant: null, items: [], subtotal: 0, total: 0, eta_minutes: null, budget: null, within_budget: null }

function formatPrice(amount: number | null | undefined) {
  return new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 }).format(amount ?? 0)
}

function formatTime(value?: string | null) {
  if (!value) return 'Just now'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? 'Just now' : new Intl.DateTimeFormat('en-IN', { hour: 'numeric', minute: '2-digit' }).format(date)
}

function displayStatus(status?: string) {
  return status ? status.replaceAll('_', ' ').toLowerCase().replace(/\b\w/g, (letter) => letter.toUpperCase()) : '—'
}

function asPreview(value: Record<string, unknown> | null): OrderPreview | null {
  if (!value || !Array.isArray(value.items) || typeof value.confirmation_id !== 'string') return null
  return value as unknown as OrderPreview
}

function App() {
  const [session, setSession] = useState<AuthSession | null>(null)
  const [profile, setProfile] = useState<Profile | null>(null)
  const [view, setView] = useState<View>('chat')
  const [cart, setCart] = useState<Cart>(emptyCart)
  const [orders, setOrders] = useState<OrderSummary[]>([])
  const [selectedOrder, setSelectedOrder] = useState<OrderSummary | null>(null)
  const [trackingOrderId, setTrackingOrderId] = useState<string | null>(null)
  const [trackingEvents, setTrackingEvents] = useState<OrderEvent[]>([])
  const [restaurants, setRestaurants] = useState<Restaurant[]>([])
  const [restaurantSearch, setRestaurantSearch] = useState('')
  const [menu, setMenu] = useState<Menu | null>(null)
  const [menuBusy, setMenuBusy] = useState(false)
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([])
  const [conversationId, setConversationId] = useState<string | undefined>()
  const [composer, setComposer] = useState('')
  const [chatBusy, setChatBusy] = useState(false)
  const [pageBusy, setPageBusy] = useState(false)
  const [cartBusyId, setCartBusyId] = useState<string | null>(null)
  const [activePreview, setActivePreview] = useState<ActivePreview | null>(null)
  const [toast, setToast] = useState('')
  const [mobilePanel, setMobilePanel] = useState(false)
  const chatAbort = useRef<AbortController | null>(null)
  const chatEndRef = useRef<HTMLDivElement>(null)
  const trackingAbort = useRef<AbortController | null>(null)

  const showToast = useCallback((message: string) => {
    setToast(message)
    window.setTimeout(() => setToast(''), 4200)
  }, [])

  const refreshCart = useCallback(async () => {
    try { setCart(await getCart()) } catch (error) { showToast(getErrorMessage(error)) }
  }, [showToast])

  const refreshOrders = useCallback(async () => {
    try {
      const result = await listOrders()
      setOrders(result.items)
      return result.items
    } catch (error) {
      showToast(getErrorMessage(error))
      return []
    }
  }, [showToast])

  const acceptSession = useCallback(async (nextSession: AuthSession) => {
    if (!nextSession.access_token) throw new Error('The authentication server did not return an access token.')
    setAccessToken(nextSession.access_token)
    setSession(nextSession)
    try {
      const [nextProfile, nextCart, orderData] = await Promise.all([getProfile(), getCart(), listOrders()])
      setProfile(nextProfile)
      setCart(nextCart)
      setOrders(orderData.items)
    } catch (error) {
      showToast(getErrorMessage(error))
    }
  }, [showToast])

  const clearSession = useCallback(() => {
    chatAbort.current?.abort()
    trackingAbort.current?.abort()
    setAccessToken(null)
    setSession(null)
    setProfile(null)
    setCart(emptyCart)
    setOrders([])
    setSelectedOrder(null)
    setTrackingOrderId(null)
    setTrackingEvents([])
    setChatMessages([])
    setConversationId(undefined)
    setActivePreview(null)
    setView('chat')
  }, [])

  const handleLogout = async () => {
    try { await logout() } catch { setAccessToken(null) } finally { clearSession() }
  }

  useEffect(() => {
    if (!session?.access_token) return
    setAccessToken(session.access_token)
    const interval = window.setInterval(() => { void refreshCart() }, 18_000)
    return () => window.clearInterval(interval)
  }, [session?.access_token, refreshCart])

  useEffect(() => { chatEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }) }, [chatMessages])

  useEffect(() => {
    if (view !== 'discover' || !session?.access_token) return
    const timeout = window.setTimeout(async () => {
      setPageBusy(true)
      try {
        const result = await searchRestaurants({ city: profile?.city, query: restaurantSearch.trim() || undefined, limit: 30 })
        setRestaurants(result.items)
      } catch (error) { showToast(getErrorMessage(error)) } finally { setPageBusy(false) }
    }, 260)
    return () => window.clearTimeout(timeout)
  }, [view, restaurantSearch, profile?.city, session?.access_token, showToast])

  useEffect(() => {
    if (view === 'orders' && session?.access_token) void refreshOrders()
  }, [view, session?.access_token, refreshOrders])

  useEffect(() => {
    if (!trackingOrderId || !session?.access_token) return
    trackingAbort.current?.abort()
    const controller = new AbortController()
    trackingAbort.current = controller
    setTrackingEvents([])
    void followOrderEvents(trackingOrderId, (event) => {
      setTrackingEvents((current) => current.some((item) => item.created_at === event.created_at && item.status === event.status) ? current : [...current, event])
      setOrders((current) => current.map((order) => order.id === trackingOrderId ? { ...order, status: event.status } : order))
      setSelectedOrder((current) => current?.id === trackingOrderId ? { ...current, status: event.status } : current)
    }, controller.signal).catch((error: unknown) => {
      if (!controller.signal.aborted) showToast(getErrorMessage(error))
    })
    return () => controller.abort()
  }, [trackingOrderId, session?.access_token, showToast])

  const greetingName = useMemo(() => session?.user_id?.slice(0, 6) || 'friend', [session?.user_id])

  if (!session?.access_token) return <AuthScreen onAuthenticated={acceptSession} />

  async function sendMessage(
    text: string,
    approval?: PendingApproval | null,
    allowUnverifiedAllergens = false,
  ) {
    const cleanText = text.trim()
    if ((!cleanText && !approval) || chatBusy) return
    chatAbort.current?.abort()
    const controller = new AbortController()
    chatAbort.current = controller
    const assistantId = `assistant-${crypto.randomUUID()}`
    if (cleanText) setChatMessages((current) => [...current, { id: `user-${crypto.randomUUID()}`, role: 'user', text: cleanText, traces: [] }])
    setChatMessages((current) => [...current, { id: assistantId, role: 'assistant', text: '', traces: [], streaming: true }])
    setComposer('')
    setChatBusy(true)
    const confirmation = approval ? {
      approved: true as const,
      preview_confirmation_id: approval.preview_confirmation_id,
      ...(approval.second_confirmation_id ? { second_confirmation_id: approval.second_confirmation_id } : {}),
      allow_unverified_allergens: allowUnverifiedAllergens,
    } : undefined

    try {
      const response = await streamGenie({
        message: cleanText || 'Confirm this preview',
        ...(conversationId ? { conversation_id: conversationId } : {}),
        ...(confirmation ? { confirmation } : {}),
      }, {
        onStart: (id) => { if (id) setConversationId(id) },
        onDelta: (delta) => setChatMessages((current) => current.map((item) => item.id === assistantId ? { ...item, text: item.text + delta } : item)),
        onToolTrace: (trace) => setChatMessages((current) => current.map((item) => item.id === assistantId ? { ...item, traces: [...item.traces, trace] } : item)),
        onDone: (result) => {
          setConversationId(result.conversation_id)
          setChatMessages((current) => current.map((item) => item.id === assistantId ? { ...item, text: result.message, streaming: false } : item))
          const serverPreview = asPreview(result.cart_preview)
          const createdPreview = result.tool_traces.some((trace) => trace.name === 'preview_order' && trace.ok)
          if (serverPreview) {
            setActivePreview((current) => ({
              data: serverPreview,
              source: createdPreview ? 'genie' : current?.source || 'genie',
              approval: result.pending_approval,
              allowUnverifiedAllergens: false,
            }))
          } else if (approval && result.pending_approval) {
            setActivePreview((current) => current ? { ...current, approval: result.pending_approval } : current)
          }
          const placed = result.tool_traces.some((trace) => trace.name === 'place_order' && trace.ok && trace.result?.placed === true)
          const cartChanged = result.tool_traces.some((trace) => trace.name === 'add_to_cart' && trace.ok)
          if (placed) {
            setActivePreview(null)
            setView('orders')
            void refreshCart()
            void refreshOrders().then((items) => {
              if (items[0]?.id) {
                setSelectedOrder(items[0])
                setTrackingOrderId(items[0].id)
              }
            })
            showToast('Order placed successfully.')
          } else if (result.error) showToast(result.error.message)
          if (cartChanged && !result.pending_approval) setActivePreview(null)
          if (confirmation && !result.pending_approval && result.tool_traces.some((trace) => trace.name === 'place_order') && !placed) setActivePreview(null)
          if (cartChanged || result.tool_traces.some((trace) => trace.name === 'clear_cart')) void refreshCart()
        },
      }, controller.signal)
      if (response.error && !response.message) showToast(response.error.message)
      if (response.tool_traces.some((trace) => trace.name === 'add_to_cart')) void refreshCart()
    } catch (error) {
      if (!controller.signal.aborted) {
        setChatMessages((current) => current.map((item) => item.id === assistantId ? { ...item, text: getErrorMessage(error), streaming: false } : item))
        showToast(getErrorMessage(error))
      }
    } finally {
      if (!controller.signal.aborted) setChatBusy(false)
    }
  }

  function submitComposer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void sendMessage(composer)
  }

  function composerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); void sendMessage(composer) }
  }

  async function openMenu(restaurantId: string) {
    setMenuBusy(true)
    try { setMenu(await getMenu(restaurantId)) } catch (error) { showToast(getErrorMessage(error)) } finally { setMenuBusy(false) }
  }

  async function addDish(dishId: string) {
    setCartBusyId(dishId)
    try { setCart(await mutateCart(dishId, 1, 'add')); setActivePreview(null); showToast('Added to your cart.') }
    catch (error) { showToast(getErrorMessage(error)) }
    finally { setCartBusyId(null) }
  }

  async function setLineQuantity(line: CartLine, quantity: number) {
    setCartBusyId(line.dish_id)
    try { setCart(await mutateCart(line.dish_id, Math.max(0, quantity), 'set')); setActivePreview(null) }
    catch (error) { showToast(getErrorMessage(error)) }
    finally { setCartBusyId(null) }
  }

  async function handleClearCart() {
    setPageBusy(true)
    try { setCart(await clearCart()); setActivePreview(null) }
    catch (error) { showToast(getErrorMessage(error)) }
    finally { setPageBusy(false) }
  }

  async function reviewOrder() {
    if (!cart.items.length) { showToast('Add something to your cart before reviewing it.'); return }
    setPageBusy(true)
    try {
      const address = profile?.delivery_address && Object.keys(profile.delivery_address).length ? profile.delivery_address : undefined
      const result = await previewOrder(address)
      setActivePreview({ data: result, source: 'checkout', approval: {
        preview_confirmation_id: result.confirmation_id,
        second_confirmation_id: null,
        requires_renewed_confirmation: result.approval_required,
        total: result.total,
        expires_at: result.expires_at,
      }, allowUnverifiedAllergens: false })
      showToast('Your itemized preview is ready.')
    } catch (error) { showToast(getErrorMessage(error)) }
    finally { setPageBusy(false) }
  }

  async function confirmOrder() {
    if (!activePreview || pageBusy) return
    if (activePreview.source === 'genie' && activePreview.approval) {
      await sendMessage(
        'Confirm this exact order preview',
        activePreview.approval,
        activePreview.allowUnverifiedAllergens,
      )
      return
    }
    setPageBusy(true)
    try {
      const result = await placeOrder(
        activePreview.data.confirmation_id,
        activePreview.approval?.second_confirmation_id || undefined,
        activePreview.allowUnverifiedAllergens,
      )
      if (result.placed === true) {
        setActivePreview(null)
        setView('orders')
        void refreshCart()
        const currentOrders = await refreshOrders()
        const orderId = typeof result.order_id === 'string' ? result.order_id : currentOrders[0]?.id
        const matching = currentOrders.find((order) => order.id === orderId)
        if (matching) setSelectedOrder(matching)
        if (orderId) setTrackingOrderId(orderId)
        showToast('Order placed successfully.')
      } else if (result.code === 'SECOND_CONFIRMATION_REQUIRED' && typeof result.second_confirmation_id === 'string') {
        const secondId = result.second_confirmation_id
        setActivePreview((current) => current ? { ...current, approval: {
          preview_confirmation_id: current.data.confirmation_id,
          second_confirmation_id: secondId,
          requires_renewed_confirmation: true,
          total: current.data.total,
          expires_at: current.data.expires_at,
        } } : current)
        showToast('Please review the total and confirm one more time.')
      } else showToast(typeof result.message === 'string' ? result.message : 'The order was not placed.')
    } catch (error) { showToast(getErrorMessage(error)) }
    finally { setPageBusy(false) }
  }

  async function cancelSelectedOrder() {
    if (!selectedOrder) return
    const orderId = selectedOrder.id
    setPageBusy(true)
    try {
      const response = await api.post<{ id: string; status: OrderSummary['status'] }>(
        `/api/orders/${encodeURIComponent(orderId)}/cancel`,
      )
      setOrders((current) => current.map((order) =>
        order.id === orderId ? { ...order, ...response.data } : order,
      ))
      setSelectedOrder((current) => current?.id === orderId
        ? { ...current, ...response.data }
        : current,
      )
      showToast('Order cancelled successfully.')
    } catch (error) { showToast(getErrorMessage(error)) }
    finally { setPageBusy(false) }
  }

  async function selectOrder(order: OrderSummary) {
    setSelectedOrder(order)
    setTrackingOrderId(order.id)
    try { setSelectedOrder(await getOrder(order.id)) } catch (error) { showToast(getErrorMessage(error)) }
  }

  return (
    <div className="app-shell">
      <aside className={`sidebar ${mobilePanel ? 'sidebar-open' : ''}`}>
        <div className="sidebar-brand"><span className="brand-mark">t</span><span>twiggy<span className="brand-light"> genie</span></span></div>
        <button className="new-chat-button" type="button" onClick={() => { setView('chat'); setConversationId(undefined); setChatMessages([]); setActivePreview(null); setMobilePanel(false) }}><span className="new-chat-plus">＋</span> New conversation <span className="shortcut">⌘ K</span></button>
        <div className="nav-label">YOUR SPACE</div>
        <nav className="side-nav" aria-label="Main navigation">
          <button className={view === 'chat' ? 'nav-item active' : 'nav-item'} onClick={() => { setView('chat'); setMobilePanel(false) }} type="button"><span className="nav-icon">✧</span> Genie chat</button>
          <button className={view === 'discover' ? 'nav-item active' : 'nav-item'} onClick={() => { setView('discover'); setMobilePanel(false) }} type="button"><span className="nav-icon">⌕</span> Discover</button>
          <button className={view === 'orders' ? 'nav-item active' : 'nav-item'} onClick={() => { setView('orders'); setMobilePanel(false) }} type="button"><span className="nav-icon">◷</span> Your orders <span className="nav-count">{orders.length || ''}</span></button>
        </nav>
        <div className="sidebar-spacer" />
        <div className="profile-card"><div className="avatar">{profile?.diet?.slice(0, 1).toUpperCase() || 'G'}</div><div className="profile-copy"><strong>{profile?.city || 'Your table'}</strong><span>{profile?.diet ? displayStatus(profile.diet) : 'Guest profile'}</span></div><button className="icon-button logout-button" type="button" title="Sign out" aria-label="Sign out" onClick={() => void handleLogout()}>↗</button></div>
        <div className="sidebar-bottom-note"><span className="online-dot" /> Genie is ready when you are</div>
      </aside>

      {mobilePanel && <button className="mobile-scrim" aria-label="Close menu" onClick={() => setMobilePanel(false)} type="button" />}

      <main className="workspace">
        <header className="topbar"><button className="mobile-menu-button icon-button" type="button" onClick={() => setMobilePanel(true)} aria-label="Open menu">☰</button><div className="breadcrumbs"><span>Workspace</span><span className="crumb-slash">/</span><strong>{view === 'chat' ? 'Genie' : view === 'discover' ? 'Discover' : 'Orders'}</strong></div><div className="topbar-right"><span className="secure-label"><span className="online-dot" /> Secure session</span><div className="top-avatar">{profile?.diet?.slice(0, 1).toUpperCase() || 'G'}</div></div></header>
        <div className={`content-grid ${view === 'orders' ? 'orders-layout' : ''}`}>
          <section className="primary-content">
            {view === 'chat' && <div className="chat-page">
              <div className="page-heading chat-heading"><div><span className="eyebrow"><span className="sparkle">✦</span> YOUR PERSONAL FOOD ASSISTANT</span><h1>Your food, figured out.</h1><p>Hi {greetingName} — tell me what sounds good, and I’ll take it from there.</p></div><div className="today-chip"><span className="sun-icon">☼</span><span>Ready to help</span></div></div>
              <div className="chat-thread" aria-live="polite">
                {chatMessages.length === 0 ? <div className="welcome-state"><div className="welcome-orbit"><span className="welcome-spark">✦</span><span className="welcome-core">t</span><span className="welcome-small">✧</span></div><h2>What are you craving?</h2><p>Share a mood, a preference, or a plan. I’ll find something that fits your profile.</p><div className="suggestion-grid">{[
                  { icon: '✧', text: 'Find something vegetarian' },
                  { icon: '⌕', text: 'Show restaurants nearby' },
                  { icon: '◷', text: 'Show my cart' },
                  { icon: '↗', text: 'Help me choose dinner' },
                ].map((suggestion) => <button type="button" className="suggestion-card" key={suggestion.text} onClick={() => void sendMessage(suggestion.text)}><span>{suggestion.icon}</span>{suggestion.text}<b>→</b></button>)}</div></div> : chatMessages.map((message) => <article className={`chat-message ${message.role}`} key={message.id}>
                  {message.role === 'assistant' && <div className="message-avatar">t</div>}
                  <div className="message-body">{message.role === 'assistant' && <div className="message-author">Genie <span>· assistant</span></div>}<div className={`message-bubble ${message.role === 'assistant' ? 'assistant-bubble' : 'user-bubble'}`}>
                    {message.text
                      ? message.role === 'assistant'
                        ? <ReactMarkdown remarkPlugins={[remarkGfm]}>{message.text}</ReactMarkdown>
                        : message.text
                      : message.streaming ? <span className="thinking-dots"><i /><i /><i /></span> : ''}
                    {message.streaming && message.text && <span className="stream-cursor" />}
                  </div>
                  {message.traces.length > 0 && <div className="trace-list">{message.traces.map((trace, index) => <details className={`trace-card ${trace.ok ? 'trace-ok' : 'trace-error'}`} key={`${message.id}-${trace.name}-${index}`}>
                    <summary><span className="trace-mark">{trace.executed === false ? '⊘' : trace.ok ? '✓' : '!'}</span><span>{trace.name.replaceAll('_', ' ')}</span><span className="trace-state">{trace.executed === false ? 'blocked' : trace.ok ? 'completed' : 'needs attention'}</span><span className="trace-chevron">⌄</span></summary>
                    <div className="trace-detail"><strong>Input</strong><pre>{JSON.stringify(trace.arguments, null, 2)}</pre>{trace.result && <><strong>Result</strong><pre>{JSON.stringify(trace.result, null, 2)}</pre></>}{trace.error && <><strong>Result</strong><p>{typeof trace.error.message === 'string' ? trace.error.message : JSON.stringify(trace.error)}</p></>}</div>
                  </details>)}</div>}</div>
                  {message.role === 'user' && <div className="user-message-mark">{profile?.diet?.slice(0, 1).toUpperCase() || 'Y'}</div>}
                </article>)}<div ref={chatEndRef} />
              </div>
              <div className="composer-wrap">{chatBusy && <div className="composer-status"><span className="spinner small-spinner" /> Checking Twiggy’s menu and cart…</div>}
                <form className="composer" onSubmit={submitComposer}><textarea value={composer} onChange={(event) => setComposer(event.target.value)} onKeyDown={composerKeyDown} placeholder="Tell Genie what you’re in the mood for…" rows={1} maxLength={4000} aria-label="Message Genie" /><div className="composer-footer"><span><span className="composer-spark">✦</span> Your preferences stay with you</span><button className="send-button" type="submit" disabled={!composer.trim() || chatBusy} aria-label="Send message">↑</button></div></form>
                <p className="composer-disclaimer">Genie checks your preferences with Twiggy before making changes.</p>
              </div>
            </div>}
            {view === 'discover' && <DiscoverView profile={profile} restaurants={restaurants} search={restaurantSearch} onSearch={setRestaurantSearch} onOpenMenu={(id) => void openMenu(id)} onAdd={addDish} cartBusyId={cartBusyId} busy={pageBusy} />}
            {view === 'orders' && <OrdersView orders={orders} selectedOrder={selectedOrder} trackingEvents={trackingEvents} trackingOrderId={trackingOrderId} onSelect={selectOrder} onCancel={() => void cancelSelectedOrder()} busy={pageBusy} />}
          </section>

          <aside className="cart-rail"><CartPanel cart={cart} preview={activePreview} busy={pageBusy} cartBusyId={cartBusyId} onQuantity={setLineQuantity} onReview={() => void reviewOrder()} onConfirm={() => void confirmOrder()} onAcknowledgeUnverified={(checked) => setActivePreview((current) => current ? { ...current, allowUnverifiedAllergens: checked } : current)} onClear={() => void handleClearCart()} onDismissPreview={() => setActivePreview(null)} profile={profile} />
            <div className="support-card"><span className="support-icon">✦</span><div><strong>Need a little help?</strong><p>Ask Genie to find a better fit for your preferences.</p></div><button type="button" onClick={() => { setView('chat'); setComposer('Help me choose something that fits my preferences') }}>Ask Genie <span>→</span></button></div>
          </aside>
        </div>
      </main>

      {menu && <MenuModal menu={menu} busyId={cartBusyId} onAdd={addDish} onClose={() => setMenu(null)} />}
      {menuBusy && !menu && <div className="modal-loading"><span className="spinner" /> Loading menu…</div>}
      {toast && <div className="toast" role="status"><span className="toast-check">✦</span>{toast}<button type="button" onClick={() => setToast('')} aria-label="Dismiss notification">×</button></div>}
    </div>
  )
}

interface DiscoverViewProps { profile: Profile | null; restaurants: Restaurant[]; search: string; onSearch: (value: string) => void; onOpenMenu: (id: string) => void; onAdd: (id: string) => void; cartBusyId: string | null; busy: boolean }
function DiscoverView({ profile, restaurants, search, onSearch, onOpenMenu, onAdd, cartBusyId, busy }: DiscoverViewProps) {
  return <div className="discover-page">
    <div className="page-heading discover-heading"><div><span className="eyebrow">CURATED FOR YOUR PROFILE</span><h1>Good things nearby.</h1><p>Every option comes from Twiggy’s live catalogue and your saved preferences.</p></div><div className="city-tag"><span>⌖</span>{profile?.city || 'Your city'}</div></div>
    <div className="discover-search"><span>⌕</span><input value={search} onChange={(event) => onSearch(event.target.value)} placeholder="Search by restaurant, cuisine or craving" aria-label="Search restaurants" /><kbd>⌘ K</kbd></div>
    <div className="results-meta"><span>{busy ? 'Finding your options…' : `${restaurants.length} places to explore`}</span><span className="results-filter">Profile-matched <span>⌄</span></span></div>
    {busy ? <LoadingPanel label="Finding open restaurants" /> : restaurants.length === 0 ? <EmptyState title="Nothing on the map yet" body="Try another search or ask Genie to help you find a match." /> : <div className="restaurant-grid">{restaurants.map((restaurant, index) => <article className="restaurant-card" key={restaurant.id}>
      <div className={`restaurant-art art-${index % 4}`}><span className="art-kicker">{restaurant.cuisine || 'LOCAL FAVORITE'}</span><span className="art-symbol">{['✳', '✦', '◈', '✧'][index % 4]}</span><span className="art-city">{restaurant.city}</span></div>
      <div className="restaurant-card-content"><div className="restaurant-title-row"><div><h3>{restaurant.name}</h3><p>{restaurant.cuisine} <span>·</span> {restaurant.city}</p></div>{restaurant.rating != null && <span className="rating-pill">★ {restaurant.rating.toFixed(1)}</span>}</div>
        <div className="restaurant-facts"><span>◷ {restaurant.eta_minutes ?? '—'} min</span><span>⌖ {restaurant.distance_km != null ? `${restaurant.distance_km.toFixed(1)} km` : 'Nearby'}</span></div>
        <div className="matching-preview">{(restaurant.matching_dishes || []).slice(0, 2).map((dish) => <button type="button" key={dish.id} className="matching-dish" onClick={() => onAdd(dish.id)} disabled={cartBusyId === dish.id}>
          <span><strong>{dish.name}</strong><small>{displayStatus(dish.diet_type)}{dish.spice_level != null ? ` · spice ${dish.spice_level}/5` : ''}</small></span><span className="matching-price">{formatPrice(dish.price)}<b>{cartBusyId === dish.id ? '…' : '+'}</b></span>
        </button>)}{restaurant.matching_dishes.length === 0 && <span className="muted-copy">Menu details available from the restaurant.</span>}</div>
        <button className="text-link restaurant-menu-link" type="button" onClick={() => onOpenMenu(restaurant.id)}>Explore menu <span>→</span></button>
      </div>
    </article>)}</div>}
  </div>
}

interface CartPanelProps { cart: Cart; preview: ActivePreview | null; profile: Profile | null; busy: boolean; cartBusyId: string | null; onQuantity: (line: CartLine, quantity: number) => void; onReview: () => void; onConfirm: () => void; onAcknowledgeUnverified: (checked: boolean) => void; onClear: () => void; onDismissPreview: () => void }
function CartPanel({ cart, preview, profile, busy, cartBusyId, onQuantity, onReview, onConfirm, onAcknowledgeUnverified, onClear, onDismissPreview }: CartPanelProps) {
  const itemCount = cart.items.reduce((total, item) => total + item.quantity, 0)
  return <div className="cart-panel">
    <div className="panel-heading"><div><span className="eyebrow">YOUR ORDER</span><h2>Live cart <span className="cart-count">{itemCount}</span></h2></div><button className="icon-button subtle" type="button" onClick={onClear} disabled={!cart.items.length || busy} aria-label="Clear cart" title="Clear cart">⌫</button></div>
    {cart.restaurant && <div className="cart-restaurant"><span className="restaurant-avatar">{cart.restaurant.name.slice(0, 1).toUpperCase()}</span><span><strong>{cart.restaurant.name}</strong><small><span className="online-dot" /> {cart.restaurant.is_open ? 'Open now' : 'Closed'} · {cart.restaurant.city}</small></span><span className="lock-mark">⌑</span></div>}
    {cart.items.length === 0 ? <div className="cart-empty"><div className="empty-bag">⌑</div><strong>Your cart is taking a breather</strong><p>Find a place or ask Genie to get started.</p></div> : <div className="cart-lines">{cart.items.map((line) => <CartLineView key={line.id} line={line} busy={cartBusyId === line.dish_id} onQuantity={onQuantity} />)}</div>}
    {cart.items.length > 0 && <>
      <div className="cart-estimate"><span>◷</span><span>Estimated arrival</span><strong>{cart.eta_minutes != null ? `${cart.eta_minutes} min` : 'Calculating'}</strong></div>
      {profile?.budget != null && <div className={`budget-note ${cart.total <= profile.budget ? 'budget-ok' : 'budget-over'}`}><span>{cart.total <= profile.budget ? '✓' : '!'}</span>{cart.total <= profile.budget ? `${formatPrice(profile.budget - cart.total)} left in your budget` : `${formatPrice(cart.total - profile.budget)} over your default budget`}</div>}
      <div className="cart-totals"><div><span>Subtotal</span><strong>{formatPrice(cart.subtotal)}</strong></div><div><span>Delivery fee</span><strong>{formatPrice(cart.total - cart.subtotal)}</strong></div><div className="total-line"><span>Estimated total</span><strong>{formatPrice(cart.total)}</strong></div></div>
      <button type="button" className="button button-primary review-button" onClick={onReview} disabled={busy}>{busy ? <><span className="spinner" /> Preparing preview…</> : <>Review order <span>→</span></>}</button>
    </>}
    {preview && <div className="preview-card">
      <div className="preview-title"><span className="preview-check">✓</span><div><strong>{preview.approval?.second_confirmation_id ? 'Renewed approval' : 'Order preview'}</strong><small>Review each detail before confirming</small></div><button type="button" className="icon-button subtle" onClick={onDismissPreview} aria-label="Dismiss preview">×</button></div>
      <div className="preview-summary"><strong>{preview.data.restaurant?.name || 'Restaurant'}</strong>{preview.data.items.map((item, index) => <div className="preview-item" key={`${item.dish_id}-${index}`}><span>{item.quantity} × {item.name}</span><b>{formatPrice(item.line_total)}</b></div>)}</div>
      {preview.data.unverified_allergen_items?.length > 0 && <div className="unverified-allergen-warning" role="alert">
        <strong>Allergen information is unverified</strong>
        <p>These items may contain allergens that are not listed:</p>
        <ul>{preview.data.unverified_allergen_items.map((item) => <li key={item.dish_id}>{item.quantity} × {item.name}</li>)}</ul>
        <label><input type="checkbox" checked={preview.allowUnverifiedAllergens} onChange={(event) => onAcknowledgeUnverified(event.target.checked)} /> I understand the allergen information is incomplete and choose to continue.</label>
      </div>}
      <div className="preview-costs"><div><span>Subtotal</span><b>{formatPrice(preview.data.subtotal)}</b></div><div><span>Delivery fee</span><b>{formatPrice(preview.data.delivery_fee)}</b></div><div><span>ETA</span><b>{preview.data.eta_minutes} min</b></div><div className="preview-grand-total"><span>Total</span><b>{formatPrice(preview.data.total)}</b></div></div>
      <div className="preview-address"><span>⌖</span><div><small>DELIVERING TO</small><strong>{Object.values(preview.data.delivery_address || {}).filter((value) => typeof value === 'string' && value.trim()).join(', ') || profile?.city || 'Saved address'}</strong></div></div>
      {preview.data.approval_required && !preview.approval?.second_confirmation_id && <div className="renewal-note">Over ₹2,000 — after this approval, Twiggy will ask you to confirm the total once more.</div>}
      <button className="button button-confirm" type="button" onClick={onConfirm} disabled={busy || (Boolean(preview.data.unverified_allergen_items?.length) && !preview.allowUnverifiedAllergens)}>{busy ? <><span className="spinner" /> Confirming…</> : preview.approval?.second_confirmation_id ? 'Confirm again' : 'Confirm order'} <span>→</span></button>
      <p className="confirm-caption">This action places the order. Review the total carefully.</p>
    </div>}
    <div className="cart-footer"><span>⌑</span> Prices are live from Twiggy</div>
  </div>
}

function CartLineView({ line, busy, onQuantity }: { line: CartLine; busy: boolean; onQuantity: (line: CartLine, quantity: number) => void }) {
  return <div className="cart-line"><div className="item-monogram">{line.name.slice(0, 1).toUpperCase()}</div><div className="cart-line-copy"><strong>{line.name}</strong><small>{formatPrice(line.unit_price)} each</small>{line.allergen_info_verified === false && <small className="allergen-unverified-label">Allergen info unverified</small>}<div className="quantity-control"><button type="button" onClick={() => onQuantity(line, line.quantity - 1)} disabled={busy} aria-label={`Remove one ${line.name}`}>−</button><span>{busy ? '…' : line.quantity}</span><button type="button" onClick={() => onQuantity(line, line.quantity + 1)} disabled={busy} aria-label={`Add one ${line.name}`}>＋</button></div></div><strong className="cart-line-total">{formatPrice(line.line_total)}</strong></div>
}

interface OrdersViewProps { orders: OrderSummary[]; selectedOrder: OrderSummary | null; trackingEvents: OrderEvent[]; trackingOrderId: string | null; onSelect: (order: OrderSummary) => void; onCancel: () => void; busy: boolean }
function OrdersView({ orders, selectedOrder, trackingEvents, trackingOrderId, onSelect, onCancel, busy }: OrdersViewProps) {
  return <div className="orders-page">
    <div className="page-heading"><div><span className="eyebrow">YOUR TABLE, YOUR TIMELINE</span><h1>Your orders, in motion.</h1><p>Follow every update from confirmation to delivery.</p></div><span className="live-chip"><span className="online-dot" /> Live updates</span></div>
    {orders.length === 0 ? <EmptyState title="Your first order is waiting" body="When you place an order, its full journey will show up here." /> : <div className="orders-grid">
      <div className="order-list"><div className="list-heading"><strong>Recent orders</strong><span>{orders.length}</span></div>
        {orders.map((order) => <button type="button" key={order.id} className={`order-list-card ${selectedOrder?.id === order.id ? 'selected' : ''}`} onClick={() => onSelect(order)}>
          <span className="order-list-icon">◷</span><span className="order-list-copy"><strong>Order {order.id.slice(0, 8)}</strong><small>{formatTime(order.placed_at)} · {order.order_items?.length || 0} items</small></span><span className={`status-pill status-${order.status.toLowerCase()}`}>{displayStatus(order.status)}</span><b>{formatPrice(order.total_amount)}</b>
        </button>)}
      </div>
      <div className="tracking-card">{selectedOrder ? <>
        <div className="tracking-card-head"><div><span className="eyebrow">ORDER TRACKING</span><h2>{displayStatus(selectedOrder.status)}</h2><p>Order {selectedOrder.id.slice(0, 12)}</p></div><span className="tracking-pulse"><i /></span></div>
        <OrderLifecycle order={selectedOrder} liveEvents={trackingEvents} />
        <div className="tracking-items"><div className="list-heading"><strong>In this order</strong><span>{selectedOrder.order_items?.length || 0} items</span></div>{selectedOrder.order_items?.map((item) => <div className="order-item-row" key={item.id}><span className="order-item-qty">{item.quantity}×</span><span>{item.dish_name}</span><b>{formatPrice(item.line_total)}</b></div>)}</div>
        <div className="tracking-activity"><div className="list-heading"><strong>Latest activity</strong><span className="activity-live"><i /> {trackingOrderId === selectedOrder.id ? 'Listening' : 'Updates'}</span></div>
          {trackingEvents.length === 0 ? <p className="muted-copy">Waiting for the next order update…</p> : trackingEvents.slice(-4).reverse().map((event, index) => <div className="activity-row" key={`${event.status}-${event.created_at}-${index}`}><span className="activity-mark">✓</span><span><strong>{displayStatus(event.status)}</strong><small>{event.note || 'Status update from Twiggy'} · {formatTime(event.created_at)}</small></span></div>)}
        </div>
        {['PLACED', 'ACCEPTED'].includes(selectedOrder.status) && <button className="text-button cancel-order" type="button" onClick={onCancel} disabled={busy}>Cancel this order</button>}
      </> : <EmptyState title="Choose an order" body="Select an order to see its status and latest updates." />}</div>
    </div>}
  </div>
}

function MenuModal({ menu, busyId, onAdd, onClose }: { menu: Menu; busyId: string | null; onAdd: (id: string) => void; onClose: () => void }) {
  return <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}><section className="menu-modal" role="dialog" aria-modal="true" aria-label={`${menu.restaurant.name} menu`}>
    <div className="menu-modal-head"><div><span className="eyebrow">LIVE TWIGGY MENU</span><h2>{menu.restaurant.name}</h2><p>{menu.restaurant.cuisine} · {menu.restaurant.city}</p></div><button className="icon-button modal-close" type="button" onClick={onClose} aria-label="Close menu">×</button></div>
    <div className="menu-modal-list">{menu.items.length === 0 ? <EmptyState title="No eligible dishes available" body="This menu currently has no dishes matching your verified preferences." /> : menu.items.map((item) => <MenuItemRow key={item.id} item={item} busy={busyId === item.id} onAdd={() => onAdd(item.id)} />)}</div>
    <div className="menu-modal-foot"><span>Items are filtered by your saved safety preferences.</span><button type="button" onClick={onClose}>Done</button></div>
  </section></div>
}

function MenuItemRow({ item, busy, onAdd }: { item: MenuItem; busy: boolean; onAdd: () => void }) {
  return <div className="menu-item-row"><div className="item-monogram menu-monogram">{item.name.slice(0, 1).toUpperCase()}</div><div className="menu-item-copy"><strong>{item.name}</strong><small>{displayStatus(item.diet_type)}{item.spice_level != null ? ` · spice ${item.spice_level}/5` : ''}{item.allergens.length ? ` · contains ${item.allergens.join(', ')}` : ''}</small></div><strong className="menu-price">{formatPrice(item.price)}</strong><button type="button" className="add-item-button" onClick={onAdd} disabled={busy}>{busy ? '…' : '+'}</button></div>
}

function OrderLifecycle({ order, liveEvents }: { order: OrderSummary; liveEvents: OrderEvent[] }) {
  const source = [...(order.order_status_history || []), ...liveEvents]
    .sort((left, right) => left.created_at.localeCompare(right.created_at))
  const timeline = source.filter((event, index) => source.findIndex((candidate) => candidate.status === event.status) === index)
  if (!timeline.some((event) => event.status === order.status)) {
    timeline.push({ status: order.status, created_at: order.placed_at || '' })
  }
  return <div className="lifecycle" aria-label="Order status lifecycle">{timeline.map((event, index) => {
    const current = index === timeline.length - 1
    return <div className={`lifecycle-step complete ${current ? 'current' : ''}`} key={`${event.status}-${event.created_at}`}>
      <span className="lifecycle-dot">{current ? '•' : '✓'}</span><span>{displayStatus(event.status)}</span>
    </div>
  })}</div>
}

function LoadingPanel({ label }: { label: string }) { return <div className="loading-panel"><span className="spinner" />{label}</div> }
function EmptyState({ title, body }: { title: string; body: string }) { return <div className="empty-state"><span className="empty-state-symbol">✧</span><h3>{title}</h3><p>{body}</p></div> }

export default App
