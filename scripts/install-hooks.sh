#!/usr/bin/env bash
# scripts/install-hooks.sh — zet de pre-push hook die scripts/gate.sh draait.
#
# Er draait geen CI: de hook is de enige plek waar de poort daadwerkelijk
# afgaat. Eenmalig draaien:
#
#   bash scripts/install-hooks.sh
#
# Hooks staan niet in versiebeheer, dus dit moet per kloon opnieuw. Een push
# forceren zonder de poort kan met `git push --no-verify` — bedoeld als
# noodgreep, niet als gewoonte.
#
# Naar een BACK-UPREMOTE slaat de poort bewust over; zie de toelichting in de
# hook hieronder. Welke namen dat zijn staat in BACKUP_REMOTES.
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

# Remotes die alleen een kopie bewaren, geen publicatie zijn. Git geeft de naam
# van de remote mee als $1.
BACKUP_REMOTES="${BACKUP_REMOTES:-hdd backup bundle offsite}"

# Een back-upremote slaat de poort over. Dat is geen gemak maar noodzaak: de
# gate van Stemspel is elf stappen inclusief een volledige Playwright-suite, en
# die vóór elke nachtelijke back-uppush draaien houdt niemand vol. Dan pusht er
# niemand meer, verouderd de kopie stil, en is de back-up er alleen op papier —
# precies de storing die de off-host back-up van FeestBouwers wekenlang dood
# hield. De poort bewaakt wat je publiceert; een kopie van je eigen commits
# heeft niets te bewaken.
for remote in $BACKUP_REMOTES; do
  if [ "${1:-}" = "$remote" ]; then
    echo "pre-push: '$remote' is een back-upremote — poort overgeslagen." >&2
    exit 0
  fi
done

if [ ! -x "$ROOT/scripts/gate.sh" ] && [ ! -f "$ROOT/scripts/gate.sh" ]; then
  echo "scripts/gate.sh ontbreekt — push toegestaan." >&2
  exit 0
fi
echo "pre-push: scripts/gate.sh draaien..."
bash "$ROOT/scripts/gate.sh"
HOOK

chmod +x "$HOOKS/pre-push"
echo "pre-push-hook geplaatst in $HOOKS/pre-push"
