#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
for archive in "$root"/images/*.tar; do
  echo "Importing $archive"
  sudo k3s ctr images import "$archive"
done
sudo k3s ctr images list | grep 'bundle.local/remote-mcp/'
