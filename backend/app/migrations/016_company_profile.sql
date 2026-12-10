-- Company profile: region and currency, contact details, brand colour, tagline and logo.
--
-- Everything but the region is optional and can be filled in later from Edit company. These are details about the
-- company itself, not hiring records, so the table stays outside row-level security like the rest of `companies`.
-- The logo is kept here (2 MB at most) and is only ever served as an image, to the super admin and to the
-- company's own people.

ALTER TABLE companies
    ADD COLUMN region          TEXT NOT NULL DEFAULT 'AE' CHECK (region ~ '^[A-Z]{2}$'),
    ADD COLUMN currency        TEXT NOT NULL DEFAULT 'AED' CHECK (currency ~ '^[A-Z]{3}$'),
    ADD COLUMN legal_name      TEXT CHECK (length(legal_name) BETWEEN 1 AND 200),
    ADD COLUMN website         TEXT CHECK (length(website) BETWEEN 1 AND 300 AND website ~ '^https?://'),
    ADD COLUMN support_email   TEXT CHECK (length(support_email) BETWEEN 3 AND 200),
    ADD COLUMN support_phone   TEXT CHECK (length(support_phone) BETWEEN 1 AND 40),
    ADD COLUMN office_address  TEXT CHECK (length(office_address) BETWEEN 1 AND 300),
    ADD COLUMN vat_number      TEXT CHECK (length(vat_number) BETWEEN 1 AND 40),
    ADD COLUMN brand_color     TEXT CHECK (brand_color ~ '^#[0-9a-f]{6}$'),
    ADD COLUMN tagline         TEXT CHECK (length(tagline) BETWEEN 1 AND 160),
    ADD COLUMN logo            BYTEA CHECK (octet_length(logo) BETWEEN 1 AND 2097152),
    ADD COLUMN logo_type       TEXT CHECK (logo_type IN ('image/png', 'image/jpeg', 'image/webp', 'image/svg+xml')),
    ADD COLUMN logo_updated_at TIMESTAMPTZ,
    ADD CONSTRAINT companies_logo_complete CHECK ((logo IS NULL) = (logo_type IS NULL)
                                                  AND (logo IS NULL) = (logo_updated_at IS NULL));
