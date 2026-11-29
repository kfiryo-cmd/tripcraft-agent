.PHONY: install dev-install lint format test eval eval-live web run deploy-cloud-run deploy-agent-engine tf-init tf-validate tf-plan clean

PYTHON ?= python3
AGENT_DIR := tripcraft_agent

install:
	pip install -e .

dev-install:
	pip install -e ".[dev]"

lint:
	ruff check tripcraft_agent tests evals scripts

format:
	ruff format tripcraft_agent tests evals scripts
	ruff check --fix tripcraft_agent tests evals scripts

test:
	pytest tests/

eval:
	$(PYTHON) evals/run_eval.py --mode offline

eval-live:
	adk eval $(AGENT_DIR) evals/tripcraft_golden.evalset.json \
		--config_file_path=evals/test_config.json \
		--print_detailed_results

web:
	adk web .

run:
	$(PYTHON) scripts/run_local.py

deploy-cloud-run:
	adk deploy cloud_run \
		--project=$${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT} \
		--region=$${GOOGLE_CLOUD_LOCATION:-us-central1} \
		--service_name=tripcraft-agent \
		--otel_to_cloud \
		--with_ui \
		$(AGENT_DIR)

deploy-agent-engine:
	adk deploy agent_engine \
		--project=$${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT} \
		--region=$${GOOGLE_CLOUD_LOCATION:-us-central1} \
		--staging_bucket=$${AGENT_STAGING_BUCKET:?Set AGENT_STAGING_BUCKET} \
		--display_name="TripCraft Travel Concierge" \
		$(AGENT_DIR)

tf-init:
	cd deployment/terraform && terraform init -backend=false

tf-validate:
	cd deployment/terraform && terraform fmt -check -recursive && terraform validate

tf-plan:
	cd deployment/terraform && terraform plan

clean:
	rm -rf .pytest_cache .ruff_cache .mypy_cache dist build *.egg-info data/*.db
	find . -type d -name "__pycache__" -exec rm -rf {} +
