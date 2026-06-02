import { describe, expect, it } from "vitest";
import { parseSseEvents, RunEventSchema } from "./events";

describe("Zod C4 RunEvent schema", () => {
  it("parses strict approval.requested and approval.decided envelopes", () => {
    const hash = "a".repeat(64);
    const req = RunEventSchema.parse({
      run_id: "run-001",
      seq: 4,
      timestamp: "2026-06-02T10:00:00Z",
      trace_id: "trace-001",
      type: "approval.requested",
      payload: {
        approval_id: "apr-001",
        action_hash: hash,
        tool_name: "create_ticket",
        preview: {
          system: "actions-mcp",
          operation: "create",
          title: "[CTL-A-01] RBI-DOR-2026-14",
          fields: { control_id: "CTL-A-01" },
        },
        risk: "medium",
        expires_at: "2026-06-03T10:00:00Z",
      },
    });
    expect(req.type).toBe("approval.requested");

    const dec = RunEventSchema.parse({
      run_id: "run-001",
      seq: 5,
      timestamp: "2026-06-02T10:00:05Z",
      trace_id: "trace-001",
      type: "approval.decided",
      payload: {
        approval_id: "apr-001",
        action_hash: hash,
        approver_sub: "cco@vajra.synthetic",
        decision: "approved",
        reason: "Verified citation",
        receipt_jti: "jti-1234",
      },
    });
    expect(dec.type).toBe("approval.decided");
  });

  it("parses SSE stream chunks and preserves seq for after=<seq> resume", () => {
    const frame = [
      "id: 7",
      "event: run.finished",
      `data: ${JSON.stringify({
        run_id: "run-001",
        seq: 7,
        timestamp: "2026-06-02T10:01:00Z",
        trace_id: "trace-001",
        type: "run.finished",
        payload: {
          state: "cancelled",
          reason_code: "cancelled_by_caller",
          assessment_summary: null,
          ticket_ids: [],
          total_tokens: 120,
          total_cost_inr: 0.04,
          duration_ms: 42.5,
        },
      })}`,
      "",
      "",
    ].join("\n");

    const parsed = parseSseEvents(frame);
    expect(parsed).toHaveLength(1);
    expect(parsed[0].seq).toBe(7);
    if (parsed[0].type === "run.finished") {
      expect(parsed[0].payload.reason_code).toBe("cancelled_by_caller");
    }
  });

  it("rejects malformed action hashes", () => {
    expect(() =>
      RunEventSchema.parse({
        run_id: "run-bad",
        seq: 1,
        timestamp: "2026-06-02T10:00:00Z",
        trace_id: "trace-bad",
        type: "approval.requested",
        payload: {
          approval_id: "apr-bad",
          action_hash: "not-a-sha256",
          tool_name: "create_ticket",
          preview: { system: "s", operation: "create", title: "t", fields: {} },
          risk: "low",
          expires_at: "2026-06-03T10:00:00Z",
        },
      }),
    ).toThrow();
  });

  it("parses multi-event SSE timeline frames for citations, usage, and tool completion", () => {
    const frames = [
      "id: 1\nevent: citation\ndata: " +
        JSON.stringify({
          run_id: "run-002",
          seq: 1,
          timestamp: "2026-06-02T10:00:00Z",
          trace_id: "trace-002",
          type: "citation",
          payload: {
            doc_id: "rbi-dor-2026-14",
            clause_id: "RBI-DOR-2026-14#1.1",
            snapshot_tag: "corpus-fixture-v2",
            span: "1",
            verbatim_quote: "Liquidity coverage within 15 days.",
          },
        }),
      "id: 2\nevent: usage\ndata: " +
        JSON.stringify({
          run_id: "run-002",
          seq: 2,
          timestamp: "2026-06-02T10:00:01Z",
          trace_id: "trace-002",
          type: "usage",
          payload: {
            operation: "quarantined_extract",
            alias: "chat-cheap",
            resolved_model: "qwen3:8b",
            input_tokens: 120,
            cached_tokens: 40,
            output_tokens: 30,
            cost_usd: 0.0001,
            cost_inr: 0.0085,
            latency_ms: 90.0,
          },
        }),
      "",
    ].join("\n\n");

    const parsed = parseSseEvents(frames);
    expect(parsed).toHaveLength(2);
    expect(parsed[0].type).toBe("citation");
    expect(parsed[1].type).toBe("usage");
  });
});
