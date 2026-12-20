"""配置加载：ranking.yaml / resolve.yaml（纯 YAML，无框架依赖）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from obs_core.rank import RankingConfig
from obs_core.resolver import ResolveConfig


def load_yaml(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    if not file_path.exists():
        return {}
    with file_path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    return data if isinstance(data, dict) else {}


def load_ranking_config(path: str | Path) -> RankingConfig:
    return RankingConfig.from_dict(load_yaml(path))


def load_resolve_config(path: str | Path) -> ResolveConfig:
    data = load_yaml(path)
    # resolve.yaml 允许把规则写在 resolve 键下，也允许平铺
    if "resolve" in data and isinstance(data["resolve"], dict):
        data = data["resolve"]
    return ResolveConfig.from_dict(data)
