"""Built-in help: one short guide per page, shown in the « ? » side panel.

A topic is found from the page's path (the first pattern that matches wins); every topic is also
reachable from the panel's list. The texts are French, like the interface; the markers on the
page itself come from the templates' ``data-help`` attributes.
"""

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Topic:
    key: str
    title: str
    pattern: str  # regular expression on the path, anchored at both ends
    intro: str
    sections: tuple[tuple[str, str], ...] = field(default_factory=tuple)


P = r"/properties/\d+"

TOPICS: tuple[Topic, ...] = (
    Topic("dashboard", "Accueil", r"/", (
        "L’accueil réunit vos biens, les échéances proches et les loyers du mois."), (
        ("Les tuiles", "Chaque partie de l’application est une tuile : un clic l’ouvre, « ? » (ou le "
         "survol à la souris) explique en détail à quoi elle sert. Le menu mène aux mêmes endroits."),
        ("Ajouter un bien", "« Nouveau bien » : un nom, une adresse et le type suffisent ; le reste se "
         "complète plus tard depuis la page du bien."),
        ("Échéances", "Les tâches datées, fins de bail, révisions de loyer, diagnostics à refaire… Les "
         "retards sont listés à part, en haut. « Tout l’agenda » ouvre la liste complète."),
        ("Loyers", "Chaque carte montre si le loyer du mois est reçu. Un clic sur le bien ouvre son suivi."),
    )),
    Topic("property", "Page d’un bien", P, (
        "La fiche du bien : ses informations, le bail en cours, ce qu’il reste à faire et l’historique. "
        "Les onglets en haut mènent aux documents, photos, finances, contrats, inventaire…"), (
        ("Accueil", "La page s’ouvre sur une tuile par espace du bien, avec où il en est (documents, "
         "tâches, loyers en retard…). « ? » sur une tuile explique en détail à quoi sert l’espace."),
        ("Aperçu", "Adresse, caractéristiques, informations clés (codes, compteurs) et locataire en place."),
        ("À faire", "Une liste de tâches avec une date, une heure, un lieu et des personnes si besoin. "
         "Le crayon modifie une tâche, la case la marque comme faite."),
        ("Événements", "Assemblées générales, travaux, passages… avec heure de début et de fin, lieu et "
         "participants. Ils vont dans l’agenda et, si vous l’avez réglé, dans Nextcloud."),
        ("Locataire", "Le bail, les loyers reçus, les quittances, la révision du loyer et le dépôt de "
         "garantie se gèrent depuis la carte du locataire."),
    )),
    Topic("property-documents", "Documents du bien", P + r"/documents", (
        "Tous les fichiers du bien, rangés en dossiers, avec recherche et filtres."), (
        ("Ajouter", "Glissez des fichiers dans la zone d’envoi ou choisissez-les ; un fichier déjà présent "
         "n’est pas ajouté deux fois."),
        ("Classement suggéré", "Après l’envoi, l’application propose une catégorie, une date, un montant et "
         "un fournisseur. Rien ne change tant que vous ne cliquez pas sur « Appliquer »."),
        ("Filtrer par colonne", "Sous chaque titre de colonne : nom, type de fichier, catégorie, période, tag. "
         "Un clic sur un titre trie la liste, un second clic inverse l’ordre."),
        ("Sélection", "Cochez des documents pour les déplacer, les taguer, les télécharger en ZIP ou les "
         "mettre à la corbeille (récupérable pendant 30 jours)."),
        ("Aperçu", "Le nom d’un document ouvre son aperçu ; « Télécharger » reste dans les actions."),
    )),
    Topic("invoices", "Factures et travaux", P + r"/invoices", (
        "Les factures du bien (travaux et factures courantes), avec le total par année pour la "
        "déclaration de revenus fonciers."), (
        ("Filtrer", "Sous les titres : fournisseur, montant minimum et maximum, période, type de fichier."),
        ("Apparaître ici", "Un document apparaît ici quand sa catégorie est « Factures & travaux » ou "
         "« Factures courantes »."),
    )),
    Topic("photos", "Photos", P + r"/photos", (
        "Les photos du bien, pour les annonces, l’inventaire et les états des lieux."), (
        ("Ajouter", "Choisissez plusieurs photos à la fois ; elles sont réduites pour rester légères."),
        ("Réutiliser", "Une photo peut illustrer un élément de l’inventaire ou d’un état des lieux."),
    )),
    Topic("property-finances", "Finances du bien", P + r"/finances", (
        "Loyers reçus, dépenses, prêts et rentabilité du bien, année par année."), (
        ("Dépenses", "« Ajouter une dépense » : montant, date, catégorie. Une facture peut devenir une dépense."),
        ("Bilan", "Le bilan compare l’année à la précédente ; l’export CSV sert à votre comptable."),
    )),
    Topic("contracts", "Contrats", P + r"/contracts", (
        "Assurance du propriétaire, abonnements (électricité, internet…) et contrats d’entretien."), (
        ("Renouvellement", "La date d’échéance d’un contrat crée un rappel dans l’agenda."),
        ("Document", "Associez le contrat signé : le sélecteur cherche parmi les documents du bien."),
    )),
    Topic("inventory", "Inventaire", P + r"/inventory", (
        "Le mobilier et les équipements, pièce par pièce, avec leur état et des photos."), (
        ("Ajouter", "Ajoutez une pièce, puis ses éléments ; l’import CSV ou JSON remplit tout d’un coup."),
        ("Photos", "Une photo se recadre et s’annote sans toucher l’original."),
        ("Bail", "L’inventaire détaillé est annexé au bail d’un logement meublé."),
    )),
    Topic("inspections", "États des lieux", P + r"/inspections", (
        "États des lieux d’entrée et de sortie, sur papier ou sur l’écran avec signature."), (
        ("Papier", "« Formulaire vierge » imprime une grille à cocher pièce par pièce."),
        ("Électronique", "Remplissez l’état de chaque élément ; le locataire peut relire et signer à "
         "distance par un lien."),
        ("Comparer", "À la sortie, l’état d’entrée s’affiche en face pour repérer les différences."),
    )),
    Topic("candidates", "Candidats", P + r"/candidates", (
        "Les dossiers de candidature pour le bien, avec les pièces demandées et les garants."), (
        ("Pièces", "La liste des pièces s’adapte à la situation (salarié, étudiant, retraité…) et aux "
         "garants. Les documents des candidats ne sont pas conservés."),
        ("Comparer", "Les revenus et le taux d’effort se comparent d’un dossier à l’autre."),
        ("Retenir", "Le candidat retenu devient locataire et son bail se prépare depuis son dossier."),
    )),
    Topic("lease", "Bail", P + r"/tenants/\d+/lease", (
        "Préparer le bail, ses annexes et l’envoi après la signature."), (
        ("Formulaire", "Les informations du logement viennent de la fiche du bien ; le reste se remplit "
         "ici et reste enregistré."),
        ("Dossier du bail", "Un PDF avec le bail et les annexes cochées, chacune retrouvée parmi les documents "
         "du bien. « Transmise par e-mail » laisse une annexe hors du PDF, citée au sommaire."),
        ("Après la signature", "Choisissez le bail signé scanné, les actes de cautionnement et les annexes à "
         "envoyer, les destinataires et le message : un brouillon d’e-mail est préparé avec les pièces jointes."),
    )),
    Topic("diagnostics", "Diagnostics", P + r"/diagnostics", (
        "DPE, électricité, gaz, plomb, amiante, état des risques… avec leur durée de validité."), (
        ("Rappels", "Un diagnostic qui expire apparaît dans l’agenda avant la date."),
        ("Document", "Liez le rapport : il sera joint au dossier du bail."),
    )),
    Topic("exit", "Départ du locataire", P + r"/tenants/\d+/exit", (
        "Le protocole de fin de location, signé par vous et le locataire : fin convenue, clés et badges "
        "rendus, dernier mois au prorata, dépôt restitué."), (
        ("Fin avant le préavis", "D’un commun accord, la location peut finir avant la fin du préavis : "
         "cochez la renonciation pour que le loyer ne soit dû que jusqu’à la remise des clés."),
        ("Montants", "Laissés vides, le loyer payé vient du suivi des loyers et le dépôt du décompte du "
         "dépôt de garantie ; tapez un montant pour le remplacer."),
        ("Enregistrer la fin du bail", "Note la date de fin, le congé et les clés cochées comme rendues : "
         "le dernier mois est ensuite suivi au prorata."),
        ("Parking ou cave", "Loué seul, il suit son contrat et le Code civil, pas la loi de 1989."),
    )),
    Topic("emergency", "Fiche d’urgence", P + r"/emergency", (
        "Une fiche imprimable à laisser au locataire : contacts utiles, coupures d’eau, de gaz et "
        "d’électricité."), ()),
    Topic("sharing", "Partage du bien", P + r"/sharing", (
        "Donnez accès au bien à un autre utilisateur : lecture seule ou modification."), ()),
    Topic("timeline", "Historique", P + r"/timeline", (
        "Tout ce qui s’est passé sur le bien : documents, loyers, tâches, courriers, par date."), ()),
    Topic("property-page", "Page du bien", P + r"/.+", (
        "Une page du bien. Les onglets en haut mènent aux autres parties de la fiche."), ()),
    Topic("documents", "Tous les documents", r"/documents", (
        "Les fichiers de tous vos biens dans une seule liste."), (
        ("Rechercher", "Tous les mots, dans n’importe quel ordre, sans tenir compte des majuscules ni des "
         "accents : nom, tag, fournisseur, bien…"),
        ("Filtrer par colonne", "Sous chaque titre : nom et type, bien, catégorie et tag, période. Un clic "
         "sur un titre trie la liste."),
        ("Origine", "« Pièces jointes d’e-mails » ne garde que les fichiers reçus par e-mail."),
    )),
    Topic("agenda", "Agenda", r"/agenda", (
        "Toutes les échéances de vos biens sur 90 jours, les retards en premier."), (
        ("Ajouter", "Un événement (heure, lieu, personnes) ou une tâche pour n’importe quel bien."),
        ("Agir", "« Fait » et « Reporter » directement sur une tâche ; « Ignorer » sur une révision de "
         "loyer que vous ne ferez pas cette année."),
        ("Calendrier", "« Ajouter à mon calendrier » télécharge un fichier .ics ; Nextcloud se synchronise "
         "tout seul une fois réglé."),
    )),
    Topic("finances", "Finances", r"/finances(/.*)?", (
        "Revenus, dépenses et rentabilité de tous vos biens, et les déclarations fiscales."), (
        ("Banque", "Importez un relevé pour rapprocher les loyers reçus et les dépenses."),
        ("Impôts", "Aide à la déclaration 2044 (location nue) ou LMNP (meublé), et export FEC."),
    )),
    Topic("contacts", "Contacts", r"/contacts", (
        "Locataires, garants, artisans, syndic, agences… et leurs échanges."), (
        ("Rechercher", "Par nom, e-mail, téléphone ou rôle."),
        ("Doublons", "Deux fiches de la même personne se fusionnent depuis la fiche à garder."),
    )),
    Topic("contact", "Fiche contact", r"/contacts/\d+(/.*)?", (
        "Une personne ou une entreprise : coordonnées, biens, documents et échanges."), (
        ("Lier un document", "Cherchez un document par son nom parmi tous vos biens et liez-le à la fiche."),
        ("Échanges", "Appels, e-mails et courriers avec cette personne, et les modèles de message."),
        ("Nextcloud", "« Envoyer vers Nextcloud » copie la fiche dans votre carnet d’adresses."),
    )),
    Topic("letters", "Courriers", r"/letters(/.*)?", (
        "Courriers et e-mails types : visite, pièces reçues, acceptation, refus, congé…"), (
        ("Modèles", "Choisissez un modèle, ajustez les options et le texte, puis téléchargez le PDF ou "
         "préparez un brouillon d’e-mail."),
        ("Destinataire", "Un contact, un candidat, un locataire, ou « Autre » avec une adresse libre."),
    )),
    Topic("imports", "Importer des données", r"/imports", (
        "Reprendre des données existantes : fichier JSON complet, contacts, événements, inventaire."), (
        ("Aperçu", "Rien n’est enregistré avant la confirmation ; un import se défait ensuite."),
    )),
    Topic("share", "Importer des fichiers", r"/share", (
        "Les fichiers partagés depuis une autre application arrivent ici pour être rangés dans un bien."), ()),
    Topic("library", "Bibliothèque de fichiers", r"/settings/library(/.*)?", (
        "Le dossier où les fichiers sont rangés sur le serveur, la corbeille et le scan des fichiers "
        "ajoutés à la main."), (
        ("Scanner", "Importe les fichiers déposés directement dans le dossier ; un fichier illisible est "
         "listé avec la raison sans arrêter le reste."),
        ("Corbeille", "Les documents supprimés se restaurent ici pendant 30 jours."),
    )),
    Topic("account", "Mes réglages", r"/settings/(account|mail|calls)(/.*)?", (
        "Votre profil, votre signature, la messagerie et Nextcloud."), (
        ("Profil", "Nom, adresse et téléphone imprimés sur les quittances, courriers et baux."),
        ("Messagerie", "Un compte Gmail ou IMAP pour préparer des brouillons et retrouver les échanges."),
        ("Nextcloud", "Agenda, tâches et contacts ; utilisez un mot de passe d’application."),
    )),
    Topic("templates", "Mes modèles", r"/settings/templates(/.*)?", (
        "Les choix proposés par le bail, les courriers et la liste des pièces des candidats, à votre goût. "
        "Vos réglages servent à tous vos biens."), (
        ("Bail", "Décochez une suggestion pour ne plus la voir, ajoutez les vôtres (une par ligne) ; choisissez les "
                 "clauses facultatives proposées et celles cochées pour un nouveau bail."),
        ("Courriers", "Pour chaque courrier : renommez, retirez ou ajoutez des choix (un ton « Amical »…), créez vos "
                      "options, vos phrases et, si vous voulez, votre propre message."),
        ("Variables", "{prénom}, {statut}, {loyer}… sont remplacés pour chaque destinataire ; cliquez une variable pour "
                      "l’insérer. « Voir l’aperçu » montre le résultat avant d’enregistrer."),
        ("Conditions", "{si garant}…{sinon}…{fin} garde un seul cas ; {si statut = Visité}, {si situation contient "
                       "étudiant}, {si taux < 3}, avec et / ou / non."),
        ("Pièces à demander", "Terminez une ligne par [si étudiant], [si Visale]… pour ne la demander que dans ces cas."),
        ("Revenir à l’origine", "Chaque rubrique peut revenir aux listes de l’application ; un bail ou un courrier déjà "
                                "rempli garde ce qui y est coché."),
    )),
    Topic("security", "Sécurité", r"/settings/security", (
        "Mot de passe, clés d’accès (passkeys) et sessions ouvertes."), ()),
    Topic("backups", "Sauvegardes et export", r"/settings/backups", (
        "Sauvegardes automatiques de la base et des fichiers, et export complet."), ()),
    Topic("privacy", "Données personnelles", r"/settings/privacy", (
        "Répondre à une demande d’accès ou d’effacement (RGPD) et purger les anciennes données."), ()),
    Topic("api", "API et webhooks", r"/settings/api", (
        "Jetons d’accès à l’API et notifications envoyées à d’autres services."), ()),
    Topic("users", "Utilisateurs", r"/users(/.*)?", (
        "Les comptes de l’application (réservé à l’administrateur)."), ()),
    Topic("status", "État du service", r"/status", (
        "Version, espace disque, sauvegardes et tâches de fond."), ()),
    Topic("search", "Recherche", r"/search", (
        "Pages, biens, contacts et documents, puis le texte des documents."), (
        ("Raccourci", "Ctrl K (⌘ K sur Mac) ou « / » depuis n’importe quelle page."),
    )),
)

GENERAL = Topic("general", "Aide", r".*", (
    "Le bouton « ? » ouvre cette aide pour la page affichée. Les petits « ? » sur la page expliquent "
    "l’élément voisin : survolez-les ou touchez-les."), (
    ("Raccourcis", "« ? » ouvre ou ferme l’aide, Ctrl K (⌘ K) ou « / » la recherche rapide, Échap ferme."),
))

_COMPILED = tuple((re.compile(rf"^{topic.pattern}$"), topic) for topic in TOPICS)
BY_KEY = {topic.key: topic for topic in TOPICS} | {GENERAL.key: GENERAL}


def topic_for(path: str) -> Topic:
    """The help of the page at ``path`` (the general help when no page matches)."""
    clean = "/" + (path or "/").split("?", 1)[0].split("#", 1)[0].strip("/")
    for pattern, topic in _COMPILED:
        if pattern.match(clean):
            return topic
    return GENERAL
