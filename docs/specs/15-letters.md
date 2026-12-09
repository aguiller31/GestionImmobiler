# 15 — Letters (« Courriers »)

Scope: messages to candidates and tenants written from ticked options — acceptance, refusal,
notice to leave (congé) — with their drafts, duplicates and templates, and the lease templates.
The wording is checked against the loi n° 89-462 du 6 juillet 1989 (articles 1, 15 and 25-8); the
interface says it is a base to reread, not legal advice.

## Writing from options

### LTR-001 Acceptance of a candidate

**Statement.** An acceptance SHALL be written from options: tone (warm: first name and « Bien à
vous »; sober: full name and « Bien cordialement »), reminder of rent, charges and deposit taken
from the lease or the latest listing, a proposed signing date (with its weekday) or a request for
availability, the place, the draft lease to come, the payment of the deposit and first rent, what
to bring and what comes next, a reply deadline. What to bring and what comes next SHALL depend on
the property: home insurance, electricity contract and check-in report for a home; keys, badges
and remotes for a parking or a cellar; the guarantor's deed when the candidate has a guarantor and
the Visale visa when the candidate chose Visale. The landlord's name, phone and e-mail SHALL sign it.

**Verified by:**
- `tests/test_letters.py::test_acceptance_follows_the_options_and_the_kind_of_property`

### LTR-002 Courteous and neutral refusal

**Statement.** A refusal SHALL only offer neutral reasons (another file chosen, property no longer
available, file left incomplete, rent too high for the income, no reason) and SHALL reject any
other value; the editor SHALL remind that a refusal can never rest on a discriminatory ground. It
SHALL thank for the visit and the file as ticked, MAY suggest the Visale guarantee only with the
income reason, and SHALL be able to say that the candidate's details are erased within three
months. In the warm tone, each reason SHALL be followed by a sincere regret written for it, in
words neutral about the landlord's gender; the sober tone SHALL give the reason alone. Marking a
refusal as sent SHALL set the candidate to « Non retenu », which starts the three-month deletion
(LET-011).

**Verified by:**
- `tests/test_letters.py::test_refusal_gives_only_a_neutral_reason_and_closes_the_candidate`

### LTR-003 Notice to leave a home rented empty

**Statement.** For a home rented empty, the notice SHALL be dated for the end of the lease or of a
renewal (3 years, 6 for a landlord company) whose deadline is not passed, the notice having to be
received six months before (three months furnished). It SHALL be a PDF letter citing article 15
(25-8 furnished), the lease date and the end date, with one reason: reprise (beneficiary, their
link, name and current address, the reasons ticked), sale (an offer to the tenant at the price in
figures and words with its conditions, valid for the first two months of the notice, and the
delays to complete the sale — not for a furnished home) or motif légitime et sérieux (the grounds
ticked and the facts). It SHALL say that the tenant may leave earlier and then only pay for the
time occupied, how the deposit is returned, and SHALL mention the information notice when ticked
for a reprise or a sale. The letter SHALL name the way it is delivered and, delivered by hand,
end with a receipt to sign. An e-mail SHALL announce the news first, humanly, without thanks for a
motif légitime. Checks SHALL flag a deadline passed (with the next possible end), a date that is
not a lease end, a missing price, beneficiary or reason, a protected tenant (over 65 with modest
resources), a dwelling bought occupied (sale only at the end of the first renewal when the term is
less than three years after the purchase; reprise not before two years), co-tenants and spouses
who must each receive the notice.

**Verified by:**
- `tests/test_letters.py::test_notice_of_an_unfurnished_home_is_dated_reasoned_and_checked`

### LTR-004 Leases that end their own way

**Statement.** A furnished lease SHALL be renewed by one year with a three-month notice and cite
article 25-8, with no pre-emption on a sale. A bail mobilité and a nine-month student lease SHALL
get no notice letter, only a reminder of the end date (the end of the mobility months, or nine
months), with a note that the landlord cannot end them. A parking or a cellar rented alone SHALL
get a Code civil letter with the notice of the contract (one to three months) and the return of
keys, badges and remotes, without reference to the loi de 1989.

**Verified by:**
- `tests/test_letters.py::test_furnished_parking_and_mobility_leases_end_their_own_way`

### LTR-005 Visit proposal

**Statement.** A visit message SHALL propose a date (with its weekday) and time, several slots, ask
for availability, or confirm the date agreed, with the meeting place adapted to the property
(door of the home, entrance of a parking, street, other), access details, its length, the rent,
charges and availability, and what is asked beforehand (send or bring the file, DossierFacile,
confirm, warn if prevented) and the landlord's phone for the day. Marking it sent SHALL record the
visit on the candidate (« Visite prévue »).

**Verified by:**
- `tests/test_letters.py::test_visit_invitation_proposes_slots_and_sets_the_visit_once_sent`

### LTR-006 Thanks for the documents

**Statement.** A message thanking a candidate for their documents SHALL read where the file stands
from the documents ticked (guarantors included), or as chosen (complete, incomplete, received to be
checked); it MAY list the documents received and SHALL list those missing with a deadline, MAY
remind of legible PDF copies, suggest DossierFacile, a guarantor or Visale; it SHALL say what comes
next (study, other files awaited, visit) with an answer date, and MAY reassure that the documents
only serve the study and are deleted if the file is not chosen.

**Verified by:**
- `tests/test_letters.py::test_thanks_for_documents_lists_what_is_missing`

### LTR-007 Free messages and writing from a contact

**Statement.** A free message (subject and text with [prénom], [nom], [bien], [adresse]) SHALL be
writable to a candidate, a tenant or any contact of the user, and kept as a template. A contact's
page SHALL offer the messages that fit them (candidate letters for a candidate's contact, the
notice for a current tenant, a free message for anyone), each also from the user's templates, and
list the drafts begun; only these choices SHALL be accepted. A letter marked as sent SHALL be added
to the recipient's « Échanges » as an outgoing e-mail. Every kind of letter SHALL also accept a
recipient typed by hand (« Autre »): name, optional postal address printed on the letter, optional
e-mail (checked) and optional property, among the user's own.

**Verified by:**
- `tests/test_letters.py::test_free_message_to_any_contact_with_placeholders_and_logged_in_exchanges`
- `tests/test_letters.py::test_a_recipient_in_no_list_is_typed_by_hand`

## Drafts and templates

### LTR-010 Drafts, retouched text, duplicates and templates

**Statement.** Every change in the editor SHALL be saved at once (a draft). The generated text MAY
be copied to be retouched by hand; the options then no longer change it, and « Revenir au texte
généré » SHALL drop the retouches. A letter SHALL be duplicable and deletable. Saving it as a
template SHALL keep its options and retouched text but not its recipient, dates, names, addresses
and amounts; the names and the property in the text SHALL become the placeholders [prénom], [nom],
[bien] and [adresse], filled for each new recipient. The list SHALL show drafts, sent letters and
templates in one query. A letter SHALL be deleted with its candidate.

**Verified by:**
- `tests/test_letters.py::test_templates_keep_options_and_text_without_personal_details`

### LTR-011 Courriers pages, shortcuts and access

**Statement.** « Courriers » in the main menu SHALL offer a new letter of each kind with its
recipient (the user's candidates, or tenants whose lease has not ended) and template, the drafts,
sent letters, templates, and the leases of the user's properties. The editor SHALL show the
options next to the text as it will be sent, the checks, the letter as PDF, and send it to the
mail program, the clipboard or the user's mailbox drafts (with the PDF). Marking a notice as sent
SHALL add the exit inspection to the property's tasks on the end date. The candidates page SHALL
offer « Annoncer qu’il est retenu » and « Écrire un refus », the tenant section « Donner congé ».
A letter SHALL only be visible to its author, and only for properties they can edit.

**Verified by:**
- `tests/test_letters.py::test_letter_pages_drafts_and_access`

### LTR-012 Lease templates

**Statement.** The lease page SHALL save its options as a lease template and apply a template to
another lease. A template SHALL keep the clauses and options but not what describes the tenant
(identity, nationality, situation…) or one home (surface, lot, DPE…), which stay as they were on
the lease it is applied to.

**Verified by:**
- `tests/test_letters.py::test_lease_templates_keep_clauses_not_the_tenant`

### LTR-013 « Mes modèles »: options of the lease and the letters per user

**Statement.** A page « Mes modèles » (`/settings/templates`) SHALL let each user, for all their
properties and without changing other users':

- for each lease field with suggestions to tick, take built-in suggestions away and add their own
  (one per line, own clauses included); the lease form and the property's « Descriptif pour le
  bail » SHALL offer and accept exactly these, plus any value already ticked on that lease;
- for each optional lease clause, choose whether it is offered and whether it is ticked for a new
  lease (a clause no longer offered is off by default);
- for each kind of letter, choose the default of every tick box, choice and multiple choice and of
  the personal word, take away items of the multiple choices that are wording (never legal
  grounds), and add their own phrases (at most 20, 600 characters each, placeholders [prénom],
  [nom], [bien], [adresse]) offered as tick boxes, ticked by default or not, and inserted before
  the e-mail's signature when ticked;
- go back to the application's lists, section by section.

Only differences from the built-in lists SHALL be stored (`users.template_prefs`, migration 44);
letters and leases already written keep what they hold. An unknown choice or a phrase too long
SHALL be refused with a message.

**Verified by:**
- `tests/test_user_templates.py::test_lease_suggestions_and_clauses_follow_the_users_choices`
- `tests/test_user_templates.py::test_letters_take_the_users_defaults_hidden_choices_and_phrases`
