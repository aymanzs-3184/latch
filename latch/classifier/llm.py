"""LLM clause classifier: one OpenAI call per lease tags every clause (mode=llm).

The model is a sensor: it gives each clause a category, says whether a renter should ask
about it (`review`) and, if so, why (a `ConcernCode`, contract 1.4.0). It never decides
legality; the prompt says so and the contract has no breach label for clauses anyway.

- One request per lease with every clause in it, strict JSON Structured Outputs.
- Answers are saved as cassettes keyed by (model, prompt version, clause texts), so a re-run
  is free and tests/CI never call the API (`offline=True` refuses to call it at all).
- If the call fails or the answer is unusable, the lease falls back to the keyword tagger,
  so a model outage never fails a job.
- Logs ids, counts and token usage only: never clause text.
"""

import hashlib
import json
import logging
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar, Final, Protocol

import httpx

from latch.contracts import Clause, ClauseCategory, ClauseLabel, ConcernCode, Risk

from .keywords import KeywordClassifier

log = logging.getLogger(__name__)

PROMPT_VERSION: Final = "classify_v2"
REVIEW_SCORE: Final = 0.9
OK_SCORE: Final = 0.1
NO_CONCERN: Final = "none"  # the schema's word for "no specific concern"

PROMPT: Final = """You label clauses from residential rental agreements (leases) for renters.

For EVERY clause, return its id, a category, a risk and a concern.

category - what the clause is mainly about:
- bond: amount, payment, lodgement, claims or deductions from the bond.
- rent_increase: when or how the rent can go up; notice of an increase.
- repairs: repairs, maintenance, damage, who fixes what and who pays.
- entry: the landlord/agent entering the premises; notice; inspections; access.
- fees: any charge other than rent and bond (cleaning, fees, water, call-outs, keys).
- break_lease: ending the agreement early or ending it by notice; reletting; break fees.
- other: anything else (house rules, pets, smoking, parking, rubbish, utilities, insurance,
  cameras, disputes, which law applies).
An early-leaving payment is break_lease; keeping or deducting bond is bond.

risk - is this clause worth a renter asking about BEFORE signing?
- review: an extra or unusual cost, a blanket deduction, entry without proper notice, the
  landlord deciding things at their discretion, a duty usually on the landlord moved to the
  renter, or a rule that limits normal living (visitors, parties, absences, insurance).
- ok: an ordinary, clear term most leases have, or one that only repeats the law.
These are ok, not review:
- entry with at least 24 hours' written notice for a stated reason (the usual Victorian rule);
- a line that only states the bond amount (a separate check compares it with the limit);
- a clause that only repeats what the law already says;
- a heading or label on its own, with no obligation in it.

concern - for a review clause, the ONE reason that fits best; for an ok clause, none:
- advance_rent: more than one rent period, or a large sum, due before moving in.
- extra_security: a deposit, "bond" or security amount on top of the bond.
- bond_non_refundable: all or part of the bond is not returned, whatever happens.
- bond_holdback: bond kept back, or deductions made, by default or at the landlord's choice.
- payment_method_fee: a fee to pay rent, or only one way to pay allowed.
- late_fee_penalty: a fee, interest or penalty for paying late.
- tribunal_costs: the renter pays the landlord's legal, tribunal or collection costs.
- compulsory_insurance: the renter must take out insurance.
- exit_cleaning: professional cleaning, carpet cleaning or fumigation required at the end.
- wear_charge: the renter pays for fair wear and tear or ageing.
- utility_charge: the renter pays the landlord's own costs (rates, owner's insurance,
  call-out fees, building charges) or utilities not metered to them.
- pet_deposit: an extra deposit or fee for a pet.
- repair_shift: repairs, maintenance or safety duties of the landlord moved to the renter.
- entry_without_notice: entry at any time, with little or no notice, or without a reason.
- inspection_frequency: inspections more often than usual.
- surveillance_privacy: cameras, monitoring or other limits on the renter's privacy.
- lockout: locks changed, belongings removed or the renter put out without an order.
- rights_waiver: the renter gives up a right: going to a tribunal (VCAT), complaining to a
  regulator (CAV), joining a claim, or any other right the law gives.
- termination_restriction: the renter cannot end the agreement, or ending it costs extra.
- rent_increase_term: the lease itself sets rent increases or their notice.
- governing_law: another state's or country's law, court or forum applies.
- pet_refusal: pets refused outright or refused without considering a request.
- occupant_restriction: limits on guests, visitors, children, curfews or absences.
- discrimination: a term that treats people differently for who they are (children,
  disability, family, religion, race and similar).
- none: worth asking about, but none of the above fits.

Never say whether a clause is legal or illegal. Only label it.
Leases are usually Victorian; a clause may still be from another Australian state or New
Zealand, and may say tenant or renter."""

SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["labels"],
    "properties": {
        "labels": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "category", "risk", "concern"],
                "properties": {
                    "id": {"type": "string"},
                    "category": {"type": "string", "enum": [c.value for c in ClauseCategory]},
                    "risk": {"type": "string", "enum": [r.value for r in Risk]},
                    "concern": {
                        "type": "string",
                        "enum": [*(c.value for c in ConcernCode), NO_CONCERN],
                    },
                },
            },
        }
    },
}


class ChatClient(Protocol):
    """Sends one Chat Completions body and returns the parsed JSON response."""

    def post(self, body: dict[str, Any]) -> dict[str, Any]: ...


class OpenAIChat:  # pragma: no cover — real network
    """Plain httpx Chat Completions client (same shape extraction uses)."""

    def __init__(self, api_key: str, base_url: str, timeout_s: float = 60.0) -> None:
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
        )

    def post(self, body: dict[str, Any]) -> dict[str, Any]:
        resp = self._http.post("/chat/completions", json=body)
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        return data


class NoCassette(Exception):
    """Offline and no saved answer for this request."""


class LlmClassifier:
    """ClauseClassifier backed by an OpenAI chat model, with cassettes and a keyword fallback."""

    IS_STUB: ClassVar[bool] = False

    def __init__(
        self,
        client: ChatClient | None,
        *,
        model: str,
        cassette_dir: Path | None = None,
        offline: bool = False,
        fallback: KeywordClassifier | None = None,
    ) -> None:
        if not model:
            raise ValueError("the llm classifier needs a pinned model id")
        self.client = client
        self.model = model
        self.cassette_dir = cassette_dir
        self.offline = offline
        self.fallback = fallback or KeywordClassifier()
        self.model_id = f"llm-{model}@{PROMPT_VERSION}"
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}

    # ---- the request ------------------------------------------------------------------

    def _body(self, clauses: Sequence[Clause]) -> dict[str, Any]:
        lines = [f"[{c.clause_id}] {c.text}" for c in clauses]
        return {
            "model": self.model,
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "clause_labels", "strict": True, "schema": SCHEMA},
            },
            "messages": [
                {"role": "system", "content": PROMPT},
                {"role": "user", "content": "Clauses:\n" + "\n".join(lines)},
            ],
        }

    def _cassette_path(self, clauses: Sequence[Clause]) -> Path | None:
        if self.cassette_dir is None:
            return None
        key = json.dumps(
            [self.model, PROMPT_VERSION, [[c.clause_id, c.text] for c in clauses]],
            ensure_ascii=False,
        )
        return self.cassette_dir / f"{hashlib.sha256(key.encode()).hexdigest()[:16]}.json"

    def _answer(self, clauses: Sequence[Clause]) -> dict[str, Any]:
        """The model's parsed JSON, from a cassette if one exists, else from the API."""
        path = self._cassette_path(clauses)
        if path is not None and path.is_file():
            saved: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            return saved
        if self.offline or self.client is None:
            raise NoCassette(path.name if path else "no cassette directory")

        started = time.monotonic()
        data = self.client.post(self._body(clauses))
        usage = data.get("usage") or {}
        self.usage["calls"] += 1
        self.usage["input_tokens"] += int(usage.get("prompt_tokens") or 0)
        self.usage["output_tokens"] += int(usage.get("completion_tokens") or 0)
        log.info(
            "classifier_llm_call",
            extra={
                "model_id": self.model,
                "clauses": len(clauses),
                "latency_ms": round((time.monotonic() - started) * 1000),
                "input_tokens": usage.get("prompt_tokens"),
                "output_tokens": usage.get("completion_tokens"),
            },
        )
        answer = _parse(data)
        if path is not None and answer:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(answer, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return answer

    # ---- ClauseClassifier ---------------------------------------------------------------

    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]:
        """One label per clause, in input order. Falls back to keywords if the model fails."""
        if not clauses:
            return []
        try:
            answer = self._answer(clauses)
        except (NoCassette, httpx.HTTPError, ValueError, TypeError, OSError) as e:
            log.warning("classifier_llm_fallback", extra={"reason": type(e).__name__})
            return self.fallback.classify(clauses)

        # Index the model's labels by clause id; anything missing or invalid -> keywords.
        by_id = _index_labels(answer, {c.clause_id for c in clauses})
        if not by_id:
            log.warning("classifier_llm_incomplete", extra={"clauses": len(clauses)})
            return self.fallback.classify(clauses)

        labels = []
        for clause in clauses:
            category, risk, concern = by_id[clause.clause_id]
            labels.append(
                ClauseLabel(
                    clause_id=clause.clause_id,
                    category=category,
                    risk=risk,
                    category_scores={c: (1.0 if c is category else 0.0) for c in ClauseCategory},
                    risk_score=REVIEW_SCORE if risk is Risk.REVIEW else OK_SCORE,
                    model_id=self.model_id,
                    concern=concern,
                )
            )
        return labels


def _index_labels(
    answer: dict[str, Any], expected: set[str]
) -> dict[str, tuple[ClauseCategory, Risk, ConcernCode | None]]:
    """Accept exactly one valid label per requested id; reject ambiguous responses.

    The concern is softer than category and risk: a missing, unknown or "none" concern, or a
    concern on an ok clause, just becomes None (the report then uses the category's text).
    """
    if not isinstance(answer, dict) or not isinstance(answer.get("labels"), list):
        return {}
    by_id: dict[str, tuple[ClauseCategory, Risk, ConcernCode | None]] = {}
    for item in answer["labels"]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            return {}
        key = item["id"]
        if key not in expected or key in by_id:
            return {}
        try:
            category, risk = ClauseCategory(item["category"]), Risk(item["risk"])
        except (KeyError, ValueError, TypeError):
            return {}
        concern = _concern(item.get("concern")) if risk is Risk.REVIEW else None
        by_id[key] = (category, risk, concern)
    return by_id if set(by_id) == expected else {}


def _concern(value: object) -> ConcernCode | None:
    """The concern code, or None for "none", a missing value or a word outside the list."""
    if not isinstance(value, str):
        return None
    try:
        return ConcernCode(value)
    except ValueError:
        return None


def _parse(data: dict[str, Any]) -> dict[str, Any]:
    """The structured object, or {} on refusal, truncation or malformed JSON."""
    try:
        choice = data["choices"][0]
        message = choice["message"]
    except (KeyError, IndexError, TypeError):
        return {}
    if not isinstance(message, dict):
        return {}
    if message.get("refusal") or choice.get("finish_reason") != "stop":
        return {}
    try:
        out = json.loads(message.get("content") or "")
    except json.JSONDecodeError:
        return {}
    return out if isinstance(out, dict) else {}
