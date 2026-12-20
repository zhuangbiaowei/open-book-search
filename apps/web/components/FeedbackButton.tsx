"use client";

import { useState } from "react";

export function FeedbackButton({ targetUrl, workId }: { targetUrl: string; workId?: string }) {
  const [state, setState] = useState<"idle" | "sending" | "done" | "error">("idle");

  async function submit() {
    setState("sending");
    try {
      const response = await fetch("/api/v1/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          target_url: targetUrl,
          kind: "broken_link",
          note: "用户报告入口不可用（来自 Web UI）",
          work_id: workId ?? null,
        }),
      });
      setState(response.ok ? "done" : "error");
    } catch {
      setState("error");
    }
  }

  if (state === "done") {
    return <span className="text-xs text-emerald-700">已收到反馈，我们会复核该入口</span>;
  }
  return (
    <button
      type="button"
      onClick={submit}
      disabled={state === "sending"}
      className="text-xs text-stone-500 underline decoration-dotted hover:text-rose-700 disabled:opacity-50"
    >
      {state === "sending" ? "提交中…" : state === "error" ? "提交失败，重试" : "报告入口失效"}
    </button>
  );
}
