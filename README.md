# Governed LLMOps Pipeline on AWS

CI/CD for an AI application, built the way a regulated bank would need it.

A normal pipeline tests code. An AI application can break without any code change: a reworded prompt, a new model version or a retrieval setting can make it hallucinate, leak data or stop citing sources. This project treats **prompts, model choice and retrieval settings as release artifacts** and puts them through the same gates as code: automated evaluation, human approval, canary release, automatic rollback and an audit trail.

The application is a **Bank Policy Assistant**: staff ask questions and get answers grounded in internal policy documents, with citations. The bank ("Meridian Bank") and its policies are fictional.

## Architecture

```mermaid
flowchart LR
    dev[Engineer: change code / prompt / model] --> pr[Pull request]
    pr --> ci{CI: lint, unit tests,<br/>offline safety eval,<br/>terraform validate}
    ci --> gate{Eval gate on Bedrock:<br/>correctness, faithfulness,<br/>refusals, injection, PII,<br/>latency, cost, vs prod baseline}
    gate -->|merge to main| stg[Staging deploy<br/>+ smoke test]
    stg --> appr[/Human approval<br/>GitHub environment/]
    appr --> canary[Prod canary:<br/>10% traffic, 5 min bake]
    canary -->|healthy| promote[Promote to 100%]
    canary -->|alarm / failed checks| rollback[Auto rollback]
    promote --> audit[(Audit trail:<br/>DynamoDB registry<br/>+ S3 eval reports)]

    subgraph AWS runtime
      api[API Gateway<br/>throttled] --> alias[Lambda alias 'live'] --> app[Guardrails -> retrieval -> Bedrock -> guardrails]
      app --> bedrock[Amazon Bedrock<br/>Nova + Guardrails]
      app --> cw[CloudWatch metrics,<br/>alarms, dashboard]
      cw --> sns[SNS alerts] --> inc[AI Incident Management<br/>project: RCA]
    end
    promote -.-> alias
```

## What happens

**On every pull request**
1. Lint and 34 unit tests (no AWS needed).
2. Offline eval with a deterministic mock model: safety cases must pass 100% (refusals, prompt injection, zero PII leaks).
3. `terraform fmt` and `validate` for both stacks.
4. **Eval gate on Amazon Bedrock**: 22 test cases scored against thresholds, plus a regression check against the metrics of the release currently in prod. The full scorecard is posted to the PR's job summary.

**On merge to main**
1. Build the Lambda zip, stamped with the git sha.
2. Eval gate again (the release must pass on the merged code).
3. Deploy to staging and smoke test it through API Gateway.
4. **Pause for approval** (GitHub `production` environment with required reviewers).
5. Publish an immutable Lambda version and route **10% of prod traffic** to it. For 5 minutes, run synthetic checks against the new version and watch its error metric and CloudWatch alarms.
6. Healthy: shift to 100%. Unhealthy: traffic goes back to the old version and the job fails.
7. Write the audit record: who approved, git sha, prompt version, model id, Lambda version, previous version (for rollback), eval scores, link to the pipeline run.

## Governance controls

| Risk | Control | Where |
|---|---|---|
| Prompt or model change makes answers worse | Eval gate with thresholds and a regression check against prod | `evals/`, `thresholds.json` |
| Hallucination | Answers only from retrieved extracts; LLM-as-judge faithfulness score; citations checked against retrieved docs | `prompts/`, `evals/judge.py`, `app/assistant.py` |
| Customer data exposure | PII redaction on input and output (card with Luhn check, IBAN, sort code, account number, NI number, email, phone); Bedrock Guardrails PII masking; questions and answers are never logged | `app/guardrails.py`, `lambda.tf`, `handler.py` |
| Prompt injection | Pattern blocking on input, system-prompt leak check on output, Bedrock PROMPT_ATTACK filter, injection cases in the eval set | `app/guardrails.py`, `lambda.tf` |
| Off-topic or advice requests | Refuses when retrieval finds nothing relevant (no LLM call, no cost); Bedrock denied topic for investment advice | `app/assistant.py`, `lambda.tf` |
| Unapproved model | IAM allows only the approved model family | `lambda.tf`, `shared/main.tf` |
| Bad release in prod | Human approval, 10% canary, auto-rollback, one-click rollback workflow | `deploy.yml`, `scripts/deploy_release.py`, `rollback.yml` |
| No traceability | Every response carries prompt version, model id and git sha; every release is recorded in DynamoDB and S3 | `app/assistant.py`, `scripts/record_release.py` |
| Cost overrun / abuse | API throttling, Lambda reserved concurrency, per-request cost metric, hourly cost alarm, cost threshold in the eval gate | `api.tf`, `monitoring.tf` |
| Long-lived credentials | GitHub OIDC: short-lived role credentials, no AWS keys stored; least-privilege deploy role | `shared/main.tf` |

## Repository layout

```
app/                 Lambda code: guardrails, retrieval (BM25), prompt registry, Bedrock client, telemetry
config/release.json  The AI release: prompt version, model id, temperature, retrieval settings, token prices
prompts/             Versioned prompts. A change is a new file, never an in-place edit
knowledge/           Policy documents (fictional)
evals/               Eval dataset, thresholds, runner, LLM-as-judge
scripts/             Package, canary deploy + rollback, smoke test, audit record
infra/terraform/
  shared/            GitHub OIDC + deploy role, release registry (DynamoDB), audit bucket (S3)
  app/               Per environment: Lambda + alias, API Gateway, Bedrock Guardrail, alarms, dashboard
.github/workflows/   ci.yml (PRs), deploy.yml (release), rollback.yml
tests/               Unit tests, including the canary/rollback logic with fake AWS clients
```

## Run it locally (no AWS account)

```bash
pip install -r requirements-dev.txt
make test                       # 34 tests
make eval                       # offline eval gate with the mock model
make ask Q="How many days does a customer have to raise a card dispute?"
make package                    # dist/lambda.zip
```

## Deploy to AWS

**Prerequisites:** an AWS account and Bedrock model access for **Amazon Nova Lite** (app) and **Nova Pro** (eval judge) in `eu-west-1`. The default model ids use the EU cross-region inference profiles (`eu.amazon.nova-lite-v1:0`). Check the model and profile are available in your region and update `config/release.json`, the IAM resource patterns and the token prices (from the Bedrock pricing page) if needed.

**Option A: from GitHub (no local tools)**
1. Add repo secrets `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` (an IAM user that can create the resources).
2. Actions > **Bootstrap infrastructure** > Run workflow (`apply`). It creates the Terraform state bucket, the shared stack, staging and prod, and prints the repo variables to set.
3. Add those repository variables, create environments `staging` and `production` (add yourself as a required reviewer on `production`).
4. Delete the two AWS secrets and deactivate the access key: from now on the pipeline uses OIDC.
5. Actions > **Deploy** > Run workflow. Approve the production step when it pauses.

**Option B: from your machine** (Terraform 1.10+, AWS CLI)
1. Create a state bucket and put its name in the `*.backend.hcl` files.
2. ```bash
   cd infra/terraform/shared
   terraform init -backend-config=envs/shared.backend.hcl
   terraform apply -var github_repo=<owner>/<repo>
   cd ../app
   terraform init -backend-config=envs/staging.backend.hcl && terraform apply -var environment=staging
   terraform init -reconfigure -backend-config=envs/prod.backend.hcl && terraform apply -var environment=prod
   ```
3. Set the repository variables `AWS_REGION`, `AWS_DEPLOY_ROLE_ARN`, `AUDIT_BUCKET`, `RELEASE_TABLE`, `STAGING_API_URL`, `PROD_API_URL` from the Terraform outputs, create the two environments, and push to `main`.

Optional variables for prod (`-var` flags): `alert_email`, `incident_sns_topic_arn`, `incident_analyzer_lambda_arn`.

**Cost:** everything is serverless and pay-per-use, so idle cost is close to zero (no vector database, no running servers). Each eval run makes about 40 small Bedrock calls. Delete with `terraform destroy` on the app stacks, then the shared stack.

## Demo scenarios

1. **Eval gate blocks a bad prompt.** In `config/release.json`, change `"prompt"` to `policy_assistant/v1` (the first version, with no citation rule) and open a PR. The Bedrock eval gate fails on citation accuracy, and the PR cannot merge. Switch back to `v2` and it passes.
2. **Canary rollback.** While the prod canary is baking, force an alarm:
   `aws cloudwatch set-alarm-state --alarm-name policy-assistant-prod-errors --state-value ALARM --state-reason "rollback demo"`.
   The deploy job sees it, puts 100% of traffic back on the old version and fails.
3. **Audit question: "which prompt answered this customer last Tuesday?"** Every logged answer has `prompt_version`, `model_id`, `git_sha` and `lambda_version`; the release registry shows who approved that version and its eval scores.

## Link to the AI Incident Management project

Pass `incident_sns_topic_arn` and/or `incident_analyzer_lambda_arn` when applying prod. Alarms then also go to the incident topic, and this app's error logs stream to the incident analyzer Lambda, which runs AI root-cause analysis. Together: LLMOps ships the AI app safely, AIOps watches it in production.

## Design choices

- **BM25 retrieval in pure Python** instead of a vector database: deterministic tests, zero idle cost, and enough for a small policy corpus. Bedrock Knowledge Bases or pgvector can replace `app/rag.py` without touching the pipeline.
- **Canary script instead of CodeDeploy:** the same alias-weight mechanism CodeDeploy uses, but with synthetic AI checks (does the new version still answer correctly?) that CodeDeploy hooks would need extra Lambdas for.
- **Terraform owns infrastructure, CI owns code and alias.** Terraform ignores the code and alias version so the two never fight.
- **Mock model in CI:** every PR gets fast, free safety checks. The real gate uses Bedrock.

## Next steps

- Auth on the API (Cognito / JWT authorizer) before any real use.
- Run the eval with the Bedrock Guardrail attached, to measure the full production stack.
- Online evaluation: sample a share of prod answers, score them with the judge, alarm on drift.
- Grow the eval set from real (redacted) staff questions and reviewer feedback.
