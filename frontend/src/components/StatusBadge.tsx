import type {
  DocumentStatus,
  ExtractionMethod,
  IssueSeverity,
  StageStatus,
} from "../api/types";

type Tone = "emerald" | "sky" | "amber" | "rose" | "slate";

const TONE_CLASSES: Record<Tone, string> = {
  emerald: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  sky: "bg-sky-500/15 text-sky-300 ring-sky-500/30",
  amber: "bg-amber-500/15 text-amber-300 ring-amber-500/30",
  rose: "bg-rose-500/15 text-rose-300 ring-rose-500/30",
  slate: "bg-slate-700/40 text-slate-300 ring-slate-600/50",
};

const DOT_CLASSES: Record<Tone, string> = {
  emerald: "bg-emerald-400",
  sky: "bg-sky-400",
  amber: "bg-amber-400",
  rose: "bg-rose-400",
  slate: "bg-slate-400",
};

export function Badge({
  tone,
  label,
  dot = false,
}: {
  tone: Tone;
  label: string;
  dot?: boolean;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ${TONE_CLASSES[tone]}`}
    >
      {dot && <span className={`h-1.5 w-1.5 rounded-full ${DOT_CLASSES[tone]}`} />}
      {label}
    </span>
  );
}

const DOC_STATUS_TONE: Record<DocumentStatus, Tone> = {
  queued: "slate",
  processing: "sky",
  completed: "emerald",
  needs_review: "amber",
  failed: "rose",
};

export function DocumentStatusBadge({ status }: { status: DocumentStatus }) {
  return <Badge tone={DOC_STATUS_TONE[status]} label={status} dot />;
}

const SEVERITY_TONE: Record<IssueSeverity, Tone> = {
  error: "rose",
  warning: "amber",
  info: "sky",
};

export function SeverityBadge({ severity }: { severity: IssueSeverity }) {
  return <Badge tone={SEVERITY_TONE[severity]} label={severity.toUpperCase()} />;
}

const METHOD_TONE: Record<ExtractionMethod, Tone> = {
  digital: "emerald",
  ocr: "sky",
  spreadsheet: "amber",
};

export function MethodBadge({ method }: { method: ExtractionMethod }) {
  return <Badge tone={METHOD_TONE[method]} label={method} />;
}

const STAGE_TONE: Record<StageStatus, Tone> = {
  pending: "slate",
  started: "sky",
  succeeded: "emerald",
  failed: "rose",
  retrying: "amber",
  skipped: "slate",
};

export function StageStatusBadge({ status }: { status: StageStatus | string }) {
  const tone = STAGE_TONE[status as StageStatus] ?? "slate";
  return <Badge tone={tone} label={status} />;
}

export function HealthStatusBadge({ ok, label }: { ok: boolean; label: string }) {
  return <Badge tone={ok ? "emerald" : "rose"} label={label} dot />;
}
