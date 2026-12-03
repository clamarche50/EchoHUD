#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
as_root() {
  if [ "$(id -u)" = 0 ]; then "$@"; else sudo "$@"; fi
}
tmp=$(mktemp -d)
trap 'rm -f "$tmp/install"; rmdir "$tmp"' EXIT
vendor_script() {
  url=$1
  shift
  curl --fail --silent --show-error --location "$url" -o "$tmp/install"
  sh "$tmp/install" "$@"
}

case $(uname -s) in
  Darwin)
    if ! xcrun --find clang >/dev/null 2>&1; then
      xcode-select --install || true
      echo 'Complete the Apple Command Line Tools dialog, then press Return.'
      read -r ignored
      xcrun --find clang >/dev/null
    fi
    if ! command -v brew >/dev/null; then
      curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh -o "$tmp/install"
      /bin/bash "$tmp/install"
    fi
    brew list --versions portaudio >/dev/null || brew install portaudio
    command -v ollama >/dev/null || brew install ollama
    ;;
  Linux)
    if command -v apt-get >/dev/null; then
      set -- curl ca-certificates build-essential pkg-config libssl-dev \
        libportaudio2 libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev zstd
      for pkg do
        if [ "$(dpkg-query -W -f='${db:Status-Status}' "$pkg" 2>/dev/null)" != installed ]; then
          as_root apt-get update
          as_root apt-get install -y "$@"
          break
        fi
      done
    elif command -v dnf >/dev/null; then
      set -- curl gcc gcc-c++ make pkgconf-pkg-config openssl-devel portaudio \
        webkit2gtk4.1-devel libayatana-appindicator-gtk3-devel librsvg2-devel zstd
      rpm -q "$@" >/dev/null || as_root dnf install -y "$@"
    elif command -v pacman >/dev/null; then
      as_root pacman -S --needed --noconfirm curl base-devel openssl portaudio webkit2gtk-4.1 \
        libayatana-appindicator librsvg zstd
    else
      echo 'Install the Tauri system libraries and PortAudio for your distribution before continuing.' >&2
      command -v curl >/dev/null
      pkg-config --exists webkit2gtk-4.1
    fi
    command -v ollama >/dev/null || vendor_script https://ollama.com/install.sh
    ;;
  *) echo 'Use install.ps1 on Windows.' >&2; exit 1 ;;
esac

command -v uv >/dev/null || vendor_script https://astral.sh/uv/install.sh
if ! command -v rustup >/dev/null && ! { command -v cargo >/dev/null && rustc --version 2>/dev/null | grep -Eq '^rustc [0-9]+\.[0-9]+\.[0-9]+ '; }; then
  vendor_script https://sh.rustup.rs -y --profile minimal --default-toolchain stable
fi
if command -v rustup >/dev/null && ! rustup run stable cargo --version >/dev/null 2>&1; then
  rustup toolchain install stable --profile minimal
fi
cd "$root"
uv run --no-project --python 3.12 scripts/setup.py
