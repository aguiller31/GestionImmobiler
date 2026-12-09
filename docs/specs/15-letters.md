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

### LTR-014 Variables and conditions in the user's texts

**Statement.** The texts a user writes (own e-mail message per kind of letter, its subject, own
phrases, text retouched in a letter, own lease clauses) SHALL accept:

- variables in braces, case, accents, spaces and dashes ignored: the recipient (`{prénom}`,
  `{nom}`, `{email}`, `{destinataire}`), the candidate (`{statut}`, `{situation}`, `{garantie}`,
  `{garant}`, `{nb_garants}`, `{revenus}`, `{taux}`, `{pieces_manquantes}`, `{dossier_complet}`…),
  the tenant (`{statut_locataire}`: à venir, en place, parti; `{date_entree}`, `{date_fin}`,
  `{colocataires}`), the property (`{bien}`, `{adresse}`, `{type_bien}`, `{meuble}`, `{loyer}`,
  `{charges}`, `{loyer_cc}`, `{depot}`…), the landlord, the date, the message's parts
  (`{salutation}`, `{texte_application}`, `{phrases}`, `{signature}`) and every option of the letter,
  own options included, under its label; the lease clauses have their own short list;
- conditions `{si …}` / `{sinon si …}` / `{sinon}` / `{fin}`, nested, with `=`, `!=`, `contient`,
  `ne contient pas`, `>`, `<`, `>=`, `<=`, `non`, `et`, `ou`; a choice matches its key or its label;
  a line holding only a condition tag leaves no blank line;
- `{{` and `}}` for braces; the former `[prénom]`, `[nom]`, `[bien]`, `[adresse]` keep working.

Nothing SHALL be evaluated as code. Saving a text with an unknown variable or a syntax error SHALL
be refused with a message naming the line; a retouched text that is not a valid template (a brace
typed for itself) SHALL be kept as typed.

**Verified by:**
- `tests/test_user_templates.py::test_text_template_variables_conditions_and_errors`
- `tests/test_user_templates.py::test_lease_clauses_with_variables_and_conditions`

### LTR-015 Own choices, options and message per kind of letter

**Statement.** In « Mes modèles », for each kind of letter, a user SHALL be able to:

- rename any built-in choice, take away any single choice (not its default) and add their own
  choices (« Amical » for the tone), each saying which built-in choice it behaves like for the
  application's text (a closing is written as typed);
- add their own options (tick box, list of choices, free text), shown in each letter under « Vos
  options » and usable as variables;
- write their own e-mail subject and message, switched on or off, that replace the application's
  e-mail (not the formal letter); the ticked phrases go where `{phrases}` stands, else before the
  signature;
- preview the message with the settings on the form, not saved, for one of their candidates or
  tenants or for nobody.

**Verified by:**
- `tests/test_user_templates.py::test_own_choices_options_and_message_with_variables`

### LTR-016 Own optional lease clauses

**Statement.** In « Mes modèles », a user SHALL be able to add their own optional lease clauses: a
name (the tick box of the lease form, marked « à vous »), the text printed in « Clauses
particulières » when ticked (variables and conditions of LTR-014, at most 2 000 characters, 30
clauses) and whether it is ticked for a new lease. A lease filled before SHALL not get a clause by
itself; a clause ticked on a lease SHALL keep the text it had when ticked and stay on that lease's
form after being removed from « Mes modèles ». A clause without name or text, or with an invalid
text, SHALL be refused with a message.

**Verified by:**
- `tests/test_user_templates.py::test_own_optional_lease_clauses`

### LTR-017 Guide to variables and conditions in the page

**Statement.** « Mes modèles » SHALL include a guide (« Variables et conditions : mode d’emploi »,
linked from the page's menu and from each editor) explaining where variables and conditions work,
how to insert a variable, how a passage is kept by a condition (`{si}`, `{sinon si}`, `{sinon}`,
`{fin}`, nesting, lines removed), every operator with an example, how values are compared (case and
accents, choices by label or key, lists, amounts, dates written JJ/MM/AAAA), the table of every
letter and lease variable with an example value and a condition to test it, complete examples and
the error messages. Comparisons SHALL work on dates (`{si date_debut < 01/01/2027}`) and amounts
(`{si loyer = 528,17 €}`), a date never compared with a plain number.

**Verified by:**
- `tests/test_user_templates.py::test_the_page_explains_variables_and_conditions`
- `tests/test_user_templates.py::test_conditions_on_dates_and_amounts`

### LTR-018 Obsolete template elements

**Statement.** In « Mes modèles », a user SHALL be able to mark obsolete a built-in optional lease
clause, a lease suggestion (built-in or own), one of their own lease clauses and one of their own
letter phrases. An obsolete element SHALL no longer be offered nor ticked for a new lease or letter.
Where it is still ticked (a lease or letter filled before), it SHALL stay ticked and be shown with an
« obsolète » badge, a notice SHALL list it before the documents are generated (the lease page, the
letter's checks), and it SHALL be left out of the generated documents (draft, lease to sign, lease
dossier, letter text), the saved lease or letter keeping it ticked.

**Verified by:**
- `tests/test_user_templates.py::test_obsolete_elements_are_kept_on_the_lease_but_not_printed`
- `tests/test_user_templates.py::test_obsolete_phrases_are_left_out_of_letters_with_a_notice`

### LTR-019 Templates shared between users

**Statement.** A user SHALL be able to send, from « Mes modèles », a copy of the parts of their
templates they changed (the lease part, each kind of letter, the documents asked of candidates) to
another user or to all the others, with an optional word. The copy SHALL be taken when sent and hold
no data about properties, tenants or candidates. The recipient SHALL see it in « Mes modèles » and
choose, for the parts ticked: « Ajouter à mes modèles » (the sender's own suggestions, clauses,
choices, options, phrases and document lines added to theirs, their message only if they have none,
their other settings unchanged), « Remplacer les miens », or « Ignorer »; the share then goes. The
sender SHALL be able to withdraw a share not answered yet. No other user SHALL be able to answer or
withdraw it.

**Verified by:**
- `tests/test_user_templates.py::test_templates_shared_between_users`
- `tests/test_user_templates.py::test_merging_documents_lists_by_section`

### LTR-020 Date set as a delay after the letter is received

**Statement.** The end date of a notice ending a contract under the Code civil (parking, cellar) SHALL
be either a precise date or a delay after the letter is received (8 or 15 days, 1, 2, 3 or 6
months). With a delay, the letter SHALL write it in words after the way it is delivered (« un mois
après la réception de cette lettre recommandée », « … la remise de cette lettre en main propre »,
« … la signification de cette lettre »); the date used by the checks, the exit task and the variables
SHALL be estimated from the day sent (or today) plus three days of delivery, and the checks SHALL say
so and warn when the delay is shorter than the notice of the contract. A template SHALL keep the
delay; an unknown delay SHALL be refused.

**Verified by:**
- `tests/test_letters.py::test_a_date_can_be_a_delay_after_the_registered_letter_is_received`
