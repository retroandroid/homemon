"""Replace template secrets in an existing .env; refuse to overwrite configured values."""

import os
import secrets
from pathlib import Path

path = Path(".env")
content = path.read_text()
for placeholder in [
    "REPLACE_WITH_RANDOM_HEX",
    "REPLACE_WITH_AT_LEAST_32_RANDOM_CHARACTERS",
]:
    while placeholder in content:
        content = content.replace(placeholder, secrets.token_hex(32), 1)
path.write_text(content)
os.chmod(path, 0o600)
