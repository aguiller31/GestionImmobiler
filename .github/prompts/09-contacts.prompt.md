---
agent: agent
description: "Step 9: contacts (people & organizations) linked to properties, loan applications and the documents they appear in"
---
Follow `.github/copilot-instructions.md`. This is step 9: contacts. Steps 1-8 are in place
(the text index from step 8 enables suggestions, see task 7).

Goal: one card per person or organization found in the documents (notary, seller, buyer, tenants and former
tenants, syndic, insurer, banks, broker, agency, contractors, diagnosticians, parking manager...). Created manually
here; step 10 also creates them from AI JSON. Each card shows the files in which the contact appears.

Tasks:
1. Models + migration:
   - `Contact(id, kind: person|organization, display_name, first_name, last_name, organization_name, email, phone,
     address, notes, created_by, created_at)`.
   - `ContactAlias(id, contact_id, alias, alias_norm)` (name variants such as "RENDIER", "M. Rendier").
   - `ContactProperty(id, contact_id, property_id, role, start_date, end_date, notes)`; roles: notary, seller, buyer,
     tenant, former_tenant, syndic, insurer, bank, broker, agency, contractor, diagnostician, parking_manager,
     utility, family, other. Several roles per property and different roles per property are allowed.
   - `DocumentContact(id, document_id, contact_id, role nullable, status: confirmed|suggested|rejected,
     source: manual|ai_import|text_match, page_hint, note)`; unique (document_id, contact_id, role).
   - Add nullable `contact_id` to `Tenant` and nullable `bank_contact_id` to `LoanApplication`.
2. Visibility: a user sees a contact if it is linked to a property they belong to, or if they created it.
3. `services/contacts.py` as plain functions reused by step 10: `find_candidates(name, email, phone)`,
   `create_contact`, `add_alias`, `link_property`, `link_document(source, status)`, `merge_contacts(keep_id, drop_id)`.
   Matching order: normalized email, then phone (digits only), then normalized full name or alias. Ambiguity is
   returned as candidates, never auto-merged.
4. Pages (French, HTMX, light):
   - Contacts list: search (name, alias, email, phone), filter by role and property, document count badge, quick add.
   - Contact page: identity (inline edit), aliases, roles per property with dates, and the main section
     "Apparaît dans": documents grouped by property then by folder path, each row with display name, category,
     date, role in the document, source badge (manual / IA / suggéré), lock badge if sensitive, preview/download,
     unlink; loan applications the document belongs to are shown as chips. Suggested rows have Confirm / Reject;
     rejections are stored and never suggested again.
   - Merge duplicates: choose the contact to keep; move all links, aliases, tenant and application references; keep
     the dropped name as an alias; confirmation step.
   - Document view: "Personnes" panel with chips, autocomplete to link an existing contact with a role, and inline
     "create contact".
   - Property page: "Contacts" block by role with `tel:` and `mailto:` links. Tenant form and loan application form
     can pick or create the linked contact. Emergency sheet (step 3) lists syndic, insurer, parking_manager, utility,
     contractor contacts with phone numbers.
5. `scripts/seed_contacts.py` reading a simple TOML list (name, kind, role, property key, aliases) so the obvious
   contacts are created in one go: agency Orpi, the notary office, banks (Casden, Caisse d'Epargne, BoursoBank, Crédit
   Mutuel, LCL) linked to their loan application, the seller Rendier, tenants Thibault Leroux and Lucas Tisné
   (verify who is a former tenant), and the family members appearing in the points-transfer forms (role family).
   Provide an example file with placeholders; nothing is created automatically from file names.
6. Roles must stay consistent with the document folders: the contact page offers a one-click "Lier aux documents du
   dossier…" to link a contact to all documents of a chosen folder or loan application (status confirmed, source manual).
7. Suggestions from the text index (only if the step 8 index is enabled; otherwise hide the feature): "Chercher dans
   les documents" button on a contact page, FTS5 phrase query per name and alias, restricted to visible properties,
   creating `suggested` rows (skip existing and rejected pairs), cap per query (e.g. 200), strictly on demand, report
   the scan duration. Sensitive documents are not indexed, so they never appear in suggestions.
8. Tests: matching rules and ambiguity, alias normalization, per-user visibility, merge (no lost link, no duplicate
   DocumentContact), reject-then-rescan keeps the rejection, tenant and application links, folder bulk link,
   emergency sheet content.

Acceptance criteria:
- From a contact page I open every document where the contact appears, and from a document I see its contacts.
- Merging never loses a link nor creates duplicates. No scan happens unless I click; the scan on a few thousand
  indexed documents takes well under a second (report it).
- No N+1 queries on the contacts list and the contact page.