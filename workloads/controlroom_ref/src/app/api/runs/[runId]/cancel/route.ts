import { NextResponse } from "next/server";
import { buildUpstreamHeaders, dutyboundUrl } from "@/lib/upstream";

export async function POST(
  _req: Request,
  context: { params: Promise<{ runId: string }> },
) {
  const { runId } = await context.params;
  const base = dutyboundUrl();
  const hdrs = await buildUpstreamHeaders(
    base,
    process.env.DUTYBOUND_IAP_AUDIENCE,
  );
  const upstream = await fetch(
    `${base}/v1/runs/${encodeURIComponent(runId)}/cancel`,
    { method: "POST", headers: hdrs },
  );
  const data = await upstream.json();
  return NextResponse.json(data, { status: upstream.status });
}
