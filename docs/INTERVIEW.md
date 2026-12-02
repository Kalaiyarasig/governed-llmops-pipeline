# Interview notes: Governed LLMOps Pipeline

## 60-second pitch

"AI applications can break without a code change. A reworded prompt or a new model version can make the assistant hallucinate or leak data. So I built a CI/CD pipeline on AWS that treats prompts, model choice and retrieval settings as release artifacts.

Every change goes through an evaluation gate on Amazon Bedrock: 22 test cases measure correctness, faithfulness with an LLM judge, refusals, prompt-injection resistance, PII leaks, latency and cost, and compare against the version currently in production. Then it deploys to staging, waits for human approval, and releases to production as a 10% canary with automatic rollback. Every release is recorded with who approved it, the prompt and model version, and the eval scores, so it is auditable. The app is a bank policy assistant with PII redaction and Bedrock Guardrails, built with Terraform, GitHub Actions with OIDC, Lambda, API Gateway and CloudWatch."

## One-pager / resume bullets (personal project)

- Built a governed LLMOps CI/CD pipeline on AWS (Terraform, GitHub Actions, Lambda, Bedrock) that versions prompts and model config as release artifacts.
- Designed an automated eval gate (correctness, LLM-as-judge faithfulness, refusal, prompt-injection, PII leakage, latency, cost) with regression checks against the production baseline.
- Implemented staged releases with human approval, 10% Lambda canary, synthetic checks and automatic rollback, plus an audit trail in DynamoDB and S3.
- Added layered guardrails: in-code PII redaction (Luhn-validated cards, IBAN, sort codes, NI numbers) and Amazon Bedrock Guardrails; OIDC-based least-privilege CI credentials.

## Likely questions

**Why not just unit tests?**
Unit tests check code paths. An LLM's behaviour changes with the prompt, model version and retrieved context, so you need behavioural tests on a fixed dataset with thresholds. The unit tests still run; the eval gate is an extra layer.

**How do you measure hallucination?**
Two ways. Correctness checks expected facts appear in the answer. Faithfulness uses a separate judge model (Nova Pro) that checks every claim in the answer is supported by the retrieved extracts. I also check that cited sources were actually retrieved, and drop citations that weren't.

**Isn't LLM-as-judge unreliable?**
It can be. I use temperature 0, a strict JSON output, a different model from the one under test, and treat a malformed judge response as a failure. In a real team I'd calibrate the judge against human-labelled samples.

**What if the eval set is too small?**
It is small by design for the demo (22 cases). In production you grow it from real, redacted questions and from every incident: each bad answer found in prod becomes a new test case, like a regression test for a bug.

**How does the canary work?**
Lambda alias weighted routing. The pipeline publishes an immutable version and sends 10% of live traffic to it. For 5 minutes it runs synthetic questions against the new version and watches its error metric and two alarms. Healthy: 100%. Any problem: the alias goes back to the old version. CodeDeploy uses the same mechanism; I wrote it as a script so the checks are AI-aware.

**How do you protect customer data?**
PII is redacted from the question before it reaches the model and from the answer before it is returned. Questions and answers are never written to logs: only metadata and metrics. Bedrock Guardrails adds a managed second layer. All storage is encrypted, the audit bucket is TLS-only.

**What would you change for a real bank?**
Authentication (Cognito or the bank's IdP), private networking (VPC endpoints for Bedrock), a proper vector store or Bedrock Knowledge Bases, KMS customer-managed keys, object lock on the audit bucket (already a variable), online evaluation of sampled prod traffic, and model risk management sign-off as part of the approval step.

**A real problem you hit?**
Building it, the offline eval gate failed on "What mortgage rate does Meridian Bank offer?": the app answered with an unrelated complaints policy instead of refusing. The cause was retrieval: every document mentions "Meridian Bank", so the bank's name alone was enough to retrieve something. I added domain stopwords and raised the minimum retrieval score, and the gate passed. That is exactly what the gate is for: it caught a quality bug no unit test was looking for.

**How did you build it?**
Be honest: "I used Claude as an AI pair programmer. I deployed it, debugged it and I can explain every part."

## Before the interview, make sure you can

- Deploy it end to end in your own AWS account and show the GitHub Actions run with the approval step.
- Show a failing eval gate (prompt v1) and a canary rollback (forced alarm).
- Walk through `app/assistant.py`, `evals/run_eval.py` and `scripts/deploy_release.py` line by line.
