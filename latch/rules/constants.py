"""Version stamps and the legal-review sentinel."""

from typing import Final

import latch

# Marks any legal value (a constant or a citation) nobody has checked yet.
PENDING_LEGAL_REVIEW: Final = "PENDING_LEGAL_REVIEW"
CERTIFIED: Final = "certified"

# Bump when the behaviour of that module changes; it's recorded on every Determination.
EXPR_VERSION: Final = "1"
# 2: total_security, advance_rent, increase_interval_months, increase_notice_days (D32).
DERIVE_VERSION: Final = "2"
ENGINE_VERSION: Final = f"{latch.__version__}+expr{EXPR_VERSION}+derive{DERIVE_VERSION}"
