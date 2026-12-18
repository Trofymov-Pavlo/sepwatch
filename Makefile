DB_COMPOSE = docker compose -f docker-compose.yml -f compose.db.yml

.PHONY: migrate db-test
migrate:
	$(DB_COMPOSE) up -d --wait db
	$(DB_COMPOSE) run --rm --no-deps migrate

db-test: export COMPOSE_PROJECT_NAME = sepwatch-db-test
db-test: migrate
	$(DB_COMPOSE) run --rm --no-deps migrate
	$(DB_COMPOSE) exec -T db psql -v ON_ERROR_STOP=1 -U postgres -d sepwatch < db/check.sql
	$(DB_COMPOSE) run --rm --no-deps --build -v ./db/check.py:/app/check.py:ro backend /app/.venv/bin/python check.py
