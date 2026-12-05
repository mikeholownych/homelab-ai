#!/usr/bin/env bash
# Build the Vulkan llama-server image on a host, as the rootless runtime account.
# Usage: build.sh [revision] [tag]
#   build.sh                                  # b12464 (qwen35-capable), tag localhost/llama-vulkan:b12464
#   build.sh d3c3e242... localhost/llama-vulkan:test
# Runs on the target host; needs root (it drops to the runtime account) and network for the source tarball.
set -euo pipefail

REVISION="${1:-d3c3e242c16b8cbf51400fad410cd69b22d64f35}"
TAG="${2:-localhost/llama-vulkan:b12464}"
RUNTIME_USER="${RUNTIME_USER:-aihost-runtime}"
RUNTIME_UID="${RUNTIME_UID:-999}"
WORKDIR="${WORKDIR:-/var/lib/local-ai/build/llama-vulkan}"
DOCKERFILE="$(cd "$(dirname "$0")" && pwd)/Dockerfile.vulkan"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "run as root (it drops to ${RUNTIME_USER})" >&2
  exit 2
fi

install -d -o "${RUNTIME_USER}" -g "${RUNTIME_USER}" -m 0755 "${WORKDIR}"
cd "${WORKDIR}"

if [[ ! -f "llama-${REVISION}.tar.gz" ]]; then
  curl -fsSL -o "llama-${REVISION}.tar.gz" \
    "https://github.com/ggml-org/llama.cpp/archive/${REVISION}.tar.gz"
fi

rm -rf "llama.cpp-${REVISION}"
tar xzf "llama-${REVISION}.tar.gz"
src="llama.cpp-${REVISION}"
[[ -d "$src" ]] || src="$(find . -maxdepth 1 -type d -name 'llama.cpp-*' | head -1)"

cp "${DOCKERFILE}" "${src}/Dockerfile.vulkan"
chown -R "${RUNTIME_USER}:${RUNTIME_USER}" "${src}"

runuser -u "${RUNTIME_USER}" -- env \
  XDG_RUNTIME_DIR="/run/user/${RUNTIME_UID}" \
  HOME="/var/lib/aihost-runtime" \
  TMPDIR="/var/lib/local-ai/podman-${RUNTIME_USER}/tmp" \
  bash -c "cd '${WORKDIR}/${src}' && podman build -f Dockerfile.vulkan -t '${TAG}' ."

echo "built ${TAG}"
runuser -u "${RUNTIME_USER}" -- env XDG_RUNTIME_DIR="/run/user/${RUNTIME_UID}" \
  podman image inspect "${TAG}" --format 'id={{.Id}} digest={{.Digest}}'
