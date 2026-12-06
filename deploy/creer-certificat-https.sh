#!/usr/bin/env bash
# Creates a small home "certificate authority" (once) and an HTTPS certificate
# signed by it for one or more host names (and IP addresses). Devices that
# trust the authority (ca.crt) then accept https://NAME without warning, which
# installing the app (PWA) requires. One certificate can serve every site of
# an nginx reverse proxy.
#
#   deploy/creer-certificat-https.sh immobilier-antoine.cloud 192.168.1.121
#   deploy/creer-certificat-https.sh immobilier-antoine.cloud nextcloud-antoine.cloud 192.168.1.121
#
# Run it again to renew the server certificate (valid 825 days); the authority
# is kept, so devices need nothing new. Files go to $TLS_DIR
# (default /var/lib/gestion-locative/tls). Keep ca.key private: whoever has it
# can create certificates your devices trust.
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage : $0 NOM_DU_SERVEUR [AUTRES_NOMS...] [ADRESSE_IP...]" >&2
  exit 1
fi
DIR="${TLS_DIR:-/var/lib/gestion-locative/tls}"
NAME=""
SAN="DNS:localhost,IP:127.0.0.1"
for item in "$@"; do
  if [[ "$item" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
    SAN="$SAN,IP:$item"
  elif [[ "$item" =~ ^[A-Za-z0-9.-]+$ ]]; then
    [[ -z "$NAME" ]] && NAME="$item"
    SAN="$SAN,DNS:$item"
  else
    echo "Nom ou adresse IP invalide : $item" >&2
    exit 1
  fi
done
if [[ -z "$NAME" ]]; then
  echo "Indiquez au moins un nom de serveur." >&2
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

Derrière nginx : ssl_certificate $DIR/server.crt;
                ssl_certificate_key $DIR/server.key;   puis sudo nginx -t && sudo systemctl reload nginx
Sans proxy : ajouter dans /opt/gestion-locative/.env
     UVICORN_SSL_CERTFILE=$DIR/server.crt
     UVICORN_SSL_KEYFILE=$DIR/server.key
   puis sudo systemctl restart gestion-locative
Dans les deux cas : installer $DIR/ca.crt sur chaque appareil (voir deploy/README-pi.md, section HTTPS).
   Ne copiez jamais ca.key ni server.key.
EOF
