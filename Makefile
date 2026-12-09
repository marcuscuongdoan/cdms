.PHONY: up down logs ps clients test test-docker vietful-stats invariants status poll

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

test-docker: ## run ALL tests (unit + emulator + Postgres integration) in containers
	cp -n .env.example .env || true
	docker compose --profile test run --rm tests

vietful-stats:
	curl -s localhost:8001/_admin/stats | python3 -m json.tool

invariants: ## check Change DB consistency (no duplicates / gaps)
	curl -s localhost:8000/admin/invariants | python3 -m json.tool

status:    ## CDMS status (changes by source, poll checkpoint, upload jobs)
	curl -s localhost:8000/admin/status | python3 -m json.tool

poll:      ## trigger a poll run now
	curl -s -X POST localhost:8000/admin/poll | python3 -m json.tool
