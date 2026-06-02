import { NextResponse } from "next/server";
import { buildUpstreamHeaders, dutyboundUrl } from "@/lib/upstream";

export async function POST(
  req: Request,
  context: { params: Promise<{ approvalId: string }> },
) {
  const { approvalId } = await context.params;
  const body = await req.json();
  const base = dutyboundUrl();
  const hdrs = await buildUpstreamHeaders(
    base,
    process.env.DUTYBOUND_IAP_AUDIENCE,
  );
  const upstream = await fetch(
    `${base}/v1/approvals/${encodeURIComponent(approvalId)}/decide`,
    {
      method: "POST",
      headers: hdrs,
      body: JSON.stringify(body),
    },
  );
  const data = await upstream.json();
  return NextResponse.json(data, { status: upstream.status });
}
