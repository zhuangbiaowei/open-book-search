import { redirect } from "next/navigation";

type SP = Record<string, string | string[] | undefined>;

function pick(sp: SP, key: string): string {
  const value = sp[key];
  return (Array.isArray(value) ? value[0] : value) ?? "";
}

export default async function SwarmhollerRedirectPage({
  searchParams,
}: {
  searchParams: Promise<SP>;
}) {
  const sp = await searchParams;
  const params = new URLSearchParams();
  for (const key of ["q", "title", "author", "isbn", "doi"]) {
    const value = pick(sp, key);
    if (value) params.set(key, value);
  }
  const qs = params.toString();
  redirect(qs ? `/search?${qs}` : "/search");
}
