"use client";

import { useState } from "react";
import { parseSseEvents, type RunEvent } from "@/lib/events";

interface Citation {
  doc_id: string;
  clause_id: string;
  quote: string;
  link_url: string;
}

interface AnswerResult {
  answer: string;
  citations: Citation[];
  refused: boolean;
  refusal_code?: string | null;
  snapshot_tag?: string;
  as_of?: string;
  trace_id: string;
  usage: {
    cost_inr: number;
    latency_ms: number;
    cache_hit?: boolean;
  };
}

function renderEventBody(ev: RunEvent) {
  switch (ev.type) {
    case "run.started":
      return (
        <p className="mt-1 text-slate-300">
          Tenant: <code>{ev.payload.tenant_id}</code> | Trigger:{" "}
          <code>{ev.payload.trigger_ref}</code> | Snapshot:{" "}
          <code>{ev.payload.snapshot_tag}</code>
        </p>
      );
    case "tool_call.started":
      return (
        <p className="mt-1 text-sky-300">
          Calling <code>{ev.payload.server}</code>.{ev.payload.tool_name}
        </p>
      );
    case "tool_call.finished":
      return (
        <p className="mt-1 text-sky-200">
          {ev.payload.tool_name} [{ev.payload.status}] in{" "}
          {ev.payload.duration_ms} ms: {ev.payload.result_summary}
        </p>
      );
    case "citation":
      return (
        <div className="mt-1 rounded border border-slate-800 bg-slate-900/70 p-2 text-slate-300">
          <div className="font-medium text-emerald-300">
            {ev.payload.doc_id} ({ev.payload.clause_id})
          </div>
          <p className="mt-0.5 text-slate-300">{ev.payload.verbatim_quote}</p>
        </div>
      );
    case "text.delta":
      return (
        <p className="mt-1 text-slate-200">
          [{ev.payload.node}] {ev.payload.delta}
        </p>
      );
    case "usage":
      return (
        <p className="mt-1 text-slate-400">
          Model: <code>{ev.payload.resolved_model}</code> | In:{" "}
          {ev.payload.input_tokens} (cached {ev.payload.cached_tokens}) | Out:{" "}
          {ev.payload.output_tokens} | INR {ev.payload.cost_inr}
        </p>
      );
    case "approval.decided":
      return (
        <p className="mt-1 text-emerald-300">
          Decision: <strong>{ev.payload.decision}</strong> by{" "}
          <code>{ev.payload.approver_sub}</code>
          {ev.payload.receipt_jti
            ? ` (KMS receipt: ${ev.payload.receipt_jti})`
            : ""}
        </p>
      );
    case "run.resumed":
      return (
        <p className="mt-1 text-indigo-300">
          Resumed from checkpoint <code>{ev.payload.from_checkpoint_id}</code> (
          {ev.payload.reason})
        </p>
      );
    case "error":
      return (
        <p className="mt-1 text-rose-300">
          [{ev.payload.reason_code}] {ev.payload.message}
        </p>
      );
    case "run.finished":
      return (
        <p className="mt-1 text-slate-200">
          Finished state: <strong>{ev.payload.state}</strong>
          {ev.payload.reason_code ? ` (${ev.payload.reason_code})` : ""} |
          Tickets: {ev.payload.ticket_ids.join(", ") || "none"} | INR{" "}
          {ev.payload.total_cost_inr} | {ev.payload.duration_ms} ms
        </p>
      );
    default:
      return null;
  }
}

export default function ReviewerDeskPage() {
  const [question, setQuestion] = useState(
    "What liquidity stress reporting deadline applies to NBFC-ICC entities under DOR.FIN.REC.2026.14?",
  );
  const [tenantId, setTenantId] = useState("tenant_a");
  const [asOf, setAsOf] = useState("2026-06-02");
  const [answerResult, setAnswerResult] = useState<AnswerResult | null>(null);
  const [runId, setRunId] = useState<string>("");
  const [runState, setRunState] = useState<string>("");
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [errorMsg, setErrorMsg] = useState<string>("");
  const [busy, setBusy] = useState(false);

  async function pullEvents(
    targetRunId: string,
    afterSeq: number,
    replace = false,
  ) {
    const evResp = await fetch(
      `/api/runs/${encodeURIComponent(targetRunId)}/events?after=${afterSeq}&tenant=${encodeURIComponent(tenantId)}`,
      { headers: { "x-samestack-tenant": tenantId } },
    );
    const text = await evResp.text();
    const parsed = parseSseEvents(text);
    setEvents((prev) => (replace ? parsed : [...prev, ...parsed]));
    const lastFinished = [...parsed]
      .reverse()
      .find((e) => e.type === "run.finished");
    if (lastFinished && lastFinished.type === "run.finished") {
      setRunState(lastFinished.payload.state);
    } else if (parsed.some((e) => e.type === "approval.requested")) {
      setRunState("awaiting_approval");
    }
  }

  async function askCiteRight() {
    setBusy(true);
    setErrorMsg("");
    try {
      const resp = await fetch("/api/chat", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-samestack-tenant": tenantId,
        },
        body: JSON.stringify({
          mode: "citeright",
          question,
          as_of: asOf || undefined,
          tenant_id: tenantId,
        }),
      });
      const body = await resp.json();
      if (!resp.ok) {
        setErrorMsg(body.detail || `CiteRight HTTP ${resp.status}`);
        return;
      }
      setAnswerResult(body as AnswerResult);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Request failed");
    } finally {
      setBusy(false);
    }
  }

  async function startDutyboundRun() {
    setBusy(true);
    setErrorMsg("");
    try {
      const resp = await fetch("/api/chat", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-samestack-tenant": tenantId,
        },
        body: JSON.stringify({
          mode: "dutybound",
          question,
          circular_ref: "RBI-DOR-2026-14",
          tenant_id: tenantId,
        }),
      });
      const created = (await resp.json()) as {
        run_id?: string;
        state?: string;
        detail?: string;
      };
      if (!resp.ok || !created.run_id) {
        setErrorMsg(created.detail || `Dutybound HTTP ${resp.status}`);
        return;
      }
      setRunId(created.run_id);
      setRunState(created.state || "running");
      await pullEvents(created.run_id, 0, true);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Run failed");
    } finally {
      setBusy(false);
    }
  }

  async function decideApproval(
    approvalId: string,
    actionHash: string,
    decision: "approved" | "rejected",
  ) {
    setErrorMsg("");
    const resp = await fetch(
      `/api/approvals/${encodeURIComponent(approvalId)}/decide`,
      {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-samestack-tenant": tenantId,
          "x-samestack-scopes":
            "citeright:read dutybound:run dutybound:approve",
        },
        body: JSON.stringify({
          decision,
          action_hash: actionHash,
          reason: "Reviewer desk sign-off",
        }),
      },
    );
    if (!resp.ok) {
      const body = (await resp.json()) as { detail?: string };
      setErrorMsg(body.detail || `Approval HTTP ${resp.status}`);
      return;
    }
    const lastSeq = events.length > 0 ? events[events.length - 1].seq : 0;
    await pullEvents(runId, lastSeq, false);
  }

  async function cancelRun() {
    if (!runId) return;
    await fetch(`/api/runs/${encodeURIComponent(runId)}/cancel`, {
      method: "POST",
      headers: { "x-samestack-tenant": tenantId },
    });
    const lastSeq = events.length > 0 ? events[events.length - 1].seq : 0;
    await pullEvents(runId, lastSeq, false);
  }

  const approvalDecidedIds = new Set(
    events
      .filter((ev) => ev.type === "approval.decided")
      .map((ev) => ev.payload.approval_id),
  );

  return (
    <main className="mx-auto max-w-5xl space-y-6 p-6">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 pb-4">
        <div>
          <h1 className="text-2xl font-semibold text-white">
            ControlRoom Reviewer Desk
          </h1>
          <p className="text-sm text-slate-400">
            CiteRight regulatory RAG + Dutybound C4 approval timeline over edge
            OIDC
          </p>
        </div>
        <div className="flex items-center gap-3 text-xs text-slate-300">
          <label htmlFor="tenant-select">Tenant</label>
          <select
            id="tenant-select"
            value={tenantId}
            onChange={(e) => setTenantId(e.target.value)}
            className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100"
          >
            <option value="tenant_a">tenant_a</option>
            <option value="tenant_b">tenant_b</option>
            <option value="tenant_c">tenant_c</option>
            <option value="tenant_d">tenant_d</option>
            <option value="tenant_e">tenant_e</option>
          </select>
          <label htmlFor="as-of-input">As-of</label>
          <input
            id="as-of-input"
            type="text"
            value={asOf}
            onChange={(e) => setAsOf(e.target.value)}
            className="w-28 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100"
          />
        </div>
      </header>

      {errorMsg ? (
        <div className="rounded border border-rose-700 bg-rose-950/60 p-3 text-sm text-rose-200">
          {errorMsg}
        </div>
      ) : null}

      <section className="space-y-3 rounded-lg border border-slate-800 bg-slate-900/60 p-4">
        <label
          htmlFor="query-input"
          className="block text-sm font-medium text-slate-300"
        >
          Regulatory Question or Circular Trigger
        </label>
        <textarea
          id="query-input"
          className="w-full rounded border border-slate-700 bg-slate-950 p-3 text-sm text-slate-100"
          rows={2}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
        />
        <div className="flex flex-wrap gap-3">
          <button
            type="button"
            disabled={busy}
            onClick={askCiteRight}
            className="rounded bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-500 disabled:opacity-50"
          >
            Query CiteRight (C3)
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={startDutyboundRun}
            className="rounded bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            Start Dutybound Run (C4)
          </button>
          {runId ? (
            <button
              type="button"
              onClick={cancelRun}
              className="rounded bg-rose-700 px-4 py-2 text-sm font-medium text-white hover:bg-rose-600"
            >
              Stop Run
            </button>
          ) : null}
        </div>
      </section>

      {answerResult ? (
        <section className="space-y-3 rounded-lg border border-slate-800 bg-slate-900/60 p-4">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-lg font-medium text-white">CiteRight Answer</h2>
            <span
              className={`rounded px-2 py-0.5 text-xs font-medium ${
                answerResult.refused
                  ? "bg-amber-900/70 text-amber-200"
                  : "bg-emerald-900/70 text-emerald-200"
              }`}
            >
              {answerResult.refused
                ? `Refused (${answerResult.refusal_code || "insufficient_evidence"})`
                : "Grounded"}
            </span>
          </div>
          <p className="text-sm text-slate-200">{answerResult.answer}</p>
          {answerResult.citations.length > 0 ? (
            <ul className="space-y-2 pt-1">
              {answerResult.citations.map((cit) => (
                <li
                  key={`${cit.doc_id}-${cit.clause_id}`}
                  className="rounded border border-slate-800 bg-slate-950 p-3 text-xs"
                >
                  <div className="flex items-center justify-between text-sky-300">
                    <span>
                      {cit.doc_id} | {cit.clause_id}
                    </span>
                    <a
                      href={cit.link_url}
                      target="_blank"
                      rel="noreferrer"
                      className="underline hover:text-sky-200"
                    >
                      Source
                    </a>
                  </div>
                  <p className="mt-1 text-slate-300">{cit.quote}</p>
                </li>
              ))}
            </ul>
          ) : null}
          <p className="text-xs text-slate-400">
            Trace: {answerResult.trace_id} | Cost: INR{" "}
            {answerResult.usage.cost_inr} | Latency:{" "}
            {answerResult.usage.latency_ms} ms
            {answerResult.usage.cache_hit ? " | cache_hit=true" : ""}
          </p>
        </section>
      ) : null}

      {events.length > 0 ? (
        <section className="space-y-3 rounded-lg border border-slate-800 bg-slate-900/60 p-4">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-medium text-white">
              Dutybound Run Timeline ({runId})
            </h2>
            {runState ? (
              <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-200">
                {runState}
              </span>
            ) : null}
          </div>
          <ul className="space-y-2">
            {events.map((ev) => (
              <li
                key={ev.seq}
                className="rounded border border-slate-800 bg-slate-950 p-3 text-xs"
              >
                <div className="flex items-center justify-between text-slate-400">
                  <span className="font-medium text-slate-200">
                    #{ev.seq} {ev.type}
                  </span>
                  <span>{ev.trace_id}</span>
                </div>
                {renderEventBody(ev)}
                {ev.type === "approval.requested" &&
                !approvalDecidedIds.has(ev.payload.approval_id) ? (
                  <div className="mt-2 flex items-center justify-between gap-3 border-t border-slate-800 pt-2">
                    <span className="text-amber-300">
                      [{ev.payload.risk}] {ev.payload.preview.title}
                    </span>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        onClick={() =>
                          decideApproval(
                            ev.payload.approval_id,
                            ev.payload.action_hash,
                            "approved",
                          )
                        }
                        className="rounded bg-emerald-600 px-3 py-1 text-white hover:bg-emerald-500"
                      >
                        Approve
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          decideApproval(
                            ev.payload.approval_id,
                            ev.payload.action_hash,
                            "rejected",
                          )
                        }
                        className="rounded bg-rose-700 px-3 py-1 text-white hover:bg-rose-600"
                      >
                        Reject
                      </button>
                    </div>
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </main>
  );
}
