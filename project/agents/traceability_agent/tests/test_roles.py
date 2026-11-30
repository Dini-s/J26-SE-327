"""The three roles can be used on their own; the coordinator just runs them in order."""

from agents.traceability_agent.roles.retriever import Retriever
from agents.traceability_agent.roles.verifier import Verifier
from shared.schemas.traceability import Artifact


def art(i, kind, text):
    return Artifact(id=i, type=kind, text=text, project="p")


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)

    def verify_link(self, source, target):
        return self.replies.pop(0)


def test_retriever_keeps_the_best_top_k_per_requirement():
    reqs = [art("R1", "requirement", "send the invoice by email")]
    code = [art("C1", "code", "void sendInvoiceByEmail(Customer c)"), art("C2", "code", "int unrelated() { return 1; }"),
            art("C3", "code", "class Mailer { void sendEmail() {} }")]
    retriever = Retriever(embedder=None, retrieval="tfidf", chunk_size=None)
    got = retriever.find(reqs, code, top_k=1, threshold=float("-inf"))
    assert len(got) == 1 and got[0].target.id == "C1"


def test_verifier_keeps_only_confident_links_and_skips_malformed_replies():
    src = art("R1", "requirement", "send the invoice")
    tgt_a, tgt_b, tgt_c = art("C1", "code", "a"), art("C2", "code", "b"), art("C3", "code", "c")
    from agents.traceability_agent.retrieval import Candidate
    cands = [Candidate(src, tgt_a, 1.0), Candidate(src, tgt_b, 0.9), Candidate(src, tgt_c, 0.8)]
    llm = FakeLLM([
        {"is_linked": True, "confidence": 0.95, "reasoning": "yes"},
        {"is_linked": "maybe", "confidence": 0.9, "reasoning": "bad type"},   # malformed -> skipped
        {"is_linked": True, "confidence": 0.6, "reasoning": "weak"},          # below the threshold -> not kept
    ])
    latencies = []
    links = Verifier(llm, pass_threshold=0.7).verify(cands, latencies=latencies)
    assert [(l.source_id, l.target_id) for l in links] == [("R1", "C1")]
    assert len(latencies) == 3  # every candidate was asked, including the malformed and rejected ones
