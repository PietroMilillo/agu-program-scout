#!/bin/sh
# Link this checkout into the Claude skills folder. Usage: ./install.sh [skills-dir]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
dest="${1:-${CLAUDE_SKILLS_DIR:-$HOME/.claude/skills}}"
mkdir -p "$dest"
target="$dest/agu-program-scout"
if [ -e "$target" ] || [ -L "$target" ]; then
  echo "exists: $target (remove it first if you want to relink)" >&2
  exit 1
fi
ln -s "$here" "$target"
echo "linked $target -> $here"
