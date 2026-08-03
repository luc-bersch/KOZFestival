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
#   make restore   herstellen (zie het doel voor de argumenten)
#   make test      de testsuite draaien
#   make lint      de statische controle draaien
#   make clean     gegenereerde rommel opruimen
#   make reset     alle instance data wissen voor een verse instantie
#   make deploy    productie-redeploy met guardrails
#   make swag      proxy-conf naar SWAG kopiëren en herladen
#

.DEFAULT_GOAL := help
.PHONY: help up down ps logs gate hooks backup restore test lint clean reset deploy swag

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

restore: ## Herstellen — zie de README voor de argumenten
	@echo 'Gebruik: bash scripts/restore.sh <backups/feestbouwers-….sql.gz.enc>'

test: ## De testsuite draaien
	bash scripts/test.sh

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
	docker exec swag nginx -t
	docker exec swag nginx -s reload
	@echo "SWAG bijgewerkt en herladen."

deploy: ## Productie-redeploy met guardrails (back-up, health, verificatie)
	bash scripts/deploy.sh
