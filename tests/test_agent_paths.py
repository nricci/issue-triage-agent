"""Un test por recorrido, de punta a punta: fake tracker + SQLite + agente + servicio.

Etapa 3: el recorrido principal (hito). Los caminos alternativos se suman en la etapa 4.
"""
from triage_agent.agent.fake_decider import ScriptedDecider, complete_bug_script
from triage_agent.domain import ProposalStatus as S
from triage_agent.memory.db import connect
from triage_agent.memory.repository import TriageRepository
from triage_agent.runtime.traces import JsonlTraceStore
from triage_agent.service import TriageService
from triage_agent.tools.write_tools import proposal_marker


def _service(tracker, tmp_path, script):
    repo = TriageRepository(connect(tmp_path / "triage.sqlite"))
    traces = JsonlTraceStore(tmp_path / "traces.jsonl")
    service = TriageService(tracker, repo, lambda prompt, decls: ScriptedDecider(script), traces=traces)
    return service, repo, traces


def test_hito_complete_bug_is_labelled_only_after_approval(tracker, tmp_path, num):
    """#28 → propose_triage → pending_review → approve → applied, con las etiquetas en el tracker."""
    n = num["N08"]
    service, repo, traces = _service(tracker, tmp_path, complete_bug_script(n))

    fetched = {f.issue_number: f.proposal_id for f in service.fetch_issues()}
    pid = fetched[n]

    processed = service.process_issue(pid)
    assert processed.status == S.PENDING_REVIEW
    assert processed.tools[0] == "get_issue" and processed.tools[-1] == "propose_triage"
    # Hasta acá, el agente no escribió nada (regla 1).
    assert tracker.writes == []
    assert tracker.get_issue(n).labels == []
    assert [p.id for p in service.list_proposals(S.PENDING_REVIEW)] == [pid]

    applied = service.approve(pid)

    assert applied.status == S.APPLIED
    assert tracker.writes == [("add_labels", n, ["bug", "area:ui", "severity:high"])]
    assert tracker.get_issue(n).labels == ["bug", "area:ui", "severity:high"]
    assert tracker.get_issue(n).state == "open"  # un bug no se cierra
    assert repo.get_proposal(pid).status == S.APPLIED
    events = {e["event"] for e in traces.read_all()}
    assert {"run_start", "decision", "observation", "run_end", "apply"} <= events


def test_hito_without_approval_nothing_is_written(tracker, tmp_path, num):
    n = num["N08"]
    service, repo, _ = _service(tracker, tmp_path, complete_bug_script(n))
    pid = {f.issue_number: f.proposal_id for f in service.fetch_issues()}[n]
    service.process_issue(pid)

    assert repo.get_proposal(pid).status == S.PENDING_REVIEW
    assert tracker.writes == []
    assert tracker.calls["add_labels"] == tracker.calls["add_comment"] == tracker.calls["close_issue"] == 0


def test_hito_survives_a_restart_between_proposal_and_approval(tracker, tmp_path, num):
    """La propuesta queda en la base: otro proceso (p. ej. la API) puede aprobarla después."""
    n = num["N08"]
    service, _, _ = _service(tracker, tmp_path, complete_bug_script(n))
    pid = {f.issue_number: f.proposal_id for f in service.fetch_issues()}[n]
    service.process_issue(pid)

    restarted, _, _ = _service(tracker, tmp_path, [])
    assert restarted.approve(pid).status == S.APPLIED
    assert tracker.get_issue(n).labels == ["bug", "area:ui", "severity:high"]


def test_comment_marker_reaches_the_tracker(tracker, tmp_path, num):
    """Con comentario: el marcador oculto queda publicado (base de la idempotencia de la etapa 4)."""
    n = num["N02"]
    script = [
        ("get_issue", {"issue_number": n}),
        ("get_repo_labels", {}),
        ("propose_triage", {
            "issue_number": n, "issue_type": "bug", "labels": ["bug", "needs-info"],
            "comment": "¡Gracias por el reporte! ¿Qué versión usás y qué pasos seguiste?",
            "confidence": 0.85, "rationale": "Faltan versión y pasos.",
        }),
    ]
    service, _, _ = _service(tracker, tmp_path, script)
    pid = {f.issue_number: f.proposal_id for f in service.fetch_issues()}[n]
    service.process_issue(pid)
    service.approve(pid)
    comments = tracker.get_issue(n).comments
    assert len(comments) == 1 and comments[0].body.endswith(proposal_marker(pid))
