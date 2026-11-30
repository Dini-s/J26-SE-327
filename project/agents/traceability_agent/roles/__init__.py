"""The three working roles of the traceability agent, each with one job and a clear input and output.

* :class:`~agents.traceability_agent.roles.retriever.Retriever` (Stage 1, Find): shortlists code candidates per requirement.
* :class:`~agents.traceability_agent.roles.verifier.Verifier` (Stage 2, Verify): the LLM confirms or rejects each candidate.
* :class:`~agents.traceability_agent.roles.watcher.Watcher` (Stage 3, Watch): re-checks links when code or requirements change.

The coordinator, :class:`~agents.traceability_agent.agent.TraceabilityAgent`, runs the roles in order and keeps the
public methods the rest of the project already uses. Behaviour is unchanged by the split; only the code is organised.
"""
