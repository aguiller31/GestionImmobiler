#!/usr/bin/env bash
# Creates a small home "certificate authority" (once) and an HTTPS certificate
# for the application, signed by it. Devices that trust the authority (ca.crt)
# then accept https://NAME without warning, which installing the app (PWA)
# requires.
#
#   deploy/creer-certificat-https.sh immobilier-antoine.cloud 192.168.1.121
#
# Run it again to renew the server certificate (valid 825 days); the authority
# is kept, so devices need nothing new. Files go to $TLS_DIR
# (default /var/lib/gestion-locative/tls). Keep ca.key private: whoever has it
# can create certificates your devices trust.
set -euo pipefail

NAME="${1:?Usage : $0 NOM_DU_SERVEUR [ADRESSE_IP]}"
IP="${2:-}"
DIR="${TLS_DIR:-/var/lib/gestion-locative/tls}"

if ! [[ "$NAME" =~ ^[A-Za-z0-9.-]+$ ]]; then
  echo "Nom de serveur invalide : $NAME" >&2
  exit 1
fi
if [[ -n "$IP" && ! "$IP" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
  echo "Adresse IP invalide : $IP" >&2
  exit 1
fi

mkdir -p "$DIR"
chmod 700 "$DIR"
cd "$DIR"
umask 077

if [[ ! -f ca.key || ! -f ca.crt ]]; then
  echo "Création de l'autorité de certification de la maison (valable 10 ans)..."
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650 -sha256 \
    -subj "/CN=Gestion immobiliere - autorite de la maison" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -keyout ca.key -out ca.crt
fi

SAN="DNS:$NAME,DNS:localhost,IP:127.0.0.1"
[[ -n "$IP" ]] && SAN="$SAN,IP:$IP"

openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -subj "/CN=$NAME" -keyout server.key -out server.csr
cat > server.ext <<EOF
subjectAltName=$SAN
basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
EOF
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -days 825 -sha256 -extfile server.ext -out server.crt
rm -f server.csr server.ext
chmod 600 ca.key server.key
chmod 644 ca.crt server.crt

cat <<EOF

Certificat créé dans $DIR (noms : $SAN).

1. Ajouter dans /opt/gestion-locative/.env :
     UVICORN_SSL_CERTFILE=$DIR/server.crt
     UVICORN_SSL_KEYFILE=$DIR/server.key
2. sudo systemctl restart gestion-locative
3. Installer $DIR/ca.crt sur chaque appareil (voir deploy/README-pi.md, section HTTPS).
   Ne copiez jamais ca.key ni server.key.
EOF
