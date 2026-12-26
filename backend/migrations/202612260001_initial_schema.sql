-- Twiggy Genie initial schema for Supabase PostgreSQL.
-- Apply through Supabase CLI migrations; each table uses UUID primary keys.

BEGIN;

CREATE TYPE public.diet_type AS ENUM ('veg', 'nonveg', 'jain', 'eggetarian');
CREATE TYPE public.order_status AS ENUM (
    'PLACED',
    'ACCEPTED',
    'PREPARING',
    'OUT_FOR_DELIVERY',
    'DELIVERED',
    'CANCELLED'
);
CREATE TYPE public.cart_status AS ENUM ('ACTIVE', 'ORDERED', 'ABANDONED');

CREATE TABLE public.profiles (
    id uuid PRIMARY KEY REFERENCES auth.users (id) ON DELETE CASCADE,
    display_name text,
    phone text,
    diet_preference public.diet_type,
    allergens text[] NOT NULL DEFAULT ARRAY[]::text[],
    city text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT profiles_allergens_no_nulls CHECK (array_position(allergens, NULL) IS NULL)
);

CREATE TABLE public.restaurants (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    external_id text UNIQUE,
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    city text NOT NULL CHECK (length(btrim(city)) > 0),
    cuisine text NOT NULL CHECK (length(btrim(cuisine)) > 0),
    description text,
    latitude double precision CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90),
    longitude double precision CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180),
    rating numeric(2, 1) CHECK (rating IS NULL OR rating BETWEEN 0 AND 5),
    open_hours text,
    is_open boolean NOT NULL DEFAULT false,
    price_band smallint CHECK (price_band IS NULL OR price_band BETWEEN 1 AND 4),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE public.dishes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    external_id text UNIQUE,
    restaurant_id uuid NOT NULL REFERENCES public.restaurants (id) ON DELETE RESTRICT,
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    description text,
    diet_type public.diet_type NOT NULL,
    jain_friendly boolean NOT NULL DEFAULT false,
    spice_level smallint CHECK (spice_level IS NULL OR spice_level BETWEEN 0 AND 5),
    allergens text[] NOT NULL DEFAULT ARRAY[]::text[],
    price numeric(10, 2) NOT NULL CHECK (price >= 0),
    prep_minutes smallint CHECK (prep_minutes IS NULL OR prep_minutes > 0),
    rating numeric(2, 1) CHECK (rating IS NULL OR rating BETWEEN 0 AND 5),
    is_available boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT dishes_allergens_no_nulls CHECK (array_position(allergens, NULL) IS NULL)
);

CREATE TABLE public.carts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES auth.users (id) ON DELETE CASCADE,
    restaurant_id uuid NOT NULL REFERENCES public.restaurants (id) ON DELETE RESTRICT,
    status public.cart_status NOT NULL DEFAULT 'ACTIVE',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- A user may have one active cart at a time; completed/abandoned carts remain as history.
CREATE UNIQUE INDEX carts_one_active_per_user_idx
    ON public.carts (user_id)
    WHERE status = 'ACTIVE';

CREATE TABLE public.cart_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    cart_id uuid NOT NULL REFERENCES public.carts (id) ON DELETE CASCADE,
    dish_id uuid NOT NULL REFERENCES public.dishes (id) ON DELETE RESTRICT,
    quantity integer NOT NULL CHECK (quantity BETWEEN 1 AND 99),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT cart_items_one_dish_per_cart UNIQUE (cart_id, dish_id)
);

CREATE TABLE public.orders (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES auth.users (id) ON DELETE CASCADE,
    cart_id uuid UNIQUE REFERENCES public.carts (id) ON DELETE SET NULL,
    restaurant_id uuid NOT NULL REFERENCES public.restaurants (id) ON DELETE RESTRICT,
    status public.order_status NOT NULL DEFAULT 'PLACED',
    delivery_address jsonb NOT NULL CHECK (
        jsonb_typeof(delivery_address) = 'object' AND delivery_address <> '{}'::jsonb
    ),
    subtotal_amount numeric(12, 2) NOT NULL CHECK (subtotal_amount >= 0),
    delivery_fee numeric(10, 2) NOT NULL DEFAULT 0 CHECK (delivery_fee >= 0),
    total_amount numeric(12, 2) NOT NULL CHECK (total_amount >= 0),
    placed_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT orders_total_matches_components
        CHECK (total_amount = subtotal_amount + delivery_fee)
);

CREATE TABLE public.order_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id uuid NOT NULL REFERENCES public.orders (id) ON DELETE CASCADE,
    dish_id uuid REFERENCES public.dishes (id) ON DELETE SET NULL,
    dish_name text NOT NULL,
    quantity integer NOT NULL CHECK (quantity BETWEEN 1 AND 99),
    unit_price numeric(10, 2) NOT NULL CHECK (unit_price >= 0),
    line_total numeric(12, 2) GENERATED ALWAYS AS (unit_price * quantity) STORED,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT order_items_one_dish_per_order UNIQUE (order_id, dish_id)
);

CREATE TABLE public.order_status_history (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id uuid NOT NULL REFERENCES public.orders (id) ON DELETE CASCADE,
    status public.order_status NOT NULL,
    changed_by uuid REFERENCES auth.users (id) ON DELETE SET NULL,
    note text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE public.order_confirmations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES auth.users (id) ON DELETE CASCADE,
    cart_id uuid REFERENCES public.carts (id) ON DELETE SET NULL,
    order_id uuid UNIQUE REFERENCES public.orders (id) ON DELETE SET NULL,
    expires_at timestamptz NOT NULL,
    used_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT confirmation_order_requires_use CHECK (order_id IS NULL OR used_at IS NOT NULL)
);

CREATE INDEX restaurants_city_idx ON public.restaurants (city);
CREATE INDEX restaurants_cuisine_idx ON public.restaurants (cuisine);
CREATE INDEX restaurants_open_city_idx ON public.restaurants (city, is_open);
CREATE INDEX dishes_restaurant_idx ON public.dishes (restaurant_id);
CREATE INDEX dishes_diet_type_idx ON public.dishes (diet_type);
CREATE INDEX dishes_allergens_gin_idx ON public.dishes USING gin (allergens);
CREATE INDEX carts_user_status_idx ON public.carts (user_id, status);
CREATE INDEX cart_items_dish_idx ON public.cart_items (dish_id);
CREATE INDEX orders_user_placed_idx ON public.orders (user_id, placed_at DESC);
CREATE INDEX orders_restaurant_status_idx ON public.orders (restaurant_id, status);
CREATE INDEX order_items_order_idx ON public.order_items (order_id);
CREATE INDEX order_items_dish_idx ON public.order_items (dish_id);
CREATE INDEX order_status_history_order_time_idx
    ON public.order_status_history (order_id, created_at DESC);
CREATE INDEX order_confirmations_user_expiry_idx
    ON public.order_confirmations (user_id, expires_at);
CREATE INDEX order_confirmations_pending_idx
    ON public.order_confirmations (cart_id, expires_at)
    WHERE used_at IS NULL;

ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.restaurants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.dishes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.carts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cart_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.order_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.order_status_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.order_confirmations ENABLE ROW LEVEL SECURITY;

CREATE POLICY profiles_select_own ON public.profiles
    FOR SELECT TO authenticated USING (id = (SELECT auth.uid()));
CREATE POLICY profiles_insert_own ON public.profiles
    FOR INSERT TO authenticated WITH CHECK (id = (SELECT auth.uid()));
CREATE POLICY profiles_update_own ON public.profiles
    FOR UPDATE TO authenticated
    USING (id = (SELECT auth.uid()))
    WITH CHECK (id = (SELECT auth.uid()));

CREATE POLICY restaurants_authenticated_read ON public.restaurants
    FOR SELECT TO authenticated USING (true);
CREATE POLICY dishes_authenticated_read ON public.dishes
    FOR SELECT TO authenticated USING (true);

CREATE POLICY carts_select_own ON public.carts
    FOR SELECT TO authenticated USING (user_id = (SELECT auth.uid()));
CREATE POLICY carts_insert_own_active ON public.carts
    FOR INSERT TO authenticated
    WITH CHECK (user_id = (SELECT auth.uid()) AND status = 'ACTIVE');
CREATE POLICY carts_update_own_active ON public.carts
    FOR UPDATE TO authenticated
    USING (user_id = (SELECT auth.uid()) AND status = 'ACTIVE')
    WITH CHECK (user_id = (SELECT auth.uid()) AND status = 'ACTIVE');
CREATE POLICY carts_delete_own_active ON public.carts
    FOR DELETE TO authenticated
    USING (user_id = (SELECT auth.uid()) AND status = 'ACTIVE');

CREATE POLICY cart_items_select_own ON public.cart_items
    FOR SELECT TO authenticated
    USING (EXISTS (
        SELECT 1 FROM public.carts c
        WHERE c.id = cart_id AND c.user_id = (SELECT auth.uid())
    ));
CREATE POLICY cart_items_insert_own_cart ON public.cart_items
    FOR INSERT TO authenticated
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM public.carts c
            WHERE c.id = cart_id AND c.user_id = (SELECT auth.uid()) AND c.status = 'ACTIVE'
        )
        AND EXISTS (
            SELECT 1 FROM public.dishes d
            JOIN public.carts c ON c.id = cart_id
            WHERE d.id = dish_id AND d.restaurant_id = c.restaurant_id
        )
    );
CREATE POLICY cart_items_update_own_cart ON public.cart_items
    FOR UPDATE TO authenticated
    USING (EXISTS (
        SELECT 1 FROM public.carts c
        WHERE c.id = cart_id AND c.user_id = (SELECT auth.uid()) AND c.status = 'ACTIVE'
    ))
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM public.carts c
            WHERE c.id = cart_id AND c.user_id = (SELECT auth.uid()) AND c.status = 'ACTIVE'
        )
        AND EXISTS (
            SELECT 1 FROM public.dishes d
            JOIN public.carts c ON c.id = cart_id
            WHERE d.id = dish_id AND d.restaurant_id = c.restaurant_id
        )
    );
CREATE POLICY cart_items_delete_own_cart ON public.cart_items
    FOR DELETE TO authenticated
    USING (EXISTS (
        SELECT 1 FROM public.carts c
        WHERE c.id = cart_id AND c.user_id = (SELECT auth.uid()) AND c.status = 'ACTIVE'
    ));

CREATE POLICY orders_select_own ON public.orders
    FOR SELECT TO authenticated USING (user_id = (SELECT auth.uid()));
CREATE POLICY order_items_select_own ON public.order_items
    FOR SELECT TO authenticated USING (EXISTS (
        SELECT 1 FROM public.orders o
        WHERE o.id = order_id AND o.user_id = (SELECT auth.uid())
    ));
CREATE POLICY order_status_history_select_own ON public.order_status_history
    FOR SELECT TO authenticated USING (EXISTS (
        SELECT 1 FROM public.orders o
        WHERE o.id = order_id AND o.user_id = (SELECT auth.uid())
    ));

CREATE POLICY confirmations_select_own ON public.order_confirmations
    FOR SELECT TO authenticated USING (user_id = (SELECT auth.uid()));
CREATE POLICY confirmations_insert_own_unused ON public.order_confirmations
    FOR INSERT TO authenticated
    WITH CHECK (
        user_id = (SELECT auth.uid())
        AND order_id IS NULL
        AND used_at IS NULL
        AND expires_at > now()
        AND EXISTS (
            SELECT 1 FROM public.carts c
            WHERE c.id = cart_id AND c.user_id = (SELECT auth.uid()) AND c.status = 'ACTIVE'
        )
    );

-- Keep the browser client away from order writes. The narrowly scoped SECURITY DEFINER
-- function below is the only authenticated order-creation path.
REVOKE ALL ON TABLE public.profiles FROM anon, authenticated;
REVOKE ALL ON TABLE public.restaurants FROM anon, authenticated;
REVOKE ALL ON TABLE public.dishes FROM anon, authenticated;
REVOKE ALL ON TABLE public.carts FROM anon, authenticated;
REVOKE ALL ON TABLE public.cart_items FROM anon, authenticated;
REVOKE ALL ON TABLE public.orders FROM anon, authenticated;
REVOKE ALL ON TABLE public.order_items FROM anon, authenticated;
REVOKE ALL ON TABLE public.order_status_history FROM anon, authenticated;
REVOKE ALL ON TABLE public.order_confirmations FROM anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON TABLE public.profiles TO authenticated;
GRANT SELECT ON TABLE public.restaurants, public.dishes TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.carts, public.cart_items TO authenticated;
GRANT SELECT ON TABLE public.orders, public.order_items, public.order_status_history TO authenticated;
GRANT SELECT, INSERT ON TABLE public.order_confirmations TO authenticated;

CREATE OR REPLACE FUNCTION public.place_order(
    p_cart_id uuid,
    p_confirmation_id uuid,
    p_delivery_address jsonb,
    p_delivery_fee numeric DEFAULT 0
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $function$
DECLARE
    v_user_id uuid := auth.uid();
    v_cart_user_id uuid;
    v_restaurant_id uuid;
    v_restaurant_is_open boolean;
    v_cart_status public.cart_status;
    v_confirmation_user_id uuid;
    v_confirmation_cart_id uuid;
    v_confirmation_expires_at timestamptz;
    v_confirmation_used_at timestamptz;
    v_order_id uuid;
    v_subtotal numeric(12, 2);
BEGIN
    IF v_user_id IS NULL THEN
        RAISE EXCEPTION 'Authentication is required' USING ERRCODE = '28000';
    END IF;
    IF p_delivery_address IS NULL
       OR jsonb_typeof(p_delivery_address) <> 'object'
       OR p_delivery_address = '{}'::jsonb THEN
        RAISE EXCEPTION 'A non-empty delivery address object is required' USING ERRCODE = '22023';
    END IF;
    IF p_delivery_fee IS NULL OR p_delivery_fee < 0 THEN
        RAISE EXCEPTION 'Delivery fee must be zero or greater' USING ERRCODE = '22023';
    END IF;

    -- Serialize placements against this cart, then ensure it is owned and still active.
    SELECT c.user_id, c.restaurant_id, c.status
      INTO v_cart_user_id, v_restaurant_id, v_cart_status
      FROM public.carts c
     WHERE c.id = p_cart_id
     FOR UPDATE;
    IF NOT FOUND OR v_cart_user_id <> v_user_id THEN
        RAISE EXCEPTION 'Cart not found' USING ERRCODE = 'P0002';
    END IF;
    IF v_cart_status <> 'ACTIVE' THEN
        RAISE EXCEPTION 'Cart is not active' USING ERRCODE = '23514';
    END IF;

    SELECT r.is_open
      INTO v_restaurant_is_open
      FROM public.restaurants r
     WHERE r.id = v_restaurant_id
     FOR SHARE;
    IF NOT FOUND OR NOT v_restaurant_is_open THEN
        RAISE EXCEPTION 'Restaurant is currently closed' USING ERRCODE = '23514';
    END IF;

    SELECT oc.user_id, oc.cart_id, oc.expires_at, oc.used_at
      INTO v_confirmation_user_id, v_confirmation_cart_id,
           v_confirmation_expires_at, v_confirmation_used_at
      FROM public.order_confirmations oc
     WHERE oc.id = p_confirmation_id
     FOR UPDATE;
    IF NOT FOUND
       OR v_confirmation_user_id <> v_user_id
       OR v_confirmation_cart_id <> p_cart_id THEN
        RAISE EXCEPTION 'Confirmation does not belong to this user and cart' USING ERRCODE = '23514';
    END IF;
    IF v_confirmation_expires_at <= clock_timestamp() THEN
        RAISE EXCEPTION 'Confirmation has expired' USING ERRCODE = '23514';
    END IF;
    IF v_confirmation_used_at IS NOT NULL THEN
        RAISE EXCEPTION 'Confirmation has already been used' USING ERRCODE = '23514';
    END IF;

    -- Freeze existing cart rows and prevent additions through their cart foreign key
    -- until the order snapshot is committed.
    PERFORM ci.id
      FROM public.cart_items ci
     WHERE ci.cart_id = p_cart_id
     ORDER BY ci.id
     FOR UPDATE;

    IF NOT EXISTS (SELECT 1 FROM public.cart_items ci WHERE ci.cart_id = p_cart_id) THEN
        RAISE EXCEPTION 'Cannot place an empty cart' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        SELECT 1
          FROM public.cart_items ci
          LEFT JOIN public.dishes d ON d.id = ci.dish_id
         WHERE ci.cart_id = p_cart_id
           AND (d.id IS NULL OR d.restaurant_id <> v_restaurant_id OR NOT d.is_available)
    ) THEN
        RAISE EXCEPTION 'Cart contains unavailable or mismatched dishes' USING ERRCODE = '23514';
    END IF;

    -- Prevent prices and availability from changing between validation and snapshotting.
    PERFORM d.id
      FROM public.cart_items ci
      JOIN public.dishes d ON d.id = ci.dish_id
     WHERE ci.cart_id = p_cart_id
     ORDER BY d.id
     FOR SHARE OF d;

    IF EXISTS (
        SELECT 1
          FROM public.cart_items ci
          JOIN public.dishes d ON d.id = ci.dish_id
         WHERE ci.cart_id = p_cart_id
           AND (d.restaurant_id <> v_restaurant_id OR NOT d.is_available)
    ) THEN
        RAISE EXCEPTION 'Cart contains unavailable or mismatched dishes' USING ERRCODE = '23514';
    END IF;

    SELECT COALESCE(sum(ci.quantity * d.price), 0)::numeric(12, 2)
      INTO v_subtotal
      FROM public.cart_items ci
      JOIN public.dishes d ON d.id = ci.dish_id
     WHERE ci.cart_id = p_cart_id;

    INSERT INTO public.orders (
        user_id, cart_id, restaurant_id, status, delivery_address,
        subtotal_amount, delivery_fee, total_amount
    ) VALUES (
        v_user_id, p_cart_id, v_restaurant_id, 'PLACED', p_delivery_address,
        v_subtotal, p_delivery_fee, v_subtotal + p_delivery_fee
    ) RETURNING id INTO v_order_id;

    INSERT INTO public.order_items (order_id, dish_id, dish_name, quantity, unit_price)
    SELECT v_order_id, d.id, d.name, ci.quantity, d.price
      FROM public.cart_items ci
      JOIN public.dishes d ON d.id = ci.dish_id
     WHERE ci.cart_id = p_cart_id;

    UPDATE public.order_confirmations
       SET used_at = clock_timestamp(), order_id = v_order_id
     WHERE id = p_confirmation_id AND used_at IS NULL;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Confirmation has already been used' USING ERRCODE = '23514';
    END IF;

    UPDATE public.carts SET status = 'ORDERED', updated_at = clock_timestamp()
     WHERE id = p_cart_id;

    INSERT INTO public.order_status_history (order_id, status, changed_by, note)
    VALUES (v_order_id, 'PLACED', v_user_id, 'Order placed');

    RETURN v_order_id;
END;
$function$;

REVOKE ALL ON FUNCTION public.place_order(uuid, uuid, jsonb, numeric) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.place_order(uuid, uuid, jsonb, numeric) FROM anon;
GRANT EXECUTE ON FUNCTION public.place_order(uuid, uuid, jsonb, numeric) TO authenticated;

COMMIT;
