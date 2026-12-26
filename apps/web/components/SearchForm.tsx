import { ACCESS_TYPE_LABELS } from "@/lib/format";

type FormValues = Record<string, string | undefined>;

export function SearchForm({ values = {} }: { values?: FormValues }) {
  return (
    <form action="/search" method="get" className="obs-card space-y-3 p-4">
      <div className="flex gap-2">
        <input
          className="obs-input"
          name="q"
          defaultValue={values.q ?? ""}
          placeholder="书名 / 作者 / ISBN / 一句话描述…"
          aria-label="搜索图书"
          autoFocus
        />
        <button className="obs-btn shrink-0" type="submit">
          搜索
        </button>
      </div>
      <label className="flex items-center gap-2 text-xs text-stone-600">
        <input
          type="checkbox"
          name="downloadable"
          value="true"
          defaultChecked={values.downloadable === "true"}
        />
        仅显示可下载
      </label>
      <details className="text-sm text-stone-600">
        <summary className="cursor-pointer select-none hover:text-accent">高级筛选</summary>
        <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="block">
            <span>书名</span>
            <input className="obs-input mt-1" name="title" defaultValue={values.title ?? ""} />
          </label>
          <label className="block">
            <span>作者</span>
            <input className="obs-input mt-1" name="author" defaultValue={values.author ?? ""} />
          </label>
          <label className="block">
            <span>ISBN</span>
            <input className="obs-input mt-1" name="isbn" defaultValue={values.isbn ?? ""} />
          </label>
          <label className="block">
            <span>DOI</span>
            <input className="obs-input mt-1" name="doi" defaultValue={values.doi ?? ""} />
          </label>
          <label className="block">
            <span>出版社</span>
            <input className="obs-input mt-1" name="publisher" defaultValue={values.publisher ?? ""} />
          </label>
          <label className="block">
            <span>语言</span>
            <select className="obs-input mt-1" name="lang" defaultValue={values.lang ?? ""}>
              <option value="">不限</option>
              <option value="zh">中文</option>
              <option value="en">English</option>
              <option value="fr">Français</option>
              <option value="de">Deutsch</option>
              <option value="es">Español</option>
              <option value="ja">日本語</option>
              <option value="ru">Русский</option>
            </select>
          </label>
          <label className="block">
            <span>出版年份（起）</span>
            <input
              className="obs-input mt-1"
              name="year_from"
              inputMode="numeric"
              defaultValue={values.year_from ?? ""}
            />
          </label>
          <label className="block">
            <span>出版年份（止）</span>
            <input
              className="obs-input mt-1"
              name="year_to"
              inputMode="numeric"
              defaultValue={values.year_to ?? ""}
            />
          </label>
          <label className="block">
            <span>获取方式</span>
            <select className="obs-input mt-1" name="access_type" defaultValue={values.access_type ?? ""}>
              <option value="">不限</option>
              {Object.entries(ACCESS_TYPE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span>文件格式</span>
            <select className="obs-input mt-1" name="format" defaultValue={values.format ?? ""}>
              <option value="">不限</option>
              <option value="epub">EPUB</option>
              <option value="pdf">PDF</option>
              <option value="mobi">MOBI</option>
              <option value="txt">TXT</option>
              <option value="html">HTML</option>
            </select>
          </label>
          <label className="block">
            <span>排序</span>
            <select className="obs-input mt-1" name="sort" defaultValue={values.sort ?? "relevance"}>
              <option value="relevance">相关性</option>
              <option value="availability">获取便利性</option>
              <option value="year">出版年份</option>
            </select>
          </label>
        </div>
      </details>
    </form>
  );
}
