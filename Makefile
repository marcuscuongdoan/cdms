.PHONY: up down logs ps clients test test-docker vietful-stats

up:        ## start postgres + vietful + cdms
	cp -n .env.example .env || true
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f --tail=100

ps:
	docker compose ps

clients:   ## start emulating webhook client
	docker compose --profile clients up --build callback-client

test:      ## run tests in a local venv (pip install -r requirements-dev.txt first)
	pytest -q

test-docker: ## run tests in a throwaway python:3.12 container (no local setup needed)
	docker run --rm -v "$(PWD)":/w -w /w python:3.12-slim \
		sh -c "pip install -q -r requirements-dev.txt && pytest -q"

vietful-stats:
	curl -s localhost:8001/_admin/stats | python3 -m json.tool
