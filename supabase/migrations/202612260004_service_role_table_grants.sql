-- The backend uses the service_role key for its database operations.
-- Explicit grants are required even when RLS is bypassed by that role.
BEGIN;

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
    public.profiles,
    public.restaurants,
    public.dishes,
    public.carts,
    public.cart_items,
    public.orders,
    public.order_items,
    public.order_status_history,
    public.order_confirmations
TO service_role;

COMMIT;
