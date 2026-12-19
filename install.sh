#!/bin/bash
# Installs the extension for the current user. Log out and back in afterwards to load it.
set -euo pipefail
src=$(dirname "$(readlink -f "$0")")
data=${XDG_DATA_HOME:-$HOME/.local/share}
dest=$data/gnome-shell/extensions/capture-video@saya

mkdir -p "$dest" "$data/applications"
cp -r "$src/capture-video@saya/." "$dest/"
glib-compile-schemas "$dest/schemas"
[ -e "$data/applications/gamescope.desktop" ] || cp "$src/extras/gamescope.desktop" "$data/applications/"

if command -v dotnet >/dev/null; then
    build=$(mktemp -d)
    trap 'rm -rf "$build"' EXIT
    cp "$src/capture-video@saya/decodeur/"{Program.cs,decodeur.csproj} "$build/"
    dotnet publish "$build/decodeur.csproj" -c Release --self-contained false -o "$dest/decodeur/bin" -v quiet
else
    echo "No .NET SDK: bot clips will be sorted by guess instead of the exact flag."
fi
echo "Installed in $dest"
echo "Log out and back in, then: gnome-extensions enable capture-video@saya"
