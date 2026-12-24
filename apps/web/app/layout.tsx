import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "OpenBookSearch · 开放电子书搜索引擎",
  description: "面向全球电子书资源的开放式聚合搜索引擎：不托管文件，只聚合元数据与获取渠道。",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <body className="min-h-screen">
        <header className="border-b border-stone-200 bg-white/80 backdrop-blur">
          <div className="obs-container flex h-14 items-center justify-between">
            <Link href="/" className="flex items-center gap-2 font-semibold tracking-tight">
              <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-accent text-sm text-white">
                书
              </span>
              <span>OpenBookSearch</span>
            </Link>
            <nav className="flex items-center gap-4 text-sm text-stone-600">
              <Link href="/" className="hover:text-accent">
                搜索
              </Link>
              <Link href="/sources" className="hover:text-accent">
                数据源
              </Link>
              <a
                href={process.env.OBS_PUBLIC_API_DOCS_URL || "http://localhost:8000/api/docs"}
                target="_blank"
                rel="noreferrer"
                className="hover:text-accent"
              >
                API 文档
              </a>
            </nav>
          </div>
        </header>
        <main className="obs-container py-8">{children}</main>
        <footer className="mt-12 border-t border-stone-200 py-6 text-center text-xs leading-relaxed text-stone-500">
          <p>OpenBookSearch 只聚合图书元数据与获取入口，不存储、不分发电子书文件。</p>
          <p className="mt-1">
            所有获取方式均标注来源、权利状态与最近验证时间；未知状态一律标记为“权利状态尚未确认”。
          </p>
        </footer>
      </body>
    </html>
  );
}
