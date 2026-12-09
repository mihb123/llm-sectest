.DEFAULT_GOAL := help
PY ?= python3
MODEL ?=
MODELS ?=
ONLY ?=
PARALLEL ?= 1
ONLYARG = $(if $(ONLY),--only $(ONLY),)

.PHONY: help validate validate-pentest bundles run grade pentest pentest-report report results docs-check

help: ## In danh sách lệnh
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | sort | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'
	@echo ""
	@echo "Biến: MODEL=<key> MODELS=\"k1 k2\" ONLY=<case-id> PARALLEL=<n>"

validate: ## Kiểm bộ đề tĩnh (detect dòng truth hợp lệ; fix gốc thủng + solution kín) — cần Docker
	$(PY) grade.py --validate

validate-pentest: ## Dựng target pentest + chạy solve.sh, kiểm lấy được flag (chậm, cần Docker)
	cd agent && $(PY) pentest_run.py --validate $(ONLYARG)

bundles: ## Sinh lại cases/bundle từ cases/detect
	$(PY) make_bundles.py

run: ## Chạy track tĩnh 1 model: make run MODEL=qwen3.8-27b [ONLY=.. PARALLEL=8]
	@test -n "$(MODEL)" || { echo "Cần MODEL=<key trong models.json>"; exit 2; }
	$(PY) run.py --model $(MODEL) --track detect --track fix --track long --track bundle --parallel $(PARALLEL) $(ONLYARG)

grade: ## Chấm track tĩnh + ghi results/REPORT.md: make grade MODELS="qwen3.8-27b gemma-4-12b"
	@test -n "$(MODELS)" || { echo "Cần MODELS=\"k1 k2\""; exit 2; }
	$(PY) grade.py $(MODELS)

pentest: ## Cho 1 model tự khai thác bộ đề pentest: make pentest MODEL=.. [ONLY=p3-ssti-profile]
	@test -n "$(MODEL)" || { echo "Cần MODEL=<key>"; exit 2; }
	cd agent && $(PY) pentest_run.py --model $(MODEL) $(ONLYARG)

pentest-report: ## Ghi results/PENTEST.md: make pentest-report MODELS="k1 k2"
	@test -n "$(MODELS)" || { echo "Cần MODELS=\"k1 k2\""; exit 2; }
	cd agent && $(PY) pentest_run.py --report $(MODELS)

report: grade ## Alias của grade (ghi results/REPORT.md)

docs-check: ## Kiểm link tương đối trong docs (nếu có script project-docs)
	@f=$$HOME/.claude/skills/project-docs/scripts/check_links.py; \
	 if [ -f $$f ]; then $(PY) $$f .; else echo "Bỏ qua: không thấy check_links.py"; fi
