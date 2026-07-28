#!/usr/bin/env bash
# scripts/install-hooks.sh — zet de pre-push hook die scripts/gate.sh draait.
#
# Deze repo heeft geen remote, dus de GitHub-workflows draaien nergens. De hook
# is daarmee de enige plek waar de poort daadwerkelijk afgaat. Eenmalig draaien:
#
#   bash scripts/install-hooks.sh
#
# Hooks staan niet in versiebeheer, dus dit moet per kloon opnieuw. Een push
# forceren zonder de poort kan met `git push --no-verify` — bedoeld als
# noodgreep, niet als gewoonte.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

git rev-parse --git-dir >/dev/null 2>&1 || { echo "Geen git-repository."; exit 1; }
HOOKS="$(git rev-parse --git-path hooks)"
mkdir -p "$HOOKS"

cat > "$HOOKS/pre-push" <<'HOOK'
#!/usr/bin/env bash
# Draait de poort vóór elke push. Overslaan: git push --no-verify
set -euo pipefail
ROOT="$(git rev-parse --show-toplevel)"
if [ ! -x "$ROOT/scripts/gate.sh" ] && [ ! -f "$ROOT/scripts/gate.sh" ]; then
  echo "scripts/gate.sh ontbreekt — push toegestaan." >&2
  exit 0
fi
echo "pre-push: scripts/gate.sh draaien..."
bash "$ROOT/scripts/gate.sh"
HOOK

chmod +x "$HOOKS/pre-push"
echo "pre-push-hook geplaatst in $HOOKS/pre-push"
