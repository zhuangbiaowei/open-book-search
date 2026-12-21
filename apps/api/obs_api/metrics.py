"""进程内 Prometheus 指标（/metrics 以文本格式暴露，version 0.0.4）。

不引入 prometheus_client 依赖：实现最小可用的计数器 / 仪表 / 直方图，渲染为 Prometheus 文本格式。
多实例部署时各实例分别暴露（架构 §10.3）；后续可无缝替换为 prometheus_client。
"""

from __future__ import annotations

import threading
from typing import Any

DEFAULT_BUCKETS: tuple[float, ...] = (0.05, 0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 5.0, 10.0)

Labels = dict[str, str] | None


def _label_key(labels: Labels) -> tuple[tuple[str, str], ...]:
    if not labels:
        return ()
    return tuple(sorted((str(k), str(v)) for k, v in labels.items()))


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format_labels(key: tuple[tuple[str, str], ...], extra: tuple[tuple[str, str], ...] = ()) -> str:
    items = list(key) + list(extra)
    if not items:
        return ""
    return "{" + ",".join(f'{name}="{_escape(value)}"' for name, value in items) + "}"


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._meta: dict[str, tuple[str, str]] = {}  # name -> (help, type)
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._gauges: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._histograms: dict[
            tuple[str, tuple[tuple[str, str], ...]], dict[str, Any]
        ] = {}

    def describe(self, name: str, help_text: str, metric_type: str = "counter") -> None:
        self._meta[name] = (help_text, metric_type)

    def inc_counter(self, name: str, labels: Labels = None, amount: float = 1.0) -> None:
        key = (name, _label_key(labels))
        with self._lock:
            self._counters[key] = self._counters.get(key, 0.0) + float(amount)
            self._meta.setdefault(name, ("", "counter"))

    def set_gauge(self, name: str, value: float, labels: Labels = None) -> None:
        key = (name, _label_key(labels))
        with self._lock:
            self._gauges[key] = float(value)
            self._meta.setdefault(name, ("", "gauge"))

    def observe_histogram(
        self,
        name: str,
        value: float,
        labels: Labels = None,
        buckets: tuple[float, ...] = DEFAULT_BUCKETS,
    ) -> None:
        key = (name, _label_key(labels))
        with self._lock:
            entry = self._histograms.get(key)
            if entry is None:
                entry = {"buckets": buckets, "counts": [0] * len(buckets), "sum": 0.0, "count": 0}
                self._histograms[key] = entry
            for index, bound in enumerate(entry["buckets"]):
                if value <= bound:
                    entry["counts"][index] += 1
            entry["sum"] += float(value)
            entry["count"] += 1
            self._meta.setdefault(name, ("", "histogram"))

    def render(self) -> str:
        lines: list[str] = []
        with self._lock:
            names = sorted({key[0] for key in (*self._counters, *self._gauges, *self._histograms)})
            for name in names:
                help_text, metric_type = self._meta.get(name, ("", "untyped"))
                if help_text:
                    lines.append(f"# HELP {name} {help_text}")
                lines.append(f"# TYPE {name} {metric_type}")
                if metric_type == "histogram":
                    entries = sorted(
                        (key, entry)
                        for key, entry in self._histograms.items()
                        if key[0] == name
                    )
                    for (_, label_key), entry in entries:
                        for bound, count in zip(entry["buckets"], entry["counts"], strict=True):
                            lines.append(
                                f"{name}_bucket{_format_labels(label_key, (('le', f'{bound:g}'),))} {count}"
                            )
                        lines.append(
                            f"{name}_bucket{_format_labels(label_key, (('le', '+Inf'),))} {entry['count']}"
                        )
                        lines.append(f"{name}_sum{_format_labels(label_key)} {entry['sum']:.6f}")
                        lines.append(f"{name}_count{_format_labels(label_key)} {entry['count']}")
                    continue
                store = self._counters if metric_type == "counter" else self._gauges
                for (_, label_key), value in sorted(
                    ((key, value) for key, value in store.items() if key[0] == name),
                    key=lambda item: item[0][1],
                ):
                    lines.append(f"{name}{_format_labels(label_key)} {value:g}")
                if not any(
                    key[0] == name for key in (*self._counters, *self._gauges)
                ) and metric_type == "gauge":
                    lines.append(f"{name} 0")
        return "\n".join(lines) + "\n"

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "counters": {f"{k[0]}{dict(k[1])}": v for k, v in self._counters.items()},
                "gauges": {f"{k[0]}{dict(k[1])}": v for k, v in self._gauges.items()},
                "histograms": {f"{k[0]}{dict(k[1])}": v["count"] for k, v in self._histograms.items()},
            }
