#!/usr/bin/env bash
# HonTex 1-Command Installer for macOS & Linux
# Usage: curl -fsSL https://raw.githubusercontent.com/IvanCuyler/HonTex/main/install.sh | bash
set -euo pipefail

REPO="${HONTEX_GITHUB_REPO:-IvanCuyler/HonTex}"
OS="$(uname -s)"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

echo "Installing HonTex from github.com/$REPO..."

API_JSON="$(curl -fsSL "https://api.github.com/repos/$REPO/releases/latest")"
TAG="$(printf '%s' "$API_JSON" | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n1)"
TAG="${TAG:-v1.0.2}"
VER="${TAG#v}"

if [ "$OS" = "Darwin" ]; then
  URL="https://github.com/$REPO/releases/download/$TAG/HonTex-v${VER}-macOS.zip"
  curl -fsSL "$URL" -o "$TMP_DIR/hontex.zip"
  mkdir -p "$HOME/Applications"
  rm -rf "$HOME/Applications/HonTex.app"
  unzip -q "$TMP_DIR/hontex.zip" -d "$HOME/Applications"
  chmod +x "$HOME/Applications/HonTex.app/Contents/MacOS/HonTex"
  xattr -dr com.apple.quarantine "$HOME/Applications/HonTex.app" 2>/dev/null || true
  echo "Installed HonTex.app to $HOME/Applications/HonTex.app"
  open "$HOME/Applications/HonTex.app" || true
else
  URL="https://github.com/$REPO/releases/download/$TAG/HonTex-v${VER}-Linux.tar.gz"
  curl -fsSL "$URL" -o "$TMP_DIR/hontex.tar.gz"
  INSTALL_DIR="$HOME/.local/share/HonTex"
  rm -rf "$INSTALL_DIR"
  mkdir -p "$INSTALL_DIR" "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/256x256/apps"
  tar -xzf "$TMP_DIR/hontex.tar.gz" --strip-components=1 -C "$INSTALL_DIR"
  ln -sf "$INSTALL_DIR/hontex" "$HOME/.local/bin/hontex"
  cp "$INSTALL_DIR/app/assets/hontex-256.png" "$HOME/.local/share/icons/hicolor/256x256/apps/hontex.png"
  cp "$INSTALL_DIR/hontex.desktop" "$HOME/.local/share/applications/hontex.desktop"
  echo "Installed HonTex! Launch from your app menu or run: hontex"
fi
