import Link from "next/link";

import { SearchForm } from "@/components/SearchForm";

const EXAMPLES = [
  { label: "Pride and Prejudice", href: "/search?q=Pride+and+Prejudice" },
  { label: "9780141439518", href: "/search?q=9780141439518" },
  { label: "史记", href: "/search?q=%E5%8F%B2%E8%AE%B0" },
  { label: "Karl Popper", href: "/search?q=Karl+Popper" },
  { label: "免费下载的 Moby-Dick", href: "/search?q=Moby-Dick&access_type=free_download" },
];

export default function HomePage() {
  return (
    <div className="space-y-10">
      <section className="pt-6 text-center sm:pt-12">
        <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">
          找到任何一本书，找到合适的获取渠道
        </h1>
        <p className="mx-auto mt-3 max-w-2xl text-sm leading-relaxed text-stone-600 sm:text-base">
          OpenBookSearch 聚合公共版权书库、数字图书馆、开放获取平台与书目元数据。
          我们只索引元数据与获取入口，不托管、不分发电子书文件。
        </p>
      </section>

      <section className="mx-auto max-w-3xl">
        <SearchForm />
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-stone-500">
          <span>试试：</span>
          {EXAMPLES.map((example) => (
            <Link
              key={example.href}
              href={example.href}
              className="rounded-full border border-stone-200 bg-white px-3 py-1 transition hover:border-accent hover:text-accent"
            >
              {example.label}
            </Link>
          ))}
        </div>
      </section>

      <section className="mx-auto grid max-w-4xl gap-4 sm:grid-cols-3">
        <div className="obs-card p-5">
          <h2 className="text-sm font-semibold">一次搜索，多个来源</h2>
          <p className="mt-2 text-sm leading-relaxed text-stone-600">
            本地索引 + 实时联邦并行，单一来源失败不影响整体结果，并明确标注部分数据源不可用。
          </p>
        </div>
        <div className="obs-card p-5">
          <h2 className="text-sm font-semibold">获取方式透明</h2>
          <p className="mt-2 text-sm leading-relaxed text-stone-600">
            每个入口都标注免费下载、在线阅读、借阅、购买或仅书目信息，以及最近验证时间。
          </p>
        </div>
        <div className="obs-card p-5">
          <h2 className="text-sm font-semibold">同一著作一个结果</h2>
          <p className="mt-2 text-sm leading-relaxed text-stone-600">
            著作、版本、数字资源与获取入口分层建模，不同版本与入口在详情页展开。
          </p>
        </div>
      </section>
    </div>
  );
}
