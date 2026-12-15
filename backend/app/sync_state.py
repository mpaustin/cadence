"""Successful source imports. Never store samples, credentials, or workout names."""

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile


def fingerprint(*values: object) -> str:
    data = json.dumps(values, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


@lru_cache(maxsize=32)
def hosted_strava_cache(project: str, user_id: str, account_id: str) -> dict[str, str]:
    # A new serverless instance starts cold. Never depend on a cache hit for correctness.
    return {}


class WorkerState:
    def __init__(self, directory: Path, project: str, user_id: str):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / (fingerprint(project, user_id) + ".json")
        try:
            data = json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            data = {}
        self.garmin = data.get("garmin", {})
        self.strava = data.get("strava", {})
        self.last_scheduled = data.get("last_scheduled", 0)
        self.retry_after = data.get("retry_after", 0)

    def save(self) -> None:
        with NamedTemporaryFile("w", dir=self.path.parent, delete=False) as file:
            json.dump({"garmin": self.garmin, "strava": self.strava,
                       "last_scheduled": self.last_scheduled, "retry_after": self.retry_after}, file)
        Path(file.name).replace(self.path)
