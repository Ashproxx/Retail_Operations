"""Score the full authenticated supervisor path. Preserve predictions for independent review."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from app.api.schemas import Role
from app.specialists.routing import ORDER
from app.specialists.supervisor_contracts import Question
from tests.platform.phase6_lab import MODEL, lab
from tests.platform.phase6_questions import questions


def case_id(body, role):
    prompt = {k: v for k, v in body.items() if k != "session_id"}
    content = json.dumps([prompt, role.name], sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()[:16]


def cases():
    rows = questions()
    tasks = {case_id(body, role): (body, role, expected) for body, role, expected in rows.values()}
    if len(tasks) != 120 or len({body["message"].casefold() for body, _, _ in tasks.values()}) != 120:
        raise ValueError("Require 120 different questions.")
    return dict(sorted(tasks.items()))


def reviewer_cases(rows):
    """Accept a separate question bank without ingesting an answer key or reusing sessions."""
    if not isinstance(rows, list) or len(rows) != 120:
        raise ValueError("A reviewer bank must have 120 questions.")
    tasks, seen = {}, set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or set(row) != {"role", "question"}:
            raise ValueError("Supply only role and question. Keep labels separate.")
        body = row["question"]
        if not isinstance(body, dict) or {"session_id", "follow_up"} & body.keys():
            raise ValueError("Each routing question must start its own conversation.")
        role = Role(row["role"])
        question = Question.model_validate(body)
        normalized = " ".join(question.message.casefold().split())
        if not normalized or normalized in seen:
            raise ValueError("Questions must be distinct and nonempty.")
        seen.add(normalized)
        prompt = question.model_dump(exclude_none=True, exclude={"session_id", "follow_up"})
        key = case_id(prompt, role)
        tasks[key] = (dict(prompt, session_id=f"review-{index}"), role, None)
    return dict(sorted(tasks.items()))


def blind_rows(tasks):
    return [
        {
            "id": key,
            "role": role.name,
            "question": {k: v for k, v in body.items() if k != "session_id"},
            "label": "",
        }
        for key, (body, role, _) in tasks.items()
    ]


def canonical(label):
    if label in ("ambiguous", "unsupported", "denied"):
        return label
    agents = label.split("+")
    if not set(agents) <= set(ORDER) or len(set(agents)) != len(agents):
        raise ValueError("Use one or more unique specialists joined by +, ambiguous, unsupported or denied.")
    return "+".join(n for n in ORDER if n in agents)


def read_labels(rows, tasks):
    labels = {}
    for row in rows:
        key = row["id"]
        if key in labels or key not in tasks:
            raise ValueError("Unknown or duplicate question.")
        body, role, _ = tasks[key]
        if row["role"] != role.name or row["question"] != {
            k: v for k, v in body.items() if k != "session_id"
        }:
            raise ValueError("Reviewer question or role changed.")
        labels[key] = canonical(row["label"])
    if labels.keys() != tasks.keys():
        raise ValueError("Label every question exactly once.")
    return labels


def measures(tp, fp, fn):
    def ratio(n, d):
        return n / d if d else None

    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
    }


def reader_activity(labels, predictions):
    """Count successful top-level reader calls separately from denials and cache hits."""
    if any("steps" not in row for row in predictions.values()):
        return None  # Legacy predictions contain only the plan and final evidence.
    attempts, reads, unexpected, affected = Counter(), Counter(), Counter(), set()
    for key, row in predictions.items():
        wanted = set(labels[key].split("+"))
        for step in row["steps"]:
            attempts[step["status"]] += 1
            if step["cached"] or step["status"] not in {"success", "insufficient_data"}:
                continue
            name = step["agent"]
            reads[name] += 1
            if name not in wanted:
                unexpected[name] += 1
                affected.add(key)
    return {
        "step_status": attempts,
        "completed_uncached": reads,
        "outside_reference": unexpected,
        "affected_questions": sorted(affected),
        "outside_reference_rate": unexpected.total() / reads.total() if reads else None,
    }


def score(labels, predictions):
    if labels.keys() != predictions.keys() or not labels:
        raise ValueError("Predictions and labels do not cover the same questions.")
    matrix, groups, misses = {}, {}, {}
    counts = {agent: Counter() for agent in ORDER}
    for key, reference in labels.items():
        expected = "clarification" if reference in {"ambiguous", "unsupported"} else reference
        actual = predictions[key]["outcome"]
        group = "multi" if "+" in reference else reference
        groups.setdefault(group, Counter(total=0, correct=0)).update(total=1, correct=int(expected == actual))
        matrix.setdefault(expected, Counter())[actual] += 1
        if expected != actual:
            misses[key] = [expected, actual]
        for agent in ORDER:
            wanted, got = agent in expected.split("+"), agent in actual.split("+")
            if wanted or got:
                counts[agent]["tp" if wanted and got else "fn" if wanted else "fp"] += 1
    totals = sum(counts.values(), Counter())

    def metrics(c):
        return measures(c["tp"], c["fp"], c["fn"])

    return {
        "n": len(labels),
        "reader_activity": reader_activity(labels, predictions),
        "exact": len(labels) - len(misses),
        "exact_rate": 1 - len(misses) / len(labels),
        "micro": metrics(totals),
        "per_specialist": {k: metrics(v) for k, v in counts.items()},
        "by_group": groups,
        "confusion_expected_by_actual": matrix,
        "mismatches": misses,
        "routing": Counter(row["routing"] for row in predictions.values()),
        "status": Counter(row["status"] for row in predictions.values()),
    }


def collect(ask, tasks):
    predictions = {}
    for key, (body, role, _) in tasks.items():
        result = ask(body, role)
        if result.status in ("denied", "clarification", "unavailable"):
            if result.results or result.sources or result.claims:
                raise RuntimeError("Abstention exposed evidence.")
            outcome = result.status
        else:
            outcome = canonical("+".join(result.plan))
        predictions[key] = {
            "outcome": outcome,
            "routing": result.routing,
            "model": result.routing_model,
            "status": result.status,
            "steps": [s.model_dump(include={"agent", "status", "cached"}) for s in result.steps],
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "answer": result.answer,
            "evidence": {k: v.model_dump(mode="json") for k, v in result.results.items()},
        }
    return predictions


def packet(tasks, predictions):
    return [
        {
            **row,
            "answer": predictions[row["id"]]["answer"],
            "evidence": predictions[row["id"]]["evidence"],
            "grade": "",
            "reason": "",
        }
        for row in blind_rows(tasks)
    ]


def grades(rows, tasks, predictions):
    expected = {row["id"]: row for row in packet(tasks, predictions)}
    counts = Counter()
    for row in rows:
        ref = expected.pop(row["id"], None)
        if ref is None or any(row.get(k) != ref[k] for k in ("role", "question", "answer", "evidence")):
            raise ValueError("Missing, duplicated or changed answer review case.")
        if row["grade"] not in {"pass", "fail", "uncertain"} or not row["reason"].strip():
            raise ValueError("Each answer requires a grade and reason.")
        counts[row["grade"]] += 1
    if expected:
        raise ValueError("Incomplete answer review.")
    return counts


def review_summary(rows, tasks, predictions, second=None):
    """Optional binary dimensions supplement, but never replace, a reasoned grade."""
    report = {"grades": grades(rows, tasks, predictions)}
    for field in ("relevant", "complete"):
        if any(field in r for r in rows):
            if not all(type(r.get(field)) is bool for r in rows):
                raise ValueError(f"Every case needs a boolean {field} assessment.")
            report[field] = sum(r[field] for r in rows)
    if second is not None:
        other = review_summary(second, tasks, predictions)
        prior = {r["id"]: r for r in second}
        if other.keys() != report.keys():
            raise ValueError("Reviewers must grade the same dimensions.")
        report["second"] = other
        report["disagreements"] = {
            field: sorted(r["id"] for r in rows if r[field] != prior[r["id"]][field])
            for field in ("grade", "relevant", "complete")
            if field in rows[0]
        }
    return report


def write_new(path, rows):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(rows, stream, indent=2, ensure_ascii=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--ollama", action="store_true")
    action.add_argument("--rescore", action="store_true")
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--grades", type=Path)
    parser.add_argument("--second-grades", type=Path)
    parser.add_argument("--questions", type=Path, help="Optional fresh reviewer questions without labels")
    args = parser.parse_args()
    if args.second_grades and not args.grades:
        parser.error("--second-grades also requires --grades.")
    root = args.directory
    bank = root / "reviewer-questions.json"
    if args.questions and args.rescore:
        parser.error("Rescoring uses the questions frozen alongside the predictions.")
    if args.questions and (args.labels or args.grades):
        parser.error("Score external labels or grades only after freezing predictions with a separate run.")
    external = bool(args.questions or (args.rescore and bank.exists()))
    if external:
        rows = json.loads((args.questions or bank).read_text("utf-8-sig"))
        tasks = reviewer_cases(rows)
    else:
        tasks = cases()
    if args.rescore:
        predictions = json.loads((root / "predictions.json").read_text("utf-8"))
    else:
        root.mkdir(parents=True, exist_ok=False)
        if external:
            write_new(bank, rows)
        write_new(root / "blind.json", blind_rows(tasks))
        with lab(ollama=args.ollama) as (ask, _):
            predictions = collect(ask, tasks)
        write_new(root / "predictions.json", predictions)
        write_new(root / "answers.json", packet(tasks, predictions))
    if predictions.keys() != tasks.keys():
        raise ValueError("Frozen questions do not match the prediction set.")
    report = {
        "labels": "unscored, awaiting reviewer labels",
        "unit": "Full supervisor routing and refusal, not raw model accuracy or answer quality",
        "models": sorted({row["model"] for row in predictions.values() if row["model"]}),
        "n": len(tasks),
        "routing": Counter(row["routing"] for row in predictions.values()),
    }
    if args.labels:
        labels = read_labels(json.loads(args.labels.read_text("utf-8-sig")), tasks)
        report.update(score(labels, predictions), labels="supplied review, independence unverified")
    elif not external:
        labels = {key: canonical(value[2]) for key, value in tasks.items()}
        report.update(score(labels, predictions), labels="synthetic development expectations")
    if args.grades:
        review = review_summary(
            json.loads(args.grades.read_text("utf-8-sig")),
            tasks,
            predictions,
            json.loads(args.second_grades.read_text("utf-8-sig")) if args.second_grades else None,
        )
        report["answer_review"] = review.pop("grades")
        if review:
            report["quality"] = review
    if not args.rescore:
        write_new(root / "score.json", report)
    print(json.dumps(report, indent=2))
    if args.ollama and MODEL not in report["models"]:
        raise SystemExit("No real model responses. See recorded fallback counts.")


if __name__ == "__main__":
    main()
