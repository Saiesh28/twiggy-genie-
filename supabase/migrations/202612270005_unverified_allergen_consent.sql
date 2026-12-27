-- Permit a user-requested, audited exception only when allergen data is missing.
-- The consent is attached to the exact cart and immutable preview, then rechecked
-- inside the service-role checkout transaction.
BEGIN;

ALTER TABLE public.cart_items
    ADD COLUMN unverified_allergen_acknowledged boolean NOT NULL DEFAULT false;

ALTER TABLE public.orders
    ADD COLUMN unverified_allergen_override boolean NOT NULL DEFAULT false;

CREATE OR REPLACE FUNCTION public.place_order_for_user(
    p_user_id uuid,
    p_cart_id uuid,
    p_confirmation_id uuid,
    p_second_confirmation_id uuid,
    p_delivery_address jsonb,
    p_delivery_fee numeric,
    p_allow_unverified_allergens boolean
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
    v_confirmation_snapshot jsonb;
    v_confirmation_expires_at timestamptz;
    v_confirmation_used_at timestamptz;
    v_profile_diet public.diet_type;
    v_profile_allergens text[];
    v_unverified_dish_ids jsonb;
    v_preview_unverified_dish_ids jsonb;
    v_order_id uuid;
BEGIN
    IF auth.role() IS DISTINCT FROM 'service_role' THEN
        RAISE EXCEPTION 'Service role is required' USING ERRCODE = '42501';
    END IF;
    IF p_user_id IS NULL OR p_allow_unverified_allergens IS NULL THEN
        RAISE EXCEPTION 'User and allergen consent state are required' USING ERRCODE = '22023';
    END IF;

    SELECT c.user_id, c.status
      INTO v_cart_user_id, v_cart_status
      FROM public.carts c
     WHERE c.id = p_cart_id
     FOR UPDATE;
    IF NOT FOUND OR v_cart_user_id <> p_user_id OR v_cart_status <> 'ACTIVE' THEN
        RAISE EXCEPTION 'Cart is missing, not owned, or inactive' USING ERRCODE = '23514';
    END IF;

    SELECT oc.user_id, oc.cart_id, oc.purpose, oc.preview_snapshot, oc.expires_at, oc.used_at
      INTO v_confirmation_user_id, v_confirmation_cart_id, v_confirmation_purpose,
           v_confirmation_snapshot, v_confirmation_expires_at, v_confirmation_used_at
      FROM public.order_confirmations oc
     WHERE oc.id = p_confirmation_id
     FOR UPDATE;
    IF NOT FOUND
       OR v_confirmation_user_id <> p_user_id
       OR v_confirmation_cart_id <> p_cart_id
       OR v_confirmation_purpose <> 'PREVIEW'
       OR v_confirmation_expires_at <= clock_timestamp()
       OR v_confirmation_used_at IS NOT NULL THEN
        RAISE EXCEPTION 'Order preview is invalid, expired, or already used' USING ERRCODE = '23514';
    END IF;

    SELECT p.diet_preference, p.allergens
      INTO v_profile_diet, v_profile_allergens
      FROM public.profiles p
     WHERE p.id = p_user_id
     FOR SHARE;
    IF NOT FOUND OR v_profile_diet IS NULL THEN
        RAISE EXCEPTION 'A valid dietary profile is required' USING ERRCODE = '23514';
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

    IF EXISTS (
        SELECT 1
          FROM public.cart_items ci
          JOIN public.dishes d ON d.id = ci.dish_id
         WHERE ci.cart_id = p_cart_id
           AND (
                d.diet_type_verified IS NOT TRUE
                OR (v_profile_diet = 'veg' AND d.diet_type NOT IN ('veg', 'jain'))
                OR (v_profile_diet = 'eggetarian' AND d.diet_type NOT IN ('veg', 'jain', 'eggetarian'))
                OR (v_profile_diet = 'jain' AND (
                    d.diet_type NOT IN ('veg', 'jain')
                    OR d.jain_friendly_verified IS NOT TRUE
                    OR d.jain_friendly IS NOT TRUE
                ))
                OR (cardinality(v_profile_allergens) > 0 AND d.allergens && v_profile_allergens)
           )
    ) THEN
        RAISE EXCEPTION 'Cart contains a dish that conflicts with verified profile constraints' USING ERRCODE = '23514';
    END IF;

    SELECT COALESCE(jsonb_agg(d.id::text ORDER BY d.id), '[]'::jsonb)
      INTO v_unverified_dish_ids
      FROM public.cart_items ci
      JOIN public.dishes d ON d.id = ci.dish_id
     WHERE ci.cart_id = p_cart_id
       AND d.allergen_info_verified IS NOT TRUE;

    IF EXISTS (
        SELECT 1
          FROM public.cart_items ci
          JOIN public.dishes d ON d.id = ci.dish_id
         WHERE ci.cart_id = p_cart_id
           AND d.allergen_info_verified IS NOT TRUE
           AND ci.unverified_allergen_acknowledged IS NOT TRUE
    ) THEN
        RAISE EXCEPTION 'Unverified allergen data was not acknowledged for every dish' USING ERRCODE = '23514';
    END IF;

    v_preview_unverified_dish_ids := COALESCE(
        v_confirmation_snapshot->'unverified_allergen_dish_ids', '[]'::jsonb
    );
    IF v_unverified_dish_ids IS DISTINCT FROM v_preview_unverified_dish_ids THEN
        RAISE EXCEPTION 'Unverified allergen items differ from the reviewed preview' USING ERRCODE = '23514';
    END IF;
    IF jsonb_array_length(v_unverified_dish_ids) > 0 AND NOT p_allow_unverified_allergens THEN
        RAISE EXCEPTION 'Explicit allergen acknowledgement is required' USING ERRCODE = '23514';
    END IF;
    IF jsonb_array_length(v_unverified_dish_ids) = 0 AND p_allow_unverified_allergens THEN
        RAISE EXCEPTION 'No unverified allergen item requires acknowledgement' USING ERRCODE = '22023';
    END IF;

    v_order_id := public.place_order_for_user(
        p_user_id,
        p_cart_id,
        p_confirmation_id,
        p_second_confirmation_id,
        p_delivery_address,
        p_delivery_fee
    );

    UPDATE public.orders
       SET unverified_allergen_override = (jsonb_array_length(v_unverified_dish_ids) > 0)
     WHERE id = v_order_id AND user_id = p_user_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Placed order could not be marked for allergen audit' USING ERRCODE = '23514';
    END IF;

    RETURN v_order_id;
END;
$function$;

REVOKE ALL ON FUNCTION public.place_order_for_user(uuid, uuid, uuid, uuid, jsonb, numeric)
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.place_order_for_user(uuid, uuid, uuid, uuid, jsonb, numeric, boolean)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.place_order_for_user(uuid, uuid, uuid, uuid, jsonb, numeric, boolean)
    TO service_role;

-- Orders must use the guarded server wrapper so cart consent is checked at checkout.
REVOKE ALL ON FUNCTION public.place_order(uuid, uuid, jsonb, numeric) FROM PUBLIC, anon, authenticated;

COMMIT;