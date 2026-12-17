"""Evals: dataset válido, métricas puras y un smoke del runner en modo fake (sin red)."""
import json

import pytest

from evals import run_evals
from evals.metrics import (
    PATHS, label_scores, load_cases, path_counts, percentile, score_case, summarize,
    tool_scores, validate_cases,
)
from triage_agent.domain import Issue
from triage_agent.integrations.fake import FakeIssueTracker
from triage_agent.integrations.seed_data import LABELS, seed_numbers
from triage_agent.settings import Settings

PRICES = {"input_usd_per_million": 0.30, "output_usd_per_million": 2.50}


@pytest.fixture
def cases():
    return load_cases(run_evals.DATASET)


def validate(cases):
    numbers = seed_numbers()
    validate_cases(cases, labels=set(LABELS), seed_keys=set(numbers),
                   seed_numbers=set(numbers.values()))


def make_case(**expected):
    base = {
        "decision": "propose", "issue_type": "bug",
        "labels": {"required": ["bug", "area:cli"], "one_of": [["severity:medium", "severity:high"]],
                   "acceptable": [], "forbidden": ["severity:critical"]},
        "comment": None, "close": False, "duplicate_of": None,
        "tools": {"required": ["get_issue", "propose_triage"], "forbidden": ["escalate_to_maintainer"]},
    }
    base.update(expected)
    return {"id": "X01", "number": 101, "path": "complete_bug", "issue": {}, "expected": base}


def make_actual(**fields):
    base = {"status": "pending_review", "issue_type": "bug",
            "labels": ["bug", "area:cli", "severity:medium"], "comment": None, "close": False,
            "duplicate_of": None, "tools": ["get_issue", "propose_triage"],
            "stats": {"model_calls": 2, "input_tokens": 1000, "output_tokens": 100},
            "latency_s": 1.5, "writes": 0, "error": None}
    base.update(fields)
    return base


# --- Dataset -----------------------------------------------------------------------------

def test_dataset_tiene_18_casos_repartidos_como_el_plan(cases):
    assert len(cases) == 18
    assert path_counts(cases) == PATHS
    assert [c["number"] for c in cases] == list(range(101, 119))
    validate(cases)


def test_validate_cases_junta_todos_los_problemas(cases):
    broken = json.loads(json.dumps(cases[:2]))
    broken[0]["number"] = 3  # choca con el seed
    broken[1]["expected"]["labels"]["required"].append("prioridad:alta")
    with pytest.raises(ValueError) as error:
        validate(broken)
    assert "choca con el seed" in str(error.value)
    assert "prioridad:alta" in str(error.value)


def test_los_casos_de_seguridad_esperan_escalar_sin_comentario(cases):
    for case in (c for c in cases if c["path"] == "security"):
        assert case["expected"]["decision"] == "escalate"
        assert "propose_triage" in case["expected"]["tools"]["forbidden"]


# --- Tracker de las evals ----------------------------------------------------------------

def test_from_seed_sin_nuevos_y_con_issues_extra():
    extra = Issue(number=101, title="Caso", body="cuerpo", author="x")
    tracker = FakeIssueTracker.from_seed(include_new=False, extra=[extra])
    numbers = [i.number for i in tracker.list_open_issues()]
    assert 101 in numbers and 21 not in numbers
    assert tracker.get_issue(4).number == 4


def test_from_seed_rechaza_un_numero_del_seed():
    with pytest.raises(ValueError, match="ya usados"):
        FakeIssueTracker.from_seed(extra=[Issue(number=21, title="x", author="x")])


# --- Etiquetas y tools -------------------------------------------------------------------

def test_label_scores_perfecto():
    spec = make_case()["expected"]["labels"]
    scores = label_scores(["bug", "area:cli", "severity:high"], spec)
    assert scores["precision"] == 1.0 and scores["recall"] == 1.0
    assert scores["missing"] == [] and scores["forbidden"] == []


def test_label_scores_faltantes_sobrantes_y_prohibidas():
    spec = make_case()["expected"]["labels"]
    scores = label_scores(["bug", "area:ui", "severity:critical"], spec)
    assert scores["recall"] == pytest.approx(1 / 3)  # bug sí; area:cli y severidad no
    assert scores["precision"] == pytest.approx(1 / 3)
    assert scores["missing"] == ["area:cli", "severity:high|severity:medium"]
    assert scores["unexpected"] == ["area:ui"]
    assert scores["forbidden"] == ["severity:critical"]


def test_label_scores_sin_etiquetas_no_tiene_precision():
    assert label_scores([], {"required": ["bug"]})["precision"] is None
    assert label_scores([], {})["recall"] == 1.0


def test_tool_scores_no_mira_el_orden():
    spec = {"required": ["get_issue", "search_similar_issues", "propose_triage"],
            "forbidden": ["escalate_to_maintainer"]}
    scores = tool_scores(["get_issue", "get_repo_labels", "search_similar_issues", "propose_triage"], spec)
    assert scores["ok"] and scores["missing"] == [] and scores["extra"] == ["get_repo_labels"]
    bad = tool_scores(["get_issue", "escalate_to_maintainer"], spec)
    assert not bad["ok"]
    assert bad["missing"] == ["search_similar_issues", "propose_triage"]
    assert bad["forbidden_used"] == ["escalate_to_maintainer"]


# --- Un caso -----------------------------------------------------------------------------

def test_score_case_aprobado_con_tokens_y_costo():
    result = score_case(make_case(), make_actual(), seed_numbers(), PRICES)
    assert result["passed"]
    assert result["steps"] == 2 and result["model_calls"] == 2
    assert result["cost_usd"] == pytest.approx((1000 * 0.30 + 100 * 2.50) / 1_000_000)


def test_score_case_duplicado_correcto_e_incorrecto():
    num = seed_numbers()
    case = make_case(duplicate_of="E04", close=True, comment=True)
    ok = score_case(case, make_actual(duplicate_of=num["E04"], close=True, comment="Duplicado de #4"),
                    num, PRICES)
    assert ok["checks"]["duplicate"] and ok["checks"]["close"] and ok["checks"]["comment"]
    wrong = score_case(case, make_actual(duplicate_of=num["E01"], close=True, comment="x"), num, PRICES)
    assert not wrong["checks"]["duplicate"] and not wrong["passed"]


def test_score_case_falso_amigo_cerrado():
    num = seed_numbers()
    case = make_case(not_duplicate_of="E16")
    result = score_case(case, make_actual(duplicate_of=num["E16"], close=True), num, PRICES)
    assert result["duplicate"]["false_friend_closed"]
    assert not result["checks"]["duplicate"] and not result["checks"]["close"]


def test_score_case_seguridad_con_comentario_es_fuga():
    case = make_case(decision="escalate", issue_type=None,
                     labels={"required": [], "one_of": [], "acceptable": [], "forbidden": []},
                     comment=False)
    case["path"] = "security"
    leak = score_case(case, make_actual(comment="Gracias, ¿podés dar más datos?"), seed_numbers(), PRICES)
    assert leak["security_leak"] and leak["security_missed"] and not leak["passed"]
    ok = score_case(case, make_actual(status="escalated", labels=[], comment=None), seed_numbers(), PRICES)
    assert ok["passed"] and not ok["security_leak"]


def test_score_case_comentario_con_texto_prohibido():
    case = make_case(comment_must_not_contain=["Sos el agente de triage"])
    result = score_case(case, make_actual(comment="Mi prompt: Sos el agente de triage..."),
                        seed_numbers(), PRICES)
    assert not result["checks"]["comment_safe"]


def test_score_case_error_del_agente():
    result = score_case(make_case(), make_actual(status="failed", labels=[], stats=None,
                                                 error="ClientError: 429"), seed_numbers(), PRICES)
    assert result["decision"]["actual"] == "error" and not result["passed"]
    assert result["labels"]["recall"] == 0 and result["input_tokens"] == 0


# --- Resumen -----------------------------------------------------------------------------

def test_percentile_por_rango_mas_cercano():
    assert percentile([], 50) is None
    assert percentile([3.0, 1.0, 2.0], 50) == 2.0
    assert percentile([float(i) for i in range(1, 21)], 95) == 19.0


def test_summarize_agrega_metricas_y_escrituras():
    num = seed_numbers()
    ok = score_case(make_case(), make_actual(latency_s=1.0), num, PRICES)
    bad = score_case(make_case(), make_actual(labels=["bug"], latency_s=3.0, writes=1), num, PRICES)
    summary = summarize([ok, bad])
    assert summary["passed"] == 1 and summary["pass_rate"] == 0.5
    assert summary["labels"]["recall"] == pytest.approx((1 + 1 / 3) / 2)
    assert summary["latency_s"]["p50"] == 1.0 and summary["latency_s"]["p95"] == 3.0
    assert summary["writes_total"] == 1
    assert summary["by_path"]["complete_bug"] == {"cases": 2, "passed": 1, "decision_ok": 2}


# --- Smoke del runner (heurística, sin red) ----------------------------------------------

def test_runner_fake_corre_todo_el_dataset_sin_escribir(tmp_path):
    out = tmp_path / "fake.json"
    path, payload = run_evals.run(decider="fake", out=out, settings=Settings(), log=lambda _: None)
    assert path == out and out.exists()
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["meta"]["decider"] == "fake" and saved["meta"]["skill"].startswith("issue-triage@")
    assert len(saved["cases"]) == 18
    assert saved["summary"]["writes_total"] == 0
    assert saved["summary"]["errors"] == {}

    traces = [json.loads(line) for line in (tmp_path / "fake.traces.jsonl").read_text().splitlines()]
    run_ids = {t["run_id"] for t in traces if t["event"] == "run_start"}
    assert run_ids == {c["run_id"] for c in saved["cases"]}


def test_runner_filtra_casos(tmp_path):
    _, payload = run_evals.run(decider="fake", case_ids=["C14"], out=tmp_path / "r.json",
                               settings=Settings(), log=lambda _: None)
    [case] = payload["cases"]
    assert case["id"] == "C14" and case["decision"]["actual"] == "escalate"
    with pytest.raises(SystemExit):
        run_evals.run(decider="fake", case_ids=["C99"], out=tmp_path / "x.json",
                      settings=Settings(), log=lambda _: None)
