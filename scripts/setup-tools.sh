#!/bin/sh
# Installs Rojo, Lune, luau-lsp, Roblox's global types and rbxship on a Linux
# or macOS machine with no Roblox tooling: a cloud agent, a CI runner, a fresh box.
#   curl -fsSL https://raw.githubusercontent.com/kingbaldwin11/rbxship/main/scripts/setup-tools.sh | sh
# Tools go to $RBXSHIP_TOOLS (default ~/.local/share/roblox-tools), linked into ~/.local/bin.
set -eu
ROJO=${ROJO_VERSION:-7.7.1}
LUNE=${LUNE_VERSION:-0.11.2}
LSP=${LUAU_LSP_VERSION:-1.71.0}
DIR=${RBXSHIP_TOOLS:-$HOME/.local/share/roblox-tools}
BIN=$HOME/.local/bin
mkdir -p "$DIR" "$BIN"
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) os=linux; a=x86_64; la=x86_64 ;;
  Linux-aarch64|Linux-arm64) os=linux; a=aarch64; la=arm64 ;;
  Darwin-arm64) os=macos; a=aarch64; la=arm64 ;;
  Darwin-x86_64) os=macos; a=x86_64; la=x86_64 ;;
  *) echo "setup-tools: no prebuilt tools for $(uname -s)-$(uname -m)" >&2; exit 1 ;;
esac
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
get() { # url, binary name inside the zip
  echo "setup-tools: $2 <- $1"
  curl -fsSL "$1" -o "$tmp/$2.zip"
  (cd "$tmp" && unzip -oq "$2.zip" "$2" && chmod +x "$2" && mv "$2" "$DIR/$2")
  ln -sf "$DIR/$2" "$BIN/$2"
}
[ -x "$DIR/rojo" ] || get "https://github.com/rojo-rbx/rojo/releases/download/v$ROJO/rojo-$ROJO-$os-$a.zip" rojo
[ -x "$DIR/lune" ] || get "https://github.com/lune-org/lune/releases/download/v$LUNE/lune-$LUNE-$os-$a.zip" lune
if [ ! -x "$DIR/luau-lsp" ]; then
  if [ "$os" = macos ]; then get "https://github.com/JohnnyMorganz/luau-lsp/releases/download/$LSP/luau-lsp-macos.zip" luau-lsp
  else get "https://github.com/JohnnyMorganz/luau-lsp/releases/download/$LSP/luau-lsp-$os-$la.zip" luau-lsp; fi
fi
[ -f "$DIR/globalTypes.d.luau" ] || curl -fsSL "https://raw.githubusercontent.com/JohnnyMorganz/luau-lsp/$LSP/scripts/globalTypes.d.luau" -o "$DIR/globalTypes.d.luau"
if ! command -v rbxship >/dev/null 2>&1; then
  src=${RBXSHIP_SOURCE:-git+https://github.com/kingbaldwin11/rbxship}
  if command -v uv >/dev/null 2>&1; then uv tool install "$src"
  elif command -v pipx >/dev/null 2>&1; then pipx install "$src"
  else python3 -m pip install --user --quiet "$src" || python3 -m pip install --user --quiet --break-system-packages "$src"; fi
fi
echo "setup-tools: ready in $DIR"
for t in rojo lune luau-lsp; do "$DIR/$t" --version 2>/dev/null | head -1; done
