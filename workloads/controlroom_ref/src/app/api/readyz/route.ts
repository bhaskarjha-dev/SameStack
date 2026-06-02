import { NextResponse } from "next/server";
import { citerightUrl, dutyboundUrl } from "@/lib/upstream";

export async function GET() {
  const checks = await Promise.allSettled([
    fetch(`${citerightUrl()}/healthz`, { signal: AbortSignal.timeout(2000) }),
    fetch(`${dutyboundUrl()}/healthz`, { signal: AbortSignal.timeout(2000) }),
  ]);
  const citerightOk = checks[0].status === "fulfilled" && checks[0].value.ok;
  const dutyboundOk = checks[1].status === "fulfilled" && checks[1].value.ok;
  const ready = citerightOk && dutyboundOk;
  return NextResponse.json(
    {
      status: ready ? "ready" : "degraded",
      upstream: { citeright: citerightOk, dutybound: dutyboundOk },
    },
    { status: ready ? 200 : 503 },
  );
}
