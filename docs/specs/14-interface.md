# 14 — Interface

Scope: page rendering and guidance, navigation, search fields, first run, and browser-level checks
(layout on desktop and phone, themes, accessibility basics). Browser tests live in `tests/e2e/` and
run with `E2E=1` (Playwright with Chromium).

## Navigation and pages

### UI-001 Pages render with guidance

**Statement.** Every main page SHALL render for a user with data and SHALL show guidance when it is
empty (« Premiers pas », drop zone, « Aucun document ici », « Votre inventaire est vide », ...).

**Verified by:**
- `tests/test_ui_pages.py::test_reworked_pages_render_with_guidance`

### UI-002 First run

**Statement.** On a fresh installation the dashboard SHALL ask for the first user's first name,
then show the getting-started guide. The guide SHALL follow the data (property created, documents,
tenant, ...) and SHALL be computed in one query.

**Verified by:**
- `tests/test_onboarding.py::test_first_run_dashboard_offers_user_creation_then_the_guide`
- `tests/test_onboarding.py::test_getting_started_follows_the_data_in_one_query`

### UI-003 Sidebar and dashboard counters

**Statement.** The sidebar « Mes biens » SHALL list the user's active properties. The dashboard SHALL
count rented properties as those with a current lease, not all properties.

**Verified by:**
- `tests/test_search_zones.py::test_sidebar_lists_active_properties`
- `tests/test_search_zones.py::test_dashboard_counts_rented_properties_not_properties`

### UI-004 Search fields accept empty parameters

**Statement.** Every search and filter form SHALL accept empty query parameters (as sent by a
browser) and SHALL use the defaults instead of answering 422.

**Verified by:**
- `tests/test_search_zones.py::test_empty_query_parameters_use_defaults`

## Browser checks

### UI-010 Every page loads cleanly

**Statement.** Every page reachable from the demo data, including each property tab, SHALL load
without HTTP error, JavaScript error or console error, and SHALL meet basic accessibility checks:
a page language, a main heading (`h1`), alternative text on images, an accessible name on every
visible link and button, and a label on every visible form field.

**Verified by:**
- `tests/e2e/test_pages.py::test_pages_desktop`

### UI-011 Phone layout

**Statement.** On a phone-sized screen every page SHALL fit the width without horizontal scrolling.

**Verified by:**
- `tests/e2e/test_pages.py::test_pages_phone_fit_the_screen`

### UI-012 Themes

**Statement.** The interface SHALL render in light and dark colour schemes, following the system
preference by default. A « Thème » button in the menu SHALL switch between automatic, dark and
light, remembered on the device and applied before the first paint. The dark theme SHALL use its
own colour steps (surfaces, text, accent, status colours), not an inversion.

**Verified by:**
- `tests/e2e/test_pages.py::test_dashboard_renders_in_both_themes`
- `tests/test_ui_pages.py::test_every_page_offers_the_theme_button_and_dark_tokens`

### UI-013 Global search

**Statement.** The search box SHALL search documents, contacts and properties and show the results.
A quick search SHALL open from any page with Ctrl+K (⌘ K) or « / », or from the search box: as
the user types it SHALL list matching pages, properties, the user's own contacts and documents,
ignoring case and accents; arrows choose a result, Enter opens it, and the full text search stays
one choice away.

**Verified by:**
- `tests/e2e/test_pages.py::test_search`
- `tests/test_ui_pages.py::test_quick_search_finds_pages_properties_and_own_contacts`

### UI-014 End-to-end flow: entity

**Statement.** A user SHALL be able, in the browser, to create a landlord entity and assign a property
to it from the property page; the property SHALL then show « Détenu par » with a link to the entity.

**Verified by:**
- `tests/e2e/test_pages.py::test_create_entity_and_assign_property`

### UI-015 Tenant portal layout

**Statement.** The tenant portal SHALL load cleanly and use the page width (main content wider than
600 px on desktop) with its receipts section.

**Verified by:**
- `tests/e2e/test_pages.py::test_tenant_portal_uses_the_page_width`

### UI-016 Drawings for properties without photo

**Statement.** A property without photo SHALL show on the dashboard a drawing of its kind: block of
flats, house (a name or notes with « maison », « villa », « pavillon »…), open parking space with
its bay number, closed box, cellar, other premises. Drawings SHALL vary from one property to
another (colours, floors, roof, cars…), stay the same for a property, be built on the server
without any image file and never contain text typed by a user.

**Verified by:**
- `tests/test_illustrations.py::test_property_drawing_follows_the_kind`
- `tests/test_illustrations.py::test_property_drawings_vary_and_never_hold_user_text`

### UI-017 Readable errors

**Statement.** When a classic form or a link is refused (invalid or missing value, missing page,
no access), the browser SHALL show a page in French with the reason, a « Retour » button that
keeps what was typed and a link to the home page, never raw JSON. HTMX requests and the API SHALL
keep their JSON answer with a French `detail`, shown by the interface in a message. A technical
message raised by Python (an invalid number or date passed on as is) SHALL be replaced by a plain
French sentence.

**Verified by:**
- `tests/test_ui_pages.py::test_classic_form_errors_show_a_readable_page_and_htmx_keeps_json`
- `tests/test_ui_pages.py::test_python_error_messages_never_reach_the_user`

### UI-018 Demo data built through the application

**Statement.** `app/demo_seed.py` SHALL create the demo data (five fictitious properties,
tenants, a flat-share, short stays, documents with indexed text, letters, a finalized inspection,
a co-owner, a tenant space…) by calling the application's own routes in-process, without any
test-only dependency (httpx is not installed on the Raspberry Pi). It SHALL be kept apart from the
user's data (`DEMO_DIR`, by default `<data dir>/demo`, which backups do not include; `demo-data/`
for `python -m scripts.demo`), rebuilt when it was made in an earlier month, and served with
`DEMO_MODE=1`. The demo process SHALL receive only a whitelist of environment variables, so it never
sees the real application's secrets.

**Verified by:**
- `tests/test_demo.py::test_seed_runs_without_httpx_and_every_tour_step_opens`
- `tests/test_demo.py::test_demo_process_gets_only_whitelisted_environment`

### UI-019 Demo mode sends nothing

**Statement.** With `DEMO_MODE=1`, the application SHALL NOT reach another server: sending or
drafting e-mails, reading the mailbox, Nextcloud (CalDAV, CardDAV), push notifications, webhooks
and the self-update SHALL be refused with a French message saying so (webhooks are recorded as
« Non envoyé (mode démo) »), and no background job that talks to the network SHALL start. Passwords
SHALL NOT be set, so no visitor can lock the others out.

**Verified by:**
- `tests/test_demo.py::test_demo_mode_sends_nothing_and_keeps_passwords`
- `tests/test_demo.py::test_demo_banner_tour_page_and_sample_statement`

### UI-020 Guided tour and reset

**Statement.** In demo mode every page SHALL show a banner (fictitious data, nothing sent) with
links to the guided tour and to « Réinitialiser ». `/demo` SHALL list the tour's chapters and
steps, whose links are found from the demo's names; a step whose page no longer exists SHALL be
left out. Once started, a bar on every page (tenant space included) SHALL give the step, its
explanation and the previous / next steps. `/demo/releve-exemple.csv` SHALL give a bank statement
matching the demo's rents. « Réinitialiser » and every start of the server SHALL restore the
pristine copy (`<data dir>.pristine`). Outside demo mode these pages SHALL NOT exist.

**Verified by:**
- `tests/test_demo.py::test_demo_banner_tour_page_and_sample_statement`
- `tests/test_demo.py::test_restore_puts_back_the_pristine_copy`
- `tests/test_demo.py::test_demo_pages_do_not_exist_outside_demo_mode`
- `tests/test_demo.py::test_seed_runs_without_httpx_and_every_tour_step_opens`

### UI-021 Demo from the sign-in page

**Statement.** With `DEMO_ENABLED` (on by default), the sign-in page SHALL offer « Découvrir la
démo ». The application SHALL build the demo data in the background after start-up, start the demo
server (a separate process on 127.0.0.1) at the first visit, show a waiting page meanwhile, and
stop it after `DEMO_IDLE_MIN` minutes without a request; each start SHALL begin again from the
original data. A visiting browser's requests SHALL be forwarded to the demo at the same address:
only the demo's own cookies (stored with a `demo__` prefix) SHALL reach it, never the real
session. « Quitter la démo » SHALL forget every demo cookie and return to the sign-in page. A page
asked while the demo is stopped SHALL go through the waiting page and come back. With
`DEMO_ENABLED=0` none of this SHALL exist.

**Verified by:**
- `tests/test_demo.py::test_sign_in_page_offers_the_demo_only_when_enabled`
- `tests/test_demo.py::test_try_waits_while_preparing_then_enters_the_demo`
- `tests/test_demo.py::test_leaving_the_demo_forgets_every_demo_cookie`
- `tests/test_demo.py::test_proxy_isolates_cookies_and_restarts_a_stopped_demo`
- `tests/test_demo.py::test_demo_host_builds_starts_and_restarts_from_the_original_data`

### UI-022 Searchable pickers

**Statement.** Where a document or a contact is chosen from a list, the list SHALL be a search
field that filters the choices as one types (accents and case ignored), usable with the keyboard
(↑ ↓ Entrée Échap) and the mouse, while the form still sends the same value. A required field
SHALL not offer an empty choice. A contact page SHALL offer « Lier un document »: the choices come
from a search over the user's documents (`GET /documents/picker?q=`, at most 30, other users'
documents never listed), and linking also links the contact to the document's property.

**Verified by:**
- `tests/test_contacts.py::test_link_one_document_from_the_contact_page_with_a_searchable_picker`

### UI-023 Built-in help

**Statement.** Every page SHALL offer an « Aide » button (and the « ? » key) that opens a side panel
explaining the current page, chosen from its address (`GET /help?path=`), with links to the help of
the other pages. While the panel is open, the main elements of the page carrying help SHALL show a
small « ? » whose explanation appears on hover, focus or touch. Échap closes the panel; whether it is
open is remembered on the device. The panel needs no other data than the page address.

**Verified by:**
- `tests/test_ui_pages.py::test_built_in_help_panel_follows_the_page_and_marks_elements`

### UI-024 Home pages as apps

**Statement.** The main home page SHALL present the main areas (Mes biens, Documents, Agenda,
Finances, Contacts, Courriers, and Appels when a calls folder is set) and the tools (Utilisateurs
for the administrator only) as tiles. Each property page SHALL open on an « Accueil » part, first
in its tab bar, with one tile per area of the property, following its kind (no Inventaire for a
parking space, Locations courtes only for short stays). Each tile SHALL open its area (a part of
the property page is shown in place), give a one-line summary and, where it applies, a live status
read in one query per page; its « ? » button, and hovering it with a mouse, SHALL show a detailed
help tied to the tile for assistive technologies. Every tile SHALL lead to an existing page.

**Verified by:**
- `tests/test_launcher.py::test_property_home_shows_every_area_as_a_tile_with_help_and_status`
- `tests/test_launcher.py::test_property_tiles_follow_the_kind_of_property`
- `tests/test_launcher.py::test_main_home_shows_main_areas_and_tools_as_tiles`
- `tests/test_launcher.py::test_every_tile_leads_to_an_existing_page`
