# Compute version from git tags (e.g., v0.9.0, or commit hash if untagged)
BOUGH_VERSION := $(shell git describe --tags --always --dirty 2>/dev/null || echo "unknown")
export BOUGH_VERSION

.PHONY: dev dev-d dev-down dev-purge prod prod-build prod-down test manage release release-check

# Start dev environment
dev:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build

# Start dev environment in background
dev-d:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build -d

# Tear down dev environment
dev-down:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml down

# Tear down dev environment AND delete the database volume
dev-purge:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml down -v

# Build prod images
prod-build:
	docker compose build

# Start prod environment
prod:
	docker compose up -d --build

# Tear down prod environment
prod-down:
	docker compose down

# Run automated tests (api)
test:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml run --rm api uv run pytest -v

# Run account management script
manage:
	docker compose exec api uv run python manage.py $(filter-out $@,$(MAKECMDGOALS))

# Silently ignore any extra targets passed as CLI arguments (e.g., `make manage help`)
%:
	@:

REGISTRY := ghcr.io/erfee7
API_IMAGE := $(REGISTRY)/bough-api
WEB_IMAGE := $(REGISTRY)/bough-web

# Validate release conditions
release-check:
	@if ! git describe --tags --exact-match HEAD >/dev/null 2>&1; then \
		echo "Error: HEAD must be tagged before releasing."; \
		exit 1; \
	fi
	@if [ -n "$$(git status --porcelain)" ]; then \
		echo "Error: Working tree must be clean before releasing."; \
		exit 1; \
	fi
	@echo "Release checks passed for $(BOUGH_VERSION)."

# Build and push release images
release: release-check
	@echo "Building release $(BOUGH_VERSION)..."
	docker compose build --provenance=false api web
	docker tag $(API_IMAGE):$(BOUGH_VERSION) $(API_IMAGE):latest
	docker tag $(WEB_IMAGE):$(BOUGH_VERSION) $(WEB_IMAGE):latest
	docker push $(API_IMAGE):$(BOUGH_VERSION)
	docker push $(WEB_IMAGE):$(BOUGH_VERSION)
	docker push $(API_IMAGE):latest
	docker push $(WEB_IMAGE):latest
	@echo "Successfully released $(BOUGH_VERSION)."