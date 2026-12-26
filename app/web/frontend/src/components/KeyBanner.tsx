import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../context";
import { providerOf } from "../modelChoices";
import { PROVIDERS } from "./QuickModelSettings";

/** Shown when the quick-change model uses a provider key that the provider is known to have rejected. */
export default function KeyBanner() {
  const { quickModel } = useApp();
  const [rejected, setRejected] = useState<string[]>([]);
  const { pathname } = useLocation();
  useEffect(() => { api.providerKeys().then(r => setRejected(r.rejected ?? [])).catch(() => {}); }, [quickModel, pathname]);
  const key = String(quickModel?.litellm_params.api_key ?? "");
  const provider = quickModel ? providerOf(String(quickModel.litellm_params.model)) : "";
  if (!quickModel || !rejected.includes(provider) || (key && !key.startsWith("os.environ/"))) return null;
  return <div className="banner error key-banner" role="alert">
    {PROVIDERS.find(p => p.id === provider)?.name ?? provider} rejected your API key, so only the free rules read your quick changes. <Link to="/settings">Open Settings</Link> and paste a new key.
  </div>;
}
