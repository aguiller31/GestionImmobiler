# Gestion immobilière

Application web personnelle de gestion immobilière : utilisateurs sans mot de passe, biens, informations pratiques et base SQLite locale.

La fiche de chaque bien regroupe les informations pratiques, les locataires et leur historique,
le statut loué/vacant, les événements, les contacts, les derniers documents et factures. Les
informations principales, locataires, événements et informations pratiques se modifient depuis
la fiche avec HTMX. La fiche d’urgence est accessible depuis le bien et dispose d’une mise en
page imprimable. Les contacts peuvent être associés à plusieurs biens, demandes de prêt et
documents; leur fiche regroupe les documents accessibles et leurs éventuelles suggestions.

Toutes les actions de l’inventaire (modifier, quantité, ajouter, déplacer, dupliquer, supprimer,
photos, état groupé, filtres) se font sans recharger la page et conservent les filtres affichés.
Après une action, l’application garde la position à l’écran, les panneaux ouverts et le champ actif,
et surligne brièvement la ligne concernée. Les formulaires classiques des autres pages qui
reviennent sur la même page retrouvent aussi la position (via `sessionStorage`).

L’import JSON versionné (`gestion-locative/1`) propose un modèle, un prompt à transmettre
manuellement à une IA externe, une prévisualisation et une application transactionnelle. Le
serveur n’appelle jamais une IA. Les exports et manifestes excluent les documents sensibles.
Les imports sont limités à 5 MiB par défaut (`APP_JSON_IMPORT_MAX_SIZE_MB`, configurable de
1 à 50 MiB); chaque import appliqué est historisé et peut être annulé depuis **Import JSON**.

Les documents et originaux photo sont enregistrés dans une bibliothèque de fichiers réelle,
avec leurs noms d’origine, sous un dossier par bien. La base conserve les liens de classement;
elle ne stocke pas les chemins fournis par les utilisateurs. Les miniatures et versions d’affichage
restent régénérables dans `APP_DATA_DIR/thumbs`.

## Run in dev (Windows / PowerShell)

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:APP_DATA_DIR = ".\data"
$env:APP_LIBRARY_DIR = ".\data\library"
$env:APP_HOST = "127.0.0.1"
$env:APP_PORT = "8000"
$env:APP_MAX_UPLOAD_SIZE_MB = "100"
$env:APP_SQL_ECHO = "0"
$env:MAIL_SYNC_INTERVAL_MIN = "0"   # disable background Gmail sync while developing
uvicorn app.main:app --host $env:APP_HOST --port $env:APP_PORT --reload
```

Open <http://127.0.0.1:8000>. The first time, create a user from **Utilisateurs**.
On a property page, use **Documents** to browse the virtual folder tree, apply its suggested
folder template, upload into the selected folder, and manage sensitive-document flags.
The checkbox in the list header selects every document of the page; when the list has several
pages, a banner then offers to select every document matching the current filters (folder,
search, category, tags…, up to 2 000 at a time) for the bulk actions (move, tag, zip, delete…).
The SQLite database, thumbnails, general temporary files, and trash are stored in `APP_DATA_DIR`.
The original files are stored in `APP_LIBRARY_DIR` (default: `.\data\library`); it can instead
point to a folder synchronized by the Nextcloud desktop/mobile client. Do not synchronize the
database, `thumbs`, temporary files, or trash. Anyone with access to a synchronized library can
read sensitive documents; the app's sensitive flag does not protect the on-disk files.
From a property,
open **Photos** to drop or select multiple images, group them by room/context, edit captions,
choose a cover photo, and view or download originals. Gallery cards load only 320 px thumbnails;
the fullscreen viewer loads a JPEG display derivative capped at 1600 px. Each original is a
separate file in the library; thumbnails and display derivatives are keyed by SHA-256 under
`APP_DATA_DIR/thumbs`. Uploads are processed one at a time. Use **Bibliothèque → Scanner
maintenant** after changing files in Explorer/Nextcloud. A startup scan is enabled by default;
set `LIBRARY_SCAN_ON_STARTUP=0` to disable it, or set `LIBRARY_SCAN_INTERVAL_MIN` to a positive
number of minutes for periodic scans. In-flight uploads use same-directory `*.part` files and
the app ignores them while scanning; Nextcloud Desktop's default exclude list also ignores
`*.part` (customized exclude rules may differ). `LIBRARY_SCAN_NICE=1` lowers scan priority on Linux and
adds a small delay between files. Deleted app files go to `APP_DATA_DIR/trash` and are retained
for 30 days by default (`TRASH_RETENTION_DAYS`).

**Multi-user.** Contacts are private to the user who created them (shared properties do not
share contacts). Each user configures their own Gmail accounts and phone-calls folder in
**Mes réglages** (`/settings/account`); with no calls folder, every call-related menu, filter and
form is hidden for that user. **Documents** in the top menu lists the files of all your
properties (filters: property, category, e-mail attachments, name). Categories include
« Factures courantes » (recurring bills, shown on « Factures » with works invoices, and an
expense category of the same name in **Finances**) and
« Attestations » (insurance certificates, attestations…). After an upload, and in each
document's edit form, the app suggests a category, date, amount, supplier and a readable name, read
from the file name and the first two pages of a PDF (no OCR for images); nothing is changed until
you click « Appliquer ». Each property page ends with
an **Historique du bien** timeline (user actions, e-mails/notes with your contacts, calls if
enabled, events). Background Gmail sync runs every `MAIL_SYNC_INTERVAL_MIN` minutes (default 60,
`0` disables it); one failing account is recorded and does not stop the others.

**Rent payments.** Set a tenant's **Jour d’échéance du loyer** (1–31; days past the end of a
short month mean its last day) and optionally the month tracking starts (default: current month,
so older months are never flagged). Each tracked month appears as a toggle on the tenant card;
click it when the rent arrives. A month is overdue when today is after its due date and it is
not checked: the dashboard lists every overdue month with a **Marquer payé** button, and the
property page shows a banner and a « Loyer en retard » badge on the tenant. Payments appear in
the property timeline.

**Rent receipts (quittances).** Each month checked as paid has a printable receipt (tenant card →
« Quittances et reçus »); print it or save it as PDF from the browser. The amounts are the ones
of the lease when the month was checked, so a later revision does not change old receipts. Enter
your profile once in **Plus → Mes réglages → Mon profil** (first and last name, postal address,
phone, e-mail; the address is required on a receipt). Each receipt also has a « PDF » link
(generated by the app, no dependency) and « Envoyer par e-mail ».

**Names and addresses on documents.** Receipts, rent notices, reminders, leases, amendments and
deposit statements show the landlord as « Prénom Nom » with the profile's address, phone and
e-mail (the user name when the profile is empty), and the tenant with their postal address: the
address of their contact card, else the rented home (except for a parking or a cellar, where
nothing is printed). E-mails are sent under the same « Prénom Nom ».

**Signature.** In **Mes réglages → Ma signature**, import a photo or scan of your handwritten
signature (PNG or JPEG): the background is cropped and the image, kept as a small JPEG in the
database, is printed on receipts, notices, reminders, leases, amendments, deposit and charge
statements.

**Unpaid rent.** When a lease has late months, its card shows the amount due and offers a
friendly reminder (by e-mail, or as PDF) and a formal notice (« mise en demeure », PDF to send by
registered mail, and by e-mail), with an 8-day deadline. Each sending is kept in the lease
history, and the card shows the date of the last reminder.

**Property page.** The page of a property is split into tabs: Aperçu (details, rent, practical
information, tenants, keys), À faire et journal, Échanges et contacts, Documents, Prêts et
annonces, Historique. The tab is kept in the address, and a link to a section opens its tab.
Without JavaScript every section shows, one after the other.

**Kinds of property.** A parking space has no inventory, check-in report or short-term rentals,
unless « Box fermé » is ticked on its form. Every property has a « Clés, badges et
télécommandes » list (what was handed to which tenant, and when it came back), shown first for a
parking space or a cellar; an item still out after the end of a lease is flagged. « Modifier » on a
row changes it (type, number, holder, dates, notes).

**Insurances and subscriptions.** « Contrats » on a property lists its insurances (PNO, unpaid
rent, home, building) and subscriptions (electricity, gas, water, internet…). Each one keeps the
provider, contract number, cost, yearly due date, phone, customer area, key details (cover,
excess, meter numbers) and a document of the property. Ticking « Seulement entre deux
locataires » marks a subscription taken in your name during a vacancy: the page reminds you of
it while the property is empty and asks to close it once it is let. « Enregistrer un paiement »
adds the amount to the property's expenses (charges paid between two tenants), with its bill if
you pick one; « Paiements enregistrés » lists the payments of each contract and links a bill to
one afterwards. A bill linked to a payment is no longer offered in Finances, so it is never
counted twice, and Finances flags a bill naming a contract's provider (« Facture EDF ») to link
it there instead. Due dates show in the agenda.

**Lease and amendments.** « Bail et avenants » on a lease fills the standard residential lease
(loi du 6 juillet 1989, furnished or unfurnished) with its rent, charges, deposit and dates, plus a
short form (surface, duration, special clauses, annexes checklist), and writes amendments
(« avenants »). Each one downloads as PDF or is saved in the « Locataires et baux » folder. A
parking space or a cellar rented on its own gets a Code civil contract instead (the loi de 1989
does not apply): free duration (open-ended or yearly renewal), notice period, optional indexation
(ILC, IRL or ICC), space number, vehicle, access devices and use restrictions. It is a starting
point to reread, not legal advice.

**Diagnostics.** « Diagnostics » (property page, next to « Modifier ») keeps the technical
diagnostics of the home (DPE with its energy class, ERP, electricity, gas, lead, asbestos,
surface, noise, termites) with their end of validity, computed from the date when left empty
(DPE 10 years, or the 2022/2024 cut-offs for older ones; electricity, gas and lead 6 years; ERP 6
months). Diagnostics to redo appear in the agenda, and so does the rental ban of homes rated G
(since 2025), F (2028) or E (2034). A missing DPE or ERP is flagged. « Modifier » changes a
diagnostic and links it to its report, chosen among the property's documents.

**Rent control.** In towns with « encadrement des loyers » (Paris, Lille, Lyon, Bordeaux,
Montpellier…), enter the « loyer de référence » and « loyer de référence majoré » per m² from the
prefectoral order in the property details. The app shows the resulting cap (majoré × surface),
warns on a current lease whose rent excluding charges is above it, and prints both values in the
generated lease.

**Tax return.** Finances → « Déclaration » (previous year by default) prepares the unfurnished
rental income: the lines of form 2044 (gross rents, 20 € flat fee per unit, insurance, works,
property tax, condo fees, loan interest) from the rents received and the expenses entered,
leaving recoverable charges out, and compares micro-foncier (30 % allowance, up to 15 000 €) with
the réel regime, including how a deficit splits between global income (up to 10 700 €) and
carry-forward. Expenses filed as « Autre » are flagged. It prepares figures, it is not advice.

The same page covers furnished rentals (LMNP, BIC): receipts of furnished leases and short stays,
micro-BIC (50 % allowance, 30 % for unclassified short stays since 2025) against the réel regime
with all expenses and the straight-line depreciation of the building (purchase price minus 15 %
for the land, over 30 years, prorated the first year), which may not create a deficit; the
excess is carried forward.

Finances → « FEC » downloads the year's accounting entries in the official FEC format (18
tab-separated columns): each rent received (bank / rents and recharged charges), each short stay
(with the platform's commission) and each expense on the account of its category, every entry
balanced, for an accountant or an accounting program.

**SCI and indivisions.** Finances → « SCI » lists the ownership entities (SCI à l’IR, SCI à
l’IS, indivision) with name, SIREN and registered address. Pick « Détenu par » in a property's
form: the entity then appears as landlord on receipts, notices, leases, reminders and deposit
statements (« SCI X, représentée par Prénom Nom », its address and SIREN), and the finances,
the tax page, the spreadsheet and the FEC export take a « Détenteur » filter (all, personal
ownership, one entity). The tax page reminds that an SCI à l’IR files form 2072 and that an SCI à
l’IS needs its accountant (FEC). Deleting an entity puts its properties back in personal
ownership.

**Loan schedule.** A loan application with an amount, a rate and a duration offers « Tableau
d’amortissement », computed like a bank's table: interest of a month on the remaining capital
(rate / 12); borrower insurance as a yearly rate on the remaining capital (decreasing, part of a
constant installment) or on the initial capital, or a fixed monthly amount; a first, broken period
from « Déblocage des fonds » to « Première échéance » counted in days (/ 365); fees (application,
guarantee) at the release of funds; roundings on the last installment. Every installment shows
capital, interest, cumulated interest, insurance, fees and remaining capital, with a total per year
and a CSV export. « Mensualité indiquée par la banque » is only checked against the computation.
« Ajouter aux dépenses » files a past year's interest, insurance and fees as one « Intérêts
d’emprunt » expense (line 250 of the tax return), and updates it if the loan's details change.
A property's **Finances** page shows the year of each accepted loan (installments, capital repaid,
deductible part, capital remaining at 31/12) with the same button.

**Net yield and cash-flow.** A property's Finances page adds the net yield (rents minus the
expenses the landlord keeps, loan interest aside, over the purchase price) and the cash-flow of
the year: everything received minus every expense and the year's payments of accepted loans
(capital, interest, insurance), also shown per month.

**Maintenance contracts.** « Contrats d’entretien » (property page, « À faire » section) lists
recurring maintenance (boiler service, chimney sweeping, air conditioning…) with its company,
phone, frequency, next date and cost. A month before each date, the hourly job adds the task to
the property's to-do list and moves the contract to its next date; the next task only comes once
that one is checked.

**Insurance claims.** « Sinistres » (property information) follows each claim: type (water
damage, theft, glass, storm, natural disaster…), date, insurer, claim number, estimated amount,
then status (to declare, declared, expert visit, accepted, compensated, refused, closed) and the
compensation received. A claim not yet declared shows its deadline (5 working days, 2 for a
theft).

**Tenant portal.** « Espace locataire » on a current lease creates a secret link (no account,
no password) for the tenant: their rent and due day, whether they are up to date, their receipts
as PDF (last 24 months) and a form to report a problem, which becomes a task of the property and
a push notification to its members. Only a hash of the link is stored: it is shown once, can be
replaced or switched off, and stops working three months after the lease ends. The tenant needs
to reach the app (public address or VPN); `/locataire/` pages are rate-limited and never show
anything else.

**Guarantees.** Each lease lists what secures it: guarantors (caution solidaire), a Visale visa or
an unpaid-rent insurance (GLI), with their reference, amount, end date and contact details.
Guarantors and Visale are named in the generated lease, and an end date appears in the agenda.

**Deposit return.** After a departure, « Dépôt de garantie » on the lease computes the legal
deadline (one month after the keys are handed back if the exit inspection matches the entry one,
two months otherwise), lists the deductions (unpaid rent is suggested), the amount to refund and,
when late, the 10 %-per-month penalty. It prints as a PDF statement; once the refund date is
entered the deadline leaves the agenda.

**Candidates.** The « Candidats » tab of a property follows people applying to rent it: contact,
visit, status, monthly income and its ratio to the rent with charges, guarantee and a link to
their DossierFacile file. « Pièces à demander » holds the list of documents asked of candidates and
of their guarantor: copy it or open it in an e-mail, and edit it as plain text (one document per
line, `# Title` for a section, « (selon le cas) » in a title when one document of the section is
enough, « (facultatif) » for a document not counted). The list belongs to the property's owner and
serves all their properties; documents the law forbids asking for (décret n° 2015-1437: RIB,
divorce judgment, photo…) are flagged. Each candidate has checkboxes for the documents received, a
count, what is missing and an e-mail asking for it. A candidate ticks every situation that applies
(CDD, temp work, work-study, student, self-employed, job seeker, retired…): in a « selon le cas »
section of situation lines (`Salarié : …`, `Étudiant : …`), the lines of each of their situations
are all asked and the others dropped. The Visale visa is listed as optional, and e-mails to a
candidate without a guarantor say that a guarantor strengthens the file (Visale is accepted
but weighs less). A candidate can have guarantors (name, relation, net
income): the table adds their income and the ratio of both incomes to the rent, and each
guarantor's documents are checked separately. Without income or under three times the rent, the
page suggests asking for a guarantor and prepares an e-mail giving the reason, offering Visale
too and including a model of the guarantor's sworn statement (a landlord insured against unpaid
rent may not require a guarantor, except from a student or an apprentice). Only the checks are kept, never the documents,
and candidates not chosen are deleted three months later, as the CNIL recommends.

**Shared tenancy.** A lease can have several co-tenants (colocation), each with a share of the rent
(the amount per month is shown) and arrival and departure dates. After a departure the card shows
until when that co-tenant remains jointly liable (six months at most). Co-tenants are named in the
generated lease.

**Short-term rentals.** « Locations courtes » on a property records stays (Airbnb, Booking.com,
direct…) with amount, platform fee and tourist tax, refuses overlapping dates, shows a month
calendar and the year's nights, occupancy, gross and net income, and warns near the 120-night
limit of a main residence. The net income is added to the property's yearly finances.

**Bank statement.** **Finances → Relevé bancaire** reads a statement exported from the bank's
website (CSV with Date / Libellé / Montant or Crédit columns, `;` or `,`, French or English
amounts; or OFX). For each credit it suggests the tenant (same amount as rent + charges, or the
tenant's name in the label) and the month paid (the next one after the 25th); tick, correct,
record. Recorded credits are remembered (`bank_transactions`), so importing the same statement
again never records a payment twice. Only leases with a due day and properties you may change
are offered.

**Payment notices and e-mails.** On the tenant card, « Avis d’échéance et e-mails » sends the notice
of the next due month (PDF) with your own mail account, and lists everything sent. In the lease
form, two boxes make it automatic: the notice a week before each due date, the receipt as soon as
the month is fully paid (checked hourly, never twice for the same month; sent by the first owner
of the property who has a mail account). A sent e-mail also appears in the contact's exchanges.

**Merging properties.** When the same property was created twice, « Plus → Fusionner avec un
autre bien… » (owners of both only) shows what will move and lets you choose, field by field,
which information of the property card to keep (empty fields are filled from the other one,
notes can be combined). Then everything is re-attached to the kept property and the other one is
deleted. Conflicts: folders and inventory rooms with the same name are merged, a file name
already taken gets a « (2) » suffix (files added by hand in the folder on disk move too),
identical contacts links and key infos are not duplicated, members keep their highest role, and
identical files are kept and listed so you can tidy them up. Files are moved first and put back
if the database update fails.

**Partial payments.** A month can be paid in several transfers: « J’ai reçu un montant » under
the month grid adds the amount received. The month shows ½ with what remains until the total
reaches rent + charges, then it turns paid. Overdue alerts show the remaining amount, a partially
paid month gets a « reçu » (not a quittance, as the law requires), and the finances count what
was actually received (split between rent and charges in proportion). Clicking a month still
marks it fully paid; more than the amount due is refused.

**Charge regularisation.** In a property's **Finances** tab, « Régularisation des charges »
compares, per lease and year, the recoverable expenses (those ticked « récupérable ») with the
charge provisions called over the year. The tenant's share is prorated by days of occupation,
and split between leases that overlap (flat share); vacant days stay with the landlord. Each
lease opens a printable statement by category where you can adjust the amounts, record it, mark
it as paid or refunded, and apply the suggested new monthly provision to the lease.

**Rent revision (IRL).** On a current lease, « Réviser le loyer (IRL) » takes the old and new INSEE
indices, shows the new rent while you type, then updates the lease and keeps the history. A
badge tells when the lease anniversary has passed without a revision. Indices are typed in by
hand: the application never contacts INSEE. « Ne pas réviser » (on the lease, or « Ignorer » in the
Agenda) skips one anniversary: the next one is suggested a year later; « Annuler » undoes it.
The revision day is the lease anniversary, unless the lease sets another one: fill « Date de
révision du loyer » on the tenant (only day and month count, for example 1 January). It is used
for the badge, the Agenda and the lease printed by the application.
Give the quarter and year of the new index too: once a revision is applied, the lease offers
« Lettre PDF », the letter telling the tenant (sender and date, recipient, subject, the indices of
both years, the computation, the new rent with and without charges, signature; worded for a
parking space or a cellar under the Code civil), and « Préparer l’e-mail avec la lettre », which
saves an e-mail with the PDF attached in the drafts of your mailbox and links to Gmail's drafts,
so you check it and send it yourself. Both stay in the revision history.

**Finances.** Per property (**Finances** tab) you record expenses (works, property tax, condo
fees, insurance, loan interest, management fees), optionally linked to the invoice document. The
**Finances** page sums, per calendar year, the rent and charges received (from the checked
months), the expenses by category, the result and the gross yield (rent / purchase price), and
exports everything as a CSV for a spreadsheet (semicolons, comma decimals).
Each expense can carry the company, its address and a free note, and can be edited later; a
company already known (an organization contact, or an earlier expense) is suggested and its
address filled in. The CSV export includes these columns. On a property's Finances page, « Ajouter depuis les factures du bien » lists the property's
invoices (« Factures & travaux » and « Factures courantes »: electricity, water, internet,
insurance premiums…) dated in the selected year or undated, with the amount, a
label and a suggested category prefilled: tick some and they become expenses linked to the
invoice. Invoices already turned into an expense that year, and those tagged « Avant achat »,
are not offered.

**Tasks and agenda.** Each property has an « À faire » list (optional due date). The **Agenda**
page, and an « À venir » block on the dashboard, gather dated events, tasks, lease ends, the
deadline to return a deposit (2 months after the lease end) and rent revision dates. « Ajouter à
mon calendrier » downloads them as an `.ics` file for phone or desktop calendars. Events and
tasks can also be added directly from the Agenda page.

**Nextcloud agenda and tasks (CalDAV).** Each user connects their own Nextcloud account in
« Mes réglages » → « Agenda et tâches Nextcloud »: server address (e.g. `https://cloud.example.fr`),
user name, an **app password** (Nextcloud → Paramètres personnels → Sécurité → « Créer un nouveau
mot de passe d’application »; stored in the database, never shown back) and the names of the
calendar and of the task list (the same name by default: one calendar holding both). Missing
calendars are created. For a local server with a self-signed certificate, tick « Accepter un
certificat HTTPS non vérifié » (per account; traffic stays encrypted but the server identity is
not checked). What is synchronized:

- events, and deadlines (lease ends, deposit returns, rent revisions) → one way, app → Nextcloud;
- tasks → both ways: ticking, re-opening, renaming or changing the due date in Nextcloud
  (phone, Thunderbird, Tasks app…) is applied in the app; a task deleted in Nextcloud is marked
  done. Tasks created directly in Nextcloud are not imported.

Changes are sent a few seconds after each edit, then every `CALDAV_SYNC_INTERVAL_MIN` minutes
(default 15, `0` = only on edits and the « Synchroniser » button); `CALDAV_TIMEOUT_SEC` bounds
each request. Disconnecting leaves the Nextcloud calendars untouched.

### Nextcloud setups

1. **Synced folder:** point `APP_LIBRARY_DIR` to a folder synchronized by a Nextcloud client.
   The application and Nextcloud clients can run on separate machines. The app scans for external
   renames, moves, additions, and removals; recently modified files are picked up by a later scan.
2. **Nextcloud on the same Raspberry Pi:** point `APP_LIBRARY_DIR` to a local folder and expose
   it to Nextcloud as local external storage. After app writes, run `occ files:scan` for that
   storage (or configure an appropriate periodic server-side rescan); desktop-client `*.part`
   exclusions do not apply to a local server-side scan.

Do not place the SQLite database or thumbnails in the library. Those are private application
state and must not be synchronized with Nextcloud.

### Move existing hash storage

Run a dry-run first; it writes a CSV plan under `reports/` and does not copy files:

```powershell
python scripts/migrate_to_library.py --data-dir .\data --library-dir .\data\library
```

Review collisions and paths in the report, then copy and verify with `--apply`. The old
`data\files` tree is retained. Only after a verified backup and a successful apply should
`--purge-old` be considered; it explicitly removes that legacy tree.
Uploads are limited to 100 MiB per file by default; change `APP_MAX_UPLOAD_SIZE_MB` to
configure the limit (there is no limit on the number of files; behind a reverse proxy, its own
request size limit applies to the whole batch). Files being received are spooled to
`APP_DATA_DIR/tmp` (`APP_TMP_DIR`), not `/tmp`, which may be a RAM disk. Document data is stored by SHA-256, independently of display names.
From the dashboard, open a property to add key information, tenants and events; verify the
rented/vacant status and monthly rent total, then open **Fiche d’urgence** and use **Imprimer**
to check the print layout.

Open **Inventaire** on a property to add rooms from furnished-apartment templates, edit items,
quantities and condition, attach photos, and link same-property purchase invoices or tickets.
The inventory summary is indicative; photos are processed sequentially through the existing
photo storage and thumbnail pipeline. Use the print option to include or omit thumbnails and
export a UTF-8 semicolon-delimited CSV.

Open **États des lieux** from a property to snapshot its active inventory for an entry
inspection, then create the exit inspection from that entry record. The phone-friendly fill
page autosaves edits, supports room/item photos and meter readings, and tracks checked items
before finalization. Compare exits with entries, manage issues and indicative deposit amounts,
print the report with an optional photo appendix, and attach the signed PDF in **Locataires et
baux**. Existing archive PDFs can also be linked as legacy inspections without detail. Issue
totals use integer cents and do not apply wear rules or legal calculations.

Pour importer des données saisies manuellement, ouvrez **Import JSON** depuis la navigation ou
depuis un bien. Téléchargez le modèle et le prompt, transmettez-les avec vos documents à votre
outil d’IA externe si vous le souhaitez, puis collez ou téléversez son JSON. Vérifiez chaque
ligne, désélectionnez les éléments à ignorer et appliquez. Les modifications ne sont enregistrées
qu’après confirmation; **Historique et annulation** permet de restaurer un lot.
Les documents sensibles sont exclus du manifeste et du prompt par défaut.

**Inventaire.** Le JSON accepte une section `inventory` : une liste de pièces (`room`) contenant
leurs objets (`items` : `label`, `category`, `quantity`, `condition`, `brand_model`,
`purchase_date`, `purchase_price_eur`, `purchase_document`, `notes`, `active`). Les libellés
français (« Électroménager », « usé »…) et les dates JJ/MM/AAAA sont acceptés. La page
**Inventaire** d’un bien a aussi un bouton **Importer** qui lit ce JSON ou le CSV de
« Exporter en CSV » (par exemple pour recopier l’inventaire d’un autre bien, ou après l’avoir
modifié dans un tableur). Dans les deux cas, on choisit de **compléter** l’inventaire (un objet
du même nom dans la même pièce est mis à jour, les autres sont ajoutés, rien n’est supprimé) ou
de le **remplacer** (pièces, objets et liens photo actuels supprimés, puis recréés depuis le
fichier). Un aperçu précède toute modification et l’import s’annule depuis l’historique des
imports, liens photo compris.

Pour préparer une annonce, ouvrez **Annonces** depuis un bien. Les champs sont préremplis depuis
le bien, le locataire courant, les informations DPE/GES et les photos ; modifiez-les puis ouvrez
le **Mode publication** pour copier les champs, cocher votre progression et télécharger les
photos ordonnées en ZIP. « Dupliquer » crée un nouveau brouillon sans historique de publication.
L’application ne publie pas l’annonce et ne contacte aucun service externe. Les limites
Leboncoin initiales et la liste de critères sont dans `app/data/listing_platforms.toml` et restent
à vérifier sur la plateforme.

Open **Contacts** to create people and organizations, add aliases and assign property roles.
A role can be marked as former (« Ancien » when assigning it, or « Marquer comme ancien »
later): it reads « Ancien syndic », « Ancien gestionnaire de parking »…, comes after the current
roles on the property and leaves the emergency sheet. A role whose end date has passed counts as
former too; tenant roles follow the leases. The JSON export and import keep it (`"former": true` on a role; an
import can mark an existing role as former, never the other way). Editing a contact updates its leases (name, e-mail,
phone; the postal address is read from the contact). A lease typed or imported without picking
the contact is linked to it when the contact is tenant of the property under the same name,
alias, e-mail or phone.
From a document preview, use **Personnes** to link an existing contact or create one; use a
contact’s **Apparaît dans** section to open or unlink its documents. Full-text contact suggestions
are only searched when **Chercher dans les documents** is clicked and the optional text index is
available. To seed a reviewed TOML list, copy and edit `scripts/seed_contacts.example.toml`, then
run:

```powershell
python scripts/seed_contacts.py --input scripts/seed_contacts.toml
```

The seed script links bank contacts to matching loan applications and uses matching lease dates
to choose current/former tenant roles. It never infers contacts from document filenames; replace
all example property keys and family/notary placeholders before running it.

Import the existing document archive in dry-run mode first. The default mapping is
`scripts/import_mapping.toml`; a CSV report is optional and is never written inside the source:

```powershell
python scripts/import_folder.py "C:\Users\antoi\Nextcloud\Documents\Immobilier\17 av Jean Rieux" --report reports/import.csv
```

Review the report, then add `--apply` to create the properties, folders, documents and loan
application links in the configured `APP_DATA_DIR`. The importer copies files with their original
names into the library and never changes the source. It refuses to apply an import from inside
`data/`.

Run the tests with (`requirements-dev.txt` adds `httpx`, needed by FastAPI's test client;
without it most test modules fail at import):

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest
```

For local query inspection, set `$env:APP_SQL_ECHO = "1"` before starting the app. Bound parameter
values are hidden from SQLAlchemy logs; leave this disabled in Pi deployments.

## Run on Raspberry Pi

See [deploy/README-pi.md](deploy/README-pi.md) for installation, service management, backup and
restore. The application listens on port 8080 there and provides `/health` plus a French `/status`
page. Text search is optional (`FTS_ENABLED=0` disables it); sensitive documents are not indexed
unless explicitly enabled with `FTS_INDEX_SENSITIVE=1`.

**Access from a family member's Windows PC (outside home):** [deploy/windows-client](deploy/windows-client/LISEZ-MOI.md)
is a double-click package that installs WireGuard, an always-on tunnel to the Freebox limited to
the application server, the host name (hosts file, no DNS change) and a desktop icon. The
WireGuard `.conf` is added by hand and never committed.

## Run with Docker

An alternative to the systemd install, on any machine with Docker (amd64 or arm64, so a
Raspberry Pi 4/5 too):

```bash
cp .env.example .env
```

```bash
mkdir -p data backups && sudo chown 1000:1000 data backups
```

```bash
docker compose up -d --build
```

The app listens on port 8000. The database, the library and the uploads live in `./data`, the
backups in `./backups` (both mounted volumes; the container runs as user 1000). `APP_DATA_DIR`,
`APP_LIBRARY_DIR`, `APP_BACKUP_DIR`, `APP_HOST` and `APP_PORT` are fixed by `compose.yaml`; every
other setting comes from `.env`. A health check calls `/health`, and memory is capped at 256 MB
(about 80 MB in use). To upgrade: `git pull` then `docker compose up -d --build`. Changes per
release are in [CHANGELOG.md](CHANGELOG.md); the running version is shown at the bottom of the
sidebar and on `/status`.

## Backups

With `APP_BACKUP_DIR` set, the app makes a backup every night at `BACKUP_HOUR` (local time, default
3; `-1` = only by hand) and keeps the last `BACKUP_RETAIN` (default 7). **Sauvegardes** (Outils)
shows them, the last error if any, and has a « Sauvegarder maintenant » button. A backup holds the
database and every file; unchanged files are hard links to the previous backup, so a nightly backup
costs little space. Each backup is verified (SQLite integrity and the fingerprint of every file)
before older ones are deleted. With `APP_BACKUP_PASSPHRASE`, the database inside each backup is
encrypted (AES-256-GCM, scrypt): keep the phrase somewhere else, it is needed to restore. Put the
backup folder off the SD card (USB disk, or a folder synced by Nextcloud for an off-site copy).
`scripts/backup.py` and `scripts/restore.py` use the same code (restore reads the phrase from
`APP_BACKUP_PASSPHRASE`).

**Full export:** the same page has « Télécharger l’export (.zip) »: the database plus the whole
library (documents and photos by property and folder, original names) and a short French readme.
It needs no backup folder and is readable without the app.

## Personal data (RGPD)

**Données personnelles** (Outils) lists former tenants whose lease ended more than
`PRIVACY_RETENTION_YEARS` years ago (default 5) and anonymizes them in one click: name, phone,
e-mail and notes are cleared, and so is the linked contact (its e-mails, phones, aliases and the
text of its exchanges) when no other lease uses it. Amounts, months paid and receipts stay for the
accounts. On a contact page, « Ses données (RGPD) » downloads everything the app holds about that
person as JSON (right of access).

## Sharing a property

Each property has a **Partage** tab. An owner shares it with another user of the app as
**Propriétaire** (everything, including sharing), **Gestionnaire** (adds and edits everything, does
not share) or **Lecture seule** (sees everything, changes nothing: every change under
`/properties/<id>/` is refused with a 403, and the property bar shows « Lecture seule »). A property
always keeps at least one owner.

## API and webhooks

**Outils → API et webhooks.** A user creates read-only API keys (shown once, only their SHA-256
kept) to read what they can see, with `Authorization: Bearer imm_…`:

- `GET /api/v1/properties` — properties;
- `GET /api/v1/properties/<id>/tenants` — leases of a property;
- `GET /api/v1/agenda?days=90` — deadlines;
- `GET /api/v1/finances/<year>` — the year's totals (amounts in cents).

Webhooks: every action written to a property's history (rent checked, document, task, lease…) is
POSTed as JSON to the webhooks of the property's members, from a background thread (5 s timeout,
no retry; the last status is shown). The body is signed with the webhook's secret:
`X-Immobilier-Signature: sha256=<HMAC-SHA256 hex>`, and `X-Immobilier-Event` holds the action.
`/api/` is exempt from sign-in and CSRF but rate-limited like the tenant portal.

## Administrator

`ADMIN_USERNAME` in `.env` names the only user who may manage users (create, rename, delete,
give a first password); the « Utilisateurs » menu is hidden from the others. Case and accents are
ignored. Left empty, or while no user has that name (first installation), everyone may, so nobody
is ever locked out.

## Sign-in (optional)

By default anyone on the network picks a user in the menu. **Sécurité** (Outils) lets a user choose a
password (10 characters minimum, hashed with scrypt): from then on every device must sign in, the
user switcher disappears and this browser stays signed in. A signed-in user can give a first
password to the other users. Optional 6-digit codes (TOTP: Aegis, Google Authenticator, 2FAS...)
are asked at every sign-in once enabled. Sessions last 30 days after the last visit; the page lists
signed-in devices and can sign them out. After 5 failed attempts from one address, sign-in waits
15 minutes. Forgotten password: `python -m scripts.reset_password "Nom"` on the server removes the
password and the code of that user (nobody left with a password = sign-in off).

**Passkeys:** in **Sécurité**, « Ajouter une clé d’accès » saves a passkey (fingerprint, face or
PIN of the phone or computer; ES256 or RS256, no attestation). The login page then offers « Se
connecter avec une clé d’accès ». Browsers allow passkeys only on `https://` (or `localhost`), and
a passkey is tied to the host name used when it was created: always open the app with the same
address (see « Installable app » for HTTPS).

**Always on:** changes (POST...) coming from another web site are refused (`Sec-Fetch-Site` or
`Origin` must be this site), each address may send 1200 requests a minute (120 on the public
tenant pages and API), and responses carry `nosniff`, `SAMEORIGIN` framing and a same-origin
referrer policy. Behind a reverse proxy, keep the original `Host` header (Caddy and nginx's
`proxy_set_header Host $host` do).

The tenant pages (`/locataire/...`) and the API (`/api/...`) use their own links or tokens.

## Supervision

**État du service** checks, every hour: free disk space (alert under 1 GB or 5 %), backups (last
one failed, or none for 2 days), mail and Nextcloud calendar sync errors. When a check starts
failing, and again when it is fixed, every user gets a notification and an e-mail to their own
address (nothing is repeated every hour; state in `DATA_DIR/monitoring.json`). `/health` returns
the same checks as JSON (`"status": "ok"` or `"problem"`) for an external monitor.

## Notifications

**Mes réglages → Notifications → Activer sur cet appareil** subscribes the phone or computer
(standard Web Push; on iPhone, install the app on the home screen first). Every morning at
`NOTIFY_HOUR` (default 8, `-1` = off) each user gets the deadlines of the day and the late rents;
server alerts use the same channel. The server signs with its own VAPID key
(`DATA_DIR/vapid.pem`, created on first use; not part of the backups) and encrypts each message for
the device (RFC 8291); the browser's push service only relays it. Set `PUSH_CONTACT` to a real
`mailto:` or `https://` address (Apple's push service requires one). Needs HTTPS, like the PWA.

## Installable app (PWA)

The application is a Progressive Web App:

- **Manifest** (`/manifest.webmanifest`): icons (any, maskable, monochrome), screenshots,
  shortcuts (Agenda, Finances, Documents, Importer), `display_override` with
  `window-controls-overlay` on desktop, `launch_handler`, `handle_links`.
- **Service worker** (`/sw.js`, generated from `app/static/js/sw.js` with the asset version):
  precached shell, network-first pages with navigation preload; the last 60 pages viewed are kept
  per user and shown offline with a banner (forms are never replayed). Pages and HTMX actions that
  need the server get a clear French « hors connexion » message. A new version shows
  « Mettre à jour » instead of switching silently.
- **Share target and file handlers**: « Partager » from another app (Android, Windows, ChromeOS)
  or « Ouvrir avec » on desktop lands on `/share`, which files the documents in a chosen property
  and folder (same validation as the documents page).
- **Badging API**: the installed icon shows the number of overdue rents and deadlines.
- Install button (with iPhone instructions), persistent storage request, cross-document View
  Transitions, Speculation Rules prefetch, safe-area insets for notched phones.

Browsers only install a PWA and run its service worker in a secure context: **HTTPS**, or
`http://localhost`. Over plain `http://` on the LAN everything works except installation and
offline mode. See *HTTPS et installation de l’application* in
[deploy/README-pi.md](deploy/README-pi.md): `deploy/creer-certificat-https.sh` creates a home
certificate authority and a server certificate, enabled with `UVICORN_SSL_CERTFILE` and
`UVICORN_SSL_KEYFILE` in `.env`.

## Interface (design system)

No build step and no JavaScript framework: Jinja2 + HTMX + plain CSS.

- **Layout**: a sidebar (navigation, search, user) on wide screens. Below 1024 px it becomes a
  top bar plus a bottom tab bar (Mes biens, Documents, Agenda, Finances, Plus). « Plus » opens a
  native `popover` sheet with the other pages. Each property shows a sticky tab bar (Aperçu,
  Documents, Photos, Factures, Finances, Inventaire, États des lieux, Fiche d’urgence), from
  `partials/property_tabs.html`.
- **CSS cascade layers**:
  - `app/static/css/app.css` declares `@layer pico, legacy, app;` and imports Pico into `pico`.
    It keeps the historical rules in `legacy`.
  - `app/static/css/design.css` holds the current design in `app`, which wins over the two
    other layers whatever their selector specificity.
  - New styles go into `design.css`.
- **Tokens** (`:root` in `design.css`):
  - colours: page `#f3f4f7`, ink `#161b29`, Toulouse woad blue `#2b4c8c` (actions and links),
    brick `#a64f39` for the logo roof, green only for « payé » or « OK » states;
  - radii: 6, 8 and 12 px;
  - controls are 36 px high (44 px on touch screens);
  - panels are flat, with hairline borders.
- **Font**: Instrument Sans, variable and self-hosted (`app/static/fonts/`, SIL Open Font
  License, see `OFL.txt`). It is preloaded and precached by the service worker.
- **Modern CSS** with fallbacks:
  - `:has()`, `color-mix()`, `@starting-style`;
  - `field-sizing: content`, `text-wrap: balance`;
  - `interpolate-size` / `::details-content` for animated `<details>`;
  - cross-document View Transitions.
  - `prefers-reduced-motion` turns animations off.
- **Formatting**: amounts are shown with the Jinja filter `|euros` (`1 234,50 €`) and decimals
  with `|decimal_fr`. Both live in `app/services/formatting.py` and are registered on every
  template environment.

## Vidéo de présentation

`promo/` contient une vidéo promotionnelle d’1 min 25 faite avec Remotion, indépendante de
l’application, ainsi que les scripts qui la rendent reproductible : données de démo créées à
travers l’application, captures d’écran Playwright et bande-son synthétisée. Voir
[promo/README.md](promo/README.md).

## Tests

The pytest suite exercises user and property creation, per-user visibility, property access
control, practical information, tenant date/status calculations, contact matching, visibility,
merge and linked-document workflows, property and emergency-sheet rendering, document and photo
upload/deduplication/deletion, photo EXIF/orientation and cover
selection, document ZIP export, virtual folders, and loan applications (templates, checklist,
attachments, integer comparison and application ZIP export), plus folder import mapping,
streamed hashing, cleanup, deduplication and apply idempotency. Inventory coverage includes
room-template idempotency and normalized uniqueness, nonnegative quantities, move/duplicate,
photo and document link safety, integer-cent totals, CSV output, and a 200-item query-count
assertion (3 inventory queries; 7 total for the rendered inventory request). Inspection
coverage includes inventory snapshots, linked exits and comparison statuses, finalization and
reopening, inventory-apply preview/idempotency, legacy PDFs, issue/deposit cent arithmetic,
photo link cascades, signed-scan document tagging, member visibility, and 100-item fill and
comparison query-count assertions (16 and 22 statements respectively).
Listing tests cover property and tenant prefill, DPE/GES matching, editable-template placeholder
substitution, TOML limits, inventory text, draft duplication, readiness, ordered ZIP names,
integer-cent publication snapshots, constant listing-card query counts, and editor/publication
page rendering.

**Browser tests** (`tests/e2e`, skipped unless `E2E=1`) seed the promo demo data, start the app
with uvicorn and drive Chromium with Playwright: every main page and every page of a property
must open without a JavaScript error or a failed request, fit a 390 px phone screen without
horizontal scrolling, and pass basic accessibility checks (page language, a heading, names for
links, buttons and images, labels for fields, unique ids); a few flows (search, creating an SCI
and assigning a property) run end to end. Locally:

```bash
pip install -r requirements-dev.txt
```

```bash
python -m playwright install chromium
```

```bash
E2E=1 python -m pytest tests/e2e
```

**Continuous integration.** `.github/workflows/ci.yml` runs the suite on Python 3.11 (the Pi's)
and 3.13, the browser tests, and builds the Docker image and calls its `/health`, on every push
and pull request.


## Échanges avec les contacts (appels, e-mails, visites, notes)

Chaque contact a une chronologie « Échanges », visible aussi sur la page du bien (« Derniers échanges »).

**Règles de confidentialité**
- Seules les données correspondant à un contact connu (adresse e-mail ou numéro) d’un bien visible sont enregistrées. Appels et e-mails sans contact sont comptés dans le résumé puis écartés.
- E-mails : en-têtes seulement (date, sens, objet, pièce jointe, Message-ID, fil Gmail). Le corps n’est jamais lu ni stocké.
- Le mot de passe d’application est saisi par chaque utilisateur dans « Mes réglages » et stocké **en clair dans la base** (jamais réaffiché ni journalisé) : protégez la base et ses sauvegardes. Alternative : indiquer le NOM d’une variable d’environnement (par exemple `GMAIL_APP_PASSWORD`, définie dans `.env`).
- Boîte ouverte en lecture seule (`readonly=True`), seulement SELECT/SEARCH/FETCH (`BODY.PEEK`). Seule écriture : « Préparer l’e-mail avec la lettre » (révision du loyer) ajoute un brouillon au dossier Brouillons (`APPEND`, dossier marqué `\Drafts`), sur action explicite. L’application contacte Gmail lorsque vous cliquez sur « Synchroniser » ou « Tester la connexion », et périodiquement pour les comptes en « Synchronisation automatique » (`MAIL_SYNC_INTERVAL_MIN`).

**Envoi (SMTP)** : le premier compte de l’utilisateur sert aussi à envoyer, uniquement sur action explicite (avis d’échéance, quittance, relance, e-mail de test). Même adresse et même mot de passe d’application ; serveur déduit de l’IMAP (`imap.gmail.com` → `smtp.gmail.com:465`), ou indiqué dans les options avancées (`hôte` ou `hôte:587` pour STARTTLS). Le message part de l’adresse de l’utilisateur et apparaît dans ses messages envoyés.

**Gmail (IMAP)** : Mes réglages → Comptes Gmail (plusieurs comptes par utilisateur). Activez la validation en deux étapes, créez un mot de passe d’application, activez IMAP dans Gmail. Dossier par défaut `[Gmail]/All Mail` (en français : `[Gmail]/Tous les messages`). Si le dossier indiqué n’existe pas, celui que Gmail marque comme « tous les messages » (`\All`) est utilisé, quelle que soit la langue du compte. Ne mettez pas `INBOX` : les e-mails envoyés n’y sont pas. Le dossier « Messages envoyés » (`\Sent`) est lu en plus à chaque synchronisation : les e-mails envoyés sont trouvés même si « Tous les messages » n’est pas accessible en IMAP (un même message n’est enregistré qu’une fois). Synchronisation incrémentale par contact : date du dernier message Gmail connu moins 3 jours ; première synchro : date choisie, sinon plus ancienne date de rattachement du contact à un bien, sinon un an. Le lien « Ouvrir dans Gmail » recherche le message par son Message-ID dans le bon compte : `https://mail.google.com/mail/u/<adresse>/#search/rfc822msgid:<id>` (repli : `#all/<fil>`). L’import des pièces jointes est une action explicite, message par message.

**Appels téléphoniques** (aucune API gratuite ne les liste) : renseignez d’abord votre dossier des appels dans « Mes réglages », puis menu Appels.
- Fichier à envoyer : export XML « SMS Backup & Restore », CSV avec en-tête en français ou en anglais dans n’importe quel ordre (`Date`, `Numéro`, `Type`/`Sens`, `Durée` ; séparateur `;` `,` tabulation ou `|` ; numéros `06.12…`, `+33 (0)6…`, `0033…` acceptés), CSV sans en-tête `date;numéro;sens;durée`, ou fichier Tasker. Aperçu avant écriture, import idempotent (`date|numéro|type`).
- Dossier synchronisé propre à chaque utilisateur (« Mes réglages » ; l’ancien `CALL_IMPORT_DIR` est repris pour le premier utilisateur), par exemple le dossier Nextcloud `Documents/PhoneCalls` alimenté par Tasker) : chaque fichier est importé puis **supprimé** après un import réussi ; un fichier illisible est conservé. `CALL_IMPORT_AUTO=1` active un traitement automatique toutes les `CALL_IMPORT_POLL_SEC` secondes (désactivé par défaut).
- Fichier Tasker sans en-tête : l’ordre des colonnes est `CALL_IMPORT_COLUMNS` (défaut `number,date,duration,type,name`) ; une ligne d’en-tête, si elle existe, est détectée ; sinon une détection par heuristique prend le relais.
