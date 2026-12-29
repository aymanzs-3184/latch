"""Phase 0 stub rule engine: a Determination with zero results and zero flags."""

from collections.abc import Mapping, Sequence
from typing import ClassVar
from uuid import UUID

from latch.contracts import ClauseLabel, Determination, Fact, Mode, Timeline


class StubEngine:
    IS_STUB: ClassVar[bool] = True
    rule_pack_sha: str = "stub"
    engine_version: str = "0.0.0-stub"

    def determine(
        self,
        document_id: UUID,
        facts: Mapping[str, Fact],
        timeline: Timeline,
        labels: Sequence[ClauseLabel],
        *,
        mode: Mode = "production",
    ) -> Determination:
        return Determination(
            document_id=document_id,
            timeline=timeline,
            mode=mode,
            results=(),
            flags=(),
            rule_pack_sha=self.rule_pack_sha,
            engine_version=self.engine_version,
        )
