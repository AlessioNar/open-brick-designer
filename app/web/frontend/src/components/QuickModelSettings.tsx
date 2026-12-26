import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, type EnvironmentUpdate, type LlmEntry, type ModelProfile } from "../api";
import { useApp } from "../context";
import { providerOf } from "../modelChoices";

export const PROVIDERS = [
  { id: "anthropic", name: "Anthropic", env: "ANTHROPIC_API_KEY", keysUrl: "https://platform.claude.com/settings/keys" },
  { id: "openai", name: "OpenAI", env: "OPENAI_API_KEY", keysUrl: "https://platform.openai.com/api-keys" },
  { id: "mistral", name: "Mistral", env: "MISTRAL_API_KEY", keysUrl: "https://console.mistral.ai/api-keys" },
  { id: "openrouter", name: "OpenRouter", env: "OPENROUTER_API_KEY", keysUrl: "https://openrouter.ai/settings/keys" },
];

/** Store the key once as the provider's environment variable (empty string removes it). */
async function storeKey(env: string, value: string) {
  const { variables } = await api.environment();
  const rows: EnvironmentUpdate[] = variables.filter(v => !(v.name === env && value === "")).map(v => ({ id: v.id, name: v.name, value: v.name === env ? value : null }));
  if (value && !variables.some(v => v.name === env)) rows.push({ name: env, value });
  await api.saveEnvironment(rows);
}
const modelOf = (m: LlmEntry) => String(m.litellm_params.model);

/** The one model the app calls itself: it reads a quick change that the rules do not understand. */
export default function QuickModelSettings() {
  const { llms, quickModel, refreshLlms } = useApp();
  const [catalog, setCatalog] = useState<ModelProfile[]>([]);
  const [keys, setKeys] = useState<Record<string, boolean>>({});
  const [rejected, setRejected] = useState<string[]>([]);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const load = useCallback(() => { api.providerKeys().then(r => { setKeys(r.keys); setRejected(r.rejected ?? []); }).catch(e => setResult({ ok: false, text: e.message })); }, []);
  useEffect(load, [load]);
  useEffect(() => { api.catalog().then(r => setCatalog(r.models)).catch(() => {}); }, []);

  const current = quickModel ? modelOf(quickModel) : "";
  const provider = PROVIDERS.find(p => p.id === providerOf(current));
  const known = catalog.some(c => c.model === current);
  const run = async (job: () => Promise<{ ok: boolean; text: string } | void>) => {
    setBusy(true); setResult(null);
    try { setResult((await job()) ?? null); } catch (e) { setResult({ ok: false, text: (e as Error).message }); }
    finally { setBusy(false); load(); refreshLlms(); }
  };
  const pick = (model: string) => run(async () => {
    const env = PROVIDERS.find(p => p.id === providerOf(model))?.env;
    const entry = llms.find(m => modelOf(m) === model)
      ?? await api.createLlm({ model_name: catalog.find(c => c.model === model)?.name ?? model, litellm_params: { model, api_key: `os.environ/${env}` } });
    await api.setQuickModel(entry.id);
  });
  const test = async () => { const r = await api.testProvider(provider!.id); return { ok: r.ok, text: (r.ok ? r.message : r.error) ?? "" }; };
  const save = (e: FormEvent) => { e.preventDefault(); if (value.trim() && provider) void run(async () => { await storeKey(provider.env, value.trim()); setValue(""); return test(); }); };
  const hasKey = !!provider && !!keys[provider.id], bad = !!provider && rejected.includes(provider.id);

  return <form className="panel provider-card" onSubmit={save} aria-labelledby="quick-model-heading">
    <header className="provider-card-head"><h2 id="quick-model-heading">Quick changes</h2>
      {provider && <span className={`badge ${!hasKey ? "" : bad ? "warn" : "ok"}`}>{!hasKey ? "No key" : bad ? "Key rejected" : "Key set"}</span>}</header>
    <p className="muted small">Optional. Rules read most quick changes for free; this model reads the others, one small call each. Your coding agent uses its own account, not this key.</p>
    <label className="field"><span>Model</span>
      <select value={current} disabled={busy} onChange={e => void pick(e.target.value)}>
        {!current && <option value="">None</option>}
        {current && !known && <option value={current}>{quickModel!.model_name}</option>}
        {PROVIDERS.map(p => <optgroup key={p.id} label={p.name}>{catalog.filter(c => providerOf(c.model) === p.id).map(c => <option key={c.model} value={c.model}>{c.name}</option>)}</optgroup>)}
      </select></label>
    {provider && <>
      <label className="provider-key"><span className="muted small">{provider.name} API key · <a href={provider.keysUrl} target="_blank" rel="noreferrer">get one</a></span>
        <input type="password" autoComplete="new-password" spellCheck={false} maxLength={65536} disabled={busy} placeholder={hasKey ? "Key saved · type to replace" : "Paste your API key"}
          value={value} onChange={e => setValue(e.target.value)} /></label>
      <div className="provider-card-actions">
        <button type="submit" className="primary" disabled={busy || !value.trim()}>Save key</button>
        <button type="button" disabled={busy || !hasKey} onClick={() => void run(test)}>{busy ? "Working…" : "Test"}</button>
        {hasKey && <button type="button" className="danger-text" disabled={busy} onClick={() => void run(() => storeKey(provider.env, ""))}>Remove key</button>}
      </div></>}
    {result && <p className={`small ${result.ok ? "ok-text" : "warn-text"}`} role="status">{result.text}</p>}
  </form>;
}
