export type Diet = 'veg' | 'nonveg' | 'jain' | 'eggetarian'
export type View = 'chat' | 'discover' | 'orders'
export type OrderStatus = 'PLACED' | 'ACCEPTED' | 'PREPARING' | 'OUT_FOR_DELIVERY' | 'DELIVERED' | 'CANCELLED' | string

export interface AuthSession {
  user_id: string | null
  access_token: string | null
  token_type: 'bearer'
  expires_in: number | null
  requires_email_confirmation: boolean
}

export interface Profile {
  diet: Diet
  allergens: string[]
  city: string
  budget: number | null
  delivery_address?: Record<string, unknown> | null
}

export interface RestaurantDish {
  id: string
  name: string
  price: number
  diet_type: Diet
  spice_level: number | null
  rating: number | null
  eta_minutes: number
  distance_km: number
}

export interface Restaurant {
  id: string
  name: string
  city: string
  cuisine: string
  is_open: boolean
  rating: number | null
  price_band?: number | null
  eta_minutes: number | null
  distance_km?: number | null
  matching_dishes: RestaurantDish[]
}

export interface MenuItem {
  id: string
  restaurant_id: string
  name: string
  diet_type: Diet
  jain_friendly: boolean
  spice_level: number | null
  allergens: string[]
  price: number
  prep_minutes: number | null
  rating: number | null
  eta_minutes: number | null
  distance_km: number | null
}

export interface Menu {
  restaurant: {
    id: string
    name: string
    city: string
    cuisine: string
    is_open: boolean
    rating: number | null
  }
  items: MenuItem[]
}

export interface CartLine {
  id: string
  dish_id: string
  name: string
  quantity: number
  unit_price: number
  line_total: number
  allergens: string[]
  allergen_info_verified?: boolean
  unverified_allergen_acknowledged?: boolean
  eta_minutes: number
  distance_km: number
}

export interface Cart {
  cart_id: string | null
  restaurant: {
    id: string
    name: string
    city: string
    is_open: boolean
  } | null
  items: CartLine[]
  subtotal: number
  total: number
  eta_minutes: number | null
  budget: number | null
  within_budget: boolean | null
}

export interface OrderPreview {
  confirmation_id: string
  expires_in: number
  expires_at: string
  delivery_address: Record<string, unknown>
  restaurant: { id: string; name: string; city?: string; is_open?: boolean }
  items: CartLine[]
  subtotal: number
  delivery_fee: number
  total: number
  eta_minutes: number
  budget: number | null
  within_budget: boolean
  approval_required: boolean
  unverified_allergen_items: Array<{ dish_id: string; name: string; quantity: number }>
}

export interface PendingApproval {
  preview_confirmation_id: string
  second_confirmation_id: string | null
  requires_renewed_confirmation: boolean
  total: number
  expires_at: string | null
}

export interface ToolTrace {
  name: string
  arguments: Record<string, unknown>
  ok: boolean
  executed?: boolean
  result?: Record<string, unknown> | null
  error?: Record<string, unknown> | null
}

export interface GenieResponse {
  conversation_id: string
  message: string
  tool_traces: ToolTrace[]
  cart_preview: Record<string, unknown> | null
  pending_approval: PendingApproval | null
  error: { code: string; message: string; retryable: boolean } | null
}

export interface OrderSummary {
  id: string
  status: OrderStatus
  total_amount: number
  placed_at: string | null
  restaurant_id: string
  order_items?: Array<{
    id: string
    dish_name: string
    quantity: number
    unit_price: number
    line_total: number
  }>
  order_status_history?: Array<{ status: OrderStatus; note?: string; created_at: string }>
  delivery_address?: Record<string, unknown>
}

export interface OrderEvent {
  status: OrderStatus
  note?: string
  created_at: string
}

export interface ApiErrorShape {
  detail?: string | { code?: string; message?: string; errors?: Array<{ code: string; message: string; field?: string }> }
}
