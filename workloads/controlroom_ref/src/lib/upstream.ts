import { headers } from "next/headers";

const FORWARD_HEADERS = [
  "authorization",
  "x-goog-iap-jwt-assertion",
  "x-amzn-oidc-data",
  "x-samestack-tenant",
  "x-samestack-sub",
  "x-samestack-scopes",
  "x-samestack-groups",
  "traceparent",
  "baggage",
];

export function citerightUrl(): string {
  return (process.env.CITERIGHT_URL || "http://127.0.0.1:8000").replace(
    /\/+$/,
    "",
  );
}

export function dutyboundUrl(): string {
  return (process.env.DUTYBOUND_URL || "http://127.0.0.1:8001").replace(
    /\/+$/,
    "",
  );
}

export async function gcpServiceAuthHeaders(
  targetUrl: string,
  explicitAudience?: string,
): Promise<Record<string, string>> {
  if (
    process.env.SAMESTACK_CLOUD !== "gcp" ||
    !targetUrl.startsWith("https://")
  ) {
    return {};
  }
  const preset = process.env.SAMESTACK_GCP_ID_TOKEN?.trim();
  if (preset) {
    return { authorization: `Bearer ${preset}` };
  }
  const audience = (explicitAudience || targetUrl).trim();
  if (!audience) {
    return {};
  }
  try {
    const metaUrl =
      "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity" +
      `?audience=${encodeURIComponent(audience)}&format=full`;
    const resp = await fetch(metaUrl, {
      headers: { "Metadata-Flavor": "Google" },
      signal: AbortSignal.timeout(2000),
    });
    if (resp.ok) {
      const token = (await resp.text()).trim();
      if (token) {
        return { authorization: `Bearer ${token}` };
      }
    }
  } catch {
    // Non-GCE/Cloud Run environments without metadata server fall back cleanly.
  }
  return {};
}

export async function buildForwardHeaders(
  extra: Record<string, string> = {},
): Promise<Record<string, string>> {
  const incoming = await headers();
  const out: Record<string, string> = {
    "content-type": "application/json",
  };
  for (const name of FORWARD_HEADERS) {
    const val = incoming.get(name);
    if (val) {
      out[name] = val;
    }
  }
  for (const [k, v] of Object.entries(extra)) {
    if (v) {
      out[k] = v;
    }
  }
  return out;
}

export async function buildUpstreamHeaders(
  targetUrl: string,
  audienceEnv?: string,
  extra: Record<string, string> = {},
): Promise<Record<string, string>> {
  const s2s = await gcpServiceAuthHeaders(targetUrl, audienceEnv);
  return buildForwardHeaders({ ...extra, ...s2s });
}
