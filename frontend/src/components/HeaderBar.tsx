import type { V1HealthResponse } from "../api/types";
import { HealthStatusBadge } from "./StatusBadge";

export type WorkspaceTab =
  | "dashboard"
  | "upload"
  | "detail"
  | "search"
  | "inspector";

interface HeaderBarProps {
  username: string;
  activeTab: WorkspaceTab;
  hasSelectedDoc: boolean;
  onTabChange: (tab: WorkspaceTab) => void;
  onLogout: () => void;
  health?: V1HealthResponse;
  healthError?: boolean;
}

export function HeaderBar({
  username,
  activeTab,
  hasSelectedDoc,
  onTabChange,
  onLogout,
  health,
  healthError,
}: HeaderBarProps) {
  const isHealthy = Boolean(health && health.status === "ok" && !healthError);
  const pillLabel = healthError
    ? "API UNREACHABLE"
    : health
      ? `API ${health.status.toUpperCase()} · DB ${health.checks.database.latency_ms}ms · Redis ${health.checks.redis.latency_ms}ms · Workers ${health.checks.worker.workers_online} · LLM ${health.checks.llm.status}`
      : "CHECKING HEALTH...";

  const navItems: Array<{ id: WorkspaceTab; label: string; hidden?: boolean }> = [
    { id: "dashboard", label: "Dashboard" },
    { id: "upload", label: "Upload" },
    { id: "detail", label: "Detail", hidden: !hasSelectedDoc },
    { id: "search", label: "Search" },
    { id: "inspector", label: "Developer / Inspector" },
  ];

  return (
    <header className="border-b border-slate-800 bg-slate-900/90 backdrop-blur">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-3 sm:px-6">
        <div className="flex flex-wrap items-center gap-5">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-widest text-sky-400">
              Document Intelligence
            </p>
            <h1 className="text-base font-semibold text-white">
              Extraction &amp; Inspection Console
            </h1>
          </div>

          <nav
            aria-label="Workspace views"
            className="flex flex-wrap items-center gap-1 rounded-lg bg-slate-950 p-1"
          >
            {navItems
              .filter((item) => !item.hidden)
              .map((item) => {
                const isActive = activeTab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    aria-current={isActive ? "page" : undefined}
                    onClick={() => onTabChange(item.id)}
                    className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                      isActive
                        ? "bg-slate-800 text-white shadow-sm"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {item.label}
                  </button>
                );
              })}
          </nav>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <HealthStatusBadge ok={isHealthy} label={pillLabel} />
          <span className="rounded-md border border-slate-800 bg-slate-950 px-2.5 py-1 text-xs text-slate-300">
            {username}
          </span>
          <button
            type="button"
            onClick={onLogout}
            className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:bg-slate-700"
          >
            Sign Out
          </button>
        </div>
      </div>
    </header>
  );
}
