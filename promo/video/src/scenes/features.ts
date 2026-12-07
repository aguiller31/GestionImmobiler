import type { FeatureProps } from "../components/Feature";

type Item = Omit<FeatureProps, "side" | "index"> & { id: string };

/** The feature cuts, in order. Regions are page CSS px of the captures in public/shots. */
export const FEATURES: Item[] = [
  {
    id: "Quittances", topic: "Quittances", lines: ["Quittances", "en un clic."],
    support: "Un PDF propre chaque mois, prêt à envoyer.",
    src: "shots/receipt.jpg", from: [230, 0, 1440, 900], to: [256, 194, 946, 810],
  },
  {
    id: "Revision", topic: "Révision IRL", lines: ["Le loyer", "se révise seul."],
    support: "L’appli prévient dès que la révision annuelle est possible.",
    src: "shots/property.jpg", from: [240, 80, 1400, 1200], to: [852, 685, 1375, 1015], mark: [1205, 700, 1357, 723],
  },
  {
    id: "Charges", topic: "Charges", lines: ["Charges", "régularisées."],
    support: "Provisions et dépenses réelles comparées, le solde calculé.",
    src: "shots/charges.jpg", from: [230, 0, 1440, 1100], to: [252, 605, 944, 1339],
  },
  {
    id: "Finances", topic: "Finances", lines: ["Votre bilan,", "à jour."],
    support: "Revenus, dépenses, rendement brut et export CSV.",
    src: "shots/finances.jpg", from: [230, 0, 1440, 1000], to: [255, 245, 1395, 575], mark: [948, 250, 1163, 370],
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
    id: "Photos", topic: "Photos", lines: ["Photos", "pièce par pièce."],
    support: "Pour l’annonce, l’état des lieux ou un sinistre.",
    src: "shots/photos.jpg", from: [230, 0, 1440, 900], to: [256, 500, 1160, 860],
  },
  {
    id: "Agenda", topic: "Agenda", lines: ["Plus aucune", "échéance ratée."],
    support: "Tâches et rappels, synchronisés avec Nextcloud ou en .ics.",
    src: "shots/agenda.jpg", from: [230, 0, 1440, 900], to: [240, 290, 1400, 670], mark: [252, 312, 1395, 370],
  },
  {
    id: "Contacts", topic: "Contacts", lines: ["Chaque échange", "retrouvé."],
    support: "Appels, e-mails Gmail, visites : l’historique par contact.",
    src: "shots/contact.jpg", from: [230, 0, 1440, 1000], to: [252, 170, 1396, 900], mark: [276, 548, 1376, 895],
  },
  {
    id: "Inventaire", topic: "Inventaire", lines: ["L’inventaire", "du meublé."],
    support: "Objet par objet, avec état, quantité et justificatif.",
    src: "shots/inventory.jpg", from: [230, 0, 1440, 1000], to: [255, 495, 1395, 970],
  },
  {
    id: "EtatDesLieux", topic: "États des lieux", lines: ["États des lieux", "guidés."],
    support: "Pièce par pièce, photos et rapport imprimable.",
    src: "shots/inspection.jpg", from: [230, 0, 1440, 900], to: [260, 1380, 1390, 1660],
  },
  {
    id: "Annonce", topic: "Annonces", lines: ["Une annonce", "prête à publier."],
    support: "Vérifications, texte à copier, photos dans l’ordre.",
    src: "shots/listing.jpg", from: [230, 0, 1440, 900], to: [256, 40, 1330, 560], mark: [256, 115, 720, 300],
  },
  {
    id: "Urgence", topic: "Fiche d’urgence", lines: ["Une fuite ?", "Tout est là."],
    support: "Compteurs, coupures, codes et contacts sur une page.",
    src: "shots/emergency.jpg", from: [230, 0, 1440, 925], to: [262, 170, 1084, 860],
  },
];
