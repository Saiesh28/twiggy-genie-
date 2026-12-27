import axios, { AxiosError } from 'axios'
import type {
  ApiErrorShape,
  AuthSession,
  Cart,
  GenieResponse,
  Menu,
  OrderEvent,
  OrderPreview,
  OrderSummary,
  Profile,
  Restaurant,
} from './types'

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')
let accessToken: string | null = null

export const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 25_000,
  headers: { 'Content-Type': 'application/json' },
})

api.interceptors.request.use((config) => {
  if (accessToken) config.headers.Authorization = `Bearer ${accessToken}`
  return config
})

export function setAccessToken(token: string | null) {
  accessToken = token
}

export function getAccessToken() {
  return accessToken
}

export function getErrorMessage(error: unknown): string {
  if (axios.isAxiosError<ApiErrorShape>(error)) {
    const detail = error.response?.data?.detail
    if (typeof detail === 'string') return detail
    if (detail?.errors?.length) return detail.errors.map((item) => item.message).join(' ')
    if (detail?.message) return detail.message
    if (error.code === 'ECONNABORTED') return 'The request took too long. Please try again.'
    return error.message || 'The service is temporarily unavailable.'
  }
  if (error instanceof Error) return error.message
  return 'Something went wrong. Please try again.'
}

export async function signup(email: string, password: string, profile: Profile) {
  const response = await api.post<AuthSession>('/api/auth/signup', { email, password, profile })
  return response.data
}

export async function login(email: string, password: string) {
  const response = await api.post<AuthSession>('/api/auth/login', { email, password })
  return response.data
}

export async function logout() {
  await api.post('/api/auth/logout')
  setAccessToken(null)
}

export async function getProfile() {
  const response = await api.get<Profile & { user_id: string }>('/api/profile')
  return response.data
}

export async function searchRestaurants(params: Record<string, string | number | undefined>) {
  const response = await api.get<{ items: Restaurant[]; count: number }>('/api/restaurants', { params })
  return response.data
}

export async function getMenu(restaurantId: string) {
  const response = await api.get<Menu>(`/api/restaurants/${encodeURIComponent(restaurantId)}/menu`)
  return response.data
}

export async function getCart() {
  const response = await api.get<Cart>('/api/cart')
  return response.data
}

export async function mutateCart(
  dishId: string,
  quantity: number,
  mode: 'add' | 'set' | 'swap' = 'add',
  replaceDishId?: string,
) {
  const response = await api.post<Cart>('/api/cart', {
    dish_id: dishId,
    quantity,
    mode,
    ...(replaceDishId ? { replace_dish_id: replaceDishId } : {}),
  })
  return response.data
}

export async function clearCart() {
  const response = await api.delete<Cart>('/api/cart')
  return response.data
}

export async function previewOrder(deliveryAddress?: Record<string, unknown>) {
  const response = await api.post<OrderPreview>('/api/orders/preview', {
    delivery_address: deliveryAddress,
  })
  return response.data
}

export async function placeOrder(
  confirmationId: string,
  secondConfirmationId?: string,
  allowUnverifiedAllergens = false,
) {
  const response = await api.post<Record<string, unknown>>('/api/orders', {
    confirmation_id: confirmationId,
    ...(secondConfirmationId ? { second_confirmation_id: secondConfirmationId } : {}),
    allow_unverified_allergens: allowUnverifiedAllergens,
  })
  return response.data
}

export async function listOrders() {
  const response = await api.get<{ items: OrderSummary[]; count: number }>('/api/orders')
  return response.data
}

export async function getOrder(orderId: string) {
  const response = await api.get<OrderSummary>(`/api/orders/${encodeURIComponent(orderId)}`)
  return response.data
}

export interface GenieRequest {
  message: string
  conversation_id?: string
  confirmation?: {
    approved: true
    preview_confirmation_id: string
    second_confirmation_id?: string
    allow_unverified_allergens?: boolean
  }
}

export async function streamGenie(
  request: GenieRequest,
  handlers: {
    onStart?: (conversationId?: string) => void
    onDelta?: (text: string) => void
    onToolTrace?: (trace: GenieResponse['tool_traces'][number]) => void
    onDone?: (response: GenieResponse) => void
  },
  signal: AbortSignal,
): Promise<GenieResponse> {
  const response = await fetch(`${API_BASE_URL}/api/agent/chat/stream`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
      ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
    },
    body: JSON.stringify(request),
    signal,
  })
  if (!response.ok) throw await responseError(response)
  if (!response.body) throw new Error('The assistant stream was empty.')

  const finalResponse: { current: GenieResponse | null } = { current: null }
  await consumeSSE(response.body, (event, data) => {
    if (event === 'start') handlers.onStart?.(data.conversation_id as string | undefined)
    if (event === 'delta' && typeof data.text === 'string') handlers.onDelta?.(data.text)
    if (event === 'tool_trace') handlers.onToolTrace?.(data as unknown as GenieResponse['tool_traces'][number])
    if (event === 'done') {
      finalResponse.current = data as unknown as GenieResponse
      handlers.onDone?.(finalResponse.current)
    }
  }, signal)

  const result = finalResponse.current
  if (!result) throw new Error('The assistant stream ended before completion.')
  return result
}

export async function followOrderEvents(
  orderId: string,
  onEvent: (event: OrderEvent) => void,
  signal: AbortSignal,
) {
  const seen = new Set<string>()
  let finished = false
  while (!signal.aborted) {
    let response: Response
    try {
      response = await fetch(`${API_BASE_URL}/api/orders/${encodeURIComponent(orderId)}/events`, {
        headers: {
          Accept: 'text/event-stream',
          ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
        },
        signal,
      })
    } catch {
      if (signal.aborted) return
      await delay(1800, signal)
      continue
    }
    if (!response.ok) throw await responseError(response)
    if (!response.body) throw new Error('Order tracking stream was empty.')

    await consumeSSE(response.body, (event, data) => {
      if (event !== 'status') return
      const update = data as unknown as OrderEvent
      const key = `${update.status}:${update.created_at}`
      if (!seen.has(key)) {
        seen.add(key)
        onEvent(update)
      }
      if (update.status === 'DELIVERED' || update.status === 'CANCELLED') finished = true
    }, signal)
    if (finished) return
    await delay(1200, signal)
  }
}

async function responseError(response: Response) {
  try {
    const body = (await response.json()) as ApiErrorShape
    if (typeof body.detail === 'string') return new Error(body.detail)
    if (body.detail?.errors?.length) return new Error(body.detail.errors.map((item) => item.message).join(' '))
    if (body.detail?.message) return new Error(body.detail.message)
  } catch {
    // Fall through to a status-based message.
  }
  return new Error(`Twiggy API request failed (${response.status}).`)
}

async function consumeSSE(
  stream: ReadableStream<Uint8Array>,
  onEvent: (event: string, data: Record<string, unknown>) => void,
  signal: AbortSignal,
) {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (!signal.aborted) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let boundary = buffer.indexOf('\n\n')
      while (boundary >= 0) {
        const frame = buffer.slice(0, boundary).replace(/\r/g, '')
        buffer = buffer.slice(boundary + 2)
        dispatchFrame(frame, onEvent)
        boundary = buffer.indexOf('\n\n')
      }
    }
    buffer += decoder.decode()
    if (buffer.trim()) dispatchFrame(buffer.replace(/\r/g, ''), onEvent)
  } finally {
    reader.releaseLock()
  }
}

function dispatchFrame(frame: string, onEvent: (event: string, data: Record<string, unknown>) => void) {
  let event = 'message'
  const dataLines: string[] = []
  for (const line of frame.split('\n')) {
    if (!line || line.startsWith(':')) continue
    const separator = line.indexOf(':')
    const field = separator < 0 ? line : line.slice(0, separator)
    const value = separator < 0 ? '' : line.slice(separator + 1).replace(/^ /, '')
    if (field === 'event') event = value
    if (field === 'data') dataLines.push(value)
  }
  if (!dataLines.length) return
  try {
    const data = JSON.parse(dataLines.join('\n')) as Record<string, unknown>
    onEvent(event, data)
  } catch {
    // Ignore malformed or non-JSON SSE frames without breaking the connection.
  }
}

function delay(milliseconds: number, signal: AbortSignal) {
  return new Promise<void>((resolve) => {
    if (signal.aborted) { resolve(); return }
    const finish = () => {
      window.clearTimeout(timeout)
      signal.removeEventListener('abort', finish)
      resolve()
    }
    const timeout = window.setTimeout(finish, milliseconds)
    signal.addEventListener('abort', finish, { once: true })
  })
}

export function isAxiosError(error: unknown): error is AxiosError {
  return axios.isAxiosError(error)
}
