"""Conexión SQLite y esquema: issues, propuestas con su estado, historial e intentos de escritura.

Una sola fila de `proposals` acompaña todo el triage de un issue, desde `fetched` hasta un
estado final (`applied`, `rejected`, `escalated` o `failed`). Los campos de la propuesta
quedan en NULL hasta que el agente llama a `propose_triage`.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from triage_agent.domain import ProposalStatus

# Estados en los que un issue todavía tiene un triage en curso. El índice único de abajo
# impide abrir dos triages a la vez para el mismo issue (por ejemplo, dos "traer issues").
ACTIVE_STATUSES: tuple[ProposalStatus, ...] = (
    ProposalStatus.FETCHED,
    ProposalStatus.PROCESSING,
    ProposalStatus.PENDING_REVIEW,
    ProposalStatus.APPROVED,
    ProposalStatus.APPLYING,
    ProposalStatus.APPLY_FAILED,
)


def _sql_list(values) -> str:
    return ", ".join(f"'{value}'" for value in values)


SCHEMA = f"""
CREATE TABLE IF NOT EXISTS issues (
    number      INTEGER PRIMARY KEY,
    title       TEXT NOT NULL,
    body        TEXT NOT NULL,
    author      TEXT NOT NULL,
    fetched_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS proposals (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_number       INTEGER NOT NULL REFERENCES issues(number),
    status             TEXT NOT NULL CHECK (status IN ({_sql_list(ProposalStatus)})),
    run_id             TEXT,
    issue_type         TEXT,
    labels             TEXT,     -- lista JSON
    comment            TEXT,
    close              INTEGER,  -- 0/1
    duplicate_of       INTEGER,
    confidence         REAL,
    rationale          TEXT,
    escalation_reason  TEXT,
    error              TEXT,
    review_note        TEXT,     -- nota del maintainer al editar o rechazar
    candidates         TEXT,     -- lista JSON de Candidate que vio el agente (para la bandeja)
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS one_active_proposal_per_issue
    ON proposals(issue_number)
    WHERE status IN ({_sql_list(ACTIVE_STATUSES)});

CREATE TABLE IF NOT EXISTS triage_history (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_number     INTEGER NOT NULL,
    issue_title      TEXT NOT NULL,
    proposed_labels  TEXT NOT NULL,  -- lista JSON
    final_labels     TEXT NOT NULL,  -- lista JSON
    note             TEXT NOT NULL,
    created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS apply_attempts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_id  INTEGER NOT NULL REFERENCES proposals(id),
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    ok           INTEGER,  -- NULL mientras está en curso
    error        TEXT
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    """Abre la base (la crea si no existe) y aplica el esquema.

    `check_same_thread=False` porque el `ToolRegistry` del curso ejecuta cada tool en un
    thread aparte (para poder cortarla por timeout). El acceso igual es secuencial: un run
    del agente llama a una tool por vez.
    """
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Agrega columnas nuevas a una base creada con un esquema anterior."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(proposals)")}
    if "review_note" not in columns:  # etapa 4
        conn.execute("ALTER TABLE proposals ADD COLUMN review_note TEXT")
    if "candidates" not in columns:  # etapa 5
        conn.execute("ALTER TABLE proposals ADD COLUMN candidates TEXT")
