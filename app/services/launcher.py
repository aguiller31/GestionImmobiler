"""« Espaces » shown as tiles: the home page of a property and the main home page present each
area of the application as an app, with what it is for, a detailed help and a live status
(« 12 documents », « 2 loyers en retard »…), so a beginner does not have to search the tabs.

Each page reads its counts in one query (scalar subqueries), so the tiles stay cheap on a
Raspberry Pi.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import func
from sqlmodel import Session, select

from app.models import (
    INVOICE_CATEGORIES,
    Candidate,
    Contact,
    Document,
    Expense,
    Inspection,
    InventoryItem,
    Photo,
    PropertyContract,
    PropertyMember,
)
from app.services.candidates import CLOSED


def plural(count: int, one: str, many: str | None = None, none: str | None = None) -> str:
    """« 1 document », « 3 documents », « Aucun document »."""
    if count == 0 and none is not None:
        return none
    return f"{count} {one if count == 1 else (many or one + 's')}"


def _count(statement):
    return statement.scalar_subquery()


# ------------------------------------------------------------------ property home


def property_counts(session: Session, property_id: int, year: int | None = None) -> dict[str, int]:
    """Counts shown on a property's tiles (1 query)."""
    year = year or date.today().year
    pid = property_id
    row = session.exec(select(
        _count(select(func.count(Document.id)).where(Document.property_id == pid, Document.trashed_at.is_(None))),
        _count(select(func.count(Document.id)).where(Document.property_id == pid, Document.trashed_at.is_(None),
                                                    Document.category.in_(INVOICE_CATEGORIES))),
        _count(select(func.count(Photo.id)).where(Photo.property_id == pid, Photo.trashed_at.is_(None))),
        _count(select(func.count(InventoryItem.id)).where(InventoryItem.property_id == pid,
                                                         InventoryItem.is_active.is_(True))),
        _count(select(func.count(Inspection.id)).where(Inspection.property_id == pid)),
        _count(select(func.count(PropertyContract.id)).where(PropertyContract.property_id == pid)),
        _count(select(func.count(Candidate.id)).where(Candidate.property_id == pid, Candidate.tenant_id.is_(None),
                                                     Candidate.status.not_in(CLOSED))),
        _count(select(func.count(Expense.id)).where(Expense.property_id == pid,
                                                   Expense.spent_on >= date(year, 1, 1),
                                                   Expense.spent_on <= date(year, 12, 31))),
    )).one()
    keys = ("documents", "invoices", "photos", "inventory", "inspections", "contracts", "candidates", "expenses")
    return dict(zip(keys, (int(value or 0) for value in row)))


def property_apps(property_, features: dict, counts: dict, *, open_tasks: int = 0, contacts: int = 0,
                  late_rents: int = 0, tenant_name: str | None = None) -> list[dict]:
    """The tiles of a property's home page, in the order of its tab bar.

    ``tab`` names a part of the overview page (shown in place), ``href`` another page."""
    base = f"/properties/{property_.id}"
    year = date.today().year
    apps = [
        {
            "key": "apercu", "tab": "apercu", "href": base + "#tab-apercu", "icon": "home", "label": "Aperçu",
            "summary": "Fiche du bien, locataire en cours et loyers",
            "details": "Les informations générales du bien (adresse, surface, prix et frais de notaire, "
                       "descriptif pour le bail), le locataire en cours avec le suivi des loyers mois par mois, "
                       "les quittances, la révision annuelle, le dépôt de garantie, les garants, les clés et "
                       "badges et les informations pratiques (codes, compteurs, syndic).",
            "status": (f"Loué à {tenant_name}" if tenant_name else "Vacant"),
            "alert": plural(late_rents, "loyer en retard", "loyers en retard") if late_rents else None,
        },
        {
            "key": "suivi", "tab": "suivi", "href": base + "#tab-suivi", "icon": "calendar", "label": "À faire",
            "summary": "Tâches, rendez-vous et rappels du bien",
            "details": "Notez ce qu’il reste à faire (appeler le syndic, faire passer un artisan…) avec une date, "
                       "un lieu et les personnes concernées. Les tâches datées et les événements apparaissent "
                       "aussi dans l’Agenda général et, si vous l’avez réglé, dans votre agenda Nextcloud.",
            "status": plural(open_tasks, "tâche ouverte", "tâches ouvertes", "Rien en attente"),
        },
        {
            "key": "echanges", "tab": "echanges", "href": base + "#tab-echanges", "icon": "chat", "label": "Échanges",
            "summary": "Contacts liés au bien, e-mails et appels",
            "details": "Les personnes et entreprises liées au bien (locataire, syndic, agence, artisans…) avec "
                       "leur rôle actuel ou ancien, et l’historique de vos échanges : e-mails synchronisés, "
                       "appels importés, notes. Écrivez un courrier ou un e-mail directement depuis un contact.",
            "status": plural(contacts, "contact", none="Aucun contact"),
        },
        {
            "key": "documents", "href": base + "/documents", "icon": "file", "label": "Documents",
            "summary": "Tous les fichiers du bien, classés et cherchables",
            "details": "Acte de vente, bail, diagnostics, avis de taxe foncière, factures, attestations… "
                       "Déposez des fichiers (ou un dossier entier), l’application propose une catégorie, une "
                       "date et des étiquettes. Filtrez par colonne, prévisualisez, téléchargez en zip.",
            "status": plural(counts["documents"], "document", none="Aucun document"),
        },
        {
            "key": "photos", "href": base + "/photos", "icon": "image", "label": "Photos",
            "summary": "Photos du bien, pour l’annonce et les états des lieux",
            "details": "Ajoutez les photos des pièces, choisissez celle de couverture, rangez-les par dossier. "
                       "Elles servent pour les annonces et peuvent être associées aux éléments de l’inventaire "
                       "et aux états des lieux.",
            "status": plural(counts["photos"], "photo", none="Aucune photo"),
        },
        {
            "key": "finances", "href": base + "/finances", "icon": "euro", "label": "Finances",
            "summary": "Dépenses, rendement, cash-flow et charges",
            "details": "Saisissez les dépenses (ou cochez les factures du bien), voyez le résultat de l’année "
                       "en vue fiscale ou en finances réelles (prêt compris), le rendement, et faites la "
                       "régularisation annuelle des charges récupérables avec le locataire.",
            "status": plural(counts["expenses"], f"dépense en {year}", f"dépenses en {year}",
                             f"Aucune dépense en {year}"),
        },
        {
            "key": "contracts", "href": base + "/contracts", "icon": "key", "label": "Contrats",
            "summary": "Assurances, abonnements et entretien",
            "details": "Assurance propriétaire non occupant, garantie loyers impayés, électricité, gaz, eau, "
                       "internet entre deux locataires, contrats d’entretien (chaudière…) avec leurs "
                       "échéances, leurs paiements et leurs documents ; les sinistres se suivent ici aussi.",
            "status": plural(counts["contracts"], "contrat", none="Aucun contrat"),
        },
    ]
    if features.get("inventory"):
        apps.append({
            "key": "inventory", "href": base + "/inventory", "icon": "box", "label": "Inventaire",
            "summary": "Meubles et équipements, pièce par pièce",
            "details": "La liste des meubles et équipements par pièce, avec leur état, leur quantité, leur "
                       "facture et leurs photos. Elle sert d’annexe au bail meublé et de base aux états des "
                       "lieux. Importable depuis un fichier JSON ou CSV.",
            "status": plural(counts["inventory"], "élément", none="Inventaire vide"),
        })
    if features.get("inspections"):
        apps.append({
            "key": "inspections", "href": base + "/inspections", "icon": "clipboard", "label": "États des lieux",
            "summary": "Entrée et sortie, sur place ou sur papier",
            "details": "Faites l’état des lieux d’entrée ou de sortie pièce par pièce sur téléphone ou "
                       "tablette, avec photos et signature électronique, ou imprimez une version papier à "
                       "remplir. La comparaison entrée / sortie aide à chiffrer les retenues.",
            "status": plural(counts["inspections"], "état des lieux", "états des lieux", "Aucun état des lieux"),
        })
    apps += [
        {
            "key": "candidates", "href": base + "/candidates", "icon": "users", "label": "Candidats",
            "summary": "Relouer : candidats, dossiers et bail",
            "details": "Suivez les personnes qui veulent louer : visite, pièces du dossier adaptées à leur "
                       "situation (cases à cocher, aucun document stocké), garants, revenus. Retenez un "
                       "candidat pour créer son bail, ses contacts et les tâches d’entrée.",
            "status": plural(counts["candidates"], "candidat en cours", "candidats en cours", "Aucun candidat"),
        },
        {
            "key": "invoices", "href": base + "/invoices", "icon": "receipt", "label": "Factures",
            "summary": "Factures de travaux et factures courantes",
            "details": "Les factures du bien regroupées : travaux, électricité, eau, assurance… Une facture "
                       "peut devenir une dépense en un clic dans Finances, ou être rattachée au paiement "
                       "d’un contrat pour ne pas être comptée deux fois.",
            "status": plural(counts["invoices"], "facture", none="Aucune facture"),
        },
        {
            "key": "projets", "tab": "projets", "href": base + "#tab-projets", "icon": "bank",
            "label": "Prêts et annonces",
            "summary": "Demandes de prêt, tableau d’amortissement, annonces",
            "details": "Comparez les offres de prêt et suivez les pièces demandées par chaque banque ; le "
                       "tableau d’amortissement est calculé comme celui de la banque et alimente les finances. "
                       "Rédigez aussi l’annonce de location avec ses photos.",
        },
        {
            "key": "historique", "tab": "historique", "href": base + "#tab-historique", "icon": "refresh",
            "label": "Historique",
            "summary": "Tout ce qui s’est passé sur le bien",
            "details": "Le fil chronologique du bien : documents ajoutés, loyers encaissés, modifications, "
                       "e-mails et appels. Pratique pour retrouver quand une chose a été faite.",
        },
        {
            "key": "letters", "href": f"/letters?property={property_.id}", "icon": "mail", "label": "Courriers",
            "summary": "Lettres et e-mails prêts à envoyer",
            "details": "Réponse à un candidat, acceptation, refus, congé, relance, révision de loyer… Cochez "
                       "les options, l’application rédige un texte humain et précis, en PDF ou en brouillon "
                       "d’e-mail. Les brouillons et vos modèles sont gardés.",
        },
        {
            "key": "emergency", "href": base + "/emergency", "icon": "alert", "label": "Fiche d’urgence",
            "summary": "Les numéros et codes utiles, à imprimer",
            "details": "Une page à imprimer ou à donner au locataire : coupures d’eau et d’électricité, "
                       "contacts du syndic, de l’assurance et des artisans, codes d’accès.",
        },
        {
            "key": "sharing", "href": base + "/sharing", "icon": "users", "label": "Partage",
            "summary": "Qui peut voir ou gérer ce bien",
            "details": "Donnez accès au bien à un autre utilisateur de l’application, comme propriétaire, "
                       "gestionnaire ou en lecture seule.",
        },
    ]
    if features.get("bookings"):
        apps.insert(-3, {
            "key": "bookings", "href": base + "/bookings", "icon": "calendar", "label": "Locations courtes",
            "summary": "Séjours, calendrier et revenus",
            "details": "Pour une location saisonnière : saisissez les séjours, voyez le calendrier du mois et "
                       "les revenus nets des commissions, comptés dans les finances et la déclaration.",
        })
    return apps


# ------------------------------------------------------------------ main home


def home_counts(session: Session, user_id: int) -> dict[str, int]:
    """Counts shown on the main home page's tiles (1 query)."""
    mine = select(PropertyMember.property_id).where(PropertyMember.user_id == user_id)
    row = session.exec(select(
        _count(select(func.count(Document.id)).where(Document.trashed_at.is_(None),
                                                    Document.property_id.in_(mine))),
        _count(select(func.count(Contact.id)).where(Contact.user_id == user_id)),
    )).one()
    return {"documents": int(row[0] or 0), "contacts": int(row[1] or 0)}


def home_apps(*, properties: int, upcoming: int, late_rents: int, counts: dict, calls: bool,
              admin: bool) -> tuple[list[dict], list[dict]]:
    """The tiles of the main home page: the main areas, then the tools."""
    main = [
        {
            "key": "properties", "href": "#mes-biens", "icon": "home", "label": "Mes biens",
            "summary": "Chaque bien a sa propre page d’accueil",
            "details": "Ouvrez un bien pour tout gérer à son sujet : locataire et loyers, documents, photos, "
                       "finances, contrats, inventaire, états des lieux, candidats. La liste est juste en "
                       "dessous, et aussi dans le menu « Mes biens ».",
            "status": plural(properties, "bien", none="Aucun bien"),
            "alert": plural(late_rents, "loyer en retard", "loyers en retard") if late_rents else None,
        },
        {
            "key": "documents", "href": "/documents", "icon": "file", "label": "Documents",
            "summary": "Les documents de tous vos biens",
            "details": "Tous vos fichiers au même endroit, tous biens confondus : recherche dans le nom, les "
                       "étiquettes et le texte des PDF, filtres par colonne, sélection multiple pour classer, "
                       "déplacer ou télécharger en zip.",
            "status": plural(counts.get("documents", 0), "document", none="Aucun document"),
        },
        {
            "key": "agenda", "href": "/agenda", "icon": "calendar", "label": "Agenda",
            "summary": "Échéances, tâches et rendez-vous",
            "details": "Les dates à ne pas manquer pour tous vos biens : loyers attendus, fins de bail, "
                       "révisions, diagnostics, contrats, réponses aux candidats, tâches. Exportable vers "
                       "votre téléphone et synchronisable avec Nextcloud.",
            "status": plural(upcoming, "échéance dans 30 jours", "échéances dans 30 jours", "Rien dans les 30 jours"),
        },
        {
            "key": "finances", "href": "/finances", "icon": "euro", "label": "Finances",
            "summary": "Bilan de l’année, déclaration et comptabilité",
            "details": "Loyers encaissés, dépenses et résultat de tous vos biens, en vue fiscale ou en "
                       "finances réelles ; aide à la déclaration (2044, LMNP), export pour un comptable (FEC), "
                       "rapprochement avec un relevé bancaire, filtre par SCI.",
        },
        {
            "key": "contacts", "href": "/contacts", "icon": "users", "label": "Contacts",
            "summary": "Locataires, garants, syndics, artisans…",
            "details": "Votre carnet d’adresses : chaque fiche rassemble les rôles de la personne sur vos "
                       "biens (actuels ou anciens), ses e-mails, appels et documents. Les modifications se "
                       "reportent sur les baux et les courriers.",
            "status": plural(counts.get("contacts", 0), "contact", none="Aucun contact"),
        },
        {
            "key": "letters", "href": "/letters", "icon": "mail", "label": "Courriers",
            "summary": "Lettres et e-mails rédigés pour vous",
            "details": "Choisissez le type de courrier et cochez les options : l’application rédige une "
                       "lettre ou un e-mail précis et chaleureux, adapté au bien et à la personne. Brouillons, "
                       "duplication et modèles inclus.",
        },
    ]
    if calls:
        main.append({
            "key": "calls", "href": "/settings/calls", "icon": "phone", "label": "Appels",
            "summary": "Journal d’appels importé de votre téléphone",
            "details": "Les appels du fichier exporté par votre téléphone sont rattachés aux contacts "
                       "reconnus par leur numéro et apparaissent dans leurs échanges.",
        })
    tools = [
        {
            "key": "share", "href": "/share", "icon": "upload", "label": "Importer des fichiers",
            "summary": "Déposer des documents ou des photos",
            "details": "Glissez des fichiers (ou partagez-les depuis votre téléphone) et choisissez le bien : "
                       "l’application propose leur catégorie et leur date ; vous pouvez les corriger juste après.",
        },
        {
            "key": "imports", "href": "/imports", "icon": "download", "label": "Importer des données",
            "summary": "Créer des biens et contacts depuis un fichier",
            "details": "Importez un fichier JSON préparé (par exemple par un assistant à partir de vos "
                       "documents) : vous voyez l’aperçu des changements avant de les appliquer, et pouvez "
                       "annuler ensuite.",
        },
        {
            "key": "settings", "href": "/settings/account", "icon": "settings", "label": "Mes réglages",
            "summary": "Profil, signature, e-mail, RIB, agenda",
            "details": "Vos nom et adresse (imprimés sur les quittances et courriers), votre signature, vos "
                       "comptes e-mail et Nextcloud, vos RIB, le dossier des appels.",
        },
        {
            "key": "templates", "href": "/settings/templates", "icon": "edit", "label": "Mes modèles",
            "summary": "Adapter baux, courriers et pièces demandées",
            "details": "Ajoutez vos propres clauses, options, phrases et tons, avec des variables "
                       "({prénom}, {loyer}…) et des conditions ; partagez-les avec un autre utilisateur.",
        },
        {
            "key": "checklists", "href": "/settings/checklists", "icon": "check", "label": "Mes listes",
            "summary": "Choses à faire ou à apporter",
            "details": "Des listes réutilisables (ce qu’il faut apporter à un état des lieux, à une visite…) "
                       "qui s’attachent aux tâches et rendez-vous de l’agenda.",
        },
        {
            "key": "backups", "href": "/settings/backups", "icon": "download", "label": "Sauvegardes",
            "summary": "Sauvegardes et export complet",
            "details": "Les sauvegardes automatiques de chaque nuit, et le téléchargement de toutes vos "
                       "données en un clic.",
        },
    ]
    if admin:
        tools.append({
            "key": "users", "href": "/users", "icon": "users", "label": "Utilisateurs",
            "summary": "Les personnes qui utilisent l’application",
            "details": "Réservé à l’administrateur : ajoutez ou retirez les utilisateurs. Chacun a ses "
                       "contacts, ses réglages et les biens qui lui sont partagés.",
        })
    return main, tools
