#!/usr/bin/env bash
# İnternetsiz sunucuda: bütünlüğü doğrular, imajları yükler, dosyaları açar.
#   ./load.sh /opt/ailon        PUBLIC_KEY=release.pem verilirse imza da doğrulanır
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); TARGET=${1:-/opt/ailon}
if [ -n "${PUBLIC_KEY:-}" ]; then openssl dgst -sha256 -verify "$PUBLIC_KEY" -signature "$here/SHA256SUMS.sig" "$here/SHA256SUMS" >/dev/null || { echo "İmza geçersiz" >&2; exit 1; }; fi
(cd "$here" && sha256sum --check --quiet SHA256SUMS) || { echo "Paket bozuk veya değiştirilmiş" >&2; exit 1; }
for f in "$here"/images/*.tar; do docker load -q -i "$f"; done
mkdir -p "$TARGET"; tar -C "$TARGET" -xf "$here/ailon.tar"
echo "Yüklendi. Şimdi: cd $TARGET && ./deploy/install.sh --no-build --tls internal --domain ... --org ... --email ..."
