---
agent: agent
description: "Step 13: saved rental listings (Leboncoin) to re-publish later, with photo selection and publication history"
---
Follow `.github/copilot-instructions.md`. This is step 13: listings. Steps 1-12 are in place.

Context: when a tenant leaves I re-post the apartment on Leboncoin. I want to save exactly what I put in the ad
(text, price, criteria, photo order) so I can re-publish the same ad later with small changes. The app NEVER posts
anywhere, never scrapes and never calls any external service: it prepares the content and I publish manually.

Tasks:
1. Migration + models:
   - `Listing(id, property_id, platform default 'leboncoin', name (internal label), title, description,
     rent_cents, charges_cents, charges_included bool, deposit_cents, agency_fees_cents nullable, furnished bool,
     surface_m2, rooms_count, bedrooms_count, floor, energy_class, ges_class, available_from nullable,
     public_location (what the ad shows: city/postcode text), attributes (JSON text of extra platform-specific
     key/value pairs), status: draft|online|closed, based_on_id nullable (copy of a previous listing), notes,
     created_by, created_at, updated_at)`.
   - `ListingPhoto(id, listing_id, photo_id, sort_order)` (links to existing Photo rows, never copies).
   - `ListingPublication(id, listing_id, published_on, ended_on nullable, external_url, rent_cents_at_publication,
     outcome: none|rented|withdrawn|expired, contacts_count nullable, notes)`.
2. `app/data/listing_platforms.toml`: per platform, the limits and the criteria list (title max length, description
   max length, max photos, list of attribute names). Defaults for leboncoin: title 70, description 4000, photos 10.
   Mark them in the file as "to verify on the platform". Everything reads from this file, no hardcoded limits.
3. `services/listings.py`, plain functions:
   - `create_from_property(property_id)`: prefill from the property (surface, floor, address -> public location,
     is_furnished), the current tenant rent/charges/deposit when present, DPE/GES from KeyInfo when a label matches
     (normalized "dpe", "ges"; the user confirms), and the cover/gallery photos ordered by room.
   - `description_from_template(listing)`: fills a French text template (editable in the TOML file) with
     `{placeholders}` replaced by simple string substitution (unknown placeholders left untouched); in a furnished
     listing, include the furniture list from the step 11 inventory (grouped by room, quantities), editable afterwards.
   - `duplicate(listing_id)` ("Republier"): new draft with `based_on_id`, same text/photos, empty publication history.
   - `readiness(listing)`: checklist (title and description within limits, price set, minimum photos, energy class
     filled, available_from set) with warnings, never blocking.
   - Publication helpers: mark online (creates a publication with the current rent snapshot), close with outcome.
   - Photo ZIP: ordered photos named `01.jpg`, `02.jpg`..., display versions (1600 px) by default or originals by
     choice, streamed with `ZIP_STORED`.
4. UI (French, HTMX, mobile-friendly):
   - Property page block "Annonces": cards (name, platform, status badge, rent, days online, photo count) and
     "Nouvelle annonce" / "Dupliquer".
   - Listing editor: fields grouped like the platform form, live character counters against the limits, photo picker
     over the property's photos (reorder by drag or up/down buttons, cover first, limit warning), inventory insertion
     button for furnished listings.
   - "Mode publication": a clean page with each field in a large block and a "Copier" button (clipboard API with a
     textarea fallback), the ordered photo list with per-photo download and the ZIP button, and a checkbox list to
     tick fields as I paste them.
   - Publication history: dates, rent at the time, outcome, contacts count, external URL; a small comparison of the
     rents of past publications.
   - Unified text export (copy-all plain text) for archiving.
5. Optional integration only if cheap: when closing a listing with outcome "rented", offer a link to create the
   tenant (do not create anything automatically).
6. Tests: prefill from property/tenant/key infos, template placeholders (unknown left untouched), limits from the
   TOML file, duplicate/republish, readiness checks, photo ordering and ZIP naming, publication snapshot rent in
   integer cents, links never copy photos, query count of the listing page constant.

Acceptance criteria:
- I can build the Leboncoin ad for the apartment from the property data, reorder photos, copy each field into
  Leboncoin and download the ordered photos as a ZIP.
- A year later, "Republier" gives me the same ad as a draft where I only change the price and the date.
- No network call is made by the app for listings (verify and state it).