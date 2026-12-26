import { useCallback, useEffect, useMemo, useState } from "react";
import { Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import { api, buildsApi, type BuildSummary, type LlmEntry } from "./api";
import { AppContext, type ViewerTarget } from "./context";
import KeyBanner from "./components/KeyBanner";
import AppBar from "./components/AppBar";
import ViewerModal from "./components/ViewerModal";
import BuildPage from "./pages/BuildPage";
import Home from "./pages/Home";
import NewBuild from "./pages/NewBuild";
import Builds from "./pages/Builds";
import Parts from "./pages/Parts";
import Sets from "./pages/Sets";
import SetDetail from "./pages/SetDetail";
import Settings from "./pages/Settings";

function OldEditorLink() {
  return <Navigate to={`/build/${useParams().id}`} replace />;
}

export default function App() {
  const [builds, setBuilds] = useState<BuildSummary[]>([]);
  const [buildsLoaded, setBuildsLoaded] = useState(false);
  const [llms, setLlms] = useState<LlmEntry[]>([]);
  const [quickId, setQuickId] = useState<string | null>(null);
  const [viewer, setViewer] = useState<ViewerTarget | null>(null);
  const location = useLocation();

  const refreshBuilds = useCallback(() => {
    buildsApi.list().then((r) => { setBuilds(r.builds); setBuildsLoaded(true); }).catch(() => {});
  }, []);
  const refreshLlms = useCallback(() => {
    api.llmModels().then((r) => { setLlms(r.models); setQuickId(r.understanding_id ?? r.default_id); }).catch(() => {});
  }, []);
  useEffect(() => refreshLlms(), [refreshLlms]);
  useEffect(() => refreshBuilds(), [location.pathname, refreshBuilds]);   // versions saved elsewhere show up in My Builds

  const state = useMemo(
    () => ({ builds, buildsLoaded, refreshBuilds, llms, quickModel: llms.find((m) => m.id === quickId) ?? null, refreshLlms, openViewer: setViewer }),
    [builds, buildsLoaded, refreshBuilds, llms, quickId, refreshLlms],
  );

  return (
    <AppContext.Provider value={state}>
      <div className="app">
        <main className="main">
          <AppBar />
          <KeyBanner />
          <div className="content">
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/new" element={<NewBuild />} />
            <Route path="/build/:id" element={<BuildPage />} />
            <Route path="/build/:id/edit" element={<OldEditorLink />} />
            <Route path="/builds" element={<Builds />} />
            <Route path="/models" element={<Navigate to="/builds" replace />} />
            <Route path="/parts" element={<Parts />} />
            <Route path="/parts/:id" element={<Parts />} />
            <Route path="/sets" element={<Sets />} />
            <Route path="/sets/:id" element={<SetDetail />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
          </div>
        </main>
      </div>
      {viewer && <ViewerModal target={viewer} onClose={() => setViewer(null)} />}
    </AppContext.Provider>
  );
}
