"""Demo de consola del hito de la etapa 3: un bug claro termina etiquetado pasando por la aprobación.

Recorre el flujo completo con el servicio real (SQLite, registry, policy, trazas):
traer issues → correr el agente sobre uno → mostrar la propuesta → preguntar al maintainer
→ aplicar solo si aprueba.

- GitHub: siempre el FakeIssueTracker (el cliente real es de la etapa 4). Nada sale a la red.
- Agente: con USE_REAL_GEMINI=0 (por defecto) usa el guion del hito (solo #28); con
  USE_REAL_GEMINI=1 decide Gemini (usa la key del .env; lo corre Nico).

Uso (desde la raíz del repo):
    python scripts/demo_hito.py            # pregunta antes de aplicar
    python scripts/demo_hito.py --yes      # aprueba sin preguntar
    USE_REAL_GEMINI=1 python scripts/demo_hito.py --issue 28
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from triage_agent.agent.decide import build_gemini_decider  # noqa: E402
from triage_agent.agent.fake_decider import ScriptedDecider, complete_bug_script  # noqa: E402
from triage_agent.domain import ProposalStatus as S  # noqa: E402
from triage_agent.integrations.fake import FakeIssueTracker  # noqa: E402
from triage_agent.integrations.seed_data import seed_numbers  # noqa: E402
from triage_agent.memory.db import connect  # noqa: E402
from triage_agent.memory.repository import TriageRepository  # noqa: E402
from triage_agent.runtime.traces import JsonlTraceStore  # noqa: E402
from triage_agent.service import TriageService  # noqa: E402
from triage_agent.settings import Settings  # noqa: E402

TRACES = ROOT / "artifacts" / "demo_hito_traces.jsonl"


def title(text: str) -> None:
    print(f"\n── {text} " + "─" * max(0, 68 - len(text)))


def short(value, limit: int = 70) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--issue", type=int, default=seed_numbers()["N08"])
    parser.add_argument("--yes", action="store_true", help="Aprueba sin preguntar.")
    opts = parser.parse_args()

    settings = Settings.from_env(ROOT / ".env")
    if settings.use_real_github:
        print("Aviso: USE_REAL_GITHUB=1 se ignora en esta demo; se usa el fake.")

    if settings.use_real_gemini:
        mode = f"Gemini real ({settings.gemini_model})"

        def factory(prompt, declarations):
            return build_gemini_decider(settings.api_key_value(), settings.gemini_model, prompt, declarations)
    else:
        if opts.issue != seed_numbers()["N08"]:
            sys.exit("En modo fake solo hay guion para #28. Usá USE_REAL_GEMINI=1 para otro issue.")
        mode = "fake (decider guionado)"

        def factory(prompt, declarations):
            return ScriptedDecider(complete_bug_script(opts.issue))

    tracker = FakeIssueTracker.from_seed()
    db_dir = tempfile.TemporaryDirectory(prefix="triage-demo-")
    repo = TriageRepository(connect(Path(db_dir.name) / "triage.sqlite"))
    traces = JsonlTraceStore(TRACES)
    service = TriageService(tracker, repo, factory, settings=settings, traces=traces)

    print(f"Agente: {mode} · GitHub: fake · Base: SQLite temporal")

    title("1. Traer issues nuevos")
    fetched = service.fetch_issues()
    for item in fetched:
        print(f"  #{item.issue_number:<3} {item.title}")
    target = next((f for f in fetched if f.issue_number == opts.issue), None)
    if target is None:
        sys.exit(f"#{opts.issue} no es un issue nuevo del sandbox.")

    title(f"2. El agente hace el triage de #{opts.issue}")
    result = service.process_issue(target.proposal_id)
    for event in traces.read_all():
        if event["run_id"] == result.run_id and event["event"] == "observation":
            payload = event["payload"]
            mark = "ok " if payload["observation"]["ok"] else "ERR"
            print(f"  [{mark}] {payload['tool']}({short(payload['arguments'])})")
    print(f"  stop_reason={result.stop_reason} · estado={result.status}")
    if result.stats:
        print(f"  modelo: {result.stats['model_calls']} llamadas, "
              f"{result.stats['input_tokens']}/{result.stats['output_tokens']} tokens")

    record = service.get_proposal(target.proposal_id)
    if record.status != S.PENDING_REVIEW:
        title("Resultado")
        print(f"  El agente no dejó una propuesta para aprobar (estado {record.status}).")
        if record.escalation_reason:
            print(f"  Escalado: {record.escalation_reason} — {record.rationale}")
        if record.error:
            print(f"  Error: {record.error}")
        print(f"  Escrituras en el tracker: {tracker.writes}")
        return 0

    title(f"3. Propuesta #{record.id} — pendiente de revisión")
    proposal = record.to_proposal()
    print(f"  tipo:       {proposal.issue_type}")
    print(f"  etiquetas:  {', '.join(proposal.labels)}")
    print(f"  comentario: {proposal.comment or '(ninguno)'}")
    print(f"  cerrar:     {'sí, duplicado de #' + str(proposal.duplicate_of) if proposal.close else 'no'}")
    print(f"  confianza:  {proposal.confidence:.2f}")
    print("  justificación:")
    print(textwrap.indent(textwrap.fill(proposal.rationale, 66), "    "))
    print(f"\n  Escrituras en el tracker hasta ahora: {tracker.writes}")

    title("4. Revisión del maintainer")
    if opts.yes:
        answer = "s"
        print("  ¿Aprobar y aplicar? [s/N] s (--yes)")
    else:
        answer = input("  ¿Aprobar y aplicar? [s/N] ").strip().lower()
    if answer not in {"s", "si", "sí", "y", "yes"}:
        print(f"  No se aprobó. La propuesta queda en {service.get_proposal(record.id).status}.")
        print(f"  Escrituras en el tracker: {tracker.writes}")
        return 0

    applied = service.approve(record.id)
    title("5. Aplicado")
    print(f"  estado={applied.status} · pasos={applied.done}")
    if applied.error:
        print(f"  error: {applied.error}")
    issue = tracker.get_issue(opts.issue)
    print(f"  #{issue.number} ahora tiene: {', '.join(issue.labels)}")
    print(f"  Escrituras en el tracker: {tracker.writes}")
    print(f"\nTrazas: {TRACES.relative_to(ROOT)} (run_id {result.run_id})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
