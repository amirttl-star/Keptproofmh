import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent / "helpers"))


@pytest.fixture
def repo(tmp_path):
    """A private copy of the demo content, so tests can change inputs without touching the repo."""
    for name in ("suites", "policies", "rubrics", "registry", "fixtures", "examples"):
        shutil.copytree(ROOT / name, tmp_path / name)
    return tmp_path


def write_config(repo: Path, name: str, targets: list[dict], suite: str = "terms", **extra) -> Path:
    import yaml

    cfg = {
        "schema_version": "0.1", "suite": f"../suites/{suite}", "requirements": "../policies/demo/requirements.yaml",
        "release_policy": "../policies/demo/release.yaml", "rubrics": "../rubrics/demo",
        "judge": {"kind": "reference", "ratings": "../rubrics/demo/reference_ratings.yaml"},
        "clock": "simulated", "turn_delay_seconds": 10, "report_languages": ["he", "en"],
        "allow_unapproved_inputs": True, "targets": targets,
    }
    cfg.update(extra)
    path = repo / "fixtures" / f"{name}.yaml"
    path.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path
