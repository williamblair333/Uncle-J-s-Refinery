"""docker/llama-heretic/compose.yaml: Heretic's saved-prompt cache stays capped (12-27: it filled 8 GB and swap)."""
import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")
_COMPOSE = Path(__file__).resolve().parent.parent / "docker" / "llama-heretic" / "compose.yaml"


def _service():
    return yaml.safe_load(_COMPOSE.read_text(encoding="utf-8"))["services"]["llama-heretic"]


def _default(value):
    return re.fullmatch(r"\$\{\w+:-(\w+)\}", value).group(1)


def test_the_prompt_cache_has_a_cap_well_below_the_container_limit():
    service = _service()
    command = service["command"]
    cache_mb = int(_default(command[command.index("--cache-ram") + 1]))
    limit_mb = int(_default(service["mem_limit"]).removesuffix("g")) * 1024
    assert 0 < cache_mb <= limit_mb // 8


def test_the_container_gets_no_swap():
    service = _service()
    assert service["mem_limit"] == service["memswap_limit"]
