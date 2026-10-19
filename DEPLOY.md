# Festivio op Railway zetten

Festivio draait op Railway met een SQLite-database en bestanden op een **Volume**
(zodat data een deploy overleeft). De build/start-instellingen staan in `railway.json`.

## Eenmalig

1. **Code naar GitHub** (privé repo), vanuit deze map:
   ```bash
   git init
   git add .
   git status        # controleer: GEEN .env, dev.db of .local-storage in de lijst!
   git commit -m "Festivio"
   git branch -M main
   git remote add origin https://github.com/<jouw-account>/festivio.git
   git push -u origin main
   ```
2. **Railway**: *New Project → Deploy from GitHub repo* → kies de repo.
3. Open de service → **Settings → Volumes → Add Volume** → mount path `/data`.
4. **Variables** toevoegen:

   | Naam | Waarde |
   |---|---|
   | `DATABASE_URL` | `file:/data/festivio.db` |
   | `STORAGE_DIR` | `/data/files` |
   | `AUTH_SECRET` | nieuwe geheime waarde, zie hieronder |
   | `AUTH_TRUST_HOST` | `true` |

   AUTH_SECRET genereren:
   ```bash
   node -e "console.log(require('crypto').randomBytes(32).toString('base64'))"
   ```
5. **Settings → Networking → Generate Domain** voor de URL.
6. Deploy. Bij elke start draait automatisch `prisma migrate deploy` (database-structuur)
   en het seed-script (Deurne-formulieren; veilig om vaker te draaien).

## Daarna

- Elke `git push` naar `main` deployt automatisch.
- Maak je account aan op `<jouw-url>/signup`. Dit is een lege omgeving: de data van je lokale
  dev-database staat er niet in.
- Eén instance (`numReplicas: 1`) is bewust: SQLite op een volume kan maar bij één proces tegelijk.
  Groeit de app naar veel gebruikers, stap dan over op Railway Postgres.

## Back-ups

SQLite-bestand + uploads staan in `/data`. Zet in Railway Volume-back-ups aan (Volume →
Backups) of kopieer het bestand af en toe weg.
