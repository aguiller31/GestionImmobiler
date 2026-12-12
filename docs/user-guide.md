# User guide

This guide explains how to use the application, page by page. The interface is in French: labels
are quoted as they appear on screen (« Mes biens »). Requirement IDs in brackets (TEN-005) point
to the [specifications](specs/README.md), which state each rule precisely and name the tests
that check it.

The application prepares documents and figures; it is not legal, tax or accounting advice.
Reread a lease, a letter or a tax summary before using it.

- [Getting started](#getting-started)
- [Finding your way](#finding-your-way)
- [Properties](#properties)
- [Documents and photos](#documents-and-photos)
- [Importing existing data](#importing-existing-data)
- [Tenants and leases](#tenants-and-leases)
- [Generating the lease](#generating-the-lease)
- [Rent](#rent)
- [Candidates](#candidates)
- [Letters: visits, documents, acceptance, refusal, notice](#letters-visits-documents-acceptance-refusal-notice)
- [Inventory](#inventory)
- [Check-in and check-out reports](#check-in-and-check-out-reports)
- [Listings and short stays](#listings-and-short-stays)
- [Finances](#finances)
- [Loans](#loans)
- [Upkeep: tasks, agenda, contracts, diagnostics, claims](#upkeep-tasks-agenda-contracts-diagnostics-claims)
- [Contacts and exchanges](#contacts-and-exchanges)
- [Your settings](#your-settings)
- [Your own templates](#your-own-templates)
- [Sharing, roles and the tenant portal](#sharing-roles-and-the-tenant-portal)
- [Personal data](#personal-data)
- [Printing](#printing)

## Getting started

1. Open the application. On a fresh installation the dashboard asks for your first name and
   creates your user (UI-002).
2. Follow « Premiers pas » on the dashboard: it ticks itself as you create a property, add
   documents, a tenant, and so on.
3. Fill in « Mes réglages → Mon profil » (first and last name, postal address, phone, e-mail).
   This identity is printed as the landlord on receipts, letters and leases (PROP-011); a receipt
   needs the address.
4. Optionally import your handwritten signature (« Ma signature ») so that it is printed on
   generated PDFs, preceded by « Lu et approuvé ». Next to each signed document, the box « Avec
   ma signature » leaves it out of that kind of document (remembered on the device), e-mail
   drafts included (PROP-012).

To try the application with sample data, click « Découvrir la démo » on the sign-in page, or run
`python -m scripts.demo`, and follow the guided tour at `/demo` (see
[installation.md](installation.md#demo-data)).

Without passwords, anyone on the network picks a user in the switcher at the bottom of the
sidebar. Setting a password turns sign-in on for everybody (see [security.md](security.md)).

## Finding your way

- **Sidebar** (computer): « Mes biens » (unfolds to the list of properties), Documents, Agenda,
  Finances, Contacts, Courriers, Appels (only when a calls folder is set), then the tools. The button next
  to the logo collapses it to icons; the choice is remembered on the device.
- **Phone**: a top bar and a bottom tab bar (Mes biens, Documents, Agenda, Finances, Plus);
  « Plus » opens the other pages.
- **Quick search**: Ctrl+K (⌘ K on a Mac) or « / » from any page, or a click in the search box:
  pages, properties, contacts and documents appear as you type; ↑ ↓ to choose, Entrée to open,
  Échap to close. The last line searches the text of the documents (UI-013).
- **Home pages as apps**: « Accueil » (the first page) shows each area of the application as a
  tile (Mes biens, Documents, Agenda, Finances, Contacts, Courriers, then the tools), and each
  property opens on its own « Accueil » with one tile per tab. A tile says what the area is for
  and shows where things stand (« 3 documents », « 1 tâche ouverte », « 2 loyers en retard »);
  the « ? » of a tile, or hovering it with a mouse, explains it in detail. The sidebar and the tab
  bar lead to the same places (UI-024).
- **Property pages** have one tab bar: Accueil, Aperçu, À faire, Échanges, Documents, Photos, Finances,
  Contrats, Inventaire, États des lieux, Candidats, and under « Autres » Factures, Prêts et
  annonces, Historique, Fiche d’urgence, Partage. Aperçu, À faire, Échanges, Prêts et annonces and
  Historique are parts of the property's own page, shown without reloading; the part is kept in
  the address. The forms to add key information are folded once the list has something.
- **Actions without reload**: most changes (inventory, check-in report, lease form) are saved in
  place; a toast confirms them and the page keeps its scroll position and open panels.
- **Installable app**: on HTTPS the browser offers to install the application (button in the
  sidebar, instructions for iPhone). Installed, it works offline for the pages already viewed,
  receives files shared from other apps, and shows the number of overdue items on its icon
  (INT-030 to INT-033). See [installation.md](installation.md#https).
- **Choosing a document or a contact**: the long lists (annexes of the lease file, files to send
  after signing, document of a diagnostic or of a contract, contact of an exchange…) are search
  fields: type a few letters of the name, accents and case ignored, then ↑ ↓ and Entrée, or a
  click. On a contact page, « Lier un document » searches all your documents the same way
  (UI-022).
- **Built-in help**: the « Aide » button at the top right of each page (or the « ? » key) opens a
  panel on the right explaining the page, with the help of the other pages at the bottom. While it
  is open, small « ? » appear next to the main elements: hover or touch them for an explanation.
  Échap closes it; on a large screen it stays open from page to page if you leave it open (UI-023).
- **Themes**: light or dark, following the system by default; the « Thème » button under the
  tools (or in « Plus » on a phone) switches between automatique, sombre and clair, remembered on
  the device (UI-012).

## Properties

### Creating a property

« Mes biens → Ajouter un bien ». Choose the kind (PROP-001):

| Kind | What it changes |
| --- | --- |
| Appartement / maison | Every tab: inventory, check-in reports, listings, short stays. |
| Parking | No inventory nor check-in report; « Clés, badges et télécommandes » comes first. Tick « Box fermé » for an enclosed box to keep the inventory. Leases and receipts follow the Code civil, not the loi du 6 juillet 1989 (RENT-011). |
| Cave | Like a parking space. |
| Autre | Every tab. |

A new property gets the folder template of its kind (DOC-022). « Détenu par » assigns it to a
landlord entity (SCI, indivision; see [Finances](#landlord-entities-sci-and-indivisions)).

### The property page

- **Aperçu**: details, rent, rental status (rented since… / vacant), key information (codes,
  meters, on-site contacts; ordered, editable; PROP-003), tenants, keys.
- **Fiche d’urgence**: a printable sheet with the current tenant, key information and emergency
  contacts (TEN-003).
- **Clés, badges et télécommandes**: what was handed to whom and when it came back; an item still
  out after a lease ended is flagged. « Modifier » on a row changes it (PROP-002).
- **Diagnostics**: see [Diagnostics](#diagnostics).
- **Contrats**: insurances and subscriptions, see [Property contracts](#property-contracts).
- **Rent control**: in towns with « encadrement des loyers », type the « loyer de référence » and
  « loyer de référence majoré » per m²; the page shows the cap and warns when the rent is above it
  (RENT-031). Both values are printed in the generated lease.

### Merging two properties

When the same property was created twice: « Plus → Fusionner avec un autre bien… » (owner of both
only). A preview lists every conflicting field with the value kept by default; choose field by
field, then confirm. Everything moves to the kept property and the duplicate is deleted. Folders
and inventory rooms of the same name are merged, a file name already taken gets « (2) ». If
anything fails, the database is rolled back and moved files are put back (PROP-020 to PROP-022).

## Documents and photos

### The library

Documents and original photos are real files with their original names, in one folder per
property, under `APP_LIBRARY_DIR` (it can be a folder synchronized by Nextcloud). The database
keeps the links and the filing. See [architecture.md](architecture.md#storage).

Anyone who can read the library folder can read every file, including those flagged sensitive:
the flag only hides them in the application, the export and the text index.

### Documents of a property

« Documents » on a property:

- **Folders** on the left, with counts. « Non classés » shows the documents without a folder.
  Folders may carry a default category, tags and sensitivity, applied when a document is moved
  in (DOC-021). Deleting a folder moves its contents to the parent (DOC-023).
- **Upload**: drop files or pick them; they go into the selected folder. Files are streamed to
  disk (any size up to `APP_MAX_UPLOAD_SIZE_MB`, 100 MiB by default). A file already in the
  property is not added twice (DOC-003).
- **Classement suggéré**: after an upload, the application suggests a category, date, amount,
  supplier and a readable name, read from the file name and the first pages of a PDF. Nothing
  changes until you click « Appliquer » (one suggestion, or all). The same suggestions appear in
  each document's edit form. Sensitive documents are never read (DOC-040 to DOC-043).
- **Just imported**: after an upload the list shows only the documents you just added, with a
  notice; edit them one by one, the others stay listed (the address keeps them, even after a
  refresh). « Voir tous les documents » goes back to the whole list (DOC-045).
- **Date by default**: a document without a date is dated by its import day, shown greyed (hover:
  « Date d’import »). Type its real date or apply the suggested one to replace it; empty the date
  to get the import date back. A JSON import that fills empty values only, and « Ajouter depuis
  les factures » in the finances, still treat it as undated (DOC-046).
- **Filters**: text, folder, year and several tags (combined with AND) above the list. The total
  of the listed invoices is shown (DOC-005).
- **Column filters**: under each column title, filter by name, file type (PDF, images, others),
  category, a date range, tag, and on the invoices by supplier and amount (min, max); on the page
  of all documents also by property. A click on a column title sorts by it, a second click
  reverses the order; ✕ clears the filters (DOC-010). The search stays after an action: moving,
  marking sensitive, a bulk action or a folder change brings you back to the same filtered list,
  and « Retour aux documents » on a preview too (DOC-044).
- **Bulk actions**: tick documents, or the box in the header for the whole page; a banner then
  offers to select every document matching the filters (up to 2 000), including those on other
  pages. Move, tag, download as ZIP, delete (DOC-006, DOC-007).
- **Preview**: PDFs open in the browser; images show a thumbnail (DOC-008).
- **Delete** sends to the trash; « Bibliothèque » restores within `TRASH_RETENTION_DAYS`
  (30 days by default; LIB-004).

Categories include « Factures & travaux », « Factures courantes » (electricity, water,
internet…), « Attestations », « Locataires et baux », « Diagnostics », « Prêts »… The top-level
« Documents » page lists the files of all your properties.

### Photos

« Photos » on a property: drop several images, group them by room or context, edit captions,
choose the cover shown on the dashboard card (without photo, the card shows a drawing of the
property's kind, UI-016), open the full-screen viewer, download originals,
move a photo to another property (PHO-001 to PHO-004). Thumbnails are 320 px, the viewer loads a
1600 px version; the original is never changed.

### Library maintenance

Files changed outside the application (Explorer, Nextcloud) are picked up by « Bibliothèque →
Scanner maintenant », by the start-up scan and optionally by a periodic scan. Renamed or moved
files are recognised by their content and keep their links (LIB-003). See
[operations.md](operations.md#library-maintenance).

### Sharing files to the application

On a phone or computer where the application is installed, « Partager » (or « Ouvrir avec ») a
file to « Immobilier »: a page asks for the property and the folder, then files it (INT-033).

## Importing existing data

### Importing an existing folder

To bring an existing archive (for example a Nextcloud folder « Immobilier ») into the
application, use the command-line importer on the server:

```bash
python scripts/import_folder.py "/path/to/Immobilier" --report reports/import.csv
```

1. Without `--apply` nothing is written: the report lists, for each file, the property, folder,
   category and loan application section chosen, the duplicates, and the files no rule matched.
2. Adjust the rules in `scripts/import_mapping.toml` (path rules win over keyword rules; IMP-002)
   and run again until the report is right.
3. Add `--apply`. Running it twice changes nothing (IMP-006).

The importer copies files into the library with cleaned display names (dates move into the
document date; IMP-005) and never changes, moves or deletes anything in the source (IMP-001). A
file is sensitive as soon as one of its rules says so (IMP-003). It refuses a source inside the
data folder.

### JSON import and export

« Importer des données » (Outils) imports data typed by hand or prepared with an AI assistant,
in the versioned format `gestion-locative/1`:

1. Download the template (« Modèle ») and, if you want, the prompt (« Prompt ») to give an
   assistant together with your documents. The server never calls an AI itself; sensitive
   documents are left out of the document list and the prompt (IMP-011).
2. Paste or upload the JSON. The parser accepts a byte order mark, Markdown code fences and
   French dates; an invalid item is reported and skipped (IMP-010).
3. Review the preview. For each existing value choose a policy: keep, replace, or fill empty
   fields only; an empty imported value never erases data. Untick items to leave them out
   (IMP-013). A reference that matches several documents or contacts is reported, never guessed
   (IMP-015).
4. Apply. The whole import is one transaction; « Historique et annulation » undoes it (IMP-012).

The file may hold properties, tenants and leases, contacts with their roles (`"former": true` for
a former role; IMP-016), events, key information, loan applications and an `inventory` section
(rooms holding items: label, category, quantity, condition, brand and model, purchase date and
price, purchase document, notes; French labels accepted).

« Plus → Exporter en JSON » on a property (owners) downloads the same format; importing it back changes nothing
(IMP-014). Imports are limited to 5 MiB by default (`APP_JSON_IMPORT_MAX_SIZE_MB`).

### Contacts from a list

`scripts/seed_contacts.py` creates contacts from a reviewed TOML file; see
[operations.md](operations.md#command-line-tools).

## Tenants and leases

### Adding a lease

On the property page, « Ajouter un locataire »:

- tenant name, e-mail, phone (kept in sync with the contact card; TEN-010), or pick the contact;
- start and optional end date, rent and charges in euros (stored in cents; TEN-002), deposit;
- « Jour d’échéance du loyer » (1–31) and the month tracking starts (RENT-001, RENT-004);
- optional « Date de révision du loyer » when the lease sets a day other than its anniversary;
- the automatic sending of notices and receipts (RENT-012).

The current tenant is the latest lease active today; a property without one is vacant (TEN-001).
Tenant rows link to the contact page (TEN-011). When a lease ends, the contact's « locataire »
role becomes « ancien locataire ».

### Co-tenants (colocation)

A lease may list co-tenants, each with a share of the rent and arrival and departure dates. After
a departure the card shows until when the co-tenant stays jointly liable (six months at most).
Co-tenants are named in the lease (TEN-020).

### Guarantees

« Garanties » on a lease: a guarantor (caution solidaire, with an optional limit), a Visale visa
(reference), or an unpaid-rent insurance (GLI). They are named in the lease, their end date goes
to the agenda (TEN-021). When the tenant comes from a retained candidate, the candidate's
guarantors and Visale are added for you (LET-015).

### Deposit return

After a departure, « Dépôt de garantie » on the lease computes the legal deadline (one month
after the keys are returned when the exit report matches the entry one, two months otherwise),
lists deductions (unpaid rent is suggested), the amount to refund and, when late, the penalty of
10 % of the monthly rent per started month. It prints a PDF statement; once the refund date is
recorded the deadline leaves the agenda (TEN-030, TEN-031).

### End-of-lease protocol

« Départ du locataire » on a lease prepares a « Protocole de fin de location », one PDF that both
parties sign (« Lu et approuvé ») in two copies (TEN-033):

1. the notice given and its usual end, and the end agreed: when it comes before the end of the
   notice, the early end by mutual consent (Code civil, article 1193), with, if ticked, the
   waiver of the rest of the notice;
2. the keys, badges and remotes handed back, taken from « Clés, badges et télécommandes » (untick
   one that was not returned);
3. the last month's rent and charges in proportion to its days (100 € × 10/31 days = 32,26 €),
   what was paid, and the refund or what is still owed;
4. the deposit returned (the « Dépôt de garantie » statement, or an amount typed);
5. the total paid to the tenant, how and when, and, if ticked, « solde de tout compte ».

« Enregistrer la fin du bail » records the end and notice dates and marks the ticked items as
returned, so the rent follow-up counts the last month in proportion. « Préparer l’e-mail » saves
a draft with the protocol attached. A parking space or a cellar rented on its own follows its
contract and the Code civil: the protocol does not cite the 1989 law, and its deposit statement
shows no legal deadline.

## Generating the lease

« Bail et avenants » on a lease opens the lease form. Everything typed is saved with the lease,
so the draft and the lease to sign always say the same thing (TEN-005).

The description of the home (habitat, régime, lot and tantièmes, période de construction,
chauffage, eau chaude, annexes, équipements, internet, mobilier…) belongs to the property: fill it
once with « Descriptif pour le bail » in the property's general information, and every lease of
the property starts from it. Changing it in a lease updates the property too (TEN-004).

### What the lease contains

- **Housing** (loi du 6 juillet 1989; furnished, unfurnished, or unfurnished with some
  furniture): the sections of the standard lease (parties with the tenant's identity details,
  the home and its annexes, destination, furniture per décret 2015-981, dates and notices, rent,
  revision, charges, payment, first payment, deposit, solidarity and termination clauses,
  obligations, notifications, special clauses, information, annexes). Rent and deposit are
  written in words and in figures.
- **Revision**: yearly, on the IRL; the reference quarter defaults to the 3rd quarter last
  published at the start date, printed in bold (TEN-006).
- **Charges**: monthly provision by default, with the yearly settlement on actual expenses in
  bold; or a flat rate.
- **Termination clause**: the four cases of article 24, in bold, followed by the legal mentions
  (TEN-008). Visits: two hours per working day, between the hours set in the form.
- **Standard clauses**, always printed: no agency fees, main residence, access for urgent works,
  smoke detector, first-category dogs, furniture breakdowns (furnished or equipped home), the
  asbestos file of a co-ownership, and for co-tenants the end of a leaving co-tenant's solidarity
  and the deposit returned when the last one leaves (TEN-023).
- **Optional clauses** (« Clauses optionnelles »): furniture detailed in the annexed inventory, no
  drilling of tiles, boiler and chimney maintenance, heat pump, garden, gutters, pool, snow,
  septic tank, roommate insurance, electronic registered mail, mixed use, sublet allowed,
  domiciliation of a business.
- **Bail mobilité** (« Durée »): 1 to 10 months, with its reason (training, studies,
  apprenticeship, internship, civic service, professional move, temporary assignment); no
  deposit, no revision, flat-rate charges, no solidarity clause.
- **Parking or cellar rented alone**: a Code civil contract instead (free duration, notice,
  optional indexation on ILC, IRL or ICC, space number, vehicle, access devices, use; TEN-004).

### Lease file (« Dossier du bail »)

The annexes ticked on the form are listed in the lease; « Dossier du bail », below the form, joins
their files after the lease in one PDF with a contents page (TEN-027). Each file is found by
itself: the document linked to the diagnostic (« Diagnostics » on the property), the signed scan
of the entry report, or a document whose name says what it is (« Notice d'information »,
« Règlement de copropriété », « Acte de cautionnement »…). The furnished inventory is printed from
the inventory if no document is chosen, and « Liste des charges récupérables » is printed by the
application (the annex of the décret n° 87-713 du 26 août 1987, word for word, with a summary of
its articles 2 and 3 on staff costs; « Aperçu » shows it; TEN-052). « Personnaliser la liste des
charges récupérables », below the lease file, leaves out the sections without object for the home
(no lift, no green spaces…; the list names them as not reproduced), hides the notes and adds your
précision, such as how the charges are paid. The decree's list is limitative: no charge can be
added to it (TEN-053). Change any choice in its list, or leave the annex out: it
is then named on the contents page as handed over apart. « Garder ces choix » keeps them. Then
download the file, save it in the documents, or prepare the e-mail to the tenant with it attached.
The tenant's own papers (identity, payslips) are not annexes of the lease and are never joined.

An annex can also be set to « Transmise par e-mail après la signature »: it stays out of the PDF
and the contents page lists it among the annexes sent by e-mail (TEN-028).

### After the signing: the signed lease and its annexes by e-mail

« Envoi après la signature », below the lease file, prepares one e-mail draft with, as separate
attachments: the scanned signed lease (a document whose name holds « bail signé », never a
« projet »), each guarantor's signed surety deed (« Acte de cautionnement » with their name), and
the annexes set to « Transmise par e-mail ». Each file is found like those of the lease file;
choose another document of the property in its list, untick what should not go, or add any other
document under « Ajouter d'autres documents du bien ». For a home with an inventory, « Inventaire
du mobilier avec photos » attaches the inventory printed by the application, each room followed by
its photos as cropped and drawn on in the inventory (« Aperçu » shows it first; TEN-029). Tick the recipients (tenant, co-tenants,
guarantors with an e-mail address) and add other addresses if needed. The message is yours; the
list of attachments and your signature follow it. The draft lands in your mailbox's drafts, to
check before sending; files over 20 MB in total are refused, send them in two e-mails then.

Under « Fichiers », « Compresser les documents » makes the scans and photos lighter (pages kept
at about 200 dpi, re-encoded as JPEG; a file that would not get lighter goes as it is): a heavy
scanned lease often goes from several MB to a few hundred KB. « Joindre un seul fichier zip à
l’e-mail » attaches one zip instead of one file per document. « Télécharger en zip » downloads
the ticked files in one zip, to send them another way or keep them; no recipient is needed and
there is no size limit. These two choices are kept for the next time (TEN-054).

### Filling the form quickly

Next to the free fields (nationality, family situation, construction period, heating, hot water,
annexes, common equipment, internet, equipment, furniture, charges, payment method, visit hours,
works, special clauses, DPE class, co-ownership shares), tick the suggestions: several for a list,
one for a single value. What is ticked is printed first, then what you type; for a single value,
what you type wins (TEN-024).

The co-ownership shares are typed in figures and printed in figures and words: « 120/10 000es
(cent vingt dix-millièmes) ».

The form saves itself a moment after each change (« Brouillon enregistré à 14:32 »);
« Enregistrer le brouillon » saves at once, « Revenir aux valeurs par défaut » starts again.

### Furniture in the inventory

For a furnished home, the lease may list the main furniture only (« Il comprend notamment… ») and
refer to the inventory annexed to the lease for the complete list: tick « Mobilier détaillé dans
l’inventaire annexé » in the optional clauses. The annexed inventory, signed by both parties, is part of the lease (article
25-5 of the loi de 1989) and prevails in case of difference (TEN-025).

### Household waste tax (TEOM)

The TEOM is a recoverable charge but the law sets no date to claim it. In « Quand la réclamer »
choose (TEN-026):

| Choice | What the lease says | Reminder task |
| --- | --- | --- |
| À date fixe | Claimed every year on the date chosen (1 November by default) | On that date |
| À réception de l’avis de taxe foncière | Claimed when the notice is received | 1 October |
| Avec la régularisation des charges | Added to the yearly adjustment | 1 December |
| Dans les provisions | Included in the monthly provision, adjusted yearly | 1 December |

It is not claimed apart with flat-rate charges or a bail mobilité.

### Draft and lease to sign

- « Projet à envoyer (PDF) »: marked « PROJET DE BAIL » on every page, without signature blocks.
  It ends with « À prévoir pour la signature » on a page of its own: in yellow what is
  indispensable on the day (missing documents of the rental file, the home insurance
  certificate, the guarantors' forms), in orange what is completed on the day of the deed
  (place and date, meter readings, handing over of the keys), with a legend (TEN-025).
- « Préparer l’e-mail du projet »: saves an e-mail in your mailbox drafts with the draft
  attached and the same list of what to prepare; you reread and send it yourself.
- « Bail à signer (PDF) »: numbered pages, initials zone, one signature block per party, no
  highlight. « Enregistrer le bail à signer » files it in « Locataires et baux ».
- « Avenant »: writes an amendment, downloaded or filed the same way.

### Guarantor forms

For each tenant and guarantor the page produces an information sheet (« Fiche de
renseignements »), and for each guarantor a deed of joint and several guarantee (« Acte de
cautionnement ») worded as the official model of service-public.gouv.fr, prefilled with what is
known (lease, guarantees, the candidate's file) and with blanks for the rest (TEN-022). The deed
states, in bold, that the guarantor signs it **by hand** before the lease is signed. « Pré-remplissage
pour … » chooses which fields are prefilled for each person.

### Signing and moving in

« Signature et entrée dans les lieux » computes the first rent prorated to the days left in the
month and the transfer due at signing (deposit, first rent and charges). « Ajouter ces étapes aux
tâches » creates, once, the moving-in tasks: transfer received, insurance certificate, electricity
contract in the tenant's name (and the vacancy contracts to close), entry inspection, TEOM
reminder (TEN-007).

## Rent

### Tracking payments

The tenant card shows the last twelve months on one line, oldest on the left: ✓ received, ½ partly
received, ! late, • due today, dashed to come; older months are folded below. Click a month for its
detail (due, received, date) and its actions: « Marquer reçu » (or « Annuler la réception »), a
partial amount, its receipt (RENT-015). A month is
overdue when it is unpaid and its due date has passed (the due day itself is not late; RENT-002).
The dashboard lists overdue months with « Marquer payé »; the property page shows a banner and a
« Loyer en retard » badge (RENT-005).

- **First month**: it is paid on the day the lease starts (signing), with the rent of the days
  left in the month and the security deposit. The card shows the detail and the total; the month
  is not late before that day, reads « à encaisser aujourd’hui » on the day and turns late the day
  after. A lease prepared ahead already shows this first payment. The deposit is never counted as
  rent in « Finances » (RENT-009). Months checked as paid are counted in « Finances » (rent and
  charges received).
- **Last month**: when the lease ends before the end of a month, that month asks only the rent and
  charges of the days until the end of the lease (RENT-014).
- **Partial payments**: « Montant reçu » in a month's detail adds an amount; the month shows what remains and
  turns paid when the total is reached (RENT-008).
- **Amounts of the time**: a paid month keeps the rent and charges in force when it was paid; a
  later revision does not change it (RENT-007).
- **Bank statement**: « Finances → Relevé bancaire » reads a CSV or OFX statement, suggests the
  lease and the month for each credit (with the reasons), and records the ones you tick. Importing
  the same statement again records nothing twice (FIN-010, FIN-011).

### Receipts, notices and reminders

- « Quittances et reçus »: the receipt of each paid month (PDF, print, e-mail). A partially paid
  month gets a « reçu » for the amount received, not a quittance (RENT-010). A parking receipt
  names the space and the Code civil (RENT-011).
- « Avis d’échéance et e-mails »: the notice of the coming month, sent with your own mail account;
  everything sent is listed. In the lease form, two boxes make it automatic: the notice a week
  before the due date, the receipt once the month is paid, never twice (RENT-012).
- **Unpaid rent**: the card shows the amount due and offers a friendly reminder and a formal
  notice (« mise en demeure », PDF to send by registered mail), with an 8-day deadline (RENT-013).

### Rent revision (IRL)

« Réviser le loyer (IRL) » on a current lease: type the old and new INSEE indices (the
application never contacts INSEE), see the new rent, apply. New rent = rent × new index / old
index, rounded to the cent (RENT-020). A badge flags an anniversary passed without revision;
« Ne pas réviser » skips one year (RENT-021). Once applied, « Lettre PDF » writes the letter to
the tenant and « Préparer l’e-mail avec la lettre » saves an e-mail with the letter in your
drafts (RENT-022).

### Charges settlement

« Finances → Régularisation des charges » compares, per lease and year, the recoverable expenses
with the provisions received, prorated by days of occupation and split between overlapping leases
(RENT-030). Each lease opens a printable statement you can adjust, record, mark as paid or
refunded, and apply the suggested new provision.

When a lease starts late in the year, « Reporter sur l’année suivante » leaves its first months
to the next year's regularisation, which then covers both periods (« Report de 2025 » line); the
suggested provision is computed on the full year only. The law (loi du 6 juillet 1989, art. 23)
asks for a yearly regularisation but sets no date; charges can be claimed for three years
(art. 7-1), and a regularisation made after the end of the following year can be paid by the
tenant in twelve monthly instalments. « Annuler le report » brings it back, as long as the next
year's regularisation is not paid (RENT-033).

## Candidates

The « Candidats » tab follows the people applying to rent the property. The table compares
them; click a name to open that candidate's panel on the right: documents to tick, letters,
« Retenir et créer le bail », guarantors and the edit form. A click outside or Échap closes it.

- **Candidate**: name, contact details, visit, status, monthly income, occupation and every
  situation that applies (CDD, temp work, work-study, student, self-employed, job seeker,
  retired… they combine), link to their DossierFacile file. The table shows the ratio of income
  to rent with charges, guarantors' incomes included (LET-010).
- **Guarantors**: name, relation, net income, phone, e-mail; each is checked separately and can
  be edited without losing its checks.
- **« Pièces à demander »**: the lists of documents asked to a tenant and to a guarantor,
  editable as plain text (one document per line, `# Title` for a section, « (selon le cas) » when
  one document of the section is enough, « (facultatif) » for an optional one). Documents the law
  forbids asking for (décret n° 2015-1437: bank statements, divorce judgement, photo…) are
  flagged (LET-012). Lines for a situation (`Étudiant : …`) are asked only of candidates in that
  situation. End a line or a `#` title with `[si étudiant]`, `[si Visale]`, `[si sans garant]`,
  `[si salarié, CDD]`… to ask it only in these cases (LET-017). The lists are also in « Mes modèles ».
- **Dated boxes**: « 3 derniers bulletins de salaire » becomes one box per month named from today
  (« septembre, octobre et novembre 2026 »), and likewise for receipts, benefit notices, tax
  notices and balance sheets, so you ask exactly for the documents due (LET-016).
- **Checks, not files**: tick the documents received; the page counts them and lists what is
  missing, for the candidate and each guarantor (LET-013). The application never stores the
  candidates' documents, and refused or withdrawn candidates are deleted three months after their
  last change (LET-011).
- **E-mails**: invitation to a visit, documents to send, documents received, missing documents,
  and a guarantor request explaining why (income below three times the rent), each worded for the
  candidate's situation and signed with your details (LET-014). Visale is offered as optional; a
  model of the guarantor's sworn statement is included.
- **« Retenir et créer le bail »**: confirm the start date, rent, charges, deposit and due day;
  the application creates the lease, the tenant contact, the guarantees and the moving-in tasks,
  then opens the lease page (LET-015).
- **« Proposer une visite » / « Remercier pour les pièces » / « Annoncer qu’il est retenu » /
  « Écrire un refus »** under each candidate open the corresponding letter in « Courriers ».
- **Their contact**: each candidate gets a temporary contact (CON-008), so their e-mails (Gmail
  synchronisation), calls and notes appear in « Échanges »; click the candidate's name. It is
  deleted with the candidate, three months after a refusal, unless they become your tenant or you
  press « Garder ce contact ». A contact you already had with the same e-mail is used instead.
- **Their guarantors**: when the candidate becomes your tenant, each guarantor becomes a contact
  too (« Garant » role on the property, CON-009), and their name in the lease's « Garanties »
  opens it, with their e-mails and calls. When the lease ends (end date, or keys returned on the
  deposit page), they become « Ancien garant » by themselves.
- **Guarantors of an existing lease**: in the lease's « Garanties », « Ajouter aux contacts » (or
  « Ajouter les N garants aux contacts ») creates the contact, or completes the one you already have
  with the same e-mail or name. A guarantor added by hand is added to your contacts too unless you
  untick it (CON-010).

**Reminders.** The agenda reminds you to answer a candidate after a number of days without news
from you (from when they were added or changed, their visit, or your last letter; none while a
visit is planned): set it at the top of the candidates page (7 days by default, 0 for none). Once
you retain a candidate, it reminds you to send a refusal to the others still waiting (« Envoyer un
refus aux N autres candidats »), until each is refused (LET-023).

## Letters: visits, documents, acceptance, refusal, notice

« Courriers » (main menu, or « Plus › Courriers » on a property for its letters only) writes the
messages you would otherwise write by hand. Pick the kind and the recipient, then tick options:
the text on the right is rewritten at each change and every change is saved as a draft. When the
person is in none of the lists, choose « Autre (saisir le destinataire) ». Then type their name,
and if you like their postal address (printed on the letter), their e-mail (for the draft) and the
property concerned.

- **« Proposer une visite »** (LTR-005): a date and time, several slots, a request for
  availability or the confirmation of the date agreed; where to meet (door, parking entrance,
  street), access code and floor, how long; rent and availability; what you ask beforehand (send
  or bring the file, DossierFacile, confirm, warn if prevented) and your phone for the day.
  Marked as sent, the visit is recorded on the candidate.
- **« Remercier pour les pièces »** (LTR-006): reads the documents ticked for the candidate and
  their guarantors (or choose: complete, incomplete, received to be checked); lists what was
  received and what is missing with a deadline; legible PDF copies, DossierFacile, guarantor or
  Visale tip; what comes next (study, other files awaited, visit) and when you will answer; a
  word on their documents being used only for the study.
- **« Message libre »** (LTR-007): your own subject and text, to a candidate, a tenant or any
  contact, with [prénom], [nom], [bien] and [adresse]; saved as a template, it becomes a reusable
  message.
- **« Accepter un dossier »** (LTR-001): warm or sober tone and closing; reminder of rent,
  charges and deposit; a proposed signing date (« mardi 10 mars 2026 à 18 h, au logement ») or a
  request for availability; the draft lease to come; deposit and first rent by transfer before
  the signing or on the day; what to bring, adapted to the property and the candidate (home
  insurance, ID, the guarantor's deed signed by hand, the Visale visa…); check-in report and keys,
  electricity contract; a reply deadline, firm or not; a personal word.
- **« Refuser un dossier »** (LTR-002): only neutral reasons (another file, no longer available,
  incomplete file, rent too high for the income, no reason); thanks for the visit or the file;
  the Visale tip with the income reason; the promise that their details are erased within three
  months. Never give a discriminatory reason: the editor reminds the list.
- **« Donner congé »** (LTR-003, LTR-004): the application reads the lease (empty or furnished,
  duration, bail mobilité, student lease, parking) and proposes the next end date for which the
  notice is still possible (six months before for a home rented empty, three furnished, the
  contract's notice for a parking). Choose the reason:
  - *reprise pour habiter*: who will live there (you, your spouse, partner, parent, child…), their
    name and current address, why (closer to work, back in the area, retirement…);
  - *vente*: the price and conditions; for a home rented empty the letter is an offer to the
    tenant, who has priority for two months;
  - *motif légitime et sérieux*: the tenant's failings and the facts with their dates.

  The PDF letter (« Lettre en PDF ») cites the law, the dates, the deposit return and that the
  tenant may leave earlier; delivered by hand, it ends with a receipt to sign. The e-mail tells
  the news first, kindly, and offers a certificate of good payment for their search. Checks warn
  when it is too late for that date, when a mention is missing, for a protected tenant over 65,
  a home bought already let, co-tenants and spouses. A bail mobilité or a student lease ends by
  itself: you get a reminder of the end date instead.

  **Notice of a parking or cellar** (LTR-020): next to « Fin de la location », choose « à une date
  précise » or a delay (« 1 mois après réception »…). The letter then writes « un mois après la
  réception de cette lettre recommandée » (or the hand delivery, or the service by a commissaire de
  justice); the checks show the estimated date, counting three days of delivery, and warn when the
  delay is shorter than the notice of the contract.
- **Send it**: copy the text, open it in your mail program, or save it with the PDF in your
  mailbox drafts (« Enregistrer dans mes brouillons e-mail »). Send the notice itself by
  registered letter with acknowledgement of receipt, by a commissaire de justice or by hand
  against signature, then « Marquer comme envoyé »: a refused candidate becomes « Non retenu », a
  notice adds the exit inspection to the property's tasks (LTR-011).
- **Your own words** (LTR-010): « Retoucher le texte » lets you edit the e-mail freely (the
  options no longer change it; « Revenir au texte généré » drops your edits). « Dupliquer » copies
  a letter; « Enregistrer comme modèle » keeps its options and text for next time, without the
  names, dates and amounts — [prénom], [nom], [bien] and [adresse] are filled for each recipient.
  New letters can start from a template.
- **From a contact** (LTR-007): « Échanges » on a contact's page offers « Écrire à partir d’un
  modèle »: the letters that fit them (visit, documents, acceptance, refusal for a candidate;
  notice for a tenant; a free message for anyone), and your templates for each. A letter marked
  as sent is added to their exchanges as an outgoing e-mail.
- **Leases**: « Courriers » lists the leases of your properties with a link to each lease page.
  There, « Modèles de bail » saves the ticked clauses and options as a template and applies one to
  another lease; the tenant's identity and the home's description are kept (LTR-012).

These letters are a careful base, not legal advice: for a notice, check the dates and, if in
doubt, ask an ADIL (free legal advice on housing).

## Inventory

« Inventaire » on a property (not for an open parking space).

- **Rooms**: add one from a template (« Ajouter la pièce et ses objets ») or empty; rename,
  reorder, delete once empty (INV-001).
- **Items**: each item is one line: its name (with brand and notes), quantity, category,
  condition, purchase document and photos. Tap the name to open its panel: label, condition,
  quantity, category, brand and model, notes, purchase document (an invoice of the property),
  purchase date and price, its photos; « Déplacer, dupliquer, supprimer » holds the rarer actions
  (INV-002, INV-014). « Enregistrer » updates that line only. Every action stays on the page
  (INV-012). The room's own actions (rename, reorder, delete) are under « Gérer la pièce ».
- **Bulk condition**: tick items and set their condition at once.
- **Photos** (INV-003):
  - The camera button of a line takes a picture with the phone or picks files; they are added to
    the property's gallery and linked to the item.
  - The folder button (« Galerie ») opens the gallery in a window. « Suggérées » comes first: photos whose caption or
    file name holds a word of the item (« fourchette.jpg » for « Fourchettes »). Then the photos of
    the item's room (a photo filed under « Salon » is offered for an item of the « Séjour »), then
    the other rooms, all shown at once in small tiles (three per row on a phone, where the
    window opens from the bottom of the screen). Type in the filter to narrow them by name or
    caption. Tap the photos to tick or untick them, then « Enregistrer »: several photos are
    linked or unlinked at once. « Nouvelle photo » takes or imports a photo from the window: it
    is added to the item at once, and the window closes.
  - **Zoom, crop, draw** (INV-013): tap a photo of the item (or the pencil on a photo of the
    gallery, before linking it). « Agrandir » zooms in (at 100 % the whole photo fits the
    window; − goes down to 50 %), « Recadrer » keeps the part you drag,
    « Dessiner » draws freehand to point at a scratch or a stain (colour, width, « Annuler le
    trait »). Only the numbers are saved: the original photo stays untouched in the gallery and
    for the other items, and no copy of the image takes up space.
  - Unlinking or deleting an item never deletes a photo.
- **Filters**: condition, category, text.
- **Import and export**: « Exporter en CSV » (French spreadsheet format), « Importer » (that CSV
  or JSON) to complete, fill the gaps or replace the inventory, after a preview; a replacement can
  be undone, photo links included (INV-010, INV-011).
- **Print**: see [Printing](#printing).

## Check-in and check-out reports

« États des lieux » on a property.

1. **Entry**: « Faire un état des lieux d’entrée » snapshots the active inventory (INS-001).
2. **Fill** on a phone: for each element tap its condition (the chosen one is filled and bold;
   INS-007), tick « Vérifié », take a photo with the camera button. « Détails » opens the rest:
   quantity, comment, the report's photos (« Retirer »), « Signaler un problème », and the
   **photos of the inventory** — those of the item, then of the other items of the room. Tap one
   to see it large; « Utiliser » adds it to the report, so there is no need to take the same
   picture again (INS-008). A room's general condition, notes and photos are under « État
   général, notes et photos de la pièce ». Add meter readings and missing elements. Everything is
   saved as you go (INS-002); on a long report the rooms load as you scroll.
3. **Finalize** once every line is checked; the report becomes read-only until reopened with a
   confirmation (INS-003).
4. **Report**: « Rapport imprimable »; tick « Ajouter une annexe photo » then « Actualiser le
   rapport » to add the photos.
5. **Exit**: « Créer l’état des lieux de sortie » from the entry report. « Comparer avec
   l’entrée » flags what got worse or
   better; issues record the costs charged to the tenant, in cents (INS-005), used by the deposit
   statement.
6. **Apply to the inventory**: after a preview, tick the conditions to copy to the inventory
   (INS-004).
7. **Signed copy**: upload the signed scan; it is filed with the property's documents in
   « Locataires et baux » (INS-005).
8. **Sign electronically** (« Signer », once finalized; INS-010, INS-011):
   - *On site*: on the phone or tablet, the landlord (or « Utiliser ma signature enregistrée »)
     and each tenant sign with a finger. Each signature records the report's exact content.
   - *From home*: « Créer le lien de signature » gives the tenant a personal link, valid 14 days,
     sent by e-mail or to copy. They read the report with its photos, tick « J'ai lu l'état des
     lieux et je l'approuve » and sign; you are notified.
   - Once both have signed, the signed PDF is filed in « Locataires et baux », used by the
     « Dossier du bail », and can be sent by e-mail; the tenant also finds it in their portal.
   - For an entry report, the tenant can ask to complete it for 10 days (the first month of the
     heating period for the heating) from the portal or the link; each request is added to the
     PDF and becomes a task. Reopening a signed report deletes its signatures.
9. **On paper**: « Imprimer un état des lieux à remplir à la main » prints the inventory's rooms,
   items and quantities with a box per condition to tick, observations, free lines and notes per
   room, meters, keys and signatures. Choose the kind and the tenant or leave them to write by
   hand; untick the standard surfaces (floor, walls…) if you do not want them (INS-009). The
   header carries the landlord, a representative line and, for an exit, the tenant's new address
   and the entry report's date, as décret n° 2016-382 requires.
   « Présentation : Bailleur, locataire, constat final » prints instead the condition you state
   (from the inventory) in a « Bailleur » column, a « Locataire » column the tenant fills only if
   they disagree, and a « Constat final » column agreed together in case of disagreement; quantity,
   observations (the inventory's notes) and room notes stay (INS-018). If you cannot agree, the
   law provides a report by a commissaire de justice at shared cost.

## Listings and short stays

### Listings

« Annonces » (property page, « Prêts et annonces »): a new listing is prefilled from the property,
the current lease, the DPE and the photos in their order; the furnished inventory can be inserted
(LET-001). The editor warns when the listing exceeds a platform's limits (title, text, photos;
LET-002). « Mode publication » lets you copy each field, tick your progress and download the
photos as a numbered ZIP (LET-004). Publishing records a snapshot; closing records the outcome;
« Dupliquer » starts a new draft (LET-003). The application never publishes anything itself.

### Short stays

« Locations courtes »: stays with dates, platform, amount, fee and tourist tax; overlapping dates
are refused. A month calendar, the year's nights, occupancy and net income, and a warning near the
120-night limit of a main residence. The net income goes to the finances (FIN-020).

## Finances

### Expenses

On a property's « Finances » tab: expenses with date, category, label, amount, optional company,
address, notes and « récupérable » flag (recoverable from the tenant; FIN-001). « Ajouter depuis
les factures du bien » turns invoices and bills filed as documents into expenses, with a
suggested category; documents already used, or linked to a contract payment, are not offered
again (FIN-004, UPK-032).

### Yearly summary

« Finances »: per property and in total, the rent and charges received, the expenses by
category, the result and the gross yield, exported as CSV (FIN-003). Each total shows its change
from the previous year, and « Mois par mois » charts income and expenses month by month (hover a
bar for its amount, « Voir les montants » for the table). « Taux d’encaissement » compares what
was received with what was due for the months already due that year. A property's page adds the
net yield and the cash flow of the year, also per month (FIN-005).

The yields are computed on the acquisition cost: the purchase price plus the « Frais de notaire »
of the property's general information, typed as an amount (« 15000 ») or a percentage of the
price (« 7,5 % »). The LMNP depreciation of the building uses the same cost (FIN-006).

Two tabs sit above the figures. « Vue fiscale » is the view for the tax return: loan interest,
insurance and fees are expenses because they are deductible, while the capital repaid is not a
charge and is left out. « Finances réelles » is your bank account's view: receipts, expenses paid
and everything paid to the lender (capital included, from the schedule of each accepted loan),
giving the cash flow per property and per month. The interest recorded as an expense is not
counted twice (FIN-007).

### Tax return

« Finances → Déclaration » (previous year by default):

- **Unfurnished** (form 2044): the lines filled from rents and expenses, micro-foncier against the
  real regime, and how a deficit splits between global income and carry-forward (TAX-001,
  TAX-002).
- **Deductible share**: each expense counts for its « Part déductible des impôts », shown in the
  « Déductible » column of a property's expenses. Left empty, it follows the category and the
  regime: for an unfurnished home, works of repair, maintenance and improvement, property tax,
  insurance, condo fees, management and loan costs are 100 % deductible, recoverable charges are
  not, and « Autre » or utilities wait for you to give a rate; for a furnished home (LMNP),
  everything spent for the rental is deductible. Type 0 % for construction or enlargement works,
  or a partial rate for a mixed expense (TAX-005). The micro regimes ignore expenses.
- **Furnished** (LMNP, BIC): micro-BIC against the real regime with the depreciation of the
  building (price and notary fees, land share excluded, over 30 years) and of furniture, which may not create a deficit
  (TAX-003).

### Accounting export (FEC)

« Finances → FEC » downloads the year's entries in the official FEC format, balanced, on the
French chart of accounts, for an accountant (TAX-004).

### Landlord entities (SCI and indivisions)

« Finances → SCI » lists your entities (SCI à l’IR or à l’IS, indivision) with name, SIREN and
address (PROP-010). A property « Détenu par » an entity names it as landlord on generated
documents, and the finances, tax page, CSV and FEC take a « Détenteur » filter.

## Loans

« Prêts et annonces → Demandes de prêt »:

- **Application file**: sections from a template (identity, income, project…); attach documents
  to each section, mark sections waived; progress counts them (LET-020). « Télécharger le
  ZIP » builds a ZIP with one folder per section, sensitive documents only on request
  (LET-022). Offers are compared on monthly payment and total cost (LET-021).
- **Schedule** (« Tableau d’amortissement »): computed like the bank's table, to the cent: monthly
  interest on the remaining capital, borrower insurance on the remaining or initial capital (or a
  fixed amount), a first broken period counted in days, fees at the release of funds, roundings on
  the last installment (LOAN-001 to LOAN-003). The installment printed by the bank is checked
  against the computation (LOAN-004). Totals per year, detailed table, CSV.
- **Deductible costs**: « Ajouter aux dépenses » files a year's interest, insurance and fees as
  one « Intérêts d’emprunt » expense and updates it when the loan changes (LOAN-005). The
  property's finances show each loan's year (LOAN-006).

## Upkeep: tasks, agenda, contracts, diagnostics, claims

### Tasks and agenda

Each property has an « À faire » list (optional due date; FIN-030). « Agenda » gathers every
deadline: rents, revisions, tasks, lease ends, deposit returns, diagnostics, contract renewals,
guarantees, maintenance, and the tenant's yearly home insurance certificate (FIN-031, TEN-032:
« Reçue » on the agenda or on the tenant card records it and sets the next reminder a year later). « Ajouter à mon calendrier » downloads them as `.ics`. Late deadlines are listed apart,
above the coming ones, on the agenda and on the dashboard. A task has « Fait » and « Reporter »
(tomorrow, in a week, in a month) right in the list.

Events and tasks take details: start and end time, place and people for an event; time, place,
people and notes for a task (« Heure, lieu, personnes, notes » under the new task, the pencil to
change an existing one). They show under the title, the agenda sorts a day by time, and the
calendar export and Nextcloud get timed appointments with their place (FIN-032).

**Lists for the day (« Mes listes »)**: what to do and bring for a lease signing, an entry or exit
inspection, a visit, works or a general assembly. The application proposes a list for each; rewrite
yours (one item per line, « À faire » and « À prendre ») or go back to the proposed one. Agenda
entries get the list their kind or title suggests: an « État des lieux » event, a task « Signature du
bail », a candidate's visit (now shown on the agenda, as is a coming lease's move-in day), a lease end.
Unfold it under the entry (already open for today and tomorrow) and tick as you go; « Liste » picks
another list or « Aucune liste » for this entry. Reminders: the morning phone notification gives,
the day before and on the day, what is left to bring and to do; the `.ics` file and Nextcloud carry
the list and two alarms, the day before and on the day (FIN-033).

**Nextcloud**: « Mes réglages → Nextcloud : agenda, tâches et contacts » sends deadlines to a Nextcloud
calendar and keeps tasks in sync both ways (a task ticked on the phone is ticked here; INT-001 to
INT-005). Use an app password; a self-signed certificate may be accepted explicitly.
« Envoyer vers Nextcloud » on a contact's page copies it to your Nextcloud address book (the one
named in the settings, « Contacts » by default); sending again updates the same card. Without a
Nextcloud account in your settings the button is disabled (INT-006).

### Property contracts

« Contrats »: landlord insurance (PNO), unpaid-rent insurance, home and building insurance,
electricity, gas, water, internet… with provider, number, cost, payer, renewal date, phone,
customer area and key details (UPK-030). The page warns when there is no landlord insurance.
« Seulement entre deux locataires » marks a subscription taken during a vacancy: it is listed « à
résilier » once the property is let (UPK-031). « Enregistrer un paiement » records an expense,
with its bill; a bill linked to a payment is never counted twice (UPK-032).

### Maintenance contracts

« Contrats d’entretien » (boiler, chimney, air conditioning…): company, period, next date, cost. A
task is created 30 days before each date, one cycle at a time (UPK-010).

### Diagnostics

« Diagnostics »: DPE (with its class), ERP, electricity, gas, lead, asbestos, surface, noise,
termites, with their end of validity computed by the legal rule when left empty (UPK-001); the
form shows the fields of the chosen kind. Diagnostics to renew and the rental ban of homes rated
G (2025), F (2028) or E (2034) appear in the agenda (UPK-002). A diagnostic can be linked to its
report among the property's documents (PROP-002).

### Insurance claims

« Sinistres »: kind, date, insurer, claim number, estimated amount, status (to declare, declared,
expert visit, accepted, compensated, refused, closed) and compensation. A claim not yet declared
shows its deadline: five working days, two for a theft (UPK-020, UPK-021).

## Contacts and exchanges

### Contacts

« Contacts »: people and organizations, private to the user who created them (ACC-023), with
several e-mails and phones (one main each; CON-005), aliases, roles on properties (syndic,
plumber, notary, tenant…; a role may be former, « Ancien syndic »; TEN-012), documents where they
appear and loan applications (CON-002). Contacts found in documents are suggested (CON-003); two
contacts can be merged (CON-004). A contact who is the tenant of a lease in progress cannot be
deleted (CON-007).

« Lier en une fois les documents d'une recherche », on a contact page, takes the search of the
Documents page (property, folder and its subfolders, words, category, tag, name, file type,
dates) and links every document it finds to the contact, with a role; « Voir ces documents »
shows them first in a new tab. Documents of a loan application can still be linked at once
(CON-011). « Garder cette recherche » (ticked by default) saves it: each document added later,
or changed so that it now matches (a category or a tag set after the upload), is linked too.
Several searches can be saved per contact; they are listed in words with « Voir » and « Ne plus
lier », which keeps the links already made (CON-012).

« Genre » on a contact's form (Femme, Homme, Autre, Non renseigné) decides how the letters and
e-mails address the tenant, candidate or guarantor linked to it: « Bonjour Madame Martin, »,
« Madame, », « née le … » in the lease and the surety deed. « Autre » and « Non renseigné » keep
« Madame, Monsieur » and the name alone. In your own texts, `{civilité}`, `{nom_civilité}` and
`{genre}` give the same (CON-013).

The contact card is the reference for the people of a lease: change a guarantor or a tenant on
« Locataires et historique » and its card follows; change the card and the lease follows (the
guarantor's name, e-mail, phone and address; the tenant's e-mail, phone and name). Old e-mail
addresses and numbers stay on the card as secondary values (CON-014).

### Exchanges

Each contact has a timeline « Échanges », also shown on the property page: e-mails, calls, visits
and notes. A note can be added by hand (COM-020).

- **Gmail**: « Mes réglages → Comptes Gmail » (several accounts; an app password and IMAP
  enabled). Synchronisation is read-only and keeps only the headers of messages exchanged with
  your contacts, never their content (COM-001). « Ouvrir dans Gmail » opens the message in the
  right account (COM-004). Attachments can be imported as documents, one message at a time
  (COM-003).
- **Sending**: receipts, notices, reminders and candidate e-mails go out through your own account
  (SMTP), only when you click (COM-030).

#### Setting up a Gmail account

1. In Google, turn on two-step verification, create an **app password**, and enable IMAP in
   Gmail's settings.
2. « Mes réglages → Comptes Gmail → Ajouter »: address, app password (stored in the database,
   never shown again; alternatively the name of an environment variable holding it), folder.
3. Folder: `[Gmail]/All Mail` by default (`[Gmail]/Tous les messages` in French). If it does not
   exist, the folder Gmail marks as « all mail » is used, whatever the account language. Do not
   use `INBOX`: sent messages are not there. The « Sent » folder is read too, and a message seen
   twice is kept once.
4. « Tester la connexion », then « Synchroniser ». The first synchronisation starts from the date
   you choose, else from the earliest link of the contact to a property, else one year back;
   later ones start three days before the last message known. Accounts set to « Synchronisation
   automatique » are read every `MAIL_SYNC_INTERVAL_MIN` minutes.

The mailbox is opened read-only (SELECT, SEARCH, FETCH with `BODY.PEEK`); the only write is the
draft saved when you ask for one (lease draft, revision letter). The first account also sends
e-mails: the SMTP server is derived from IMAP (`imap.gmail.com` → `smtp.gmail.com:465`) or typed
in the advanced options (`host` or `host:587` for STARTTLS). « Ouvrir dans Gmail » searches the
message by its Message-ID in the right account
(`https://mail.google.com/mail/u/<address>/#search/rfc822msgid:<id>`).
- **Calls**: no free API lists phone calls. Set your calls folder in « Mes réglages », then
  import an « SMS Backup & Restore » XML export or a CSV (any column order, French or English
  headers `Date`, `Numéro`, `Type`/`Sens`, `Durée`; separators `;` `,` tab or `|`) from the
  « Appels » page; a preview comes first and importing twice changes nothing. Files dropped in
  the calls folder (for example by Tasker into a Nextcloud folder) are imported, then deleted
  once imported; an unreadable file is kept. A Tasker file without header follows
  `CALL_IMPORT_COLUMNS`. Calls with unknown numbers leave no trace (COM-010 to COM-012).
  Without a calls folder every call feature is hidden.

## Your settings

« Mes réglages » (« Plus » on a phone):

| Section | What it does |
| --- | --- |
| Mon profil | Identity printed as landlord (PROP-011). |
| Ma signature | Handwritten signature (PNG or JPEG), cropped and printed on PDFs (PROP-012). |
| Mes comptes bancaires (RIB) | Several IBANs, each with the RIB document of the bank, one by default; offered in the e-mails asking for a payment (RENT-032, below). |
| Comptes Gmail | Reading exchanges and sending e-mails (COM-001, COM-030). |
| Dossier des appels | Calls folder (COM-012). |
| Nextcloud : agenda, tâches et contacts | CalDAV synchronisation (INT-005). |
| Notifications | « Activer sur cet appareil »: a morning digest of the day's deadlines and late rents, plus server alerts (INT-010 to INT-012). The weekly summary by e-mail (Mondays: unpaid rents, late deadlines and the week's) is ticked here too; it needs your profile e-mail and a mail account (INT-013). |

**Bank accounts** (RENT-032): add each account (name, holder, IBAN, BIC, bank) and, if you have it,
the RIB the bank gives you (PDF or image). The IBAN is checked with its key. In the e-mails
prepared by the application — a letter (the proposal ticks your default account), the lease's
draft, the lease dossier, the annexes after signing, the charges regularisation (« Préparer
l'e-mail au locataire » on its page) — choose « Coordonnées bancaires dans l'e-mail »: the holder,
IBAN, BIC and bank are written before your signature and the RIB is attached. The rent notices and
reminders sent by e-mail give your default account, without the file.

Other tools: « Sécurité » (password, authenticator codes, passkeys, devices; ACC-010 to ACC-018),
« API et webhooks » ([api.md](api.md)), « Sauvegardes et export »
([operations.md](operations.md#backups)), « Données personnelles », « Utilisateurs »
(administrator only; ACC-003), « État du service » ([operations.md](operations.md#health-and-status)),
« Mise à jour » (administrator only, when `APP_SELF_UPDATE=1`: fetch a branch, review its commits,
check it out and/or update it, restart; new commits on any branch are announced once by a banner
and a notification, « Ignorer » silences them until the next commit; PLAT-031 to PLAT-035,
[operations.md](operations.md#updating-from-the-interface)).

## Your own templates

« Mes modèles », under the tools, sets once for all your properties what the forms offer; other
users keep theirs. Each section has a « Revenir … » button back to the application's lists, and a
lease or a letter already filled keeps what it holds (LTR-013).

- **Bail**: for each field with suggestions to tick (heating, equipment, furniture, charges,
  clauses particulières…), untick what you never use and add your own, one per line: they show
  after the others in the lease form and the property's « Descriptif pour le bail ». For the
  optional clauses, choose those offered and those ticked for a new lease.
- **Courriers**: for each kind of letter, what is ticked or chosen when you create one (tone,
  closing, delays, what to bring to the signing…), the wording items no longer offered, and your
  own phrases (« [prénom] », « [nom] », « [bien] », « [adresse] » are replaced): each becomes a
  box in the letter, ticked by default or not, and goes just before the signature.
- **Pièces à demander**: the lists of documents asked of candidates and guarantors, with the
  `[si …]` cases above.

Your own **optional lease clauses** (LTR-016) are added under « Clauses facultatives »: a name, the
text printed in « Clauses particulières » when the box is ticked on a lease, and whether it is
ticked for a new lease. A lease filled before does not get it by itself.

**Obsolete elements** (LTR-018): tick « Obsolète » next to an optional clause, under « Marquer
obsolète » in a suggestion field, on one of your clauses or on one of your phrases. Nothing changes
in the documents: the element stays offered and printed. It is only flagged « obsolète » in the
lease form and the letter editor, and a notice lists those ticked, so you can check they are still
right.

**Sharing** (LTR-019): under « Partager », choose a user (or all of them), the parts to send (Bail,
a kind of letter, Pièces à demander) and a word. A copy is sent: your later changes are not, and
nothing about your properties, tenants or candidates is. The recipient sees it at the top of « Mes
modèles » and chooses, part by part, « Ajouter à mes modèles » (your own suggestions, clauses,
choices, options, phrases and document lines are added to theirs; their own settings stay),
« Remplacer les miens » or « Ignorer ». You can withdraw a share not answered yet.

The page ends with « Variables et conditions : mode d’emploi » (LTR-017): every variable with an
example and a condition to test it, the operators, complete examples and the error messages.

Each kind of letter can go further (LTR-015):

- **Options et choix**: rename a choice by typing its new name, untick « Proposé » to hide it, add
  your own (a tone « Amical » that writes like « Chaleureux », a closing « À très vite »).
- **Vos options**: your own tick boxes, lists or free texts, offered in every letter of the kind
  under « Vos options » and usable in your texts (« Relancer plus tard » is `{relancer_plus_tard}`).
- **Votre message**: write the e-mail yourself. « Partir du texte de l’application » starts from
  `{salutation}`, `{texte_application}`, `{phrases}` and `{signature}`; click a variable on the right
  to insert it; « Voir l’aperçu » writes it for one of your candidates or tenants before saving.

Texts accept variables and conditions (LTR-014), for example:

```
{salutation}

{si statut = Visité}Merci d’être venu(e) visiter {bien}.{fin}
{si situation contient étudiant}Pensez à votre certificat de scolarité.
{sinon si garantie = Visale}Merci d’ajouter votre visa Visale.
{sinon si non garant et taux < 3}Un garant renforcerait votre dossier.{fin}
Le loyer est de {loyer} hors charges ({loyer_cc} charges comprises).

{signature}
```

Comparisons ignore case and accents; `et`, `ou`, `non`, `contient`, `>`, `<` are available; `{{`
writes a brace. The same works in your phrases, in a text retouched inside a letter, and in your
own lease clauses (`{si meuble}…{sinon}…{fin}`, `{loyer}`, `{duree}`…).

## Sharing, roles and the tenant portal

### Sharing a property

« Partage »: share a property with another user as « Propriétaire » (everything, including
sharing), « Gestionnaire » (edits, does not share) or « Lecture seule » (reads only). A property
always keeps an owner (ACC-020, ACC-021). Contacts are not shared.

### Tenant portal

« Espace locataire » on a current lease creates a secret link for the tenant, without account:
their rent and due day, whether they are up to date, their receipts (PDF) and a form to report a
problem, which becomes a task and a notification. Only a hash of the link is stored; it is shown
once, can be replaced or switched off, and stops some time after the lease ends (TEN-050,
TEN-051). The tenant must be able to reach the application (public address or VPN).

## Personal data

« Données personnelles » lists former tenants whose lease ended more than
`PRIVACY_RETENTION_YEARS` years ago (5 by default) and anonymizes them: names and contact details
go, amounts stay for the accounts (TEN-040). On a contact page, « Ses données (RGPD) » downloads
everything held about that person (TEN-041). Candidates' documents are never stored (LET-011).

## Printing

Pages meant for paper print cleanly from the browser (« Imprimer », or Ctrl+P, then « Enregistrer
au format PDF » to keep a file):

- **Inventory**: a document titled « Inventaire et état détaillé du mobilier » with the property,
  one table per room (item, quantity, category, condition, brand and model, notes) and signature
  blocks for landlord and tenant. Tick « Inclure les photos à l’impression » to add each item's
  photos, full size, with their crop and drawing; a photo shared by several items is printed
  once, with the list of its items.
- **Check-in report**: header, meters, one table per room, issues, signature blocks, and with
  « Ajouter une annexe photo » the photos at full width (up to 11.5 cm high).
- **Emergency sheet**, receipts, statements.

Printed pages are A4; table text wraps instead of being cut, table headers repeat on each page,
and a long inventory simply takes more pages (INS-007).

Generated PDFs (receipts, notices, reminders, leases, letters, deposit and charges statements)
are produced by the application itself, without a browser.
