import { z } from "zod";

export const RunStateSchema = z.enum([
  "created",
  "running",
  "awaiting_approval",
  "completed",
  "failed",
  "cancelled",
  "rejected",
]);

export const ReasonCodeSchema = z.enum([
  "budget_steps_exceeded",
  "budget_tokens_exceeded",
  "budget_time_exceeded",
  "budget_cost_exceeded",
  "guardrail_blocked",
  "approval_rejected",
  "approval_expired",
  "unauthorized_approval_attempt",
  "tool_error",
  "schema_validation_failed",
  "cancelled_by_caller",
]);

const BaseEnvelope = z.object({
  run_id: z.string().min(1),
  seq: z.number().int().min(1),
  timestamp: z.string().min(1),
  trace_id: z.string().min(1),
});

export const RunEventSchema = z.discriminatedUnion("type", [
  BaseEnvelope.extend({
    type: z.literal("run.started"),
    payload: z.object({
      tenant_id: z.string(),
      initiator_sub: z.string(),
      trigger_kind: z.string(),
      trigger_ref: z.string(),
      snapshot_tag: z.string(),
      assurance_enabled: z.boolean(),
    }),
  }),
  BaseEnvelope.extend({
    type: z.literal("run.resumed"),
    payload: z.object({
      from_checkpoint_id: z.string(),
      worker_id: z.string(),
      lease_epoch: z.number().int().min(1),
      reason: z.string(),
    }),
  }),
  BaseEnvelope.extend({
    type: z.literal("text.delta"),
    payload: z.object({
      node: z.string(),
      delta: z.string(),
    }),
  }),
  BaseEnvelope.extend({
    type: z.literal("tool_call.started"),
    payload: z.object({
      call_id: z.string(),
      server: z.string(),
      tool_name: z.string(),
      redacted_args: z.record(z.string(), z.unknown()),
    }),
  }),
  BaseEnvelope.extend({
    type: z.literal("tool_call.finished"),
    payload: z.object({
      call_id: z.string(),
      server: z.string(),
      tool_name: z.string(),
      redacted_args: z.record(z.string(), z.unknown()),
      result_summary: z.string(),
      duration_ms: z.number().min(0),
      status: z.enum(["ok", "error"]),
      idempotency_key: z.string().nullable().optional(),
      approval_id: z.string().nullable().optional(),
    }),
  }),
  BaseEnvelope.extend({
    type: z.literal("approval.requested"),
    payload: z.object({
      approval_id: z.string(),
      action_hash: z.string().regex(/^[0-9a-f]{64}$/),
      tool_name: z.string(),
      preview: z.object({
        system: z.string(),
        operation: z.string(),
        title: z.string(),
        fields: z.record(z.string(), z.unknown()),
      }),
      risk: z.enum(["low", "medium", "high", "critical"]),
      expires_at: z.string(),
    }),
  }),
  BaseEnvelope.extend({
    type: z.literal("approval.decided"),
    payload: z.object({
      approval_id: z.string(),
      action_hash: z.string().regex(/^[0-9a-f]{64}$/),
      approver_sub: z.string(),
      decision: z.enum(["approved", "rejected", "expired", "unauthorized"]),
      reason: z.string(),
      receipt_jti: z.string().nullable().optional(),
    }),
  }),
  BaseEnvelope.extend({
    type: z.literal("citation"),
    payload: z.object({
      doc_id: z.string(),
      clause_id: z.string(),
      snapshot_tag: z.string(),
      span: z.string(),
      verbatim_quote: z.string(),
    }),
  }),
  BaseEnvelope.extend({
    type: z.literal("usage"),
    payload: z.object({
      operation: z.string(),
      alias: z.string(),
      resolved_model: z.string(),
      input_tokens: z.number().int().min(0),
      cached_tokens: z.number().int().min(0),
      output_tokens: z.number().int().min(0),
      cost_usd: z.number().min(0),
      cost_inr: z.number().min(0),
      latency_ms: z.number().min(0),
    }),
  }),
  BaseEnvelope.extend({
    type: z.literal("error"),
    payload: z.object({
      reason_code: ReasonCodeSchema,
      message: z.string(),
      recoverable: z.boolean(),
    }),
  }),
  BaseEnvelope.extend({
    type: z.literal("run.finished"),
    payload: z.object({
      state: RunStateSchema,
      reason_code: ReasonCodeSchema.nullable().optional(),
      assessment_summary: z
        .record(z.string(), z.unknown())
        .nullable()
        .optional(),
      ticket_ids: z.array(z.string()),
      total_tokens: z.number().int().min(0),
      total_cost_inr: z.number().min(0),
      duration_ms: z.number().min(0),
    }),
  }),
]);

export type RunEvent = z.infer<typeof RunEventSchema>;

export function parseSseEvents(rawChunk: string): RunEvent[] {
  const events: RunEvent[] = [];
  const frames = rawChunk.split(/\r?\n\r?\n/);
  for (const frame of frames) {
    const dataLines = frame
      .split(/\r?\n/)
      .filter((ln) => ln.startsWith("data:"))
      .map((ln) => ln.slice(5).trim());
    if (dataLines.length === 0) continue;
    const parsed = JSON.parse(dataLines.join("\n"));
    events.push(RunEventSchema.parse(parsed));
  }
  return events;
}
