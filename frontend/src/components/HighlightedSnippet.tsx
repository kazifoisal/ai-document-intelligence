import type { ReactNode } from "react";

function decodeEntities(raw: string): string {
  return raw
    .replaceAll("&lt;", "<")
    .replaceAll("&gt;", ">")
    .replaceAll("&quot;", '"')
    .replaceAll("&#x27;", "'")
    .replaceAll("&#39;", "'")
    .replaceAll("&amp;", "&");
}

/**
 * Safely renders backend `<mark>...</mark>` highlighted snippets without
 * `dangerouslySetInnerHTML`, preserving HTML escaping on raw document text.
 */
export function HighlightedSnippet({ snippet }: { snippet: string }) {
  const nodes: ReactNode[] = [];
  const pattern = /<mark>([\s\S]*?)<\/mark>/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let key = 0;

  while ((match = pattern.exec(snippet)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(decodeEntities(snippet.slice(lastIndex, match.index)));
    }
    key += 1;
    nodes.push(
      <mark
        key={`m-${key}`}
        className="rounded bg-amber-400/25 px-0.5 font-semibold text-amber-200 ring-1 ring-amber-400/40"
      >
        {decodeEntities(match[1])}
      </mark>,
    );
    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < snippet.length) {
    nodes.push(decodeEntities(snippet.slice(lastIndex)));
  }

  return <span>{nodes}</span>;
}
