import EnvironmentSettings from "../components/EnvironmentSettings";
import QuickModelSettings from "../components/QuickModelSettings";

const COMMAND = `claude mcp add --transport http open-brick-designer ${window.location.origin}/mcp --header "Authorization: Bearer YOUR_TOKEN"`;

export default function Settings() {
  return <div className="page settings">
    <header className="page-head"><div><h1>Settings</h1><p className="muted">Connect your coding agent, and choose the small model for quick changes.</p></div></header>
    <section className="panel provider-card" aria-labelledby="agent-heading">
      <h2 id="agent-heading">Your coding agent</h2>
      <p className="muted small">An agent such as Claude Code designs in this app through MCP. Set LDRAW_NOVA_MCP_TOKEN in app/.env, start the app again, then connect with the same token:</p>
      <pre className="command">{COMMAND}</pre>
      <p className="muted small">Its models arrive as proposals in the build, for you to keep or discard.</p>
    </section>
    <QuickModelSettings />
    <details className="advanced-settings">
      <summary>Advanced: search keys, environment variables, status</summary>
      <EnvironmentSettings />
    </details>
  </div>;
}
