-- API support: persisted profile preferences, revocable API tokens, and
-- service-role checkout for application-issued evaluator tokens.
BEGIN;

ALTER TABLE public.profiles
    ADD COLUMN budget integer CHECK (budget IS NULL OR budget > 0),
    ADD COLUMN delivery_address jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(delivery_address) = 'object'),
    ADD COLUMN latitude double precision CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90),
    ADD COLUMN longitude double precision CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180),
    ADD CONSTRAINT profiles_coordinates_paired
        CHECK ((latitude IS NULL) = (longitude IS NULL));

ALTER TABLE public.order_confirmations
    ADD COLUMN purpose text NOT NULL DEFAULT 'PREVIEW'
        CHECK (purpose IN ('PREVIEW', 'SECONDARY')),
    ADD COLUMN preview_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(preview_snapshot) = 'object'),
    ADD COLUMN parent_confirmation_id uuid REFERENCES public.order_confirmations (id) ON DELETE CASCADE;
ALTER TABLE public.order_confirmations
    DROP CONSTRAINT order_confirmations_order_id_fkey,
    ADD CONSTRAINT order_confirmations_order_id_fkey
        FOREIGN KEY (order_id) REFERENCES public.orders (id) ON DELETE CASCADE;
ALTER TABLE public.order_confirmations
    DROP CONSTRAINT order_confirmations_cart_id_fkey,
    ADD CONSTRAINT order_confirmations_cart_id_fkey
        FOREIGN KEY (cart_id) REFERENCES public.carts (id) ON DELETE CASCADE;
CREATE UNIQUE INDEX order_confirmations_one_live_secondary_idx
    ON public.order_confirmations (parent_confirmation_id)
    WHERE purpose = 'SECONDARY' AND used_at IS NULL;

CREATE OR REPLACE FUNCTION public.prevent_order_confirmation_snapshot_mutation()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $function$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.user_id IS DISTINCT FROM OLD.user_id
       OR NEW.cart_id IS DISTINCT FROM OLD.cart_id
       OR NEW.purpose IS DISTINCT FROM OLD.purpose
       OR NEW.preview_snapshot IS DISTINCT FROM OLD.preview_snapshot
       OR NEW.parent_confirmation_id IS DISTINCT FROM OLD.parent_confirmation_id
       OR NEW.expires_at IS DISTINCT FROM OLD.expires_at
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR (OLD.used_at IS NOT NULL AND NEW.used_at IS DISTINCT FROM OLD.used_at)
       OR (OLD.order_id IS NOT NULL AND NEW.order_id IS DISTINCT FROM OLD.order_id) THEN
        RAISE EXCEPTION 'Order confirmation snapshot and ownership are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$function$;

CREATE TRIGGER order_confirmations_snapshot_immutable
    BEFORE UPDATE ON public.order_confirmations
    FOR EACH ROW EXECUTE FUNCTION public.prevent_order_confirmation_snapshot_mutation();

CREATE TABLE public.api_tokens (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES auth.users (id) ON DELETE CASCADE,
    token_hash text NOT NULL UNIQUE,
    token_kind text NOT NULL DEFAULT 'eval' CHECK (token_kind IN ('eval', 'personal')),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX api_tokens_user_active_idx
    ON public.api_tokens (user_id, expires_at)
    WHERE revoked_at IS NULL;
ALTER TABLE public.api_tokens ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.api_tokens FROM anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.api_tokens TO service_role;

-- The API validates its own signed bearer token and supplies that user's UUID.
-- Only service_role can call this wrapper; the original authenticated-user
-- place_order function remains available for direct Supabase JWT clients.
CREATE OR REPLACE FUNCTION public.place_order_for_user(
    p_user_id uuid,
    p_cart_id uuid,
    p_confirmation_id uuid,
    p_second_confirmation_id uuid,
    p_delivery_address jsonb,
    p_delivery_fee numeric DEFAULT 0
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $function$
DECLARE
    v_cart_user_id uuid;
    v_cart_status public.cart_status;
    v_confirmation_user_id uuid;
    v_confirmation_cart_id uuid;
    v_confirmation_purpose text;
    v_preview_snapshot jsonb;
    v_confirmation_expires_at timestamptz;
    v_confirmation_used_at timestamptz;
    v_second_user_id uuid;
    v_second_cart_id uuid;
    v_second_purpose text;
    v_second_parent_confirmation_id uuid;
    v_second_expires_at timestamptz;
    v_second_used_at timestamptz;
    v_subtotal numeric(12, 2);
    v_current_items jsonb;
    v_preview_items jsonb;
    v_order_id uuid;
BEGIN
    IF auth.role() IS DISTINCT FROM 'service_role' THEN
        RAISE EXCEPTION 'Service role is required' USING ERRCODE = '42501';
    END IF;
    IF p_user_id IS NULL THEN
        RAISE EXCEPTION 'User is required' USING ERRCODE = '22023';
    END IF;

    SELECT c.user_id, c.status
      INTO v_cart_user_id, v_cart_status
      FROM public.carts c
     WHERE c.id = p_cart_id
     FOR UPDATE;
    IF NOT FOUND OR v_cart_user_id <> p_user_id THEN
        RAISE EXCEPTION 'Cart not found' USING ERRCODE = 'P0002';
    END IF;
    IF v_cart_status <> 'ACTIVE' THEN
        RAISE EXCEPTION 'Cart is not active' USING ERRCODE = '23514';
    END IF;

        SELECT oc.user_id, oc.cart_id, oc.purpose, oc.expires_at, oc.used_at, oc.preview_snapshot
      INTO v_confirmation_user_id, v_confirmation_cart_id,
                     v_confirmation_purpose, v_confirmation_expires_at, v_confirmation_used_at,
                     v_preview_snapshot
      FROM public.order_confirmations oc
     WHERE oc.id = p_confirmation_id
     FOR UPDATE;
    IF NOT FOUND
       OR v_confirmation_user_id <> p_user_id
       OR v_confirmation_cart_id <> p_cart_id
       OR v_confirmation_purpose <> 'PREVIEW' THEN
        RAISE EXCEPTION 'Invalid order preview confirmation' USING ERRCODE = '23514';
    END IF;
    IF v_confirmation_expires_at <= clock_timestamp() OR v_confirmation_used_at IS NOT NULL THEN
        RAISE EXCEPTION 'Order preview confirmation expired or already used' USING ERRCODE = '23514';
    END IF;

    IF p_second_confirmation_id IS NOT NULL THEN
       SELECT oc.user_id, oc.cart_id, oc.purpose, oc.expires_at, oc.used_at,
            oc.parent_confirmation_id
        INTO v_second_user_id, v_second_cart_id, v_second_purpose,
            v_second_expires_at, v_second_used_at, v_second_parent_confirmation_id
          FROM public.order_confirmations oc
         WHERE oc.id = p_second_confirmation_id
         FOR UPDATE;
        IF NOT FOUND
           OR v_second_user_id <> p_user_id
           OR v_second_cart_id <> p_cart_id
           OR v_second_purpose <> 'SECONDARY'
           OR v_second_parent_confirmation_id IS DISTINCT FROM p_confirmation_id THEN
            RAISE EXCEPTION 'Invalid additional confirmation' USING ERRCODE = '23514';
        END IF;
        IF v_second_expires_at <= clock_timestamp() OR v_second_used_at IS NOT NULL THEN
            RAISE EXCEPTION 'Additional confirmation expired or already used' USING ERRCODE = '23514';
        END IF;
    END IF;

    PERFORM ci.id
      FROM public.cart_items ci
     WHERE ci.cart_id = p_cart_id
     ORDER BY ci.id
     FOR UPDATE;
    PERFORM d.id
      FROM public.cart_items ci
      JOIN public.dishes d ON d.id = ci.dish_id
     WHERE ci.cart_id = p_cart_id
     ORDER BY d.id
     FOR SHARE OF d;

    SELECT COALESCE(sum(ci.quantity * d.price), 0)::numeric(12, 2)
      INTO v_subtotal
      FROM public.cart_items ci
      JOIN public.dishes d ON d.id = ci.dish_id
     WHERE ci.cart_id = p_cart_id;
    SELECT COALESCE(
        jsonb_agg(
            jsonb_build_object(
                'dish_id', COALESCE(d.external_id, d.id::text),
                'quantity', ci.quantity,
                'unit_price', d.price
            ) ORDER BY COALESCE(d.external_id, d.id::text)
        ),
        '[]'::jsonb
    )
      INTO v_current_items
      FROM public.cart_items ci
      JOIN public.dishes d ON d.id = ci.dish_id
     WHERE ci.cart_id = p_cart_id;
    SELECT COALESCE(
        jsonb_agg(
            jsonb_build_object(
                'dish_id', item->>'dish_id',
                'quantity', (item->>'quantity')::integer,
                'unit_price', (item->>'unit_price')::numeric
            ) ORDER BY item->>'dish_id'
        ),
        '[]'::jsonb
    )
    INTO v_preview_items
    FROM jsonb_array_elements(COALESCE(v_preview_snapshot->'items', '[]'::jsonb)) AS preview(item);
    IF v_current_items IS DISTINCT FROM v_preview_items
       OR COALESCE((v_preview_snapshot->>'total')::numeric, -1) IS DISTINCT FROM v_subtotal THEN
        RAISE EXCEPTION 'Cart differs from the approved preview' USING ERRCODE = '23514';
    END IF;
    IF v_subtotal > 2000 AND p_second_confirmation_id IS NULL THEN
        RAISE EXCEPTION 'Additional confirmation required for orders above 2000' USING ERRCODE = 'P0001';
    END IF;
    IF v_subtotal <= 2000 AND p_second_confirmation_id IS NOT NULL THEN
        RAISE EXCEPTION 'Additional confirmation is not applicable' USING ERRCODE = '22023';
    END IF;
    IF v_preview_snapshot->'delivery_address' IS DISTINCT FROM p_delivery_address THEN
        RAISE EXCEPTION 'Delivery address differs from the approved preview' USING ERRCODE = '23514';
    END IF;

    -- auth.uid() in the base function reads this transaction-local claim.
    PERFORM pg_catalog.set_config('request.jwt.claim.sub', p_user_id::text, true);
    PERFORM pg_catalog.set_config(
        'request.jwt.claims',
        pg_catalog.jsonb_build_object('sub', p_user_id::text, 'role', 'service_role')::text,
        true
    );
    v_order_id := public.place_order(
        p_cart_id,
        p_confirmation_id,
        p_delivery_address,
        p_delivery_fee
    );

    IF p_second_confirmation_id IS NOT NULL THEN
        UPDATE public.order_confirmations
           SET used_at = clock_timestamp()
         WHERE id = p_second_confirmation_id AND used_at IS NULL;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Additional confirmation has already been used' USING ERRCODE = '23514';
        END IF;
    END IF;

    RETURN v_order_id;
END;
$function$;

REVOKE ALL ON FUNCTION public.place_order_for_user(uuid, uuid, uuid, uuid, jsonb, numeric) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.place_order_for_user(uuid, uuid, uuid, uuid, jsonb, numeric) FROM anon, authenticated;
GRANT EXECUTE ON FUNCTION public.place_order_for_user(uuid, uuid, uuid, uuid, jsonb, numeric) TO service_role;

CREATE OR REPLACE FUNCTION public.record_order_status_change()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $function$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO public.order_status_history (order_id, status, changed_by, note)
        VALUES (
            NEW.id,
            NEW.status,
            NULL,
            'Order status changed to ' || lower(replace(NEW.status::text, '_', ' '))
        );
    END IF;
    RETURN NEW;
END;
$function$;

CREATE TRIGGER orders_record_status_change
    AFTER UPDATE OF status ON public.orders
    FOR EACH ROW EXECUTE FUNCTION public.record_order_status_change();

COMMIT;
