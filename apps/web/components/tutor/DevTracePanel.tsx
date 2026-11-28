"use client";

/**
 * The tutor's reasoning log on the board (ADR-041), shown as "Reasoning".
 *
 * A toggle in the board's top-left corner opens a read-only list of what the worker
 * extracted from the lesson document and what each tutor turn is grounded in. It renders
 * nothing at all until the worker has published a `DEV_TRACE` entry, and the worker only
 * does that when it runs with `TUTOR_DEV_TRACE` — local development and a demo that shows
 * how the tutor thinks. It observes the lesson; it never drives it.
 */

import { ScrollText, X } from "lucide-react";
import React, { useEffect, useMemo, useRef, useState } from "react";

import { LIMITS, type DevTraceCategory } from "@tutor/contracts";

import { useDevTraceStore, type DevTraceEntry } from "@/store/useDevTraceStore";

import styles from "./DevTracePanel.module.css";

const CATEGORIES = LIMITS.enums.devTraceCategory;
type Filter = DevTraceCategory | "all";

/** Extraction and plan happen once; the rest is the lesson as it runs. */
const LIVE: readonly DevTraceCategory[] = CATEGORIES.filter(
  (category) => category !== "extraction" && category !== "plan",
);

function clock(ms: number): string {
  return new Date(ms).toLocaleTimeString([], { hour12: false });
}

function asText(entries: readonly DevTraceEntry[]): string {
  return entries
    .map((entry) =>
      [
        `#${entry.sequence} ${clock(entry.receivedAtMs)} [${entry.category}] ${entry.title}`,
        entry.detail ?? "",
        ...(entry.refs ?? []).map(
          (ref) => `  - ${ref.id}${ref.label ? ` (${ref.label})` : ""}${ref.text ? `: ${ref.text}` : ""}`,
        ),
      ]
        .filter(Boolean)
        .join("\n"),
    )
    .join("\n\n");
}

export function DevTracePanel() {
  const entries = useDevTraceStore((state) => state.entries);
  const clear = useDevTraceStore((state) => state.clear);
  return <DevTraceLog entries={entries} onClear={clear} />;
}

/** The view, store-free so it can be rendered with any log. */
export function DevTraceLog({
  entries,
  onClear,
  defaultOpen = false,
}: {
  entries: readonly DevTraceEntry[];
  onClear: () => void;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const [filter, setFilter] = useState<Filter>("all");
  const [follow, setFollow] = useState(true);
  const listRef = useRef<HTMLOListElement | null>(null);

  const shown = useMemo(
    () => (filter === "all" ? entries : entries.filter((entry) => entry.category === filter)),
    [entries, filter],
  );
  const latest = useMemo(
    () => [...entries].reverse().find((entry) => LIVE.includes(entry.category)) ?? null,
    [entries],
  );

  useEffect(() => {
    if (open && follow && listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [open, follow, shown]);

  // The worker did not opt in: no toggle, no panel, nothing for a learner to find.
  if (entries.length === 0) return null;

  const download = () => {
    const url = URL.createObjectURL(new Blob([asText(entries)], { type: "text/plain" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "tutor-reasoning-log.txt";
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className={styles.root} data-open={open}>
      <button
        type="button"
        className={styles.toggle}
        aria-label={open ? "Hide how the tutor is thinking" : "Show how the tutor is thinking"}
        aria-expanded={open}
        title="How the tutor is thinking"
        onClick={() => setOpen(!open)}
      >
        {open ? <X aria-hidden="true" /> : <ScrollText aria-hidden="true" />}
        <span className={styles.count}>{entries.length}</span>
      </button>
      {open ? (
        <section className={styles.panel} aria-label="How the tutor is thinking">
          <header className={styles.head}>
            <strong>Reasoning</strong>
            <span className={styles.badge}>live</span>
          </header>
          {latest ? (
            <p className={styles.now}>
              <span>Referring to now</span>
              {latest.title}
            </p>
          ) : null}
          <div className={styles.filters} role="toolbar" aria-label="Filter log entries">
            {(["all", ...CATEGORIES] as const).map((category) => (
              <button
                key={category}
                type="button"
                data-active={filter === category}
                data-category={category}
                onClick={() => setFilter(category)}
              >
                {category}
                {category === "all"
                  ? ` ${entries.length}`
                  : ` ${entries.filter((entry) => entry.category === category).length}`}
              </button>
            ))}
          </div>
          <ol
            ref={listRef}
            className={styles.list}
            onScroll={(event) => {
              const list = event.currentTarget;
              setFollow(list.scrollHeight - list.scrollTop - list.clientHeight < 24);
            }}
          >
            {shown.map((entry) => (
              <li key={`${entry.sequence}:${entry.title}`} data-category={entry.category}>
                <p className={styles.meta}>
                  <span className={styles.tag} data-category={entry.category}>
                    {entry.category}
                  </span>
                  <time>{clock(entry.receivedAtMs)}</time>
                  <span>#{entry.sequence}</span>
                </p>
                <p className={styles.title}>{entry.title}</p>
                {entry.detail ? <pre className={styles.detail}>{entry.detail}</pre> : null}
                {entry.refs?.length ? (
                  <ul className={styles.refs}>
                    {entry.refs.map((ref, index) => (
                      <li key={`${ref.id}:${index}`}>
                        <code>{ref.id}</code>
                        {ref.label ? <em>{ref.label}</em> : null}
                        {ref.text ? <q>{ref.text}</q> : null}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </li>
            ))}
          </ol>
          <footer className={styles.foot}>
            <span>{follow ? "Following live" : "Scroll to the end to follow"}</span>
            <button type="button" onClick={download}>
              Download .txt
            </button>
            <button type="button" onClick={onClear}>
              Clear
            </button>
          </footer>
        </section>
      ) : null}
    </div>
  );
}
