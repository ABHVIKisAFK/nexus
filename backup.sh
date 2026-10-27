#!/data/data/com.termux/files/usr/bin/sh
# Copies NEXUS code to phone storage, outside Termux. Never copies keys.
dest="$HOME/storage/shared/NexusBackup"
mkdir -p "$dest"
rm -rf "$dest/nexus-code"
mkdir -p "$dest/nexus-code"
cp -r "$HOME/nexus/nexus" "$HOME/nexus/backup.sh" "$dest/nexus-code/"
echo "Backed up to internal storage: NexusBackup/nexus-code"
