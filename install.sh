#!/bin/bash
# Downloads Quire into your home folder and starts it. Run it again to update.
#   curl -fsSL https://raw.githubusercontent.com/henry9960/quire/main/install.sh | bash
main() {
  local from="${QUIRE_ZIP:-https://github.com/henry9960/quire/releases/latest/download/quire.zip}" to="${QUIRE_DIR:-$HOME/quire}" there=""
  stop() { echo "Quire wasn't installed. $1" >&2; exit 1; }
  [ "$(uname)" = Darwin ] || [ -n "$QUIRE_NO_START" ] || stop "This is for a Mac. On Windows, use the line for PowerShell."
  if [ -e "$to/.git" ]; then stop "$to is a git copy. Update it with git pull."; fi
  if [ -e "$to" ] && [ ! -e "$to/Start Quire.command" ] && [ -n "$(ls -A "$to")" ]; then stop "$to has something else in it. Rename that folder, or set QUIRE_DIR to another one."; fi
  [ -e "$to/Start Quire.command" ] && there=yes
  new="$(mktemp -d)" || stop "There is no room for the download."
  trap 'rm -rf "$new"' EXIT
  echo "Downloading Quire."
  if [ -f "$from" ]; then cp "$from" "$new/quire.zip"; else curl -fsSL --retry 3 -o "$new/quire.zip" "$from"; fi || stop "Check your internet connection and run this again."
  unzip -q "$new/quire.zip" -d "$new" && [ -f "$new/quire/Start Quire.command" ] || stop "The download was not complete. Run this again."
  # Sources somebody has set up stay as they are, and so does a .env file, which is never in the download.
  if [ -e "$to/quire_sources.json" ]; then rm "$new/quire/quire_sources.json"; fi
  mkdir -p "$to" && cp -R "$new/quire/." "$to/" && chmod +x "$to/Start Quire.command" || stop "It couldn't be put in $to."
  echo "Quire is in $to"
  [ -n "$QUIRE_NO_START" ] && return
  [ -n "$there" ] && echo "If Quire was open, close it and open it again to get the new version."
  bash "$to/Start Quire.command" </dev/null
  echo "To keep Quire at hand, right-click its icon in the Dock and choose Options, Keep in Dock."
}
main
