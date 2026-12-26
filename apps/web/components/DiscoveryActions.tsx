"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

type ActionState = "idle" | "discovering" | "revalidating" | "done" | "error";

export function DiscoveryActions({ workId, hasEntries }: { workId: string; hasEntries: boolean }) {
  const router = useRouter();
  const [state, setState] = useState<ActionState>("idle");
  const [message, setMessage] = useState("");

  async function run(kind: "discover" | "revalidate") {
    setState(kind === "discover" ? "discovering" : "revalidating");
    setMessage("");
    try {
      const query = kind === "discover" ? "?force=true" : "";
      const response = await fetch(`/api/v1/works/${encodeURIComponent(workId)}/${kind}${query}`, {
        method: "POST",
      });
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        setState("error");
        setMessage(payload?.error?.message ?? "操作失败，请稍后重试");
        return;
      }
      if (kind === "discover") {
        const attached = Number(payload?.attached ?? 0);
        setMessage(
          attached > 0
            ? `已补全 ${attached} 条资源入口`
            : "本次未发现新的可用获取入口，可稍后重试或检查数据源状态",
        );
      } else {
        const stats = payload?.stats ?? {};
        setMessage(`已重新验证 ${Number(stats.checked ?? 0)} 个入口`);
      }
      setState("done");
      router.refresh();
    } catch {
      setState("error");
      setMessage("操作失败，请稍后重试");
    }
  }

  const busy = state === "discovering" || state === "revalidating";
  return (
    <div className="flex flex-wrap items-center gap-2">
      <button
        type="button"
        className="obs-btn-ghost px-3 py-1.5 text-xs"
        disabled={busy}
        onClick={() => run("discover")}
      >
        {state === "discovering" ? "正在发现渠道…" : hasEntries ? "重新发现获取渠道" : "查找可用获取渠道"}
      </button>
      {hasEntries && (
        <button
          type="button"
          className="obs-btn-ghost px-3 py-1.5 text-xs"
          disabled={busy}
          onClick={() => run("revalidate")}
        >
          {state === "revalidating" ? "正在验证…" : "重新验证入口"}
        </button>
      )}
      {message && (
        <span className={`text-xs ${state === "error" ? "text-rose-700" : "text-stone-500"}`}>
          {message}
        </span>
      )}
    </div>
  );
}
