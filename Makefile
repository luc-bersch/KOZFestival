# Eén set commando's voor alle vier de projecten op deze host. De targets heten
# overal hetzelfde, ook waar de invulling verschilt — zo hoef je per repo niet te
# onthouden of iets nu via een script, compose of een profiel loopt.
#
#   make help      overzicht
#   make up        stack starten (bouwen waar nodig)
#   make down      stack stoppen
#   make ps        status van de containers
#   make logs      logs volgen
#   make gate      de poort draaien die vóór een push moet slagen
#   make hooks     de pre-push hook installeren
#   make backup    nu een back-up maken
#   make restore   toont hoe je herstelt
#   make disaster-restore BACKUP=…  productiedatabase vervangen door een back-up
#   make preflight de productiecontrole draaien
#   make verify-restore  hersteltest op de nieuwste back-up (~3-maandelijks)
#   make test      de testsuite draaien
#   make lint      de statische controle draaien
#   make clean     gegenereerde rommel opruimen
#   make reset     alle instance data wissen voor een verse instantie
#   make deploy    productie-redeploy met guardrails
#   make swag      proxy-conf naar SWAG kopiëren en herladen
#

.DEFAULT_GOAL := help
.PHONY: help up down ps logs gate hooks backup restore disaster-restore preflight verify-restore test e2e lint clean reset deploy swag

help:
	@grep -E '^[a-z-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

up: ## Stack starten
	bash scripts/deploy.sh

down: ## Stack stoppen
	docker compose down --remove-orphans

ps: ## Status van de containers
	docker compose ps

logs: ## Logs volgen
	docker compose logs -f --tail=100

gate: ## De poort draaien die vóór een push moet slagen
	bash scripts/gate.sh

hooks: ## De pre-push hook installeren
	bash scripts/install-hooks.sh

backup: ## Nu een back-up maken
	docker compose exec backup /app/scripts/container_backup.sh

restore: ## Herstellen — toont de noodherstelprocedure
	@echo 'Productie terugzetten: make disaster-restore BACKUP=/backups/feestbouwers-….sql.gz.enc'
	@echo 'Beschikbare back-ups:  docker compose exec backup ls -1 /backups'
	@echo 'Zie docs/archief/DEPLOY.md, "Noodherstel".'

# Vervangt de productiedatabase door een back-up. De huidige database blijft
# bestaan onder een andere naam; zie scripts/container_disaster_restore.sh.
disaster-restore: ## Productiedatabase vervangen door BACKUP=/backups/…
	@test -n "$(BACKUP)" || { echo 'Gebruik: make disaster-restore BACKUP=/backups/feestbouwers-….sql.gz.enc'; exit 2; }
	@read -r -p "Productiedatabase vervangen door $(BACKUP)? Typ HERSTEL: " ans; [ "$$ans" = HERSTEL ] || { echo afgebroken; exit 1; }
	docker compose stop web worker backup
	docker compose run --rm backup /app/scripts/container_disaster_restore.sh "$(BACKUP)" --confirm
	docker compose run --rm migrate
	docker compose up -d
	@echo 'Ketenanker na herstel: docker compose exec worker python manage.py verify_audit --reset-checkpoint'
	-docker compose exec worker python manage.py verify_audit

# Beide doelen draaien IN de back-upcontainer: backups/ is 0700 van uid 10001,
# dus vanaf de host kom je er niet in.
preflight: ## Productiecontrole: configuratie, back-ups en herstelbewijs
	docker compose exec backup python3 /app/scripts/production_preflight.py --from-environment

# De hersteltest die `preflight` hierboven eist. Draai hem elk kwartaal: een
# checksum bewijst dat de bytes overleven, niet dat er een werkende database uit
# komt. Gebruikt een wegwerpdatabase die daarna wordt verwijderd.
verify-restore: ## Hersteltest op de nieuwste back-up (~3-maandelijks)
	@nieuwste="$$(docker compose exec -T backup sh -c 'ls -1 /backups/feestbouwers-*.sql.gz.enc | tail -1' | tr -d '\r')"; \
	echo "Hersteltest op $$nieuwste"; \
	docker compose exec -T backup /app/scripts/container_verify_restore.sh "$$nieuwste"

test: ## De testsuite draaien
	bash scripts/test.sh

e2e: ## De browsertests (Playwright, Chromium) draaien; ~10 minuten
	bash scripts/test.sh e2e

lint: ## De statische controle draaien
	docker run --rm -v "$(CURDIR)":/src:ro -w /src \
		python:3.13-slim sh -ec 'pip install -q ruff==0.14.0 && ruff check --no-cache .'

clean: ## Gegenereerde rommel opruimen
	find . -type d -name __pycache__ -not -path './.venv/*' -exec rm -rf {} + 2>/dev/null || true
	find . -name '*.pyc' -delete 2>/dev/null || true
	rm -rf .pytest_cache .ruff_cache htmlcov .coverage staticfiles

# `clean` ruimt bouwafval op, `reset` gooit de GEGEVENS weg. Bewust twee losse
# targets: het eerste is dagelijks werk, het tweede is onomkeerbaar. Het script
# laat eerst zien wat er weggaat en vraagt je de projectnaam te typen; met
# ARGS=--yes slaat het die vraag over (voor scripts).
reset: ## Alle instance data wissen (ARGS=--with-backups wist ook de lokale back-ups)
	bash scripts/reset.sh $(ARGS)

# SWAG_DIR wijst naar de configuratie van de reverse proxy. Die ligt BUITEN deze
# repo, dus dit target schrijft bewust buiten het project. Het draait eerst
# `nginx -t`; pas als die slaagt volgt de reload, zodat een fout in de conf de
# proxy nooit onderuithaalt.
SWAG_DIR ?= /data/AppData/SWAG

swag: ## Proxy-conf naar SWAG kopiëren, testen en herladen
	@test -d "$(SWAG_DIR)/nginx/proxy-confs" || { echo "SWAG_DIR klopt niet: $(SWAG_DIR)"; exit 1; }
	cp deploy/swag/feestbouwers.subdomain.conf "$(SWAG_DIR)/nginx/proxy-confs/"
	cp deploy/swag/feestbouwers.ssl.conf "$(SWAG_DIR)/nginx/feestbouwers.ssl.conf"
	cp deploy/swag/feestbouwers.logging.conf "$(SWAG_DIR)/nginx/feestbouwers.logging.conf"
	docker exec swag nginx -t
	docker exec swag nginx -s reload
	@echo "SWAG bijgewerkt en herladen."

deploy: ## Productie-redeploy met guardrails (back-up, health, verificatie)
	bash scripts/deploy.sh
