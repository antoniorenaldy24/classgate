UV ?= uv
UV_RUN = $(UV) run --all-packages
CONTRACT_SCHEMAS := $(wildcard contracts/*.schema.json)

.DEFAULT_GOAL := help
.PHONY: help setup fmt lint format-check typecheck test contracts-check hub-openapi hub-openapi-check check e2e-skeleton e2e lab-up lab-diagnosa models

help: ## Tampilkan bantuan
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-20s %s\n", $$1, $$2}'

setup: ## Siapkan dependensi dan hook pre-commit
	$(UV) sync --all-packages
	$(UV_RUN) pre-commit install

fmt: ## Rapikan kode secara otomatis
	$(UV_RUN) ruff check --fix .
	$(UV_RUN) ruff format .

lint: ## Jalankan lint tanpa mengubah berkas
	$(UV_RUN) ruff check .

format-check: ## Periksa format tanpa mengubah berkas
	$(UV_RUN) ruff format --check .

typecheck: ## Jalankan mypy strict untuk paket shared
	$(UV_RUN) mypy shared/classgate_common

test: ## Jalankan seluruh uji dengan coverage
	$(UV_RUN) pytest --cov=classgate_common --cov=classgate_node --cov=classgate_hub --cov-report=term-missing

contracts-check: ## Validasi skema JSON di contracts/ bila ada
	@if [ -z "$(CONTRACT_SCHEMAS)" ]; then \
		echo "contracts-check: belum ada skema JSON di contracts/, dilewati."; \
	else \
		$(UV_RUN) check-jsonschema --check-metaschema $(CONTRACT_SCHEMAS); \
	fi

hub-openapi: ## Tulis ulang contracts/hub.openapi.json dari aplikasi hub
	$(UV_RUN) python -m classgate_hub.export_openapi

hub-openapi-check: ## Periksa contracts/hub.openapi.json sama dengan aplikasi
	$(UV_RUN) python -m classgate_hub.export_openapi --check

check: lint format-check typecheck test contracts-check hub-openapi-check ## Jalankan semua pemeriksaan lokal

e2e-skeleton: ## Walking skeleton end-to-end (J-04)
	$(UV_RUN) pytest tests/e2e/test_skeleton.py

e2e: ## Semua uji end-to-end; syarat rilis milestone (J-05, RPL-19)
	$(UV_RUN) pytest tests/e2e

lab-up: ## Nyalakan lab uji internal (J-06)
	$(UV_RUN) python -m tools.lab

lab-diagnosa: ## Periksa laptop, router, dan kamera C100 sebelum soak (J-06)
	$(UV_RUN) python -m tools.lab --diagnosa

models: ## Unduh model yang tercatat di models/manifest.yaml (SC-17)
	$(UV_RUN) python -m tools.models
