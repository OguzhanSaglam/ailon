#!/usr/bin/env bash
# On the offline server: verifies integrity, loads images, unpacks files.
#   ./load.sh /opt/ailon        with PUBLIC_KEY=release.pem the signature is verified too
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); TARGET=${1:-/opt/ailon}
if [ -n "${PUBLIC_KEY:-}" ]; then openssl dgst -sha256 -verify "$PUBLIC_KEY" -signature "$here/SHA256SUMS.sig" "$here/SHA256SUMS" >/dev/null || { echo "Signature is not valid" >&2; exit 1; }; fi
(cd "$here" && sha256sum --check --quiet SHA256SUMS) || { echo "Package is damaged or has been changed" >&2; exit 1; }
for f in "$here"/images/*.tar; do docker load -q -i "$f"; done
mkdir -p "$TARGET"; tar -C "$TARGET" -xf "$here/ailon.tar"
echo "Loaded. Next: cd $TARGET && ./deploy/install.sh --no-build --tls internal --domain ... --org ... --email ..."
