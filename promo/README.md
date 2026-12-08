# Vidéo de présentation

Vidéo promotionnelle de l’application (1 min 57, 1920×1080, 30 i/s), faite avec
[Remotion](https://www.remotion.dev/) (React). Ce dossier est indépendant de l’application :
rien ici n’est installé ni chargé par le serveur.

```
promo/
├── scripts/
│   ├── seed_demo.py    lance scripts/demo_seed.py (données de démo)
│   ├── capture.mjs     captures d’écran des pages montrées (Playwright)
│   └── soundtrack.py   musique et sons de transition synthétisés (numpy), calés sur les images
└── video/              projet Remotion (scènes dans src/, captures dans public/shots/)
```

## Rendre la vidéo

Les captures sont dans le dépôt : seules la bande-son et les dépendances sont à préparer.

```bash
python3 promo/scripts/soundtrack.py promo/video/public/soundtrack.wav
cd promo/video
npm ci
npm run render      # → promo/video/out/gestion-immobiliere-promo.mp4
```

`npx remotion studio` ouvre l’aperçu interactif (chaque scène est aussi une composition
séparée, dans le dossier « Scenes »). Sans accès réseau pour télécharger Chrome Headless Shell,
indiquez un Chromium installé : `REMOTION_BROWSER=/chemin/vers/chrome npm run render`.

## Refaire les captures

1. Créer les données de démo dans un dossier vide (depuis la racine du dépôt ; le script est
   `scripts/demo_seed.py`, `promo/scripts/seed_demo.py` le lance) :

   ```bash
   APP_DATA_DIR=promo/.demo-data python -m scripts.demo_seed
   ```

2. Lancer l’application sur ces données :

   ```bash
   APP_DATA_DIR=promo/.demo-data LIBRARY_SCAN_ON_STARTUP=0 MAIL_SYNC_INTERVAL_MIN=0 CALDAV_SYNC_INTERVAL_MIN=0 uvicorn app.main:app --port 8000
   ```

3. Capturer les écrans (le script crée un lien d’espace locataire pour le capturer, puis marque
   un loyer en retard comme payé, pour l’écran « après » ; la lettre de révision est convertie
   en image avec `pdftoppm`, de poppler-utils, comme la dernière page du projet de bail ; la
   galerie de l’inventaire est ouverte sur le canapé) :

   ```bash
   node promo/scripts/capture.mjs http://127.0.0.1:8000 promo/video/public/shots
   ```

Les dates des données suivent la date du jour : relancer les trois étapes pour une vidéo à jour.
Si la mise en page de l’application change, les zones zoomées se règlent dans
`promo/video/src/scenes/features.ts` (coordonnées en pixels CSS d’une page de 1440 px de large).

## Rythme

Tout est calé sur un tempo de 120 bpm, soit un temps toutes les 15 images
(`promo/video/src/timeline.ts`) : un mot par temps en ouverture, puis chaque fonctionnalité
reste 8 temps (4 s, le temps de lire la légende) et le mur final ajoute deux tuiles par temps. `soundtrack.py`
reprend les mêmes numéros d’image (`N_FEATURES` doit suivre le nombre d’entrées de `features.ts`) ;
modifier l’un implique de modifier l’autre. Les coupes sont marquées par une note douce dans la
tonalité, sans bruit blanc (l’ancien « whoosh » rappelait une page qu’on tourne).
