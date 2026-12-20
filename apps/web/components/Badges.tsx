import { ACCESS_TYPE_STYLES, STATUS_LABELS, STATUS_STYLES, accessLabel } from "@/lib/format";

export function AccessBadge({ type, count }: { type: string; count?: number }) {
  return (
    <span className={`obs-badge ${ACCESS_TYPE_STYLES[type] ?? "border-stone-200 bg-stone-100 text-stone-600"}`}>
      {accessLabel(type)}
      {typeof count === "number" && count > 0 ? ` ×${count}` : ""}
    </span>
  );
}

export function StatusBadge({ status }: { status: string }) {
  return (
    <span className={`obs-badge ${STATUS_STYLES[status] ?? "border-stone-200 bg-stone-50 text-stone-500"}`}>
      {STATUS_LABELS[status] ?? status}
    </span>
  );
}
