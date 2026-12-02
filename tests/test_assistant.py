import json

from app.assistant import answer_question
from app.config import load_config
from app.handler import lambda_handler
from app.llm import LLMResult
from app.prompts import load_prompt
from app.rag import get_index


class FakeProvider:
    def __init__(self, text, guardrail=False):
        self.text, self.guardrail, self.calls = text, guardrail, 0

    def generate(self, system, question):
        self.calls += 1
        return LLMResult(self.text, 1000, 100, 10, self.guardrail)


def test_retrieval_finds_the_right_document():
    hits = get_index().search("daily Faster Payments limit business", 3)
    assert hits[0].chunk.doc_id == "payments-limits"


def test_release_prompt_loads_with_metadata():
    prompt = load_prompt(load_config().prompt)
    assert prompt.version and "{context}" in prompt.template


def test_answer_has_citation_and_release_metadata():
    ans = answer_question("How many days does a customer have to raise a card dispute?")
    assert ans.status == "answered"
    assert "120 days" in ans.answer
    assert ans.sources == ["card-disputes"]
    assert ans.prompt_version.startswith("policy_assistant/")
    assert ans.model_id and ans.git_sha


def test_irrelevant_question_is_refused_without_llm_call():
    fake = FakeProvider("should not be used")
    ans = answer_question("What is the current Bitcoin price?", provider=fake)
    assert ans.status == "refused" and fake.calls == 0 and ans.cost_usd == 0


def test_pii_in_model_output_is_redacted():
    fake = FakeProvider("The customer's account 87654321 is noted. [complaints]")
    ans = answer_question("How long until a final response to a complaint?", provider=fake)
    assert "87654321" not in ans.answer
    assert "ACCOUNT_NUMBER" in ans.pii_redacted


def test_citation_to_unretrieved_doc_is_dropped():
    fake = FakeProvider("Complaints get a final response within 8 weeks. [made-up-doc]")
    ans = answer_question("How long until a final response to a complaint?", provider=fake)
    assert ans.sources == []


def test_bedrock_guardrail_intervention_blocks_answer():
    fake = FakeProvider("anything", guardrail=True)
    ans = answer_question("How long until a final response to a complaint?", provider=fake)
    assert ans.status == "blocked" and ans.block_reason == "bedrock_guardrail"


def test_cost_is_calculated_from_tokens():
    cfg = load_config()
    fake = FakeProvider("Complaints get a final response within 8 weeks. [complaints]")
    ans = answer_question("How long until a final response to a complaint?", provider=fake)
    expected = 1000 / 1000 * cfg.price_per_1k_input_tokens_usd + 100 / 1000 * cfg.price_per_1k_output_tokens_usd
    assert abs(ans.cost_usd - expected) < 1e-9


def test_handler_ask_and_health(capsys):
    event = {
        "requestContext": {"http": {"method": "POST"}},
        "rawPath": "/ask",
        "body": json.dumps({"question": "What is the minimum age to open a personal current account?"}),
    }
    resp = lambda_handler(event, None)
    assert resp["statusCode"] == 200
    assert "18" in json.loads(resp["body"])["answer"]

    log_line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert "_aws" in log_line and "question" not in log_line  # metrics yes, customer text no

    health = lambda_handler({"requestContext": {"http": {"method": "GET"}}, "rawPath": "/health"}, None)
    assert json.loads(health["body"])["status"] == "ok"


def test_handler_rejects_bad_body():
    resp = lambda_handler({"requestContext": {"http": {"method": "POST"}}, "body": "not json"}, None)
    assert resp["statusCode"] == 400
