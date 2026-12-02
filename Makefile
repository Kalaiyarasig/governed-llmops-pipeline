.PHONY: test lint eval eval-bedrock package

test:            ## unit tests (no AWS needed)
	pytest -q

lint:
	ruff check . && ruff format --check .

eval:            ## offline eval gate with the mock model
	python -m evals.run_eval --provider mock

eval-bedrock:    ## real eval gate (needs AWS credentials and Bedrock model access)
	python -m evals.run_eval --provider bedrock

package:         ## build dist/lambda.zip
	bash scripts/build_package.sh

ask:             ## local question with the mock model: make ask Q="..."
	LLM_PROVIDER=mock python -c "import json,sys; from app.assistant import answer_question; print(json.dumps(answer_question(sys.argv[1]).to_dict(), indent=2))" "$(Q)"
