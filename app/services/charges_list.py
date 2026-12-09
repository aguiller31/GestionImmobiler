"""« Liste des charges récupérables »: the annex of the décret n° 87-713 du 26 août 1987, printed by
the app as an annex of the lease (services/lease_bundle.py), so no file needs to be found for it.

The text is the decree's annex (sections I to VIII) word for word, as published on Légifrance;
the notes sum up its articles 2 and 3. A landlord who prefers their own file can still choose it in the lease file.
"""

from __future__ import annotations

from app.models import Property, Tenant
from app.services.simple_pdf import Line, render

TITLE = "Liste des charges récupérables"
SOURCE = ("Annexe au décret n° 87-713 du 26 août 1987 fixant la liste des charges récupérables "
          "(article 23 de la loi n° 89-462 du 6 juillet 1989)")

# The annex word for word, as published on Légifrance (version in force since 30 August 1987).
# (level, text): 0 section, 1 numbered heading, 2 lettered heading, 3 dashed item, 4 plain paragraph.
ANNEX: list[tuple[int, str]] = [
    (0, "I. – Ascenseurs et monte-charge."),
    (1, "1. Dépenses d’électricité."),
    (1, "2. Dépenses d’exploitation, d’entretien courant, de menues réparations :"),
    (2, "a) Exploitation :"),
    (3, "visite périodique, nettoyage et graissage des organes mécaniques ;"),
    (3, "examen semestriel des câbles et vérification annuelle des parachutes ;"),
    (3, "nettoyage annuel de la cuvette, du dessus de la cabine et de la machinerie ;"),
    (3, "dépannage ne nécessitant pas de réparations ou fournitures de pièces ;"),
    (3, "tenue d’un dossier par l’entreprise d’entretien mentionnant les visites techniques, incidents et faits "
        "importants touchant l’appareil."),
    (2, "b) Fournitures relatives à des produits ou à du petit matériel d’entretien (chiffons, graisses et huiles "
        "nécessaires) et aux lampes d’éclairage de la cabine."),
    (2, "c) Menues réparations :"),
    (3, "de la cabine (boutons d’envoi, paumelles de portes, contacts de portes, ferme-portes automatiques, "
        "coulisseaux de cabine, dispositif de sécurité de seuil et cellule photo-électrique) ;"),
    (3, "des paliers (ferme-portes mécaniques, électriques ou pneumatiques, serrures électromécaniques, contacts "
        "de porte et boutons d’appel) ;"),
    (3, "des balais du moteur et fusibles."),

    (0, "II. – Eau froide, eau chaude et chauffage collectif des locaux privatifs et des parties communes."),
    (1, "1. Dépenses relatives :"),
    (4, "A l’eau froide et chaude des locataires ou occupants du bâtiment ou de l’ensemble des bâtiments "
        "d’habitation concernés ;"),
    (4, "A l’eau nécessaire à l’entretien courant des parties communes du ou desdits bâtiments, y compris la "
        "station d’épuration ;"),
    (4, "A l’eau nécessaire à l’entretien courant des espaces extérieurs ;"),
    (4, "Les dépenses relatives à la consommation d’eau incluent l’ensemble des taxes et redevances ainsi que les "
        "sommes dues au titre de la redevance d’assainissement, à l’exclusion de celles auxquelles le "
        "propriétaire est astreint en application de l’article L. 35-5 du code de la santé publique ;"),
    (4, "Aux produits nécessaires à l’exploitation, à l’entretien et au traitement de l’eau ;"),
    (4, "A l’électricité ;"),
    (4, "Au combustible ou à la fourniture d’énergie, quelle que soit sa nature."),
    (1, "2. Dépenses d’exploitation, d’entretien courant et de menues réparations :"),
    (2, "a) Exploitation et entretien courant :"),
    (3, "nettoyage des gicleurs, électrodes, filtres et clapets des brûleurs ;"),
    (3, "entretien courant et graissage des pompes de relais, jauges, contrôleurs de niveau ainsi que des "
        "groupes moto-pompes et pompes de puisards ;"),
    (3, "graissage des vannes et robinets et réfection des presse-étoupes ;"),
    (3, "remplacement des ampoules des voyants lumineux et ampoules de chaufferie ;"),
    (3, "entretien et réglage des appareils de régulation automatique et de leurs annexes ;"),
    (3, "vérification et entretien des régulateurs de tirage ;"),
    (3, "réglage des vannes, robinets et tés ne comprenant pas l’équilibrage ;"),
    (3, "purge des points de chauffage ;"),
    (3, "frais de contrôles de combustion ;"),
    (3, "entretien des épurateurs de fumée ;"),
    (3, "opérations de mise en repos en fin de saison de chauffage, rinçage des corps de chauffe et tuyauteries, "
        "nettoyage de chaufferies, y compris leurs puisards et siphons, ramonage des chaudières, carneaux et "
        "cheminées ;"),
    (3, "conduite de chauffage ;"),
    (3, "frais de location d’entretien et de relevé des compteurs généraux et individuels ;"),
    (3, "entretien de l’adoucisseur, du détartreur d’eau, du surpresseur et du détendeur ;"),
    (3, "contrôles périodiques visant à éviter les fuites de fluide frigorigène des pompes à chaleur ;"),
    (3, "vérification, nettoyage et graissage des organes des pompes à chaleur ;"),
    (3, "nettoyage périodique de la face extérieure des capteurs solaires ;"),
    (3, "vérification, nettoyage et graissage des organes des capteurs solaires."),
    (2, "b) Menues réparations dans les parties communes ou sur des éléments d’usage commun :"),
    (3, "réparation de fuites sur raccords et joints ;"),
    (3, "remplacement des joints, clapets et presse-étoupes ;"),
    (3, "rodage des sièges de clapets ;"),
    (3, "menues réparations visant à remédier aux fuites de fluide frigorigène des pompes à chaleur ;"),
    (3, "recharge en fluide frigorigène des pompes à chaleur."),

    (0, "III. – Installations individuelles."),
    (4, "Chauffage et production d’eau chaude, distribution d’eau dans les parties privatives :"),
    (1, "1. Dépenses d’alimentation commune de combustible ;"),
    (1, "2. Exploitation et entretien courant, menues réparations :"),
    (2, "a) Exploitation et entretien courant :"),
    (3, "réglage de débit et température de l’eau chaude sanitaire ;"),
    (3, "vérification et réglage des appareils de commande, d’asservissement, de sécurité d’aquastat et de "
        "pompe ;"),
    (3, "dépannage ;"),
    (3, "contrôle des raccordements et de l’alimentation des chauffe-eau électriques, contrôle de l’intensité "
        "absorbée ;"),
    (3, "vérification de l’état des résistances, des thermostats, nettoyage ;"),
    (3, "réglage des thermostats et contrôle de la température d’eau ;"),
    (3, "contrôle et réfection d’étanchéité des raccordements eau froide – eau chaude ;"),
    (3, "contrôle des groupes de sécurité ;"),
    (3, "rodage des sièges de clapets des robinets ;"),
    (3, "réglage des mécanismes de chasses d’eau."),
    (2, "b) Menues réparations :"),
    (3, "remplacement des bilames, pistons, membranes, boîtes à eau, allumage piézo-électrique, clapets et joints "
        "des appareils à gaz ;"),
    (3, "rinçage et nettoyage des corps de chauffe et tuyauteries ;"),
    (3, "remplacement des joints, clapets et presse-étoupes des robinets ;"),
    (3, "remplacement des joints, flotteurs et joints cloches des chasses d’eau."),

    (0, "IV. – Parties communes intérieures au bâtiment ou à l’ensemble des bâtiments d’habitation."),
    (1, "1. Dépenses relatives :"),
    (4, "A l’électricité ;"),
    (4, "Aux fournitures consommables, notamment produits d’entretien, balais et petit matériel assimilé "
        "nécessaires à l’entretien de propreté, sel."),
    (1, "2. Exploitation et entretien courant, menues réparations :"),
    (2, "a) Entretien de la minuterie, pose, dépose et entretien des tapis ;"),
    (2, "b) Menues réparations des appareils d’entretien de propreté tels qu’aspirateur."),
    (1, "3. Entretien de propreté (frais de personnel)."),

    (0, "V. – Espaces extérieurs au bâtiment ou à l’ensemble de bâtiments d’habitation (voies de circulation, "
        "aires de stationnement, abords et espaces verts, aires et équipements de jeux)."),
    (1, "1. Dépenses relatives :"),
    (4, "A l’électricité ;"),
    (4, "A l’essence et huile ;"),
    (4, "Aux fournitures consommables utilisées dans l’entretien courant : ampoules ou tubes d’éclairage, "
        "engrais, produits bactéricides et insecticides, produits tels que graines, fleurs, plants, plantes de "
        "remplacement, à l’exclusion de celles utilisées pour la réfection de massifs, plates-bandes ou haies."),
    (1, "2. a) Exploitation et entretien courant :"),
    (4, "Opérations de coupe, désherbage, sarclage, ratissage, nettoyage et arrosage concernant :"),
    (3, "les allées, aires de stationnement et abords ;"),
    (3, "les espaces verts (pelouses, massifs, arbustes, haies vives, plates-bandes) ;"),
    (3, "les aires de jeux ;"),
    (3, "les bassins, fontaines, caniveaux, canalisations d’évacuation des eaux pluviales ;"),
    (3, "entretien du matériel horticole ;"),
    (3, "remplacement du sable des bacs et du petit matériel de jeux."),
    (2, "b) Peinture et menues réparations des bancs de jardins et des équipements de jeux et grillages."),

    (0, "VI. – Hygiène."),
    (1, "1. Dépenses de fournitures consommables :"),
    (4, "Sacs en plastique et en papier nécessaires à l’élimination des rejets ;"),
    (4, "Produits relatifs à la désinsectisation et à la désinfection, y compris des colonnes sèches de "
        "vide-ordures."),
    (1, "2. Exploitation et entretien courant :"),
    (4, "Entretien et vidange des fosses d’aisances ;"),
    (4, "Entretien des appareils de conditionnement des ordures."),
    (1, "3. Elimination des rejets (frais de personnel)."),

    (0, "VII. – Equipements divers du bâtiment ou de l’ensemble de bâtiments d’habitation."),
    (1, "1. La fourniture d’énergie nécessaire à la ventilation mécanique."),
    (1, "2. Exploitation et entretien courant :"),
    (4, "Ramonage des conduits de ventilation ;"),
    (4, "Entretien de la ventilation mécanique ;"),
    (4, "Entretien des dispositifs d’ouverture automatique ou codée et des interphones ;"),
    (4, "Visites périodiques à l’exception des contrôles réglementaires de sécurité, nettoyage et graissage de "
        "l’appareillage fixe de manutention des nacelles de nettoyage des façades vitrées."),
    (1, "3. Divers :"),
    (4, "Abonnement des postes de téléphone à la disposition des locataires."),

    (0, "VIII. – Impositions et redevances."),
    (4, "Droit de bail."),
    (4, "Taxe ou redevance d’enlèvement des ordures ménagères."),
    (4, "Taxe de balayage."),
]

# Articles 2 and 3 of the decree, summed up: how staff costs and individual installations count.
NOTES = [
    "Frais de personnel (article 2) : la rémunération d’un gardien ou d’un concierge, charges sociales et "
    "fiscales comprises, est récupérable à hauteur de 75 % lorsqu’il assure à la fois l’entretien des parties "
    "communes et l’élimination des rejets, et de 40 % lorsqu’il n’assure que l’une de ces deux tâches ; celle "
    "d’un employé d’immeuble qui assure l’une ou l’autre l’est en totalité. Ne sont pas retenus : le salaire en "
    "nature, l’intéressement et la participation, les indemnités de départ à la retraite et de licenciement, la "
    "mutuelle prise en charge par l’employeur, la participation au comité d’entreprise et à l’effort de "
    "construction, la médecine du travail. Les dépenses d’encadrement technique d’un service en régie sont "
    "récupérables à hauteur de 10 %.",
    "Le remplacement d’éléments d’équipement n’est assimilable aux menues réparations que si son coût est au "
    "plus égal au coût de celles-ci (article 2, e).",
    "Les dépenses d’entretien courant et de menues réparations des installations individuelles (III) sont "
    "récupérables lorsqu’elles sont effectuées par le bailleur au lieu et place du locataire (article 3).",
]


def lines(property_: Property | None = None, tenant: Tenant | None = None) -> list[Line]:
    """The annex as PDF lines: title, the lease it belongs to, the decree's list, the staff note."""
    out = [Line(TITLE, size=15, bold=True, align="center"),
           Line(SOURCE, size=9, align="center", space_before=4)]
    if property_ is not None:
        place = f"{property_.name} — {property_.address or ''}".strip(" —")
        out.append(Line(f"Annexe au bail{(' de ' + tenant.name) if tenant is not None else ''} : {place}",
                        size=9.5, align="center", space_before=2))
    for level, text in ANNEX:
        if level == 0:
            out.append(Line(text, size=11.5, bold=True, space_before=12))
        elif level == 1:
            out.append(Line(text, bold=True, space_before=5))
        elif level == 2:
            out.append(Line("   " + text, space_before=3))
        elif level == 3:
            out.append(Line("      – " + text, size=10))
        else:
            out.append(Line("   " + text, size=10, space_before=1))
    for index, note in enumerate(NOTES):
        out.append(Line(note, size=9.5, space_before=14 if index == 0 else 4))
    return out


def pdf(property_: Property | None = None, tenant: Tenant | None = None) -> bytes:
    return render(lines(property_, tenant), title=TITLE)
