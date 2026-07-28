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
#   make swag      proxy-conf naar SWAG kopiëren en herladen
#   make deploy    productie-redeploy met guardrails
#

.DEFAULT_GOAL := help
.PHONY: help up down ps logs gate hooks backup restore deploy swag

help:
	@grep -E '^[a-z-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

up: ## Stack starten
	bash scripts/deploy.sh

down: ## Stack stoppen
	docker compose down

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
	@echo 'Gebruik: bash scripts/restore.sh <backup-uit-./backups>'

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

deploy: ## Productie-redeploy met guardrails (backup, health, verificatie)
	bash scripts/deploy.sh
