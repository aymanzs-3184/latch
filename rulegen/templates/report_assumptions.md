## Pinned assumptions (interpretive, not extracted)

These are choices the generator makes because no instrument makes them. Each one is in the
relevant template's `compute_note` and belongs in a legal review.

| Where | Assumption | Why it matters |
|---|---|---|
| `vic.bond.maximum` | A month's rent is `weekly x 52 / 12`, the method Consumer Affairs Victoria publishes. | The alternative (`weekly / 7 x 365 / 12`) gives 2694.05 on 620.00 against 2686.67 — a 7.38 divergence, larger than a rounding error and smaller than the 10.00 tolerance. |
| `vic.bond.maximum` | A 10.00 tolerance before a bond counts as excessive. | Engineering slack, not law: it absorbs the cent-level disagreement between conversion methods so a lawful bond is never flagged. |
| `vic.rent_increase.notice_period` | "At least N days notice" counts the day the increase takes effect and not the day of the notice. | s 44 does not say which end is counted; one day either way decides a breach. |
| `vic.rent_increase.frequency` | A calendar month clamps to month end (31 Jan + 1 month = 28/29 Feb). | The Interpretation of Legislation Act 1984 does not settle it. |
| `vic.bond.lodgement` | Business days skip weekends and Victorian public holidays from the pinned `holidays` library, counting from the day after payment. | A gazetted substitute day the library lacks would shift the deadline. |
| all | `weekly_rent` is derived at full precision and never rounded before use. | Rounding a derived weekly rent to cents and multiplying back by 52/12 makes a monthly lease's cap differ from its own printed rent. |
