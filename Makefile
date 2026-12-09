.PHONY: up down logs ps clients test fmt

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

test:
	pytest -q
