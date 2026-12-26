-- Fail closed for legacy catalogue rows until an authorized source verifies
-- dietary classification, Jain suitability, and complete allergen information.
ALTER TABLE public.dishes
    ADD COLUMN diet_type_verified boolean NOT NULL DEFAULT false,
    ADD COLUMN jain_friendly_verified boolean NOT NULL DEFAULT false,
    ADD COLUMN allergen_info_verified boolean NOT NULL DEFAULT false;
