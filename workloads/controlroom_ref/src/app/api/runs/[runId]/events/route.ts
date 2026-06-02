import { buildUpstreamHeaders, dutyboundUrl } from "@/lib/upstream";

export async function GET(
  req: Request,
  context: { params: Promise<{ runId: string }> },
) {
  const { runId } = await context.params;
  const url = new URL(req.url);
  const after = url.searchParams.get("after") || "0";
  const tenant = url.searchParams.get("tenant") || "";
  const base = dutyboundUrl();
  const hdrs = await buildUpstreamHeaders(
    base,
    process.env.DUTYBOUND_IAP_AUDIENCE,
    tenant ? { "x-samestack-tenant": tenant } : {},
  );
  const upstream = await fetch(
    `${base}/v1/runs/${encodeURIComponent(runId)}/events?after=${encodeURIComponent(after)}`,
    { headers: hdrs },
  );
  return new Response(upstream.body, {
    status: upstream.status,
    headers: {
      "content-type": "text/event-stream",
      "cache-control": "no-cache",
    },
  });
}
