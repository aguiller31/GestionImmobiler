# Installation sur Raspberry Pi

Cette procédure vise Raspberry Pi OS 64 bits avec Python 3.11. Le service utilise un seul worker
Uvicorn, écoute sur le réseau local au port 8080 et conserve les données hors du dépôt.

## Première installation

```bash
sudo apt update
sudo apt install -y git nano python3 python3-venv
sudo mkdir -p /opt/gestion-locative /var/lib/gestion-locative
sudo chown -R pi:pi /opt/gestion-locative /var/lib/gestion-locative
git clone <URL_DU_DEPOT> /opt/gestion-locative
cd /opt/gestion-locative
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
nano .env
```

Renseigner les valeurs suivantes dans `.env` :

```text
APP_DATA_DIR=/var/lib/gestion-locative
APP_LIBRARY_DIR=/var/lib/gestion-locative/library
APP_HOST=0.0.0.0
APP_PORT=8080
APP_MAX_UPLOAD_SIZE_MB=100
APP_SQL_ECHO=0
APP_VERSION=pi
FTS_ENABLED=1
FTS_INDEX_SENSITIVE=0
FTS_MAX_PAGES=30
FTS_MAX_CHARS=100000
LIBRARY_SCAN_ON_STARTUP=1
LIBRARY_SCAN_INTERVAL_MIN=0
LIBRARY_SCAN_NICE=1
TRASH_RETENTION_DAYS=30
APP_BACKUP_DIR=/home/pi/Nextcloud/gestion-locative-backups
```

`APP_LIBRARY_DIR` peut rester sous `/var/lib/gestion-locative/library`, ou pointer vers un
répertoire accessible à `pi` synchronisé par un client Nextcloud. Une autre option est d’exposer
la bibliothèque locale comme stockage externe local Nextcloud. Dans ce dernier cas, lancer
`occ files:scan` pour le stockage après les écritures de l’application, ou configurer une analyse
périodique côté serveur. Les exclusions `*.part` du client Desktop ne s’appliquent pas à une
analyse serveur locale. Ne jamais synchroniser la base SQLite, `thumbs`, les fichiers temporaires
ou la corbeille. Les documents sensibles deviennent visibles à toute personne ayant accès au
dossier synchronisé.

Le dossier Nextcloud de sauvegarde doit être monté et accessible à l’utilisateur `pi` avant d’y
configurer `APP_BACKUP_DIR`. L’indexation est séquentielle et de faible priorité. Elle analyse uniquement les
PDF, limite l’extraction aux 30 premières pages et plafonne le texte à 100 000 caractères par
document. Un document sensible est exclu par défaut. Garder `APP_SQL_ECHO=0` sur le Pi ; les logs
SQL sont réservés au diagnostic local.

Protéger le fichier local, installer le service et l’activer :

```bash
chmod 600 .env
sudo install -o root -g root -m 644 deploy/gestion-locative.service /etc/systemd/system/gestion-locative.service
sudo systemctl daemon-reload
sudo systemctl enable --now gestion-locative
sudo systemctl status gestion-locative
```

Sur un ordinateur du réseau local, ouvrir `http://ADRESSE_IP_DU_PI:8080`. L’état de santé technique
est disponible sur `/health`, et la page lisible en français sur `/status`. Aucun port Internet
n’est requis pour un usage local.

## HTTPS et installation de l’application (PWA)

L’application peut s’installer comme une vraie application (icône sur l’écran d’accueil du
téléphone ou sur le bureau, fenêtre à part, lecture hors connexion des pages déjà vues, partage de
fichiers depuis les autres applications). Les navigateurs ne l’autorisent qu’en **HTTPS** (ou sur
`http://localhost`) : en `http://` sur le réseau local, l’application fonctionne normalement mais
ne propose pas l’installation.

Le plus simple, pour un serveur qui n’est pas exposé sur Internet, est une petite **autorité de
certification de la maison** : le script ci-dessous la crée une fois, puis signe le certificat du
serveur (à relancer tous les deux ans environ pour le renouveler ; les appareils n’ont alors rien à
refaire).

```bash
cd /opt/gestion-locative
deploy/creer-certificat-https.sh immobilier-antoine.cloud 192.168.1.121
nano .env
```

Ajouter dans `.env` (Uvicorn lit ces variables directement, le service systemd ne change pas) :

```text
UVICORN_SSL_CERTFILE=/var/lib/gestion-locative/tls/server.crt
UVICORN_SSL_KEYFILE=/var/lib/gestion-locative/tls/server.key
```

```bash
sudo systemctl restart gestion-locative
```

L’adresse devient `https://immobilier-antoine.cloud:8080` (même port). Il reste à faire confiance
à l’autorité sur chaque appareil, en y copiant **uniquement** `/var/lib/gestion-locative/tls/ca.crt`
(jamais `ca.key` ni `server.key`, qui doivent rester sur le Pi) :

- **Windows** : mettre `ca.crt` dans le dossier `deploy/windows-client` avant de lancer
  `Installer.bat`, qui l’installe tout seul ; ou double-clic sur `ca.crt` → *Installer le
  certificat* → *Ordinateur local* → *Autorités de certification racines de confiance*. Edge et
  Chrome l’utilisent aussitôt.
- **Android** : *Paramètres → Sécurité → Chiffrement et identifiants → Installer un certificat →
  Certificat CA*, puis choisir `ca.crt`.
- **iPhone / iPad** : ouvrir `ca.crt` (envoyé par AirDrop ou par e-mail), *Réglages → Profil
  téléchargé → Installer*, puis *Réglages → Général → Informations → Réglages des certificats* et
  activer la confiance totale pour « Gestion immobiliere - autorite de la maison ».
- **Mac** : double-clic sur `ca.crt` (trousseau *Système*), puis dans *Trousseaux d’accès*,
  ouvrir le certificat et choisir *Toujours approuver*.
- **Firefox** (tous systèmes) : *Paramètres → Vie privée et sécurité → Certificats → Afficher les
  certificats → Autorités → Importer*, cocher « identifier des sites web ».

Ensuite, ouvrir l’adresse en `https://` : **Edge/Chrome** proposent *Installer Gestion
immobilière* (icône dans la barre d’adresse, ou menu *Plus → Installer l’application* de
l’application elle-même) ; **Android** propose *Installer l’application* ; sur **iPhone**,
*Partager → Sur l’écran d’accueil*.

Si vous possédez réellement le nom de domaine, un certificat Let’s Encrypt obtenu par validation
DNS (par exemple avec `certbot` et le plugin de votre registrar) évite d’installer `ca.crt` sur les
appareils ; il suffit alors de pointer `UVICORN_SSL_CERTFILE`/`UVICORN_SSL_KEYFILE` vers
`fullchain.pem`/`privkey.pem`.

## Mise à jour

```bash
cd /opt/gestion-locative
git pull
. .venv/bin/activate
python -m pip install -r requirements.txt
sudo systemctl restart gestion-locative
sudo systemctl status gestion-locative
```

Vérifier ensuite `/health` et `/status`. Avant une mise à jour importante, créer une sauvegarde.

## Sauvegarde et restauration

Créer une sauvegarde depuis le Pi (le script utilise l’API de sauvegarde SQLite, pas une copie brute
du fichier potentiellement en WAL) :

```bash
cd /opt/gestion-locative
. .venv/bin/activate
python scripts/backup.py --data-dir /var/lib/gestion-locative --library-dir /var/lib/gestion-locative/library --target /home/pi/Nextcloud/gestion-locative-backups --retain 7
```

Chaque dossier horodaté est un instantané restaurable contenant `app.db`, `library/`, `trash/`
et éventuellement `thumbs/` ainsi que l’ancien `files/` si présent. Les fichiers inchangés sont
réutilisés par liens physiques lorsqu’ils sont disponibles, avec
copie de secours si le système de fichiers l’interdit.

Pour transférer les données réelles du poste de développement Windows au Pi :

1. Sur le poste de développement, créer l’instantané avec `python scripts/backup.py --target <DOSSIER_NEXTCLOUD>`.
2. Arrêter le service Pi avant le remplacement des données.
3. Copier le dossier horodaté complet dans un répertoire temporaire du Pi, par exemple depuis
   PowerShell avec `scp -r "C:\chemin\vers\<HORODATAGE>" pi@ADRESSE_IP_DU_PI:/tmp/gestion-locative-snapshot`.
4. Préserver toute donnée Pi à conserver dans une sauvegarde séparée. Le `rmdir` ci-dessous ne
   réussit que si le dossier cible est vide ; la restauration refuse toute destination non vide.
5. Lancer la restauration vers `/var/lib/gestion-locative`, puis redémarrer et vérifier `/health`.

Commandes sur le Pi :

```bash
sudo systemctl stop gestion-locative
sudo chown -R pi:pi /tmp/gestion-locative-snapshot
sudo rmdir /var/lib/gestion-locative
python3 /opt/gestion-locative/scripts/restore.py /tmp/gestion-locative-snapshot --data-dir /var/lib/gestion-locative
sudo chown -R pi:pi /var/lib/gestion-locative
sudo systemctl start gestion-locative
sudo systemctl status gestion-locative
```

Le script refuse les destinations non vides et vérifie `PRAGMA integrity_check` ainsi que l’existence
et l’empreinte des fichiers référencés dans `library/`. Si la bibliothèque est externe, fournir
`--library-dir` au script de restauration et conserver le même chemin que celui configuré dans
`.env`. L’application doit rester arrêtée durant toute la copie/restauration.

## Contrôle de légèreté et mesures

Ne pas considérer ces valeurs comme des mesures faites sur le Pi : elles doivent être relevées sur
le matériel cible, au repos puis pendant un téléversement et pendant l’indexation. La limite systemd
`MemoryMax=300M` protège la machine, tandis que la cible projet reste inférieure à 100 Mo RSS au
repos. Exemple de mesure sur le Pi :

```bash
systemctl show gestion-locative -p MemoryCurrent
ps -o pid,rss,cmd -C uvicorn
```

Pour mesurer les temps de réponse, répéter les requêtes vers le tableau de bord, une fiche de bien,
la page Documents (arborescence) et une demande de prêt ; noter les temps médians et la mémoire avant,
pendant/après un téléversement puis pendant l’indexation. Sur Windows, utiliser le Gestionnaire des
tâches ou le Moniteur de ressources, les mêmes pages et le journal SQLAlchemy en mode développement
pour repérer les requêtes par page. Les listes sont paginées/chargées en lots afin d’éviter les
requêtes N+1. Ne pas indexer de documents sensibles pour mesurer l’indexation.

### Référence relevée sur Windows (2 décembre 2026)

Mesure faite sur un serveur Uvicorn local et un jeu temporaire synthétique (1 bien, 5 demandes de
prêt, 5 PDF de 30 pages), pas sur le Pi. Le processus était à 86,6 Mo de Working Set au repos ;
le maximum observé était 88,9 Mo pendant l’indexation initiale et 89,4 Mo durant un téléversement
de 20 Mio, puis 88,4 Mo après celui-ci. Ces valeurs sont des mesures Windows de Working Set, proches
du RSS mais pas une mesure de mémoire privée Linux.

Temps médians de rendu ASGI (5 requêtes, sans latence réseau) : tableau de bord 7,14 ms, fiche de
bien 11,61 ms, Documents/arborescence 10,97 ms, demande de prêt 11,84 ms. Les requêtes HTTP locales
mesurées depuis PowerShell étaient respectivement 204,63 ms, 356,36 ms, 359,53 ms et 341,09 ms ;
elles incluent le coût du client PowerShell et ne sont pas directement comparables aux temps ASGI.
Comptage SQL instrumenté sur les mêmes pages : 5, 14, 9 et 10 requêtes. Le résumé des checklists
sur la fiche de bien reste à exactement 2 requêtes pour 5 demandes, sans N+1.

La sauvegarde/restauration du `data/` présent dans cet espace Windows a également réussi :
base de 196 608 octets, `integrity_check=ok`, zéro hash de fichier référencé. Ce dossier contient
actuellement zéro document/photo/demande de prêt ; si le véritable jeu importé utilise un autre
`APP_DATA_DIR`, répéter le contrôle avec ce chemin explicite. Les résultats ci-dessus ne sont pas
des mesures Raspberry Pi. Le Pi devra être mesuré avec son vrai volume de données avant de conclure
au respect de la cible RAM de 100 Mo au repos.

Validation de sauvegarde/restauration sur un dossier de données vierge :

```bash
python scripts/backup.py --data-dir /var/lib/gestion-locative --target /tmp/gestion-locative-backups --retain 2
sudo systemctl stop gestion-locative
python scripts/restore.py /tmp/gestion-locative-backups/<HORODATAGE> --data-dir /tmp/gestion-locative-restore
sudo systemctl start gestion-locative
```

Sur le poste Windows de développement, ces deux scripts sont également exécutables depuis le
PowerShell de l’environnement virtuel avec les mêmes options. Aucun essai sur Raspberry Pi n’a été
effectué par cette préparation.
