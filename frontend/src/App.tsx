import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { fetchCurrentUser } from "./api/auth";
import {
  clearStoredToken,
  getStoredToken,
  setStoredToken,
  setUnauthorizedHandler,
} from "./api/client";
import { fetchHealth } from "./api/health";
import { DashboardPage } from "./components/DashboardPage";
import { DocumentDetailPage } from "./components/DocumentDetailPage";
import { HeaderBar, type WorkspaceTab } from "./components/HeaderBar";
import { InspectorPage } from "./components/InspectorPage";
import { LoginView } from "./components/LoginView";
import { SearchPanel } from "./components/SearchPanel";
import { UploadPage } from "./components/UploadPage";
import { frontendConfig } from "./config";

export function App() {
  const queryClient = useQueryClient();
  const [token, setToken] = useState<string | null>(() => getStoredToken());
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("dashboard");
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearStoredToken();
      setToken(null);
      queryClient.clear();
    });
    return () => setUnauthorizedHandler(null);
  }, [queryClient]);

  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: () => fetchHealth(),
    refetchInterval: frontendConfig.healthPollIntervalMs,
    retry: false,
  });

  const userQuery = useQuery({
    queryKey: ["auth-me", token],
    queryFn: () => fetchCurrentUser(),
    enabled: Boolean(token),
    retry: false,
  });

  function handleLoginSuccess(newToken: string) {
    setStoredToken(newToken);
    setToken(newToken);
    setActiveTab("dashboard");
  }

  function handleLogout() {
    clearStoredToken();
    setToken(null);
    setSelectedDocId(null);
    setActiveTab("dashboard");
    queryClient.clear();
  }

  function openDocumentDetail(docId: string) {
    setSelectedDocId(docId);
    setActiveTab("detail");
  }

  function openDocumentInspector(docId: string) {
    setSelectedDocId(docId);
    setActiveTab("inspector");
  }

  if (!token || !userQuery.data) {
    return (
      <LoginView
        onSuccess={handleLoginSuccess}
        health={healthQuery.data}
        healthLoading={healthQuery.isLoading}
        healthError={healthQuery.isError ? healthQuery.error : null}
        onRefreshHealth={() => void healthQuery.refetch()}
        healthFetching={healthQuery.isFetching}
      />
    );
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <HeaderBar
        username={userQuery.data.username}
        activeTab={activeTab}
        hasSelectedDoc={Boolean(selectedDocId)}
        onTabChange={setActiveTab}
        onLogout={handleLogout}
        health={healthQuery.data}
        healthError={healthQuery.isError}
      />

      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        {activeTab === "upload" && (
          <UploadPage
            onOpenDocument={openDocumentDetail}
            onGoToDashboard={() => setActiveTab("dashboard")}
          />
        )}

        {activeTab === "dashboard" && (
          <DashboardPage
            onOpenDocument={openDocumentDetail}
            onOpenInspector={openDocumentInspector}
            onGoToUpload={() => setActiveTab("upload")}
          />
        )}

        {activeTab === "detail" && selectedDocId && (
          <DocumentDetailPage
            documentId={selectedDocId}
            onBack={() => setActiveTab("dashboard")}
            onDeleted={() => {
              setSelectedDocId(null);
              setActiveTab("dashboard");
            }}
            onOpenInspector={openDocumentInspector}
          />
        )}

        {activeTab === "detail" && !selectedDocId && (
          <section className="rounded-xl border border-dashed border-slate-800 bg-slate-900/30 p-8 text-center text-xs text-slate-400">
            Select a document from the Dashboard to open its split-view preview and extracted
            fields.
          </section>
        )}

        {activeTab === "search" && (
          <SearchPanel
            onOpenDocument={openDocumentDetail}
            onOpenInspector={openDocumentInspector}
          />
        )}

        {activeTab === "inspector" && (
          <InspectorPage
            selectedDocId={selectedDocId}
            onSelectDocId={setSelectedDocId}
            onOpenDetail={openDocumentDetail}
          />
        )}
      </main>
    </div>
  );
}

export default App;
