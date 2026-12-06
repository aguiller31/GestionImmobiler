# Accès à la gestion immobilière depuis un PC Windows (hors de la maison)

Ce dossier installe en un double-clic, sur un PC Windows 10 ou 11, tout ce qu’il faut pour ouvrir
l’application qui tourne sur le Raspberry Pi de la maison :

- **WireGuard** (le VPN de la Freebox), s’il n’est pas déjà installé ;
- un **tunnel toujours actif**, qui démarre tout seul avec Windows : rien à allumer ni à cliquer ;
- le **nom de l’application** (`immobilier-antoine.cloud`), sans dépendre du Pi-hole ;
- une **icône « Gestion immobilière »** sur le bureau et dans le menu Démarrer.

Seul le trafic vers le serveur de l’application passe par le VPN : Internet, l’imprimante et la
box de l’ordinateur fonctionnent comme avant, même si sa box utilise aussi des adresses
192.168.1.x. Les réglages DNS de l’ordinateur ne sont pas modifiés.

## 1. Préparer le paquet (une fois, chez vous)

1. **Créer un accès VPN dédié** dans Freebox OS (une configuration par appareil : ne réutilisez
   pas la vôtre) : *Paramètres de la Freebox → Mode avancé → Serveur VPN → WireGuard →
   Utilisateurs → Ajouter* (par exemple « maman »), puis téléchargez son fichier de configuration
   (`.conf`).
2. **Copier ce dossier** (`windows-client`) sur une clé USB et y mettre le fichier `.conf`. Un
   seul `.conf` dans le dossier.
3. **Vérifier `reglages.ini`** (avec le Bloc-notes) :
   - `ADRESSE` : l’adresse que vous tapez dans le navigateur, avec le port s’il y en a un
     (`http://immobilier-antoine.cloud:8042`, par exemple) ;
   - `IP_DU_SERVEUR` : l’adresse IP vers laquelle Pi-hole envoie ce nom (commande
     `nslookup immobilier-antoine.cloud` depuis un ordinateur de la maison). Elle doit être fixe :
     réservez-la dans le DHCP de la Freebox si ce n’est pas déjà fait.
4. Dans l’application, **créer l’utilisateur** de la personne (menu *Utilisateurs*) et partager
   avec elle les biens qu’elle doit voir.
5. *Facultatif, recommandé* : si le Pi est passé en HTTPS (voir `deploy/README-pi.md`, section
   « HTTPS et installation de l’application »), copier aussi **`ca.crt`** dans le dossier (et
   seulement lui : jamais `ca.key` ni `server.key`), et mettre l’adresse en `https://` dans
   `ADRESSE`. Le paquet installe ce certificat dans Windows : Edge et Chrome font alors confiance
   au serveur de la maison, sans avertissement.

Le paquet modifie lui-même la configuration WireGuard : il retire la ligne `DNS` et limite
`AllowedIPs` à l’adresse du serveur. Inutile de la retoucher à la main.

## 2. Installer sur son PC (5 minutes)

1. Copier le dossier de la clé USB vers le Bureau (ne pas lancer depuis un `.zip`).
2. Double-cliquer sur **`Installer.bat`**, puis répondre **Oui** à la question de Windows
   (« Voulez-vous autoriser cette application à apporter des modifications… »).
3. Attendre le message « C’est prêt ! » : l’application s’ouvre dans le navigateur. Choisir son
   nom en haut à droite (le navigateur s’en souviendra).
4. **Supprimer le fichier `.conf` de la clé USB et du Bureau** : il contient la clé d’accès à
   votre réseau. Une copie protégée est conservée dans `C:\ProgramData\AccesGestionImmo`
   (lisible par les administrateurs uniquement).

Si Windows affiche « Windows a protégé votre ordinateur », cliquer sur *Informations
complémentaires → Exécuter quand même*. L’installation peut être relancée sans risque (par
exemple après un changement de `reglages.ini`) : elle remplace l’ancienne.

**Ensuite, au quotidien :** double-cliquer sur l’icône « Gestion immobilière ». C’est tout.

**En HTTPS**, l’application peut aussi s’installer comme un vrai logiciel : dans Edge, menu
*Plus* de l’application → *Installer l’application* (ou l’icône d’installation dans la barre
d’adresse). Elle s’ouvre alors dans sa propre fenêtre, apparaît dans le menu Démarrer, garde les
pages déjà consultées lisibles si la connexion coupe, et propose « Ouvrir avec Gestion
immobilière » sur les PDF et les photos pour les ranger dans un bien.

## Dépannage

- **L’icône ouvre une page qui ne charge pas** : l’ordinateur a-t-il Internet ? Le Pi et la
  Freebox sont-ils allumés ? Le journal de l’installation est dans
  `C:\ProgramData\AccesGestionImmo\installation.log`.
- **Le tunnel** apparaît dans l’application WireGuard sous le nom `GestionImmo`, et dans les
  *Services* Windows sous `WireGuardTunnel$GestionImmo` (démarrage automatique).
- **Ordinateur perdu ou donné** : supprimez l’utilisateur correspondant dans le serveur VPN de la
  Freebox ; l’accès est coupé immédiatement.
- **Retirer l’accès** : double-cliquer sur `Desinstaller.bat` (retire aussi le certificat de la
  maison ; WireGuard reste installé, on peut le désinstaller depuis les paramètres de Windows).
- **« Votre connexion n’est pas privée »** en HTTPS : `ca.crt` n’a pas été mis dans le dossier
  avant l’installation (relancer `Installer.bat` après l’y avoir copié), ou le certificat du
  serveur ne contient pas le nom tapé (relancer `deploy/creer-certificat-https.sh` sur le Pi
  avec le bon nom).

## Et sur un Mac ?

Pas de paquet automatique : installer *WireGuard* depuis l’App Store, importer le fichier `.conf`
(après avoir remplacé `AllowedIPs` par `IP_DU_SERVEUR/32` et supprimé la ligne `DNS`), cocher
« Activation à la demande », et ajouter dans `/etc/hosts` la ligne
`192.168.1.121 immobilier-antoine.cloud`. Puis créer un favori dans Safari.
