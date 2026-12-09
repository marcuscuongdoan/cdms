.PHONY: load-tests load up down logs ps clients spike excel excel-vietful failure-tests failure test test-docker vietful-stats invariants status poll

up:        ## start postgres + vietful + cdms
	cp -n .env.example .env || true
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f --tail=100

ps:
	docker compose ps

ROWS ?= 1000
# build first, then run (older Compose versions have no `run --build`)
CLIENT_RUN = docker compose --profile clients build callback-client && docker compose --profile clients run --rm callback-client

clients:   ## run the emulating webhook client (CB_RATE, CB_DURATION, CB_PHASES, CB_DUP_RATE ...)
	$(CLIENT_RUN)

spike: export CB_PHASES = 10:15,500:10,10:15
spike: export CB_BATCH_SIZE = 20
spike:     ## webhook spike: 10 ev/s -> 500 ev/s -> 10 ev/s
	$(CLIENT_RUN)

excel:     ## generate ROWS fake products as .xlsx and upload it (then upload it again: dedupe)
	$(CLIENT_RUN) sh -c \
		"python gen_excel.py --out /tmp/products.xlsx --rows $(ROWS) && python excel_upload_client.py /tmp/products.xlsx /tmp/products.xlsx"

excel-vietful: ## export Vietful's current products to .xlsx and upload (mostly UNCHANGED)
	$(CLIENT_RUN) sh -c \
		"python gen_excel.py --out /tmp/vietful.xlsx --from-vietful http://vietful:8001 && python excel_upload_client.py /tmp/vietful.xlsx"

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

failure-tests: ## all failure scenarios (~15 min, resets the stack!) -> .failure-runs/report.md
	python3 tests/failure/run_failures.py

failure:   ## one failure scenario: make failure SCENARIO=kill-cdms  (see --list)
	python3 tests/failure/run_failures.py $(SCENARIO)

load-tests: ## spike & concurrent load scenarios (~12 min, resets the stack!) -> load/results/report.md
	python3 load/run_load.py

load:      ## one load scenario: make load SCENARIO=webhook-spike  (see --list)
	python3 load/run_load.py $(SCENARIO)
