import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import type { DescribeResult } from "../../workspace/types";
import type { RequestEntry, Workspace } from "../../workspace/useWorkspace";
import ProposalCard from "./ProposalCard";

const EXAMPLES = ["Build a small house", "Make the roof blue", "Add two more windows"];
const TWEAKS = ["Make it bigger", "Make it smaller", "Change the main colour"];
const ASK_AI = "Ask the AI";        // older servers offer it as a reply; the coding agent's prompt replaces it
const show = (v: unknown) => (typeof v === "object" && v !== null ? JSON.stringify(v) : String(v));
const summaryOf = (r: DescribeResult) => r.history ? "Went back one step"
  : r.route === "generator" ? `Built ${r.title ?? r.generator} from the generator`
  : (r.changes ?? []).map((c) => `${c.label}: ${show(c.from)} → ${show(c.to)}`).join("; ") || "No visible change";

function CopyPrompt({ ws, wish }: { ws: Workspace; wish?: string }) {
  const [done, setDone] = useState(false);
  const prompt = `In Open Brick Designer, work on the build "${ws.detail?.build.title ?? ws.id}" (id ${ws.id}). ${wish ? `${wish.trim().replace(/\.?$/, ".")} ` : ""}Read the build first. Use edit_build for a small change; otherwise check and render your model, then leave it as a proposal.`;
  const copy = async () => { try { await navigator.clipboard.writeText(prompt); setDone(true); } catch { window.prompt("Copy this for your coding agent", prompt); } };
  return <button type="button" onClick={copy} title={prompt}>{done ? "Copied" : "Copy a prompt for your coding agent"}</button>;
}

/** What waits for the person (an agent's proposals) and quick changes in plain words: rules, or one small model call.
 *  Anything bigger is for the person's own coding agent, which reaches this build through MCP. */
export default function RequestPanel({ ws }: { ws: Workspace }) {
  const handed = (useLocation().state as { prompt?: string } | null)?.prompt;      // from "Design something like this"
  const [text, setText] = useState("");
  const [shown, setShown] = useState(false);      // "Show them": the parts a question is about are selected on the canvas
  const end = useRef<HTMLDivElement>(null);
  const { requests, asking } = ws;
  const last = requests.at(-1);
  useEffect(() => { end.current?.scrollIntoView({ block: "nearest" }); }, [requests.length, asking]);
  useEffect(() => { if (!ws.selection.length) setShown(false); }, [ws.selection.length]);

  const send = (t: string) => { if (!t.trim() || asking) return; setText(""); setShown(false); void ws.ask(t.trim()); };
  const onKey = (e: KeyboardEvent) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(text); } };

  function answer(q: RequestEntry): ReactNode {
    if (q.error) return <div className="banner error" role="alert">{q.error}</div>;
    const r = q.result;
    if (!r) return <p className="muted small"><span className="spinner" aria-hidden /> Working…</p>;
    const live = q === last && !asking;
    const notes = !!r.notes?.length && <ul className="ws-fp-notes">{r.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>;
    if (r.route === "generator" || r.route === "edit") {
      const rows = r.history || r.route === "generator" ? [] : r.changes ?? [];
      const canUndo = live && !ws.viewing && (ws.draft?.undo_depth ?? 0) > 0 && !ws.busy;
      return (
        <div className="ws-fp" data-route={r.route}>
          <div className="ws-fp-line"><span>{rows.length > 1 ? `${rows.length} changes` : summaryOf(r)}</span>
            {!!r.understanding_cost_eur && <span className="ws-meta mono">€{r.understanding_cost_eur.toFixed(4)}</span>}
            {canUndo && <button className="ws-fp-undo" onClick={ws.undo}>Undo</button>}</div>
          {rows.length > 1 && <ul className="ws-fp-changes">{rows.map((c, i) => <li key={i}><b>{c.label}</b> <span className="muted">{show(c.from)}</span> → {show(c.to)}</li>)}</ul>}
          {notes}
          {live && r.route === "generator" && !r.history && <div className="ws-chips" role="group" aria-label="Try next">{TWEAKS.map((t) => <button key={t} className="ws-chip-btn" onClick={() => send(t)}>{t}</button>)}</div>}
        </div>
      );
    }
    if (r.route === "clarify") {
      const choices = (r.choices ?? []).filter((c) => c !== ASK_AI);
      return (
        <div className="ws-fp" data-route="clarify">
          <div className="ws-fp-line"><span>{r.question}</span></div>
          {notes}
          {live && <div className="ws-chips" role="group" aria-label="Quick replies">
            {!!r.highlight?.length && <button className="ws-chip-btn" aria-pressed={shown} onClick={() => { if (shown) ws.hideParts(); else ws.showParts(r.highlight!); setShown(!shown); }}>{shown ? "Hide them" : "Show them"}</button>}
            {choices.map((c) => <button key={c} className="ws-chip-btn" onClick={() => send(c)}>{c}</button>)}
          </div>}
          {live && <div className="ws-ai-actions"><CopyPrompt ws={ws} wish={q.text} /></div>}
        </div>
      );
    }
    return (
      <div className="ws-fp" data-route="needs_ai">
        <div className="ws-fp-line"><span>This is too big for a quick change{r.reason ? `: ${r.reason}` : ""}. Hand it to your coding agent; its result comes back here as a proposal.</span></div>
        <div className="ws-ai-actions"><CopyPrompt ws={ws} wish={q.text} /></div>
      </div>
    );
  }

  const names = [...new Set(ws.selection.map((p) => p.name || p.part))];
  return (
    <section className="ws-panel ws-ai" role="tabpanel" aria-label="Requests">
      <div className="ws-requests">
        {ws.proposals.map((p) => <ProposalCard key={p.id} p={p} ws={ws} />)}
        {!requests.length && <div className="muted small">
          {handed && <><p>{handed}</p><div className="ws-ai-actions"><CopyPrompt ws={ws} wish={handed} /></div></>}
          <p>Say what to change, or start from an example:</p>
          <div className="ws-chips" role="group" aria-label="Examples">{EXAMPLES.map((e) => <button key={e} className="ws-chip-btn" onClick={() => send(e)}>{e}</button>)}</div>
          <p>Quick changes happen at once and can be undone. For your own designs, use a coding agent connected to this app.</p>
          {!handed && <CopyPrompt ws={ws} />}
        </div>}
        {requests.map((q) => <div className="ws-request" key={q.id}><p className="ws-request-text">{q.text}</p>{answer(q)}</div>)}
        <div ref={end} />
      </div>
      <form className="ws-composer" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        {ws.selection.length > 0 && <div className="ws-context" role="status">
          <span>{names.length === 1 ? names[0] : "Parts"} · {ws.selection.length} selected</span>
          <button type="button" className="ws-chip-btn" onClick={() => { ws.hideParts(); setShown(false); }}>Clear</button>
        </div>}
        <div className="ws-ask">
          <textarea rows={2} aria-label="Describe a change" placeholder="Describe a change, e.g. make the roof blue" value={text} onChange={(e) => setText(e.target.value)} onKeyDown={onKey} />
          <button type="submit" className="primary" disabled={asking || !text.trim()}>Send</button>
        </div>
      </form>
    </section>
  );
}
