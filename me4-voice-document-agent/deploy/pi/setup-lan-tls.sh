#!/usr/bin/env bash
# Issue one LAN certificate with a dedicated local CA. Never overwrite a directory.
set -euo pipefail
tls_dir=${1:?usage: setup-lan-tls.sh NEW_DIRECTORY HOSTNAME.local PI_IPV4}
hostname=${2:?hostname required}
address=${3:?IPv4 address required}
if [[ ! "$hostname" =~ ^[a-zA-Z0-9-]+\.local$ || ! "$address" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "Provide the Pi's .local hostname and current IPv4 address." >&2
  exit 1
fi
umask 077
mkdir -- "$tls_dir"
cd -- "$tls_dir"
cat > server.ext <<EOF
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature
extendedKeyUsage = serverAuth
subjectAltName = DNS:$hostname,IP:$address
EOF
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 365 \
  -out ca.pem -keyout ca.key -subj "/CN=Swift ME4 $hostname LAN CA" \
  -addext "basicConstraints=critical,CA:TRUE,pathlen:0" -addext "keyUsage=critical,keyCertSign,cRLSign"
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -out server.csr -keyout server.key \
  -subj "/CN=$hostname"
openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 90 \
  -extfile server.ext -out server.pem
openssl x509 -in ca.pem -noout -fingerprint -sha256
