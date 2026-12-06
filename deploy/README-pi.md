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

### Avec un reverse proxy nginx (déjà en HTTPS)

Si nginx sert déjà les autres services de la maison en HTTPS, il suffit d’y ajouter
l’application ; Uvicorn reste en `http://` local et fait confiance aux en-têtes
`X-Forwarded-Proto` envoyés depuis `127.0.0.1` (réglage par défaut d’Uvicorn, rien à configurer).
Le bloc à ajouter (ou à corriger) dans la configuration nginx :

```nginx
server {
    listen 443 ssl;
    server_name immobilier-antoine.cloud;

    ssl_certificate /etc/nginx/ssl/server.crt;
    ssl_certificate_key /etc/nginx/ssl/server.key;

    # Sans cette ligne, nginx refuse tout envoi de plus de 1 Mo (erreur 413).
    # C'est la taille de TOUT l'envoi : 60 photos de téléphone font 300 à 600 Mo.
    client_max_body_size 1G;
    # Transmettre l'envoi au fur et à mesure au lieu de le recopier d'abord sur la carte SD.
    proxy_request_buffering off;

    location / {
        proxy_pass http://127.0.0.1:8042;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_http_version 1.1;
        proxy_read_timeout 300s;   # synchronisation des e-mails, gros imports
        proxy_redirect off;
    }
}
```

```bash
sudo nginx -t && sudo systemctl reload nginx
```

Deux limites différentes s’appliquent aux envois : `client_max_body_size` (nginx) limite
**l’envoi entier** (toutes les photos choisies d’un coup), `APP_MAX_UPLOAD_SIZE_MB` (`.env`) limite
**chaque fichier** (100 Mo par défaut, largement assez pour une photo ou un PDF). Il n’y a pas de
limite au nombre de fichiers sur les pages Documents et Photos. Les fichiers en cours de réception
sont écrits dans `APP_DATA_DIR/tmp` (modifiable avec `APP_TMP_DIR`, par exemple vers le disque dur),
jamais dans `/tmp`, qui est en mémoire vive sur les versions récentes de Raspberry Pi OS.
`MAIL_ATTACHMENT_MAX_MB` (200 au plus) ne concerne que les pièces jointes des e-mails.

Dans `.env`, mettre alors `APP_HOST=127.0.0.1` pour que l’application ne soit plus joignable qu’au
travers de nginx (en HTTPS), et ne pas renseigner `UVICORN_SSL_CERTFILE`/`UVICORN_SSL_KEYFILE`.

**Le certificat doit être reconnu sans avertissement** par chaque appareil : si le navigateur
affiche « Votre connexion n’est pas privée » et qu’on clique sur *Continuer*, les pages s’ouvrent
mais le navigateur refuse le service worker, donc ni installation ni mode hors connexion. Deux
vérifications sur le Pi :

```bash
openssl x509 -in /etc/nginx/ssl/server.crt -noout -subject -enddate -ext subjectAltName,basicConstraints
```

- `immobilier-antoine.cloud` doit figurer dans *Subject Alternative Name* : un certificat créé
  avant l’ajout de l’application ne le contient pas ;
- un certificat **auto-signé** (sans `CA:TRUE`) est accepté par Windows, Mac et iPhone une fois
  installé dans les autorités de confiance, mais **Android refuse de l’installer comme autorité**.
  Dans ce cas (ou pour repartir proprement), le script ci-dessous crée une autorité de la maison et
  un certificat unique pour tous les sites de nginx, à installer une seule fois par appareil :

```bash
cd /opt/gestion-locative
TLS_DIR=/home/antoine/tls deploy/creer-certificat-https.sh immobilier-antoine.cloud \
  nextcloud-antoine.cloud pihole-antoine.cloud immich-antoine.cloud portainer-antoine.cloud \
  cockpit-antoine.cloud backrest-antoine.cloud sport-antoine.cloud 192.168.1.121
```

puis faire pointer `ssl_certificate`/`ssl_certificate_key` de chaque bloc nginx vers
`/home/antoine/tls/server.crt` et `server.key`.

### Sans reverse proxy (Uvicorn en HTTPS)

Le script crée une **autorité de certification de la maison** une fois, puis signe le certificat
du serveur (à relancer tous les deux ans environ pour le renouveler ; les appareils n’ont alors
rien à refaire).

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

L’adresse devient `https://immobilier-antoine.cloud:8080` (même port).

### Faire confiance au certificat sur chaque appareil

Copier sur l’appareil **uniquement** le certificat de l’autorité (`ca.crt`, ou le `server.crt`
auto-signé de nginx), jamais une clé (`.key`, `.p12`) : elles doivent rester sur le Pi.

- **Windows** : double-clic sur le certificat → *Installer le certificat* → *Ordinateur local* →
  *Placer tous les certificats dans le magasin suivant* → *Autorités de certification racines de
  confiance*. Edge et Chrome l’utilisent aussitôt.
- **Android** : *Paramètres → Sécurité → Chiffrement et identifiants → Installer un certificat →
  Certificat CA* (uniquement un certificat d’autorité, `CA:TRUE`).
- **iPhone / iPad** : ouvrir le certificat (AirDrop ou e-mail), *Réglages → Profil téléchargé →
  Installer*, puis *Réglages → Général → Informations → Réglages des certificats* et activer la
  confiance totale.
- **Mac** : double-clic (trousseau *Système*), puis dans *Trousseaux d’accès*, ouvrir le
  certificat et choisir *Toujours approuver*.
- **Firefox** (tous systèmes) : *Paramètres → Vie privée et sécurité → Certificats → Afficher les
  certificats → Autorités → Importer*, cocher « identifier des sites web ».

Ensuite, ouvrir l’adresse en `https://` : **Edge/Chrome** proposent *Installer Gestion
immobilière* (icône dans la barre d’adresse, ou menu *Plus → Installer l’application* de
l’application elle-même) ; **Android** propose *Installer l’application* ; sur **iPhone**,
*Partager → Sur l’écran d’accueil*.

Si vous possédez réellement le nom de domaine, un certificat Let’s Encrypt obtenu par validation
DNS (par exemple avec `certbot` et le plugin de votre registrar) évite d’installer `ca.crt` sur les
appareils ; il suffit alors de pointer `ssl_certificate`/`ssl_certificate_key` (nginx) ou
`UVICORN_SSL_CERTFILE`/`UVICORN_SSL_KEYFILE` vers `fullchain.pem`/`privkey.pem`.

Pour vérifier un appareil, ouvrir *Plus → État du service* : la ligne « Application
installable » indique si la connexion est sécurisée et si le mode hors connexion est actif.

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
