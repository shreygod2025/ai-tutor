"use client";

import { useParams } from "next/navigation";
import { SessionShell } from "@/lib/ui/SessionShell";
import { SessionProvider } from "@/components/tutor/SessionProvider";

/**
 * Keyed by session id on purpose (ADR-028). A provider/voice switch starts a
 * new session and `router.replace`s to it; the key makes that a full remount —
 * the old shell's teardown disconnects its room and resets the store, and the
 * new one boots from its own payload — instead of a shell holding a room for a
 * session it is no longer showing.
 */
export default function SessionPage() {
  const params = useParams<{ sessionId: string }>();
  return (
    <SessionProvider key={params.sessionId} sessionId={params.sessionId}>
      <SessionShell key={params.sessionId} sessionId={params.sessionId} />
    </SessionProvider>
  );
}
