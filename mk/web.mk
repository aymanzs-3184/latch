# mk/web.mk — owned by the web folder.
.PHONY: web-dev web-check web-e2e
web-dev:   ; cd web && pnpm dev
web-check: ; cd web && pnpm gen:api && pnpm sync:fixtures && pnpm typecheck && pnpm lint && pnpm test && pnpm build
web-e2e:   ; cd web && pnpm e2e
.PHONY: web-live-smoke
web-live-smoke: ## browser -> API -> worker through the real stack: make web-live-smoke FILE=lease.pdf
	cd web && node scripts/live-smoke.mjs "$(abspath $(or $(FILE),latch/extraction/tests/fixtures/lease_weekly_3page.pdf))"
