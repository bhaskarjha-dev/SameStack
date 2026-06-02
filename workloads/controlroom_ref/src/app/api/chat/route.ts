import { NextResponse } from "next/server";
import {
  buildUpstreamHeaders,
  citerightUrl,
  dutyboundUrl,
} from "@/lib/upstream";

const ALLOWED_TENANTS = new Set([
  "tenant_a",
  "tenant_b",
  "tenant_c",
  "tenant_d",
  "tenant_e",
]);

async function safeJson(resp: Response): Promise<unknown> {
  const txt = await resp.text();
  try {
    return JSON.parse(txt);
  } catch {
    return { detail: txt || `Upstream returned HTTP ${resp.status}` };
  }
}

export async function POST(req: Request) {
  const body = (await req.json()) as {
    mode?: "citeright" | "dutybound";
    question?: string;
    circular_ref?: string;
    as_of?: string;
    applies_to?: string;
    tenant_id?: string;
  };
  const tenantExtra: Record<string, string> =
    body.tenant_id && ALLOWED_TENANTS.has(body.tenant_id)
      ? { "x-samestack-tenant": body.tenant_id }
      : {};

  if (body.mode === "dutybound") {
    const base = dutyboundUrl();
    const hdrs = await buildUpstreamHeaders(
      base,
      process.env.DUTYBOUND_IAP_AUDIENCE,
      tenantExtra,
    );
    const resp = await fetch(`${base}/v1/runs`, {
      method: "POST",
      headers: hdrs,
      body: JSON.stringify({
        circular_ref: body.circular_ref || "RBI-DOR-2026-14",
        query:
          body.question || "RBI-DOR-2026-14 liquidity stress reporting KYC",
      }),
    });
    return NextResponse.json(await safeJson(resp), { status: resp.status });
  }

  const base = citerightUrl();
  const hdrs = await buildUpstreamHeaders(
    base,
    process.env.CITERIGHT_IAP_AUDIENCE,
    tenantExtra,
  );
  const resp = await fetch(`${base}/v1/answer`, {
    method: "POST",
    headers: hdrs,
    body: JSON.stringify({
      question: body.question || "",
      as_of: body.as_of,
      applies_to: body.applies_to,
      stream: false,
    }),
  });
  return NextResponse.json(await safeJson(resp), { status: resp.status });
}
