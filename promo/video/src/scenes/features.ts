import type { FeatureProps } from "../components/Feature";

type Item = Omit<FeatureProps, "side" | "index"> & { id: string };

/** The feature cuts, in order. Regions are page CSS px of the captures in public/shots. */
export const FEATURES: Item[] = [
  {
    id: "Quittances", topic: "Quittances", lines: ["Quittances", "en un clic."],
    support: "Votre nom, les adresses, le montant : un PDF propre chaque mois, envoyé par e-mail.",
    src: "shots/receipt.jpg", from: [230, 0, 1440, 900], to: [256, 194, 946, 810], mark: [270, 312, 600, 456],
  },
  {
    id: "Revision", topic: "Révision du loyer", lines: ["La lettre de", "révision, prête."],
    support: "Indices, calcul, nouveau loyer et signature : un PDF, et le brouillon d’e-mail qui le joint.",
    src: "shots/revision-letter.jpg", from: [0, 0, 1440, 900], to: [80, 120, 1360, 1090], mark: [120, 860, 960, 1030],
  },
  {
    id: "Candidats", topic: "Candidats", lines: ["Un dossier", "sur mesure."],
    support: "CDD, alternance, garants : les pièces demandées suivent le candidat, bulletins datés du bon mois.",
    src: "shots/candidates.jpg", from: [230, 0, 1440, 900], to: [255, 250, 1396, 560], mark: [275, 382, 1375, 471],
  },
  {
    id: "Bail", topic: "Bail", lines: ["Le bail,", "à cocher."],
    support: "Clauses du bail type, options, bail mobilité : cochez, le projet se remplit.",
    src: "shots/lease-form.jpg", from: [230, 0, 1440, 900], to: [255, 1350, 1396, 1980], mark: [272, 1715, 1380, 1825],
  },
  {
    id: "Signature", topic: "Signature", lines: ["À prévoir,", "surligné."],
    support: "Le projet se termine par la page de signature : en jaune l’indispensable, en orange ce qui se remplit le jour J.",
    src: "shots/lease-signing.jpg", from: [0, 0, 1440, 900], to: [100, 130, 1340, 1100], mark: [132, 266, 1280, 366],
  },
  {
    id: "Contrats", topic: "Assurances et abonnements", lines: ["Zéro", "double compte."],
    support: "PNO, loyers impayés, électricité : échéances à l’agenda, paiements liés à leur facture.",
    src: "shots/contracts.jpg", from: [230, 0, 1440, 900], to: [255, 330, 1396, 780], mark: [291, 609, 1359, 698],
  },
  {
    id: "Parking", topic: "Parking", lines: ["Un parking", "n’est pas un T2."],
    support: "Pas d’inventaire, des badges et télécommandes à récupérer, une quittance qui dit « emplacement ».",
    src: "shots/parking.jpg", from: [230, 0, 1440, 900], to: [255, 130, 1396, 790], mark: [255, 539, 1395, 781],
  },
  {
    id: "Inventaire", topic: "Inventaire", lines: ["La bonne photo,", "suggérée."],
    support: "canape-bleu-sejour.jpg pour le canapé : les photos qui le nomment et celles de sa pièce d’abord.",
    src: "shots/inventory-photos.jpg", from: [0, 0, 1440, 900], to: [280, 150, 1150, 750], mark: [304, 276, 436, 430],
  },
  {
    id: "EtatDesLieux", topic: "État des lieux", lines: ["L’état,", "d’un coup d’œil."],
    support: "L’état choisi ressort ; le rapport s’imprime en A4 lisible, photos en grand.",
    src: "shots/inspection.jpg", from: [230, 0, 1440, 900], to: [255, 1390, 1396, 1960], mark: [294, 1476, 936, 1524],
  },
  {
    id: "Declaration", topic: "Impôts", lines: ["Votre 2044,", "pré-remplie."],
    support: "Micro-foncier ou réel, LMNP : les lignes calculées depuis vos loyers et dépenses.",
    src: "shots/tax.jpg", from: [230, 0, 1440, 900], to: [256, 292, 1396, 962], mark: [830, 368, 1376, 468],
  },
  {
    id: "CashFlow", topic: "Rentabilité", lines: ["Rendement net", "et cash-flow."],
    support: "Après les dépenses et les mensualités du prêt, bien par bien.",
    src: "shots/cashflow.jpg", from: [230, 0, 1440, 900], to: [255, 245, 1395, 548], mark: [487, 402, 701, 545],
  },
  {
    id: "Pret", topic: "Prêt", lines: ["Votre crédit,", "année par année."],
    support: "Tableau d’amortissement ; les intérêts passent en dépenses d’un clic.",
    src: "shots/loan.jpg", from: [230, 0, 1440, 900], to: [255, 100, 1396, 600], mark: [255, 205, 1396, 310],
  },
  {
    id: "SCI", topic: "SCI", lines: ["SCI et", "indivisions."],
    support: "La SCI devient le bailleur sur les documents, les finances se filtrent par détenteur.",
    src: "shots/sci.jpg", from: [230, 0, 1440, 900], to: [240, 40, 1400, 390], mark: [256, 200, 1395, 382],
  },
  {
    id: "Diagnostics", topic: "Diagnostics", lines: ["DPE F ?", "Vous le savez."],
    support: "Validité de chaque diagnostic et dates d’interdiction de louer.",
    src: "shots/diagnostics.jpg", from: [230, 0, 1440, 900], to: [255, 220, 1396, 575], mark: [256, 226, 863, 282],
  },
  {
    id: "Entretien", topic: "Entretien", lines: ["L’entretien", "ne s’oublie plus."],
    support: "Chaudière, ramonage : la tâche arrive 30 jours avant chaque passage.",
    src: "shots/maintenance.jpg", from: [230, 0, 1440, 900], to: [255, 100, 1396, 395], mark: [256, 310, 1395, 378],
  },
  {
    id: "Sinistres", topic: "Sinistres", lines: ["Une fuite ?", "Suivie de A à Z."],
    support: "Délai de déclaration, n° de sinistre, indemnité : tout est noté.",
    src: "shots/claims.jpg", from: [230, 0, 1440, 900], to: [255, 100, 1396, 415], mark: [256, 247, 1395, 412],
  },
  {
    id: "Portail", topic: "Espace locataire", lines: ["Un espace", "pour le locataire."],
    support: "Ses paiements, ses quittances, et un formulaire pour signaler un souci.",
    src: "shots/portal.jpg", from: [0, 0, 1440, 900], to: [383, 20, 1043, 560], mark: [402, 228, 1022, 268],
  },
  {
    id: "Documents", topic: "Documents", lines: ["Chaque papier", "à sa place."],
    support: "Bail, diagnostics, factures : classés par bien et par dossier.",
    src: "shots/documents.jpg", from: [230, 0, 1440, 1100], to: [255, 540, 1395, 1200],
  },
  {
    id: "Recherche", topic: "Recherche", lines: ["Cherchez", "dans les PDF."],
    support: "Un mot suffit, même au milieu d’une facture.",
    src: "shots/search.jpg", from: [0, 0, 1440, 900], to: [240, 0, 1400, 240], mark: [255, 140, 740, 214],
  },
  {
    id: "Agenda", topic: "Agenda", lines: ["Plus aucune", "échéance ratée."],
    support: "Diagnostics, révisions, entretiens : synchronisés avec Nextcloud ou en .ics.",
    src: "shots/agenda.jpg", from: [230, 0, 1440, 900], to: [240, 290, 1400, 670], mark: [252, 312, 1395, 370],
  },
  {
    id: "Contacts", topic: "Contacts", lines: ["Chaque échange", "retrouvé."],
    support: "Appels, e-mails Gmail, visites : l’historique par contact.",
    src: "shots/contact.jpg", from: [230, 0, 1440, 1000], to: [252, 170, 1396, 935], mark: [276, 553, 1376, 930],
  },
];
