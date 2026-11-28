# Local services on the ports settings.py expects by default.
up:
	docker compose up -d --wait

down:
	docker compose down

test:
	pytest -q

worker:
	celery -A shop worker -l info

beat:
	celery -A shop beat -l info
