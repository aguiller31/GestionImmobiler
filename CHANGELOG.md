# Changelog

Releases follow [semantic versioning](https://semver.org/). The running version is shown at the
bottom of the sidebar and on « État du service » (`/status`); it comes from `app/__init__.py`
unless `APP_VERSION` is set in `.env`.

## Unreleased

Database migrations 33 to 51 run by themselves at start-up; take a backup before upgrading. The
new `letters`, `template_shares`, `bank_accounts`, `checklists`, `checklist_runs` and `contact_document_rules` tables are created
at start-up too.

### Signature
- The signature printed on generated documents is now preceded by « Lu et approuvé ».
- Each signed document (receipts, reminders, revision letters, letters, leases, amendments, lease
  file, deposit statement, end-of-lease protocol, charges statement) has a box « Avec ma
  signature »: untick it to produce the document without the signature, also for the e-mail
  drafts that attach it. The choice is remembered on the device for each kind of document
  (PROP-012, migration 51).

### End of a lease
- « Départ du locataire » prepares a « Protocole de fin de location » signed by both parties: early
  end by mutual consent before the end of the notice, keys, badges and remotes handed back, last
  month in proportion to its days with the refund of what was overpaid, deposit returned, total
  paid and an optional « solde de tout compte ». It can record the end on the lease and save an
  e-mail draft with the PDF (TEN-033).
- The deposit statement of a parking space or a cellar rented on its own no longer shows the
  deadlines and late-return increase of the 1989 law, which do not apply to it.

### Home pages
- « Accueil » presents every area of the application as an app tile with what it is for, a live
  status (documents, deadlines in 30 days, late rents…) and a detailed help in a popover (« ? » or
  hovering). Each property opens on its own « Accueil » with one tile per tab (Aperçu, À faire,
  Échanges, Documents, Photos, Finances, Contrats, Inventaire, États des lieux, Candidats…),
  adapted to its kind; the tab bar and the sidebar stay (UI-024).

### Finances and charges
- A tenant who arrived late in the year (in December) need not be asked for a regularisation of a
  few weeks: « Reporter sur l’année suivante » leaves the lease's first year to the next one, whose
  statement then covers both periods, each prorated on its own expenses. The law asks for a yearly
  regularisation without a set date and allows three years to claim charges (RENT-033, migration 48).
- « Frais de notaire » in the property's general information, as an amount (15 000) or a percentage
  of the price (7,5 %). They are added to the price for the gross and net yields and for the LMNP
  depreciation of the building (FIN-006, migration 49).
- « Finances » has two views. « Vue fiscale » (as before) now says why only the loan interest,
  insurance and fees are expenses: they are deductible, the capital repaid is not a charge.
  « Finances réelles » shows the money that came in and went out: receipts, expenses paid and
  everything paid to the lender (capital, interest, insurance, fees), with the cash flow per
  property and per month; recorded interest is not counted twice (FIN-007).
- Not every invoice is deductible: each expense has a « Part déductible des impôts » (100, 50, 0 %
  or any rate), automatic by default from its category and the property's regime (unfurnished:
  works, property tax, insurance, condo fees, interest 100 %, recoverable charges and « Autre »
  0 %; furnished LMNP: 100 %). The expenses table shows it, and the tax return counts only that
  share (TAX-005, migration 50).

### Your own templates (« Mes modèles »)
- A new page sets, per user, the lease's suggestions (hide built-in ones, add your own, own clauses
  included), the optional clauses offered and ticked by default, each letter's defaults, the wording
  items it offers and your own phrases inserted before the signature (LTR-013, migration 44).
- Texts take variables and conditions: `{prénom}`, `{statut}`, `{statut_locataire}`, `{loyer}`,
  `{si garant}…{sinon}…{fin}`, `contient`, `et`/`ou`… in your own message, phrases, retouched
  letters and lease clauses; mistakes are refused with the line (LTR-014).
- Each kind of letter can have renamed, hidden and own choices (a tone « Amical »), own options
  (tick box, list, text) and your own e-mail message, with a list of variables to click and a
  preview for a chosen recipient (LTR-015).
- Own optional lease clauses: a name (tick box of the lease form), the text printed when ticked, with
  variables and conditions, and ticked or not for a new lease (LTR-016).
- « Mes modèles » ends with a full guide to variables and conditions, with every variable, an
  example, a condition to test it, complete examples and the error messages; conditions now compare
  dates (`{si date_debut < 01/01/2027}`) and amounts (`{si loyer = 528,17 €}`) correctly (LTR-017).
- Mark a template element obsolete (an optional clause, a suggestion, your own clause or phrase): it
  stays offered and printed, but is flagged « obsolète » in the lease form and the letter editor,
  with a notice listing those ticked, to review them (LTR-018).
- Share your templates with another user or all of them (« Partager » in « Mes modèles »): they add
  them to theirs, replace theirs or ignore them; a copy is sent, nothing about your properties
  (LTR-019).
- The documents asked of candidates can depend on their case: end a line with `[si étudiant]`,
  `[si Visale]`, `[si sans garant]`… (LET-017).

### Bank accounts (RIB)
- Several IBANs per user in « Mes réglages », each with the RIB document of the bank; one is the
  default. Choose one in the e-mails of a letter (proposal: the default ticked), the lease's draft,
  dossier and annexes after signing, and the new charges regularisation e-mail: the details are
  written before the signature and the RIB attached. Rent notices and reminders give the default
  account (RENT-032).

### Letters
- The end of a parking or cellar contract can be « 1 mois après réception » (8 or 15 days, 1 to 6
  months) instead of a date: the letter writes the delay after the registered letter, hand delivery
  or service, and the date is estimated for the checks and the exit task (LTR-020).

### Paper inspection report
- New layout « Bailleur, locataire, constat final »: the landlord's condition from the inventory,
  a tenant column filled only in case of disagreement, a final finding, with quantity,
  observations and room notes kept (INS-018).
- The paper report's header now has the landlord, a representative line and, on exit, the
  tenant's new address and the entry report's date (décret n° 2016-382); printed tables no longer
  show their headings at the bottom of the PDF.

### Built-in help
- An « Aide » button on every page (or the « ? » key) opens a side panel explaining the page, with
  the help of the other pages; small « ? » next to the main elements explain them on hover or touch.

### Signed lease and annexes by e-mail
- « Dossier du bail »: an annex can be set to « Transmise par e-mail après la signature »; it is left
  out of the PDF and listed apart on the contents page.
- « Envoi après la signature » prepares one e-mail draft to the tenant, the co-tenants and the
  guarantors (each untickable, other addresses allowed) with the scanned signed lease, each
  guarantor's signed deed, the annexes sent by e-mail and any other document of the property,
  each file found by itself and changeable; choices and message are kept (TEN-028).
- The same e-mail can carry the inventory printed by the application with its photos, cropped and
  drawn on as in the inventory (TEN-029).
- « Liste des charges récupérables » is printed by the application: the annex of the décret
  n° 87-713 word for word, with a summary of its articles 2 and 3, headed with the property and the
  tenant. The lease file and the e-mail after the signing use it when no file of the property is
  found for it; « Aperçu » shows it (TEN-052).
- « Personnaliser la liste des charges récupérables », below the lease file: leave out the sections
  without object for the home (named as not reproduced), hide the notes on articles 2 and 3, add a
  précision; nothing can be added to the decree's limitative list (TEN-053).
- « Envoi après la signature »: « Télécharger en zip » downloads the ticked files in one zip;
  « Joindre un seul fichier zip à l’e-mail » attaches one zip; « Compresser les documents » makes
  scans and photos lighter first (pypdf and Pillow, already required). Both choices are kept
  (TEN-054).

### Agenda
- « Mes listes »: what to do and bring on the day of a lease signing, an entry or exit inspection, a
  visit, works or a general assembly (pen, keys, lease copies, meter readings…). Each user rewrites
  their own lists. Agenda entries get the list of their kind or title (another one or none can be
  chosen), ticked right on the agenda and the dashboard. The agenda now shows coming candidate
  visits and move-in days. Reminders the day before and on the day: morning phone notification,
  and two alarms with the list in the `.ics` export and Nextcloud (FIN-033).
- Candidates: the agenda reminds to answer a candidate after a number of days without news from
  you (7 by default, set on the candidates page, 0 for none), and once a candidate is retained, to
  send a refusal to the others still waiting (LET-023).
- Events take a start and end time, a place and the people taking part; tasks take a time, a
  place, people and notes, and can now be edited (pencil). The details show in the lists and the
  agenda, and the calendar export and Nextcloud get timed appointments with their place.

### Documents
- An action on a document (move, mark sensitive, bulk action, folder change, saved change) and
  « Retour aux documents » on a preview go back to the list with its search and filters, instead
  of the unfiltered list (DOC-044).
- After an upload the list shows the documents just imported, alone, with their suggestions; an
  edit of one keeps the others listed, until « Voir tous les documents » (DOC-045).
- A document added without a date takes its import date, greyed with « Date d’import » in the
  lists, and gets it back when its date is emptied; a JSON import that fills empty values and the
  finances still treat it as undated (DOC-046, migration 46 dates the existing ones).
- On a contact page, « Lier en une fois les documents d'une recherche » replaces the link by
  folder: the search of the Documents page (property, folder with its subfolders, words,
  category, tag, name, type, dates) links every document found; « Voir ces documents » shows them
  first. The page of all documents also takes a folder (CON-011).
- Saved searches on a contact: « Garder cette recherche » links the documents added or changed
  later that the search finds; several per contact, listed with « Voir » and « Ne plus lier »
  (CON-012). New table `contact_document_rules`, created at start-up.
- A contact has a gender (Femme, Homme, Autre, Non renseigné): letters, rent e-mails, the revision
  letter, the lease and the surety deed say « Madame Martin », « Monsieur, », « née »…, and keep
  « Madame, Monsieur » when it is not known; variables `{civilité}`, `{nom_civilité}`, `{genre}`
  (CON-013, migration 47).
- A document's name opens its preview page instead of downloading it; « Télécharger » stays in the
  actions and on the preview page. Files the browser cannot show (Word, CSV…) get the same page
  with a message instead of an error.
- The file type takes less room: a small file icon (red for PDF, the extension in its tooltip) or a
  small thumbnail for pictures, and the row actions are compact icon buttons, so the list no longer
  scrolls sideways.
- Filter each column of the document tables: name, file type, category, date range, tag,
  property, supplier and amount range; a click on a column title sorts by it (twice: reversed).
- Picking a document is a search field everywhere a document is chosen (lease file annexes, files
  sent after signing, diagnostics, contracts, inventory items, exchanges…): type a few letters,
  then the arrows and Entrée. The same picker serves the contact lists. A contact page gains
  « Lier un document », which searches all your documents.

### Demo mode
- `python -m scripts.demo` starts the application with five fictitious lets and a guided tour
  (`/demo`, 26 steps, a bar on every page). Nothing leaves the demo (e-mail, Nextcloud,
  notifications, webhooks and updates are refused with a message), and « Réinitialiser » or a
  restart restores the original data. The demo data is built through the application without
  test dependencies, so it also runs on the Raspberry Pi (UI-018 to UI-020).
- « Découvrir la démo » on the sign-in page: the application builds the demo data in the
  background, starts the demo server at the first visit (a separate process with its own data and
  none of your secrets, served at the same address), and stops it after `DEMO_IDLE_MIN` minutes
  without a visit. « Quitter la démo » goes back to the sign-in page. `DEMO_ENABLED=0` removes it
  (UI-021).
- The demo data adds a flat let by the night, a flat-share, a co-owner, letters, a finalized
  check-in report, an online listing, done tasks and a report from the tenant space.

### Bug fixes
- A guarantor edited on « Locataires et historique » did not change its contact card, nor the card
  the guarantor; a tenant renamed on the lease kept its old name on the contact. The card is now
  the reference, both ways (CON-014).
- « Scanner maintenant » no longer fails as a whole (« Échec du scan : division by zero ») because
  of one unreadable file: a damaged or zero-sized picture is listed with its path and reason, and
  every other file is imported. A picture document whose thumbnail cannot be made is kept without it.
- Finalizing a check-in/out report from the fill page no longer ends in an error.
- « Marquer comme sensible » in a document's menu works again: the route shadowed the function
  it called, so the flag never changed.
- A property's JSON export no longer fails when a candidate or a guarantor is among its contacts.
- A refused form or a missing page now shows a page in French with the reason and a « Retour »
  button that keeps what was typed, instead of raw JSON (UI-017).
- Technical Python messages (« invalid literal for int() », « day is out of range ») no longer
  reach the user: an empty PDF choice for a paper report, an empty quantity, an empty destination
  room or a wrong publication date now get a clear French message.
- « Appels »: the file field has a label; « Bibliothèque de fichiers »: no more duplicated
  identifier around the scan status. The browser tests now cover every settings page (the old
  list had three wrong addresses).
- Listings: a new description no longer shows « · pièce(s) · chambre(s) » or « Disponible le . »
  when a value is missing, and writes « 28 m² » rather than « 28.0 »; the publication page and the
  text export show French numbers and dates, and « Copier » no longer copies leading spaces.
- « Importer des données »: the history shows the property's name, « Tout » and « 3 changements »
  instead of an id, « bundle », « applied » and « changement(s) »; an undone import is marked
  « annulé ». Listing readiness reads « Au moins 1 photo ».
- Messages with a count (imports, calendar sync, monitoring, digests, merges, lease occupants…)
  agree with it instead of writing « (s) ».
- The unused `/docs` and `/redoc` pages, which loaded Swagger from a CDN, are turned off; nothing
  is loaded from another site any more (PLAT-040).

### Electronic check-in/out report
- « Signer » on a finalized report: the landlord and the tenants sign on the screen with a finger;
  each signature keeps the report's content fingerprint, and reopening the report deletes them.
- Or send the tenant a personal link (14 days, used once): they read the report with its photos
  and sign from home; the landlord is notified.
- The signed PDF is filed in the documents, sent by e-mail on request and shown in the tenant's
  portal. For an entry report the tenant can ask to complete it within 10 days (first month of the
  heating period for the heating); each request is added to the PDF and becomes a task
  (INS-010, INS-011). New tables `inspection_signatures`, `inspection_signing_links` and
  `inspection_remarks` are created at start-up.

### Lease file with its annexes
- « Bail et avenants » › « Dossier du bail »: the lease to sign and the files of the ticked
  annexes (diagnostics, notice, entry report, inventory, guarantor's deed…) in one PDF with a
  contents page and bookmarks. The files are found by themselves (diagnostic link, signed entry
  report, document name) and can be changed; scans in JPEG or PNG become pages. Download it, save
  it in the documents or attach it to an e-mail draft to the tenant (TEN-027).

### Paper check-in/out report
- « États des lieux » › « Imprimer un état des lieux à remplir à la main »: a sheet with the
  inventory's rooms, items and quantities, a box to tick per condition, an observations column,
  free lines, room notes, meters, keys and signatures. Floor, walls, ceiling, doors, windows and
  sockets are added to each room unless the inventory already lists them (INS-009).

### A long inventory no longer lags
- With hundreds of items and photos the inventory page was very slow, above all on a phone (on a
  test home of 200 items and 250 photos: 1.8 MB of page, 26 000 elements, 6.5 s to open on a slow
  phone). Each item is now a single read-only line — name, quantity, category, condition, photos,
  camera and gallery buttons — and a tap on its name opens a panel with everything else. The same
  page is now 0.46 MB, 7 000 elements and opens in 1.1 s. Rooms off screen are not laid out.
- On a phone each item is a card line, with no sideways scrolling. The condition is a coloured tag
  and is chosen in the panel with large buttons.
- Saving an item redraws its line only, with the totals. The room's actions are under « Gérer la
  pièce ». The « Rechercher un justificatif » filter is gone: the panel lists the documents.

### Check-in/out reports: light to fill, inventory photos reused
- A long report no longer lags either (200 elements: 12 000 elements and 2.2 s on a slow phone,
  now 2 600 and 0.6 s). Each element is a light card: name, six condition buttons, « Vérifié »,
  photos, camera and « Détails ». The first two rooms come with the page, the others load as you
  scroll.
- « Détails » opens the element's panel: quantity, comment, its photos (« Retirer » keeps the
  photo in the gallery), a problem to record, and the photos of the inventory — of the item,
  then of the other items of the room. Tap one to see it large and « Utiliser » to add it to the
  report instead of taking the same photo again.
- Fixed: a photo added to an element, a room or a meter could insert a copy of the whole page
  into the list of photos; now only that list is redrawn. The progress bar could read
  « True/200 » instead of « 1/200 ».

### Inventory photos: zoom, crop and draw
- A photo of an inventory item opens in an editor: zoom, crop, and draw freehand on it (colours,
  widths, undo) to show a scratch or a stain. It works from the gallery too, before linking the
  photo. Only a few numbers are stored: the original file stays as it is and no copy is made.
  At 100 % the whole photo fits the window (tall photos included), and it zooms out to 50 %.
- In the printed inventory with photos, a photo shared by several items (same crop and drawing)
  is printed once, with the list of its items.
- The « Galerie » window of an inventory item works on a phone. It used to open half off screen,
  because hidden file fields widened the page. It now opens from the bottom of the screen, with
  three photos per row. Every room is shown at once, with a filter by name, and « Nouvelle photo »
  takes or imports a photo straight from the window.
- Photo actions in the inventory no longer stall the page. Adding, linking, unlinking, cropping or
  drawing redraws only that item's row, not the whole inventory. A photo taken with the camera
  button shows at once, greyed with a spinner, while it is sent. The server processes it in the
  background, so it keeps answering the other actions.

### Document search
- Searching documents now finds every word, in any order, whatever the case and accents. It looks
  in the name, the file name, the supplier, the notes, the category and the tags, and on
  « Documents » the property's name too. « electricite 2024 » finds « Facture Électricité »
  tagged « 2024 ». « Documents » can also filter by tag. The search at the top of the menu lists
  the documents found by name or tag, even when their text was never read.

### Letters
- A letter can go to someone in none of the lists. « Autre (saisir le destinataire) » asks for
  their name, and optionally their postal address (printed on the letter), their e-mail and the
  property concerned. Migration 40.
- Warmer refusals. « Je sais que ce n’est pas la réponse que vous espériez » is gone. In the warm
  tone, each reason now comes with a regret written for it (« Je le regrette sincèrement, d’autant
  que votre candidature avait toute sa place »…), and the wish at the end fits a parking space or
  a cellar. A notice to leave now says « je le regrette sincèrement » instead of « Je sais que ce
  n’est jamais une nouvelle agréable ».

### Lease
- « Descriptif pour le bail » in the property's general information: habitat, régime, lot and
  tantièmes, construction period, heating, hot water, annexes, equipment, internet, furniture… are
  typed once for the property and fill every lease; a change made in a lease updates the property.
  Existing properties take the description of their latest lease (migration 42).

### Quick search
- Ctrl+K (⌘ K) or « / » opens a quick search from any page: pages and actions, properties,
  contacts and documents as you type, accents ignored; arrows and Entrée to open, Échap to close.
  The sidebar search box and the phone's search button open it too.

### Dark theme
- A dark theme with its own colours, following the system by default. The « Thème » button at the
  bottom of the tools (sidebar, or « Plus » on phones) switches between automatique, sombre and
  clair; the choice is kept on the device. Hard-coded colours of older pages now use the shared
  colour tokens, so every page follows the theme.

### Finances
- On phones the key figures sit in two compact columns, so rents, charges, expenses, result and
  collection rate fit on one screen instead of a long column of cards.

### Contacts to Nextcloud
- « Envoyer vers Nextcloud » on a contact copies it to your own Nextcloud address book (the account
  of « Mes réglages », one per user; the button is disabled without it). Sending again updates the
  same card. The address book is chosen in the settings (« Contacts » by default).

### Finances
- Each total shows its change from the previous year (« ▲ +12 % par rapport à 2025 »), and a bar
  chart shows income and expenses month by month, with the amounts in a table below.
- « Taux d’encaissement »: what was received for the months already due that year over what was
  due, with the amount still awaited (shown in red below 95 %).

### Property page
- One tab bar instead of two: the parts of the overview (À faire, Échanges, Prêts et annonces,
  Historique) sit with the property's other pages; the least used ones are under « Autres ». The
  latest documents and invoices are on « Aperçu ».
- « Informations pratiques »: the add form is folded once there is something to show (open after
  an addition, to add another one), like the keys and badges.

### Contacts
- The contacts list is a dense table: name, roles, phone and e-mail, last exchange; on phones
  each contact is a compact block and the filters sit side by side. « 0 document(s) » is gone, and
  counts across the application use real French plurals (« 1 fichier », « 3 fichiers »).

### Candidates
- One panel per candidate, opened by clicking their name (or their documents count) in the
  comparison: documents to tick, letters, « Retenir et préparer le bail », guarantors and the edit
  form, instead of two long lists of folded blocks under the table. The address keeps the open
  panel, so it comes back after saving; a click outside or Échap closes it.

### Rent strip
- A tenant's rents fit on one line: the last twelve months, oldest on the left, each marked by a
  sign and a colour (received, partly, late, due today, to come). A month opens its detail with
  « Marquer reçu » or « Annuler la réception », a partial amount and its receipt (RENT-015). The
  separate « J’ai reçu un montant » form is replaced by the amount in each month's detail.

### Agenda
- Late deadlines are listed apart (« En retard », with their count) above the coming ones, on the
  agenda and on the dashboard; the dashboard no longer hides coming deadlines behind late ones.
- A task is marked « Fait » or « Reporter » (tomorrow, in a week, in a month) from the list
  itself, without opening the property.
- Weekly summary by e-mail, to tick in « Mes réglages › Notifications »: every Monday morning the
  unpaid rents, the late deadlines and those of the week, sent from your own mail account to your
  profile address; nothing on a quiet week; « M’envoyer le récapitulatif maintenant » to try it
  (INT-013, migration 41).

### Tenant's home insurance
- Every year, the agenda and the tenant card remind you to ask the tenant for their home insurance
  certificate (a year after the last one, or on the lease anniversary). « Reçue » records it.
  Not for parking spaces and cellars.

### Drawings for properties without photo
- On the dashboard, a property without photo shows a small drawing of its kind instead of an
  icon: block of flats, house, parking space with its number, box, cellar, shop. Each one is a
  little different (colours, floors, roof, cars), so three parking spaces do not look alike.

### First month of a lease
- The first month is due on the day the lease starts (signing), not on the usual due day: no more
  « late » warning before the lease. It asks the rent and charges of the days left in the month
  plus the security deposit; the card shows the detail and « à encaisser aujourd’hui » on the
  day, and it turns late the day after. A lease prepared ahead already shows this payment. The
  notice and the bank statement matching follow; the deposit is not counted as rent in
  « Finances ».
- The last month of a lease ending before the end of a month asks only the rent and charges of
  its days.
- Surfaces are shown the French way (« 28 m² », « 96,5 m² » instead of « 28.0 m² »).

### Candidates' contacts and more letters
- Each rental candidate gets a temporary contact (« Candidat » role), so their Gmail e-mails, calls
  and notes appear in « Échanges ». It is deleted with the candidate (three months after a
  refusal) unless they become the tenant or you keep it; an existing contact with the same e-mail
  is used instead.
- When a candidate becomes the tenant, their guarantors become contacts too (« Garant » role),
  linked from the lease's guarantees. Their role turns into « Ancien garant » when the lease ends.
- Guarantors of a lease made earlier can be added to the contacts from « Garanties » (one by one or
  all at once), merged with an existing contact with the same e-mail or name; a guarantor added by
  hand is added to the contacts too.
- New letters in « Courriers »: « Proposer une visite » (date, slots, availability or
  confirmation, meeting place, access, what to prepare) and « Remercier pour les pièces » (read
  from the documents ticked: received, missing with a deadline, DossierFacile, guarantor or
  Visale, next step and answer date), plus « Message libre » to anyone, with placeholders, to
  keep as templates.
- « Écrire à partir d’un modèle » on a contact's page, with the letters that fit them; a letter
  marked as sent is added to their exchanges.

### Updating from the interface
- Every 30 seconds (`APP_UPDATE_CHECK_SEC`) every branch of the remote is checked: the
  administrator is told once about each new commit (banner with « Voir » / « Ignorer », phone
  notification, count in the menu); ignored or left alone, it is not reported again until the
  next commit.
- « Outils → Mise à jour », for the administrator only and off unless `APP_SELF_UPDATE=1`: pick a
  branch, fetch it, read the new commits and the warnings (dependencies, migrations, systemd unit,
  settings), then check it out and/or fast-forward it, with a backup first, the dependencies
  reinstalled when needed, the new code checked before restarting, and a way back to the previous
  version. Under systemd the service restarts by itself (exit code 75 and `Restart=on-failure`).

### Letters (« Courriers »)
- A new « Courriers » section writes the acceptance of a candidate, a refusal and the notice to
  leave (congé) from ticked options, with the text shown as it will be sent and saved as a draft
  at each change. Tone and closing, signing date or availability, what to bring, payment, reply
  deadline; neutral refusal reasons only.
- Notice to leave: the next possible end date is computed from the lease (six months before for a
  home rented empty, three furnished, the contract's notice for a parking); reprise with its
  beneficiary and reasons, sale with the offer to the tenant, motif légitime et sérieux with the
  facts; PDF letter citing article 15 or 25-8, receipt to sign when handed over, a kind
  accompanying e-mail; checks for late notices, protected tenants, homes bought already let,
  co-tenants and spouses. A bail mobilité or a student lease gets a reminder of its end instead.
- Drafts, sent letters, duplicates, text retouched by hand, templates with [prénom], [nom],
  [bien] and [adresse]; copy, open in the mail program or save in the mailbox drafts with the PDF.
  Marking a refusal as sent closes the candidate; a notice adds the exit inspection to the tasks.
- Lease templates: save the ticked clauses of a lease and apply them to another one. Shortcuts
  from the candidates page and the tenant section.

### Documentation
- User guide covering every page, developer guide, index of the documentation; the README is now a
  short English overview linking to them. A test checks every link and anchor of the
  documentation.
- « Plus → Exporter en JSON » on a property (owners): the export existed but had no button.

### Inspections and inventory
- Linking gallery photos to an inventory item: a « Galerie » button on the row opens a dialog with
  the photos of the item's room first; tick or untick several and save once. Photos whose caption
  or file name names the item (« fourchette.jpg » for « Fourchettes ») are suggested at the top.
- The condition chosen for an inspection line is filled, bold and ticked; the others are light.
- Printed inspection reports and inventories fit A4: wrapping tables, repeated headers, full-size
  photos; the printed inventory is a plain document with signature blocks.

### Rental management
- Lease clauses gathered from the standard lease and the example leases: agency fees, main
  residence, urgent works, smoke detector, dangerous dogs, furniture breakdowns, asbestos file,
  co-tenants' solidarity and deposit; options for tiles and ventilation, boiler and chimney,
  garden, co-tenants' insurance, electronic registered letters, mixed use, rent supplement,
  works increase or decrease, energy savings contribution; annexes for the rental permit and the
  neighbourhood rents; bail mobilité for a furnished home.
- Lease form: suggestions to tick next to the free fields (heating, annexes, equipment,
  furniture, charges, works, clauses…), co-ownership shares printed in figures and in words, more
  optional clauses (chimney, heat pump, gutters, pool, pavement, sewage, sublet, domiciliation).
  The form is saved as a draft on each change and can be resumed or reset.
- Draft lease: « À prévoir pour la signature » on a last page of its own, indispensable items
  highlighted in yellow, what is completed on the day of the deed (place and date, meter
  readings, keys) in orange. PDF text widths now follow the Helvetica metrics.
- Lease option: the furniture described only in the annexed inventory, part of the lease
  (article 25-5). More suggestions to tick (occupation, rooms, occupants, equipment, furniture,
  charges, works, clauses, annexes, common equipment).
- Household waste tax (TEOM): claimed at a date chosen (1st November by default), on receipt of
  the tax notice, with the charges adjustment, or included in the provisions; lease, entry task
  and signing steps follow. Furniture: the lease can name part of it, the annexed inventory
  giving the full detail and prevailing.
- Lease wording checked against service-public.gouv.fr: a rent supplement is contested within a
  year (not three months) and refused for a DPE F or G home; a furnished home's smoke detector is
  kept by the landlord; no solidarity between co-tenants of a bail mobilité; article numbers that
  could not be checked are no longer printed.
- Retain a candidate: the lease is created with the agreed terms, a tenant contact, the
  candidate's guarantors and Visale, and the moving-in tasks.
- Housing lease rewritten after the standard lease: tenant identity, building and equipment,
  furniture list for a furnished home, rent and deposit in words, IRL revision on the 3rd quarter,
  provision for charges with yearly settlement, household waste tax (TEOM) asked every October,
  prorated first rent and the transfer due at signing.
- Two versions of the lease: a draft to send before signing (also as a Gmail draft with the PDF
  attached) and the lease to sign, with numbered pages, initials and signature blocks. The form is
  saved with the lease.
- Documents asked of candidates and guarantors dated from today: one box per payslip month
  (the three months before the current one), per allowance notice and per balance sheet, earliest
  date for « de moins de 3 mois », years of the tax notice, school year; missing documents name
  the months.
- Information sheets (tenants and guarantors) and the guarantor's deed (acte de cautionnement,
  official model of service-public.gouv.fr), prefilled from the lease and the candidate's file,
  attached to the draft e-mail and asked before the signing; the deed is to be signed by hand,
  said in bold.
- Guarantors can be edited, on the lease (« Garanties ») and in the candidate's file.
- Choose, for each guarantor, what is prefilled on their sheet and deed (address, contact,
  relation, income, rent, amount, duration); the rest is left blank to be written by hand.
- Lease clauses in bold: IRL of the 3rd quarter, yearly settlement of charges on actual
  expenses, household waste tax paid on top with its proof sent every 1 November, and the four
  cases of the termination clause with their legal mentions; visits two hours per working day.
- Third kind of home: unfurnished with some furniture (not a furnished letting under the law);
  « première location depuis l’acquisition » instead of the previous tenant's rent; DPE class,
  maximum occupants, works since the last lease, and a signature block per guarantor.
- « À prévoir pour la signature » and « Déroulé de la signature », the same in the draft lease,
  its e-mail and the lease page: missing documents of the rental file, home insurance required on
  the day of the signing, transfer, identity, guarantee deed or Visale, electricity contract.
- Candidate documents: the current home (rent receipts, previous landlord's or accommodation
  certificate) is now optional; a section marked « facultatif » in its title is optional.
- Moving-in steps: transfer at signing, insurance certificate, electricity contract, entry
  inspection, added once to the tasks.

### Contacts
- Delete a contact from its page. Deletion is refused while the contact is the tenant of a lease
  in progress: end the lease first (end date on the property page); the contact then becomes a
  former tenant. Leases keep the name and amounts; exchanges are deleted.
- Fix: ending a lease left the « locataire » role next to « ancien locataire ».

### Tooling
- CI split into static checks (dependencies, compilation, spec traceability), unit tests on
  Python 3.11 and 3.13, browser tests and the Docker build.
- English specifications with requirement identifiers linked to tests, and a generated
  traceability matrix (`docs/specs/`); full English documentation in `docs/`.

## 2.0.0 — 2026-12

Landlord features, security and integrations. Database migrations 9 to 32 run by themselves at
start-up; take a backup before upgrading.

### Data and security
- Nightly verified backups, with the database optionally encrypted (`APP_BACKUP_PASSPHRASE`),
  and a one-click export of all data.
- Personal data tools: anonymize former tenants, export everything about a person.
- Optional sign-in: password, authenticator codes, passkeys (WebAuthn), device list.
- Property sharing with owner, manager and read-only roles; user management reserved to the
  administrator named in `ADMIN_USERNAME`.
- Cross-site request protection, per-address rate limiting and security headers.

### Communication
- A scanned signature per user (Mes réglages → Ma signature), printed on the PDF and printable documents: receipts, notices, reminders, leases, amendments, deposit and charge statements.
- E-mail through each user's own SMTP account: payment notices and rent receipts as PDF, by hand
  or automatically; unpaid rent reminders and formal notices.
- Web push notifications with a daily digest of deadlines; supervision checks with alerts.
- Tenant portal behind a secret link: payments, receipts, problem reports.

### Rental management
- Suggestions for documents, read from the file name and the text of a PDF's first pages: category, date, amount, supplier (including the ones you already typed, with their usual category) and a readable name instead of « scan_0042.pdf ». Shown after an upload (« Classement suggéré », one click per file or for all) and in the edit form (« Appliquer » fills the field). Nothing changes without a click; a sensitive document's text is not read.
- Insurances and subscriptions per property (PNO, unpaid rent, electricity, gas, water…): key details, document, due dates in the agenda, subscriptions taken between two tenants, and payments recorded as expenses. A bill can be linked to a contract payment (when recording it or afterwards), and is then no longer offered as an expense, so it is not counted twice (migration 31).
- Document categories « Factures courantes » (electricity, water, internet, insurance premiums…), listed with the invoices, and « Attestations ». Expenses get the matching « Factures courantes » category (suggested for such bills, exported to account 606100 in the FEC, left out of form 2044 like « Autre »).
- Pages follow the kind of property: an open parking space has no inventory, check-in report or short-term rentals (« Box fermé » brings them back); keys, badges and remotes with their holder and return date, flagged when still out after the lease, and editable (migration 28).
- Rent receipts, payment notices and reminders for a parking space or a cellar name the space (« Emplacement loué », level, lot) and the Code civil instead of the housing law.
- Candidate situations, which can be combined (fixed-term job + work-study + student…): the documents asked follow each situation (work-study contract, temp missions, France Travail statement…), the Visale visa is listed (optional with a guarantor) and e-mails say, as a suggestion, that a guarantor strengthens the file and that Visale is accepted but weighs less; e-mails name the property by its kind (« mon appartement « … » »). Candidate occupation: the guarantor request explains the reason for that situation, thanks for the visit (to come or done), says what was already received and lists the rest; candidate e-mails end with the landlord's name, phone and e-mail.
- Candidate guarantors: income, ratio with guarantors, their own document checks, a reasoned request e-mail and a model sworn statement; the default list gives validity periods and covers students and candidates on a parent's tax notice.
- Contact roles can be marked as former (« Ancien syndic »); former contacts leave the emergency sheet.
- Rent revision letter as PDF (indices of both years, computation, new rent with charges, signature; parking and cellar wording), and an e-mail with the letter attached saved in the mailbox drafts (IMAP), opened from a Gmail link (migration 29).
- Rent revision day per tenant when the lease sets one other than its anniversary.
- Bank statement reconciliation (CSV or OFX).
- Residential leases and amendments as PDF; Code civil contracts for parkings and cellars.
- Guarantors, Visale and unpaid-rent insurance; deposit return statement with legal deadline.
- Candidates with comparison; an editable, copyable list of the documents asked (candidate and guarantor), with per-candidate checkboxes and what is missing; shared tenancy with rent shares.
- Short-term rentals: stays, calendar and yearly income.
- Diagnostics with validity and DPE rental bans (the add form shows the energy class only for a DPE, with a hint per diagnostic), editable and linked to their report among the property's documents (migration 30); rent control (reference rents and cap).
- Maintenance contracts that create their tasks; insurance claims.
- User profile and postal addresses printed on documents.

### Taxes and finances
- Unfurnished income (form 2044, micro-foncier or réel) and LMNP (micro-BIC or réel with
  depreciation).
- Loan amortization schedule; yearly interest filed as an expense. Computed like a bank's table (checked to the cent against one): insurance as a rate on the remaining or initial capital, first broken period from the release of funds, fees, cumulated interest and yearly totals; a « Prêts » block in each property's Finances; a recorded year is updated when the loan changes (migration 32).
- Net yield and cash-flow per property; FEC export for an accountant.
- SCI and indivisions: the entity is the landlord on documents, finances filter by holder.

### Interface
- Inventory items show their photos on the row, with a camera button to add one (taken with the phone or chosen), and a picker links a photo already in the property's gallery.
- The property page is split into tabs (Aperçu, À faire et journal, Échanges et contacts, Documents, Prêts et annonces, Historique), kept in the address; exchanges and history load when their tab opens.
- The desktop sidebar collapses to icons; « Mes biens » unfolds to the list of properties (open on a property page, remembered on the device).

### Integrations and tooling
- Read-only REST API with keys, and signed webhooks.
- Docker image and `compose.yaml`; this changelog; version in the interface.

### Fixes
- The dashboard counted every property as rented (« 2 sur 2 » with one vacant).
- Gmail links did not open: an e-mail now opens through `?authuser=<address>`, and with a Gmail account every e-mail link (prefilled or not) opens Gmail’s compose window.
- Searching or filtering with an empty choice (« Tous les biens »…) answered « L’action n’a pas pu être effectuée (422) »: contacts, documents, invoices, imports, inventory, inspections, timeline.
- E-mails used a tenant's old address after a contact edit.
- A contact edit did not reach a lease typed or imported without picking the contact; a renamed contact did not rename its leases.
- The « Mettre à jour » button of the update notice did nothing.
- Backups held an empty `files` folder.

## 1.x

Properties, documents with full-text search, photos, folders, imports, contacts and their
exchanges (calls, Gmail), inspections, inventory, listings, loan applications, rent tracking,
receipts, rent revision, expenses and yearly finances, partial payments, charge regularisation,
property merge, Nextcloud agenda and tasks, installable app (PWA), the dense design system.
