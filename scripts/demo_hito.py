"""Demo de consola del triage: un issue nuevo pasa por el agente y la aprobación del maintainer.

Recorre el flujo completo con el servicio armado por `wiring.build_app` (SQLite temporal,
registry, policy, trazas): traer issues → correr el agente sobre uno → mostrar la propuesta
→ preguntar al maintainer → aplicar solo si aprueba (y ofrecer reintentar si falla).

- GitHub: con USE_REAL_GITHUB=0 (por defecto) el fake en memoria; con 1, el sandbox real
  (escribe en GitHub al aprobar: lo corre Nico).
- Agente: con USE_REAL_GEMINI=0 (por defecto) los guiones del seed (#21–#30); con 1, Gemini.

Uso (desde la raíz del repo):
    python scripts/demo_hito.py                     # #28, pregunta antes de aplicar
    python scripts/demo_hito.py --issue 21 --yes    # duplicado, aprueba sin preguntar
    USE_REAL_GEMINI=1 python scripts/demo_hito.py --issue 28
    USE_REAL_GITHUB=1 python scripts/demo_hito.py --issue 28    # escribe en el sandbox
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

from triage_agent.domain import ProposalStatus as S  # noqa: E402
from triage_agent.integrations.seed_data import seed_numbers  # noqa: E402
from triage_agent.settings import Settings  # noqa: E402
from triage_agent.wiring import build_app  # noqa: E402

TRACES = ROOT / "artifacts" / "demo_hito_traces.jsonl"


def title(text: str) -> None:
    print(f"\n── {text} " + "─" * max(0, 68 - len(text)))


def short(value, limit: int = 70) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def writes_summary(app) -> str:
    """Escrituras hechas: el fake las registra; con GitHub real se muestra el issue."""
    writes = getattr(app.tracker, "writes", None)
    return str(writes) if writes is not None else "(GitHub real: ver el issue en el sandbox)"


def ask(question: str, auto_yes: bool) -> bool:
    if auto_yes:
        print(f"  {question} [s/N] s (--yes)")
        return True
    return input(f"  {question} [s/N] ").strip().lower() in {"s", "si", "sí", "y", "yes"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--issue", type=int, default=seed_numbers()["N08"])
    parser.add_argument("--yes", action="store_true", help="Aprueba sin preguntar.")
    opts = parser.parse_args()

    settings = Settings.from_env(ROOT / ".env")
    db_dir = tempfile.TemporaryDirectory(prefix="triage-demo-")
    app = build_app(settings, database_path=Path(db_dir.name) / "triage.sqlite", traces_path=TRACES)
    service, traces = app.service, app.traces
    print(f"{app.description} · Base: SQLite temporal")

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
        print(f"  Escrituras en el tracker: {writes_summary(app)}")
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
    print(f"\n  Escrituras en el tracker hasta ahora: {writes_summary(app)}")

    title("4. Revisión del maintainer")
    if settings.use_real_github:
        print(f"  Atención: aprobar escribe en GitHub ({settings.github_repo}).")
    if not ask("¿Aprobar y aplicar?", opts.yes):
        print(f"  No se aprobó. La propuesta queda en {service.get_proposal(record.id).status}.")
        print(f"  Escrituras en el tracker: {writes_summary(app)}")
        return 0

    applied = service.approve(record.id)
    while applied.status == S.APPLY_FAILED:
        print(f"  Falló la aplicación: {applied.error}")
        print(f"  pasos hechos={applied.done} (el reintento verifica el marcador antes de comentar)")
        if not ask("¿Reintentar?", False):
            break
        applied = service.retry_apply(record.id)

    title("5. Resultado de la aplicación")
    print(f"  estado={applied.status} · pasos={applied.done} · salteados={applied.skipped}")
    issue = app.tracker.get_issue(opts.issue)
    print(f"  #{issue.number} ({issue.state}) tiene: {', '.join(issue.labels)} · "
          f"{len(issue.comments)} comentario(s)")
    print(f"  Escrituras en el tracker: {writes_summary(app)}")
    print(f"\nTrazas: {TRACES.relative_to(ROOT)} (run_id {result.run_id})")
    app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
