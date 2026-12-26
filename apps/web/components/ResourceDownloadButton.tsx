"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

export type DownloadChoice = {
  resource_id: string;
  edition_title: string;
  edition_language: string | null;
  format: string;
  available: boolean;
  unavailable_reason?: string | null;
};

type Job = {
  job_id: string;
  status: string;
  phase?: string;
  path: string | null;
  error: string | null;
  downloaded_bytes?: number | null;
  total_bytes?: number | null;
  progress?: number | null;
  elapsed_seconds?: number | null;
  stalled_seconds?: number | null;
  stall_timeout_seconds?: number | null;
  cancel_available?: boolean;
  duplicate?: boolean;
};

function optionLabel(option: DownloadChoice): string {
  return option.format && option.format !== "unknown" ? option.format.toUpperCase() : "格式未知";
}

function formatBytes(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  if (value < 1024) return `${value} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let size = value / 1024;
  let index = 0;
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024;
    index += 1;
  }
  return `${size.toFixed(size >= 100 ? 0 : size >= 10 ? 1 : 2)} ${units[index]}`;
}

function phaseLabel(job: Job): string {
  if (job.phase === "queued") return "排队中…";
  if (job.phase === "resolving") return "解析种子信息…";
  if (job.phase === "verifying") return "校验文件 MD5…";
  if (job.phase === "completed") return "已完成";
  if (job.phase === "failed") return "下载失败";
  if (job.phase === "cancelled") return "已取消";
  return job.status === "done"
    ? "已完成"
    : job.status === "error"
      ? "下载失败"
      : job.status === "cancelled"
        ? "已取消"
        : "下载中…";
}

export function ResourceDownloadButton({ options }: { options: DownloadChoice[] }) {
  const available = useMemo(() => options.filter((option) => option.available), [options]);
  const firstAvailableId = available[0]?.resource_id ?? "";
  const [selectedId, setSelectedId] = useState(firstAvailableId);
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState("");
  const [cancelling, setCancelling] = useState(false);
  const activeJobRef = useRef<string | null>(null);

  const trackJob = useCallback(async (jobId: string) => {
    if (activeJobRef.current === jobId) return;
    activeJobRef.current = jobId;
    let current: Job | null = null;
    try {
      while (activeJobRef.current === jobId) {
        const poll = await fetch(`/api/v1/swarmholler/jobs/${encodeURIComponent(jobId)}`);
        if (!poll.ok) break;
        current = (await poll.json()) as Job;
        setJob(current);
        if (!["queued", "running"].includes(current.status)) break;
        await new Promise((resolve) => setTimeout(resolve, 1000));
      }
    } catch {
      // 网络中断时保留已有状态，下一次点击/刷新可恢复
    } finally {
      activeJobRef.current = null;
    }
  }, []);

  useEffect(() => {
    if (!available.some((option) => option.resource_id === selectedId)) {
      setSelectedId(firstAvailableId);
    }
  }, [available, selectedId, firstAvailableId]);

  useEffect(() => {
    if (!selectedId) return;
    let saved: string | null = null;
    try {
      saved = window.localStorage.getItem(`obs:download:${selectedId}`);
    } catch {
      saved = null;
    }
    if (!saved) {
      setJob(null);
      return;
    }
    let cancelled = false;
    fetch(`/api/v1/swarmholler/jobs/${encodeURIComponent(saved)}`)
      .then((response) => (response.ok ? response.json() : null))
      .then((payload: Job | null) => {
        if (cancelled || !payload) return;
        setJob(payload);
        if (["queued", "running"].includes(payload.status)) void trackJob(payload.job_id);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [selectedId, trackJob]);

  if (available.length === 0) return null;
  const selected = available.find((option) => option.resource_id === selectedId) ?? available[0];
  const busy = Boolean(job && ["queued", "running"].includes(job.status));
  const showSelector = options.length > 1;
  const stallThreshold = job?.stall_timeout_seconds ?? 180;
  const showCancel = Boolean(
    busy &&
      (job?.cancel_available ||
        (job?.stalled_seconds ?? 0) >= stallThreshold),
  );

  async function start() {
    setError("");
    try {
      const response = await fetch(
        `/api/v1/resources/${encodeURIComponent(selected.resource_id)}/download`,
        { method: "POST" },
      );
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        setError(payload?.error?.message ?? "启动下载失败");
        return;
      }
      const current = payload as Job;
      setJob(current);
      try {
        window.localStorage.setItem(`obs:download:${selected.resource_id}`, current.job_id);
      } catch {
        // 忽略本地存储不可用
      }
      if (["queued", "running"].includes(current.status)) {
        await trackJob(current.job_id);
      }
    } catch {
      setError("下载请求失败，请检查本机服务状态");
    }
  }

  async function cancel() {
    if (!job) return;
    setError("");
    setCancelling(true);
    try {
      const response = await fetch(
        `/api/v1/swarmholler/jobs/${encodeURIComponent(job.job_id)}/cancel`,
        { method: "POST" },
      );
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        setError(payload?.error?.message ?? "取消下载失败");
        return;
      }
      setJob(payload as Job);
    } catch {
      setError("取消下载失败，请检查本机服务状态");
    } finally {
      setCancelling(false);
    }
  }

  const bytesPercent =
    job?.downloaded_bytes !== null &&
    job?.downloaded_bytes !== undefined &&
    job?.total_bytes &&
    job.total_bytes > 0
      ? Math.round(Math.max(0, Math.min(1, job.downloaded_bytes / job.total_bytes)) * 100)
      : null;
  const percent =
    bytesPercent !== null
      ? bytesPercent
      : job?.progress !== null && job?.progress !== undefined
        ? Math.round(Math.max(0, Math.min(1, job.progress)) * 100)
        : null;

  return (
    <div
      className="inline-flex flex-col gap-1"
      data-selected-resource-id={selected.resource_id}
      data-download-options={options.length}
    >
      <div className="inline-flex flex-wrap items-center gap-2">
        {showSelector && (
          <select
            className="obs-input max-w-[160px] py-1 text-xs"
            value={selected.resource_id}
            disabled={busy}
            onChange={(event) => {
              if (!available.some((option) => option.resource_id === event.target.value)) return;
              setSelectedId(event.target.value);
              setError("");
            }}
            aria-label="选择下载版本"
          >
            {options.map((option) => (
              <option
                key={option.resource_id}
                value={option.resource_id}
                disabled={!option.available}
              >
                {optionLabel(option)}
                {!option.available
                  ? `（暂不可下载${option.unavailable_reason ? `：${option.unavailable_reason}` : ""}）`
                  : ""}
              </option>
            ))}
          </select>
        )}
        {busy ? (
          <span className="text-xs text-stone-600">
            {phaseLabel(job!)} {percent !== null ? `${percent}%` : ""}
          </span>
        ) : (
          <button type="button" className="obs-btn px-3 py-1.5 text-xs" onClick={start}>
            {job?.status === "error"
              ? "重试下载"
              : job?.status === "cancelled"
                ? "重新下载"
                : "下载"}
          </button>
        )}
        {showCancel && (
          <button
            type="button"
            className="obs-btn-ghost px-3 py-1.5 text-xs text-rose-700"
            onClick={cancel}
            disabled={cancelling}
          >
            {cancelling ? "取消中…" : "取消"}
          </button>
        )}
        {job?.status === "done" && (
          <span className="text-xs text-emerald-700">
            已下载并校验{job.path ? `：${job.path}` : ""}
          </span>
        )}
        {job?.status === "cancelled" && (
          <span className="text-xs text-stone-500">已取消下载</span>
        )}
        {job?.status === "error" && (
          <span className="text-xs text-rose-700" title={job.error ?? ""}>
            下载失败：{(job.error ?? "未知错误").slice(0, 160)}
          </span>
        )}
        {error && <span className="text-xs text-rose-700">{error}</span>}
      </div>

      {busy && (
        <div className="min-w-[220px] space-y-1">
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-stone-200">
            <div
              className={`h-full rounded-full bg-accent transition-all ${
                percent === null ? "w-1/3 animate-pulse" : ""
              }`}
              style={percent === null ? undefined : { width: `${percent}%` }}
            />
          </div>
          <div className="flex flex-wrap items-center gap-x-2 text-[11px] text-stone-500">
            <span>{phaseLabel(job!)}</span>
            <span>
              已下载 {formatBytes(job?.downloaded_bytes)}
              {job?.total_bytes ? ` / ${formatBytes(job.total_bytes)}` : ""}
            </span>
            {percent !== null && <span>{percent}%</span>}
            {job?.elapsed_seconds !== null && job?.elapsed_seconds !== undefined && (
              <span>已用时 {Math.round(job.elapsed_seconds)}s</span>
            )}
            {(job?.stalled_seconds ?? 0) >= 5 && (
              <span className="text-amber-700">
                已 {(job?.stalled_seconds ?? 0).toFixed(0)}s 无新数据
                {showCancel ? "，可继续等待或点击取消" : ""}
              </span>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
