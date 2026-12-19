#!/bin/bash
# Run a real Home Assistant in Podman to test the integration by hand.
#
# Podman on SELinux, why the flags below:
#
#   --network=host
#       The container must reach the IP1 gateway on the LAN: 443 (REST, TCP) and
#       3671 (KNX/IP, **UDP**). Rootless Podman defaults to slirp4netns/pasta,
#       which does not. Side effect: -p is ignored, HA is on localhost:8123.
#
#       Reachability check - use the right protocol. KNX/IP tunneling is UDP, so
#       `nc -z` or a TCP connect to 3671 reports "connection refused" even when
#       the gateway is perfectly healthy:
#
#           podman exec <container> python - <<'PY'
#           import socket, binascii
#           s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(3)
#           s.sendto(binascii.unhexlify("06100201000E0801000000000000"),
#                    ("192.168.1.167", 3671))
#           print(len(s.recvfrom(1024)[0]), "byte SEARCH_RESPONSE")
#           PY
#
#       A working gateway answers a KNX/IP SEARCH_REQUEST immediately.
#
#   no --userns=keep-id
#       The HA image sets no User, so it runs as root *inside*. With keep-id,
#       root maps to a subuid and s6-overlay cannot write its own directories.
#       The venv-based test container uses keep-id because it runs as a normal
#       user; this one must not.
#
#   named volume for /config
#       Avoids host-UID ownership problems entirely: the volume is owned by the
#       container, so nothing appears in your checkout owned by a subuid.
#
#   --security-opt label=disable
#       Lets the container read the bind-mounted component without relabelling
#       it. A ':Z' mount would rewrite the SELinux label of the directory in
#       your checkout to container_file_t, which can lock you out of it. Only
#       this one container disables labelling.
#
#   component mounted read-only
#       The source is a bind mount, so edits are visible immediately; restart HA
#       to reload. Read-only prevents HA from writing .pyc files into your
#       working tree.
#
# Usage:
#   scripts/run_ha_podman.sh              # start (foreground, Ctrl-C to stop)
#   scripts/run_ha_podman.sh --reset      # wipe the HA config volume first
#   scripts/run_ha_podman.sh --logs       # tail the HA log of a running instance
#   scripts/run_ha_podman.sh --shell      # root shell inside the container
#
# First start takes a few minutes while HA initialises /config.

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="${LUXOR_HA_IMAGE:-docker.io/homeassistant/home-assistant:dev}"
CONTAINER="${LUXOR_HA_CONTAINER:-luxor-ha}"
CONFIG_VOLUME="${LUXOR_HA_CONFIG_VOLUME:-luxor-ha-config}"
COMPONENT_SRC="${PROJECT_DIR}/custom_components/luxor_living"
COMPONENT_DST="/config/custom_components/luxor_living"

case "${1:-}" in
    --logs)
        exec podman logs -f "${CONTAINER}"
        ;;
    --shell)
        exec podman exec -it "${CONTAINER}" bash
        ;;
    --reset)
        echo "Removing container and config volume (all HA state is lost)..."
        podman rm -f "${CONTAINER}" >/dev/null 2>&1 || true
        podman volume rm -f "${CONFIG_VOLUME}" >/dev/null 2>&1 || true
        ;;
    --help|-h)
        sed -n '2,40p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
        exit 0
        ;;
esac

if [ ! -d "${COMPONENT_SRC}" ]; then
    echo "error: ${COMPONENT_SRC} not found" >&2
    exit 1
fi

podman container exists "${CONTAINER}" >/dev/null 2>&1 && podman rm -f "${CONTAINER}" >/dev/null
podman volume exists "${CONFIG_VOLUME}" 2>/dev/null || podman volume create "${CONFIG_VOLUME}" >/dev/null

echo "Starting Home Assistant (${IMAGE})"
echo "  UI:        http://localhost:8123"
echo "  config:    volume ${CONFIG_VOLUME}"
echo "  component: ${COMPONENT_SRC} -> ${COMPONENT_DST} (read-only)"
echo
echo "First run: finish onboarding at localhost:8123, then"
echo "  Settings -> Devices & Services -> Add Integration -> LUXORliving"
echo "  host 192.168.1.167, username admin, your REST password."
echo "The project file is downloaded from the gateway; no .lxp upload needed."
echo

exec podman run --rm --name "${CONTAINER}" \
    --network=host \
    --security-opt label=disable \
    -v "${CONFIG_VOLUME}:/config" \
    -v "${COMPONENT_SRC}:${COMPONENT_DST}:ro" \
    --stop-timeout 30 \
    "${IMAGE}"
