"""Fine-tuned encoder: MiniLM trained end to end with two heads (category, risk).

The plan's `ClauseModel` (docs/plans/classifier.md "Encoder"): a pretrained transformer,
mean-pooled, then a 7-way category head and a 1-way risk head. Unlike `embed.py`, every
encoder weight is updated during training, so the model learns lease language itself.

Data use (fixed before any test run):
- train on the training rows only;
- the validation rows pick the best epoch (macro-F1, patience 2) and the review threshold
  (lowest threshold with at most FALSE_FLAG_BUDGET false flags on validation);
- the test rows are only scored afterwards, by compare_zero_shot.

torch and transformers are imported only inside this module, which is imported lazily.
"""

import hashlib
import json
import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, Final

# CI's "types" job runs without torch/transformers (see .gitlab-ci.yml), so these ignores
# must hold whether or not they are installed; hence `unused-ignore` alongside.
import torch  # type: ignore[import-not-found, unused-ignore]
from torch import nn  # type: ignore[import-not-found, unused-ignore]
from transformers import (  # type: ignore[import-not-found, unused-ignore]
    AutoModel,
    AutoTokenizer,
)

from latch.contracts import Clause, ClauseCategory, ClauseLabel, Risk

from .dataset import ClauseRecord, normalise
from .metrics import category_report
from .threshold import choose_threshold

BACKBONE: Final = "sentence-transformers/all-MiniLM-L6-v2"
CATEGORIES: Final = list(ClauseCategory)
FALSE_FLAG_BUDGET: Final = 0.05  # chosen before the first test run (see classifier-results.md)
MAX_LEN: Final = 128
BATCH: Final = 16
EPOCHS: Final = 8
PATIENCE: Final = 2
LR: Final = 5e-5
WEIGHT_DECAY: Final = 0.01


class ClauseModel(nn.Module):  # type: ignore[misc, unused-ignore]  # nn is Any without torch
    """Encoder + mean pooling + category head + risk head."""

    def __init__(self, backbone: str = BACKBONE) -> None:
        super().__init__()
        self.enc = AutoModel.from_pretrained(backbone)
        hidden = int(self.enc.config.hidden_size)
        self.drop = nn.Dropout(0.1)
        self.cat = nn.Linear(hidden, len(CATEGORIES))
        self.risk = nn.Linear(hidden, 1)

    def forward(
        self, input_ids: torch.Tensor, attention_mask: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor]:
        out = self.enc(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
        # Mean of the token vectors, ignoring padding.
        mask = attention_mask.unsqueeze(-1).float()
        pooled = (out * mask).sum(1) / mask.sum(1).clamp(min=1.0)
        z = self.drop(pooled)
        return self.cat(z), self.risk(z).squeeze(-1)


@dataclass
class TrainResult:
    model: ClauseModel
    backbone: str
    threshold: float
    best_epoch: int
    val_macro_f1: float
    val_review_recall: float | None
    val_false_flag_rate: float | None


def _seed_everything(seed: int) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    torch.use_deterministic_algorithms(True, warn_only=True)


def load_tokenizer(name: str | Path) -> Any:  # noqa: ANN401 — transformers is untyped
    """The fast tokenizer for a backbone name or a saved bundle directory."""
    return AutoTokenizer.from_pretrained(name)  # type: ignore[no-untyped-call, unused-ignore]  # untyped lib


def _predict(
    model: ClauseModel,
    tokenizer: Any,  # noqa: ANN401 — transformers is untyped
    texts: Sequence[str],
) -> tuple[list[list[float]], list[float]]:
    """(category probabilities, P(review)) for each text, in order."""
    model.eval()
    cat_probs: list[list[float]] = []
    review: list[float] = []
    with torch.no_grad():
        for start in range(0, len(texts), BATCH):
            batch = tokenizer(
                list(texts[start : start + BATCH]),
                padding=True,
                truncation=True,
                max_length=MAX_LEN,
                return_tensors="pt",
            )
            cat_logits, risk_logit = model(batch["input_ids"], batch["attention_mask"])
            cat_probs += torch.softmax(cat_logits, dim=-1).tolist()
            review += torch.sigmoid(risk_logit).tolist()
    return cat_probs, review


def _one_epoch(
    model: ClauseModel,
    tokenizer: Any,  # noqa: ANN401 — transformers is untyped
    batches: list[list[int]],
    *,
    texts: list[str],
    targets: tuple[torch.Tensor, torch.Tensor],
    losses: tuple[nn.Module, nn.Module],
    steppers: tuple[torch.optim.Optimizer, torch.optim.lr_scheduler.LRScheduler],
) -> None:
    """One pass over the training batches: both losses added, one optimiser step each."""
    model.train()
    for idx in batches:
        batch = tokenizer(
            [texts[i] for i in idx],
            padding=True,
            truncation=True,
            max_length=MAX_LEN,
            return_tensors="pt",
        )
        cat_logits, risk_logit = model(batch["input_ids"], batch["attention_mask"])
        loss = losses[0](cat_logits, targets[0][idx]) + losses[1](risk_logit, targets[1][idx])
        steppers[0].zero_grad()
        loss.backward()
        steppers[0].step()
        steppers[1].step()


def _flag_rates(
    gold: Sequence[Risk], scores: Sequence[float], threshold: float
) -> tuple[float | None, float | None]:
    """(review recall, false-flag rate) at `threshold`."""
    flagged = [s >= threshold for s in scores]
    positives = sum(r is Risk.REVIEW for r in gold)
    negatives = len(gold) - positives
    tp = sum(f and r is Risk.REVIEW for f, r in zip(flagged, gold, strict=True))
    fp = sum(f and r is Risk.OK for f, r in zip(flagged, gold, strict=True))
    return (tp / positives if positives else None, fp / negatives if negatives else None)


def train(
    training: Sequence[ClauseRecord],
    validation: Sequence[ClauseRecord],
    seed: int,
    backbone: str = BACKBONE,
) -> TrainResult:
    """Fine-tune on `training`; choose the epoch and threshold on `validation`."""
    _seed_everything(seed)
    tokenizer = load_tokenizer(backbone)
    model = ClauseModel(backbone)

    texts = [normalise(r.text) for r in training]
    cat_targets = torch.tensor([CATEGORIES.index(r.category) for r in training])
    risk_targets = torch.tensor([1.0 if r.risk is Risk.REVIEW else 0.0 for r in training])

    # Class weights: rare categories and the rarer risk label count for more.
    counts = [max(int((cat_targets == i).sum()), 1) for i in range(len(CATEGORIES))]
    cat_weight = torch.tensor([len(training) / (len(CATEGORIES) * c) for c in counts])
    positives = max(float(risk_targets.sum()), 1.0)
    pos_weight = torch.tensor((len(training) - positives) / positives)
    cat_loss = nn.CrossEntropyLoss(weight=cat_weight)
    risk_loss = nn.BCEWithLogitsLoss(pos_weight=pos_weight)

    steps_per_epoch = math.ceil(len(training) / BATCH)
    optimiser = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=WEIGHT_DECAY)
    warmup = max(1, int(0.1 * steps_per_epoch * EPOCHS))
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimiser,
        lambda step: min((step + 1) / warmup, max(0.0, 1 - step / (steps_per_epoch * EPOCHS))),
    )

    val_texts = [normalise(r.text) for r in validation]
    val_gold = [r.category for r in validation]
    best_f1, best_epoch, best_state, waited = -1.0, 0, None, 0
    order = list(range(len(training)))
    shuffler = random.Random(seed)  # noqa: S311 — training-order shuffle, not security

    for epoch in range(1, EPOCHS + 1):
        shuffler.shuffle(order)
        batches = [order[i : i + BATCH] for i in range(0, len(order), BATCH)]
        _one_epoch(
            model,
            tokenizer,
            batches,
            texts=texts,
            targets=(cat_targets, risk_targets),
            losses=(cat_loss, risk_loss),
            steppers=(optimiser, schedule),
        )

        # Early stopping on validation macro-F1.
        cat_probs, _ = _predict(model, tokenizer, val_texts)
        predicted = [CATEGORIES[max(range(len(p)), key=p.__getitem__)] for p in cat_probs]
        f1 = category_report(val_gold, predicted)["macro_f1"]
        if f1 > best_f1:
            best_f1, best_epoch, waited = f1, epoch, 0
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        else:
            waited += 1
            if waited >= PATIENCE:
                break

    if best_state is not None:
        model.load_state_dict(best_state)
    _, val_review = _predict(model, tokenizer, val_texts)
    val_risk = [r.risk for r in validation]
    threshold = choose_threshold(val_risk, val_review, budget=FALSE_FLAG_BUDGET)
    recall, false_flags = _flag_rates(val_risk, val_review, threshold)
    return TrainResult(
        model=model,
        backbone=backbone,
        threshold=threshold,
        best_epoch=best_epoch,
        val_macro_f1=best_f1,
        val_review_recall=recall,
        val_false_flag_rate=false_flags,
    )


def save(result: TrainResult, out_dir: Path, seed: int, data_sha: str) -> str:
    """Write model.pt + metadata.json (+ tokenizer); return model.pt's sha256 to pin."""
    out_dir.mkdir(parents=True, exist_ok=True)
    torch.save(result.model.state_dict(), out_dir / "model.pt")
    load_tokenizer(result.backbone).save_pretrained(out_dir)
    sha = hashlib.sha256((out_dir / "model.pt").read_bytes()).hexdigest()
    metadata = {
        "backbone": result.backbone,
        "seed": seed,
        "threshold": result.threshold,
        "best_epoch": result.best_epoch,
        "val_macro_f1": result.val_macro_f1,
        "val_review_recall": result.val_review_recall,
        "val_false_flag_rate": result.val_false_flag_rate,
        "false_flag_budget": FALSE_FLAG_BUDGET,
        "data_sha256": data_sha,
        "model_sha256": sha,
        "categories": [c.value for c in CATEGORIES],
    }
    (out_dir / "metadata.json").write_text(json.dumps(metadata, indent=1) + "\n", "utf-8")
    return sha


class FinetunedClassifier:
    """ClauseClassifier backed by a saved fine-tuned bundle (sha-checked)."""

    IS_STUB: ClassVar[bool] = False

    def __init__(self, bundle: Path, expected_sha: str, threshold: float | None = None) -> None:
        metadata = json.loads((bundle / "metadata.json").read_text("utf-8"))
        weights = (bundle / "model.pt").read_bytes()
        if not expected_sha or hashlib.sha256(weights).hexdigest() != expected_sha:
            raise ValueError("fine-tuned model checksum mismatch")
        if metadata["categories"] != [c.value for c in CATEGORIES]:
            raise ValueError("fine-tuned model categories do not match the contract")
        self.model = ClauseModel(metadata["backbone"])
        self.model.load_state_dict(torch.load(bundle / "model.pt", weights_only=True))
        self.tokenizer = load_tokenizer(bundle)
        self.threshold = float(metadata["threshold"]) if threshold is None else threshold
        short = str(metadata["backbone"]).rsplit("/", maxsplit=1)[-1]
        self.model_id = f"ft-{short}-s{metadata['seed']}@{expected_sha[:12]}"

    def classify(self, clauses: Sequence[Clause]) -> list[ClauseLabel]:
        """One label per clause, in input order."""
        if not clauses:
            return []
        cat_probs, review = _predict(
            self.model, self.tokenizer, [normalise(c.text) for c in clauses]
        )
        labels = []
        for clause, probs, score in zip(clauses, cat_probs, review, strict=True):
            scores = {c: float(p) for c, p in zip(CATEGORIES, probs, strict=True)}
            labels.append(
                ClauseLabel(
                    clause_id=clause.clause_id,
                    category=max(CATEGORIES, key=lambda c: scores[c]),
                    risk=Risk.REVIEW if score >= self.threshold else Risk.OK,
                    category_scores=scores,
                    risk_score=min(max(float(score), 0.0), 1.0),
                    model_id=self.model_id,
                )
            )
        return labels
