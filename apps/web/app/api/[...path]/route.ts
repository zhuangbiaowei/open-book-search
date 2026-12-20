import { NextRequest } from "next/server";

// 运行时 API 代理：浏览器请求同源 /api/*，由 Next 服务端转发到 OBS API。
// 这样打包后的镜像无需在构建期固化 API 地址，也避免浏览器跨域问题。

function apiBase(): string {
  return (process.env.OBS_API_INTERNAL_URL || "http://localhost:8000").replace(/\/$/, "");
}

type Context = { params: Promise<{ path: string[] }> };

async function proxy(request: NextRequest, context: Context): Promise<Response> {
  const { path } = await context.params;
  const target = `${apiBase()}/api/${path.join("/")}${request.nextUrl.search}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  const apiKey = request.headers.get("x-api-key");
  if (apiKey) headers["X-API-Key"] = apiKey;
  const requestId = request.headers.get("x-request-id");
  if (requestId) headers["X-Request-ID"] = requestId;

  let body: string | undefined;
  if (request.method === "POST" || request.method === "PUT" || request.method === "PATCH") {
    body = await request.text();
    headers["Content-Type"] = request.headers.get("content-type") ?? "application/json";
  }

  try {
    const upstream = await fetch(target, {
      method: request.method,
      headers,
      body,
      cache: "no-store",
    });
    const payload = await upstream.arrayBuffer();
    const responseHeaders = new Headers();
    const contentType = upstream.headers.get("content-type");
    if (contentType) responseHeaders.set("content-type", contentType);
    const retryAfter = upstream.headers.get("retry-after");
    if (retryAfter) responseHeaders.set("retry-after", retryAfter);
    return new Response(payload, { status: upstream.status, headers: responseHeaders });
  } catch {
    return new Response(
      JSON.stringify({
        error: { code: "OBS-WEB-002", message: "API 服务暂不可用", details: {}, trace_id: null },
      }),
      { status: 502, headers: { "content-type": "application/json" } },
    );
  }
}

export const GET = proxy;
export const POST = proxy;
