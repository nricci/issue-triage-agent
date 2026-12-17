"""UI del maintainer (Streamlit): issues nuevos y bandeja de revisión.

Habla solo con la API por HTTP (`API_URL`); no importa nada de `triage_agent` (capas de
CLAUDE.md: ui → api → service). Para levantarla, con la API corriendo:

    API_URL=http://localhost:8000 streamlit run ui/app.py

Dos páginas:
- **Issues nuevos**: traer del tracker y correr el agente sobre cada uno.
- **Bandeja del maintainer**: propuestas para revisar (aprobar, editar con nota, rechazar con
  nota), escalados, aplicaciones fallidas (reintentar) y resueltos.

El contenido del issue y lo que el agente derivó de él se muestran como texto plano
(`st.text`), nunca como Markdown: es dato de un tercero.

Streamlit vuelve a correr este script entero en cada clic. Por eso después de una acción el
resultado se guarda en `st.session_state["flash"]` y se pide `st.rerun()`: el mensaje se
muestra en la corrida siguiente, con los datos ya actualizados.
"""
from __future__ import annotations

import os

import httpx
import streamlit as st

API_URL = os.environ.get("API_URL", "http://localhost:8000")
# Procesar espera al agente: con Gemini real son varios segundos por issue.
TIMEOUT_S = float(os.environ.get("API_TIMEOUT_SECONDS", "120"))

ISSUE_TYPES = ["bug", "question", "feature", "unclear"]
PAGES = ["Issues nuevos", "Bandeja del maintainer"]

STATUS_TEXT = {
    "pending_review": "quedó para revisar",
    "escalated": "se escaló al maintainer",
    "failed": "falló",
    "applied": "se aplicó en el tracker",
    "apply_failed": "falló al aplicar",
    "rejected": "se rechazó",
}


# --- Cliente HTTP --------------------------------------------------------------------------


class ApiError(Exception):
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self.body = body
        detail = body.get("detail", body)
        if isinstance(detail, list):  # 422 de FastAPI por un body inválido
            detail = "; ".join(f"{'.'.join(map(str, e.get('loc', [])))}: {e.get('msg')}" for e in detail)
        super().__init__(f"{status_code}: {detail}")


class TriageApi:
    """Un método por endpoint de `api/main.py`."""

    def __init__(self, http: httpx.Client):
        self._http = http

    def _call(self, method: str, path: str, **kwargs):
        response = self._http.request(method, path, **kwargs)
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = {"detail": response.text}
            raise ApiError(response.status_code, body)
        return response.json()

    def health(self) -> dict:
        return self._call("GET", "/health")

    def fetch(self) -> list[dict]:
        return self._call("POST", "/issues/fetch")

    def labels(self) -> list[str]:
        return [label["name"] for label in self._call("GET", "/labels")]

    def proposals(self, *statuses: str) -> list[dict]:
        return self._call("GET", "/proposals", params=[("status", s) for s in statuses])

    def process(self, proposal_id: int) -> dict:
        return self._call("POST", f"/proposals/{proposal_id}/process")

    def approve(self, proposal_id: int) -> dict:
        return self._call("POST", f"/proposals/{proposal_id}/approve")

    def edit(self, proposal_id: int, changes: dict, note: str) -> dict:
        return self._call("POST", f"/proposals/{proposal_id}/edit", json={**changes, "note": note})

    def reject(self, proposal_id: int, note: str) -> dict:
        return self._call("POST", f"/proposals/{proposal_id}/reject", json={"note": note})

    def retry(self, proposal_id: int) -> dict:
        return self._call("POST", f"/proposals/{proposal_id}/retry")


def get_api() -> TriageApi:
    # Los tests ponen en session_state un TestClient de FastAPI (es un httpx.Client).
    if "http" not in st.session_state:
        st.session_state["http"] = httpx.Client(base_url=API_URL, timeout=TIMEOUT_S)
    return TriageApi(st.session_state["http"])


# --- Helpers de UI -------------------------------------------------------------------------


def flash(kind: str, message: str) -> None:
    st.session_state["flash"] = (kind, message)


def show_flash() -> None:
    if "flash" in st.session_state:
        kind, message = st.session_state.pop("flash")
        getattr(st, kind)(message)


def act(action, success: str) -> None:
    """Corre una llamada a la API, deja el resultado como mensaje y vuelve a dibujar."""
    try:
        result = action()
    except ApiError as exc:
        extra = f" ({exc.body['error_type']})" if "error_type" in exc.body else ""
        flash("error", f"La API respondió {exc}{extra}")
    else:
        status = result.get("status") if isinstance(result, dict) else None
        if status in ("apply_failed", "failed"):
            flash("error", f"{success}: {STATUS_TEXT[status]}. {result.get('error') or ''}")
        elif status:
            flash("success", f"{success}: {STATUS_TEXT.get(status, status)}.")
        else:
            flash("success", success)
    st.rerun()


def plain(text: str) -> str:
    """Escapa Markdown para usar texto del issue en títulos y etiquetas de Streamlit."""
    for char in "\\`*_[]()#<>|~$":
        text = text.replace(char, "\\" + char)
    return text


def issue_header(record: dict) -> str:
    return f"#{record['issue_number']} · {plain(record.get('issue_title') or '(sin título)')}"


def show_proposal(record: dict) -> None:
    """Issue a la izquierda; lo que propone el agente a la derecha."""
    left, right = st.columns(2)
    with left:
        st.caption("Issue (texto del autor)")
        st.text(record.get("issue_body") or "")
    with right:
        st.caption(f"Propuesta {record['id']} · estado `{record['status']}`")
        if record.get("escalation_reason"):
            st.warning(f"Escalado: {record['escalation_reason']}")
        if record.get("issue_type"):
            st.markdown(f"**Tipo:** `{record['issue_type']}`")
            labels = " ".join(f"`{label}`" for label in record["labels"]) or "—"
            st.markdown(f"**Etiquetas:** {labels}")
            if record.get("close"):
                st.markdown(f"**Cerrar** como duplicado de #{record['duplicate_of']}")
            elif record.get("duplicate_of"):
                st.markdown(f"**Duplicado de** #{record['duplicate_of']} (sin cerrar)")
        if record.get("confidence") is not None:
            confidence = record["confidence"]
            st.progress(confidence, text=f"Confianza {confidence:.0%}")
            if confidence < 0.5:
                st.caption("Confianza baja: la regla es pedir aclaración al autor.")
        if record.get("rationale"):
            st.caption("Justificación del agente")
            st.text(record["rationale"])
        if record.get("issue_type"):
            st.caption("Comentario público que se publicaría")
            st.text(record.get("comment") or "(sin comentario)")
        if record.get("review_note"):
            st.caption("Nota del maintainer")
            st.text(record["review_note"])
        if record.get("error"):
            st.error(record["error"])
    show_candidates(record)


def show_candidates(record: dict) -> None:
    candidates = record.get("candidates") or []
    if not candidates:
        return
    st.caption("Posibles duplicados que vio el agente")
    for c in candidates:
        mark = " ← propuesto como duplicado" if c["number"] == record.get("duplicate_of") else ""
        labels = ", ".join(c["labels"]) or "sin etiquetas"
        st.markdown(f"- #{c['number']} · {plain(c['title'])} · {c['state']} · {plain(labels)}{mark}")


# --- Páginas -------------------------------------------------------------------------------


def page_new_issues(api: TriageApi) -> None:
    st.header("Issues nuevos")
    st.write("Abiertos, sin etiquetas y sin triage previo. El agente solo propone: nada se "
             "escribe en el tracker hasta que el maintainer aprueba.")
    if st.button("Traer issues nuevos", key="fetch", type="primary"):
        try:
            flash("success", f"Issues nuevos traídos: {len(api.fetch())}.")
        except ApiError as exc:
            flash("error", f"La API respondió {exc}")
        st.rerun()

    pending = api.proposals("fetched")
    if not pending:
        st.info("No hay issues esperando al agente. Traé issues nuevos.")
    else:
        if st.button(f"Procesar todos ({len(pending)})", key="process-all"):
            counts: dict[str, int] = {}
            with st.spinner("El agente está procesando…"):
                for record in pending:
                    try:
                        status = api.process(record["id"])["status"]
                    except ApiError:  # p. ej. otro clic ya lo procesó (409)
                        status = "error de la API"
                    counts[status] = counts.get(status, 0) + 1
            flash("success", "Procesados: " + ", ".join(f"{n} {s}" for s, n in counts.items()))
            st.rerun()
        for record in pending:
            header, button = st.columns([5, 1])
            header.markdown(issue_header(record))
            if button.button("Procesar", key=f"process-{record['id']}"):
                with st.spinner(f"El agente está procesando #{record['issue_number']}…"):
                    act(lambda: api.process(record["id"]), f"#{record['issue_number']}")

    failed = api.proposals("failed")
    if failed:
        st.subheader("Procesados con error")
        st.caption("Vuelven a aparecer al traer issues nuevos.")
        for record in failed:
            st.markdown(issue_header(record))
            st.text(record.get("error") or "")


def page_inbox(api: TriageApi) -> None:
    st.header("Bandeja del maintainer")
    pending = api.proposals("pending_review")
    escalated = api.proposals("escalated")
    apply_failed = api.proposals("apply_failed")
    resolved = api.proposals("applied", "rejected")
    tabs = st.tabs([
        f"Para revisar ({len(pending)})", f"Escalados ({len(escalated)})",
        f"Error al aplicar ({len(apply_failed)})", f"Resueltos ({len(resolved)})",
    ])

    with tabs[0]:
        if not pending:
            st.info("No hay propuestas para revisar.")
        labels = api.labels() if pending else []
        for record in pending:
            with st.container(border=True):
                st.subheader(issue_header(record))
                show_proposal(record)
                review_actions(api, record, labels)

    with tabs[1]:
        if not escalated:
            st.info("No hay issues escalados.")
        for record in escalated:
            with st.container(border=True):
                st.subheader(issue_header(record))
                st.caption("No se publicó nada. Se resuelve por un canal privado.")
                show_proposal(record)

    with tabs[2]:
        if not apply_failed:
            st.info("No hay aplicaciones fallidas.")
        for record in apply_failed:
            with st.container(border=True):
                st.subheader(issue_header(record))
                show_proposal(record)
                st.caption("Reintentar vuelve a aplicar todo: etiquetas y cierre son idempotentes "
                           "y el comentario no se repite si su marcador ya está en el issue.")
                if st.button("Reintentar", key=f"retry-{record['id']}", type="primary"):
                    act(lambda: api.retry(record["id"]), f"Reintento de #{record['issue_number']}")

    with tabs[3]:
        if not resolved:
            st.info("Todavía no hay propuestas resueltas.")
        for record in sorted(resolved, key=lambda r: r["id"], reverse=True):
            with st.expander(f"{issue_header(record)} — {record['status']}"):
                show_proposal(record)


def review_actions(api: TriageApi, record: dict, labels: list[str]) -> None:
    pid = record["id"]
    if st.button("Aprobar y aplicar", key=f"approve-{pid}", type="primary"):
        act(lambda: api.approve(pid), f"#{record['issue_number']}")

    with st.expander("Editar y aplicar"):
        with st.form(key=f"edit-{pid}"):
            issue_type = st.selectbox("Tipo", ISSUE_TYPES, index=ISSUE_TYPES.index(record["issue_type"]),
                                      key=f"edit-type-{pid}")
            new_labels = st.multiselect("Etiquetas", labels,
                                        default=[l for l in record["labels"] if l in labels],
                                        key=f"edit-labels-{pid}")
            comment = st.text_area("Comentario público (vacío = no comentar)",
                                   value=record.get("comment") or "", key=f"edit-comment-{pid}")
            duplicate_of = st.number_input("Duplicado de (0 = ninguno)", min_value=0, step=1,
                                           value=record.get("duplicate_of") or 0, key=f"edit-dup-{pid}")
            close = st.checkbox("Cerrar como duplicado", value=record.get("close", False),
                                key=f"edit-close-{pid}")
            note = st.text_area("Nota (obligatoria: por qué corregís)", key=f"edit-note-{pid}")
            if st.form_submit_button("Guardar cambios y aplicar", key=f"edit-submit-{pid}"):
                changes = edit_changes(record, issue_type=issue_type, labels=new_labels, comment=comment,
                                       duplicate_of=int(duplicate_of) or None, close=close)
                act(lambda: api.edit(pid, changes, note), f"#{record['issue_number']} editado")

    with st.expander("Rechazar"):
        with st.form(key=f"reject-{pid}"):
            note = st.text_area("Nota (obligatoria: por qué no sirve la propuesta)", key=f"reject-note-{pid}")
            if st.form_submit_button("Rechazar sin escribir en el tracker", key=f"reject-submit-{pid}"):
                act(lambda: api.reject(pid, note), f"#{record['issue_number']}")


def edit_changes(record: dict, **values) -> dict:
    """Solo los campos que el maintainer cambió (la API exige al menos uno)."""
    changes = {}
    for key, value in values.items():
        current = record.get(key)
        if key == "comment":
            current, value = current or "", value.strip()
        if value != current:
            changes[key] = value
    return changes


# --- Script --------------------------------------------------------------------------------


def main() -> None:
    st.set_page_config(page_title="Issue Triage Agent", layout="wide")
    api = get_api()
    st.sidebar.title("Issue Triage Agent")
    try:
        mode = api.health()["mode"]
    except (httpx.HTTPError, ApiError) as exc:
        st.error(f"No se pudo conectar con la API en {API_URL}: {exc}")
        st.stop()
    st.sidebar.caption(mode)
    page = st.sidebar.radio("Página", PAGES, key="page")
    show_flash()
    if page == PAGES[0]:
        page_new_issues(api)
    else:
        page_inbox(api)


main()
