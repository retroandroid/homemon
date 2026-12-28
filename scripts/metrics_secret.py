"""Create the ignored local Prometheus credential file from an exported environment."""

import hashlib
import os
from pathlib import Path

root = Path(".secrets")
root.mkdir(mode=0o700, exist_ok=True)
root.chmod(0o700)
path = root / "metrics-token"
path.write_text(
    hashlib.sha256(
        ("homemon-metrics-v1:" + os.environ["HOMEMON_ADMIN_TOKEN"]).encode()
    ).hexdigest()
)
# Parent is private on the host; file must be readable by the non-root container.
path.chmod(0o644)
