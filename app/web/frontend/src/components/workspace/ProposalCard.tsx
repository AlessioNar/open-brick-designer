import { timeAgo } from "../../api";
import type { Proposal } from "../../workspace/types";
import type { Workspace } from "../../workspace/useWorkspace";

/** A change a coding agent left for review: keep it in the draft, look at it on the canvas, or throw it away. */
export default function ProposalCard({ p, ws }: { p: Proposal; ws: Workspace }) {
  const previewing = ws.viewing?.kind === "proposal" && ws.viewing.id === p.id;
  const { added, removed, moved } = p.summary;
  const busy = ws.busy === "proposal";
  return (
    <div className={`ws-ai-card${previewing ? " active" : ""}`}>
      <div className="label">Needs you · review before it joins the draft</div>
      <div className="mono ws-diffline"><span className="ok-text">+ {added} part{added === 1 ? "" : "s"}</span> <span className="muted">· {removed} removed · {moved} moved</span></div>
      {!!p.summary.parts?.length && (
        <details className="ws-diff-parts">
          <summary>What changes, by part</summary>
          <ul className="mono">{p.summary.parts.map((r) => <li key={r.part}>{r.part}{r.added ? <span className="ok-text"> +{r.added}</span> : null}{r.removed ? <span className="warn-text"> −{r.removed}</span> : null}</li>)}</ul>
        </details>
      )}
      <div className="ws-ai-actions">
        <button className="primary" disabled={busy} onClick={() => ws.keepProposal(p)}>Keep in draft</button>
        <button disabled={busy} aria-pressed={previewing} onClick={() => (previewing ? ws.backToDraft() : ws.previewProposal(p))}>{previewing ? "Stop preview" : "Preview"}</button>
        <button disabled={busy} onClick={() => ws.dropProposal(p)}>Discard</button>
      </div>
      <span className="ws-meta mono">proposed {timeAgo(p.created_at)}</span>
    </div>
  );
}
