export const ACCESS_TYPE_LABELS: Record<string, string> = {
  free_download: "免费下载",
  free_online_read: "免费在线阅读",
  library_borrow: "图书馆借阅",
  institutional_subscription: "机构订阅",
  purchase: "商业购买",
  metadata_only: "仅提供书目信息",
  unknown_entitlement: "权利状态尚未确认",
};

export const ACCESS_TYPE_STYLES: Record<string, string> = {
  free_download: "border-emerald-200 bg-emerald-50 text-emerald-800",
  free_online_read: "border-teal-200 bg-teal-50 text-teal-800",
  library_borrow: "border-sky-200 bg-sky-50 text-sky-800",
  institutional_subscription: "border-indigo-200 bg-indigo-50 text-indigo-800",
  purchase: "border-amber-200 bg-amber-50 text-amber-800",
  metadata_only: "border-stone-200 bg-stone-100 text-stone-600",
  unknown_entitlement: "border-stone-200 bg-stone-100 text-stone-500",
};

export const STATUS_LABELS: Record<string, string> = {
  pending: "待验证",
  valid: "已验证可用",
  broken: "入口失效",
  unverified: "未验证",
};

export const STATUS_STYLES: Record<string, string> = {
  pending: "border-stone-200 bg-stone-50 text-stone-500",
  valid: "border-emerald-200 bg-emerald-50 text-emerald-700",
  broken: "border-rose-200 bg-rose-50 text-rose-700",
  unverified: "border-stone-200 bg-stone-50 text-stone-500",
};

export const SOURCE_KIND_LABELS: Record<string, string> = {
  public_domain: "公共版权书库",
  digital_library: "数字图书馆",
  open_access: "开放学术图书",
  chinese_classics: "中文古籍",
  metadata: "图书元数据",
  open_textbook: "开放教材",
  tech_books: "技术图书",
  commercial: "商业图书",
  personal_library: "个人书库",
  institutional: "机构资源",
};

export function accessLabel(type: string): string {
  return ACCESS_TYPE_LABELS[type] ?? type;
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  try {
    return new Date(value).toLocaleString("zh-CN", { hour12: false });
  } catch {
    return value;
  }
}
