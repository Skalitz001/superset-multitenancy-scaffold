.PHONY: setup run test init-db git-init

setup:
	python3 -m venv .venv
	. .venv/bin/activate && pip install -r requirements.txt

run:
	. .venv/bin/activate && uvicorn src.control_plane.app.main:app --reload --host 0.0.0.0 --port 8080

test:
	. .venv/bin/activate && pytest -q

init-db:
	. .venv/bin/activate && python scripts/init_db.py

git-init:
	git init
	git add .
	git commit -m "Initial Superset multitenancy control-plane scaffold"
