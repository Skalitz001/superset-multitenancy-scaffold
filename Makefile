.PHONY: setup run test init-db migrate-db health-checks git-init

setup:
	python3 -m venv .venv
	. .venv/bin/activate && pip install -r requirements-dev.txt

run:
	. .venv/bin/activate && uvicorn src.control_plane.app.main:app --reload --host 0.0.0.0 --port 8080

test:
	. .venv/bin/activate && PYTHONPATH=. pytest -q

init-db:
	. .venv/bin/activate && PYTHONPATH=. python scripts/init_db.py

migrate-db:
	. .venv/bin/activate && PYTHONPATH=. python scripts/migrate_db.py

health-checks:
	. .venv/bin/activate && PYTHONPATH=. python scripts/run_instance_health_checks.py

seed-demo:
	. .venv/bin/activate && PYTHONPATH=. python scripts/seed_demo.py

git-init:
	git init
	git add .
	git commit -m "Initial Superset multitenancy control-plane scaffold"
