#!/bin/bash
# Start Home Assistant for Development

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
HA_CONFIG="${HOME}/.homeassistant"

echo "🏠 Starting Home Assistant Development Environment"
echo "=================================================="

# Activate venv
echo "📦 Activating virtual environment..."
# shellcheck disable=SC1091
source "${PROJECT_DIR}/venv/bin/activate"

# Create config directory if it doesn't exist
if [ ! -d "${HA_CONFIG}" ]; then
    echo "📁 Creating Home Assistant config directory: ${HA_CONFIG}"
    mkdir -p "${HA_CONFIG}"
fi

# Create symbolic link for custom component
CUSTOM_COMP_DIR="${HA_CONFIG}/custom_components"
mkdir -p "${CUSTOM_COMP_DIR}"

if [ ! -L "${CUSTOM_COMP_DIR}/luxor_living" ]; then
    echo "🔗 Creating symbolic link for luxor_living integration..."
    ln -sf "${PROJECT_DIR}/custom_components/luxor_living" "${CUSTOM_COMP_DIR}/luxor_living"
    echo "   Linked: ${CUSTOM_COMP_DIR}/luxor_living -> ${PROJECT_DIR}/custom_components/luxor_living"
else
    echo "✅ Symbolic link already exists"
fi

# The project file is normally fetched from the gateway during setup, so a
# missing local .lxp is the expected case, not a warning. Point at the manual
# upload fallback only.
echo ""
echo "ℹ️  The LXP project is downloaded from the gateway during setup."
echo "   Upload a file manually only in case you have to do so."
echo ""

echo ""
echo "🚀 Starting Home Assistant..."
echo "   Config: ${HA_CONFIG}"
echo "   URL: http://localhost:8123"
echo ""
echo "📊 Logs in separate terminal:"
echo "   tail -f ${HA_CONFIG}/home-assistant.log | grep luxor"
echo ""
echo "Press Ctrl+C to stop"
echo "=================================================="
echo ""

# Start Home Assistant
hass -c "${HA_CONFIG}"
