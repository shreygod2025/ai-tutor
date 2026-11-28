import {
  AccessToken,
  AgentDispatchClient,
  RoomServiceClient,
  TokenVerifier,
  TrackSource,
} from "livekit-server-sdk";
import { AgentDispatchHandoffSchema, LIMITS, type AgentDispatchHandoff } from "@tutor/contracts";
import { livekitUrlForClient, serverEnv } from "@/lib/config";
import { ensureTutorDispatch } from "@/lib/livekit/durableDispatch";
import { sessionRoomOptions } from "@/lib/livekit/sessionRoom";
import {
  lookupDispatch,
  noteRedispatch,
  redispatchVerdict,
  rememberDispatch,
  type RedispatchVerdict,
} from "@/lib/livekit/dispatchRegistry";

function livekitHttpUrl(wsUrl: string): string {
  return wsUrl.replace(/^ws:/, "http:").replace(/^wss:/, "https:");
}

function roomNameFor(tenantId: string, sessionId: string): string {
  return LIMITS.livekit.roomNameTemplate
    .replace("{tenantId}", tenantId)
    .replace("{sessionId}", sessionId);
}

export async function mintLiveKitRoom(opts: {
  sessionId: string;
  tenantId: string;
  identity: string;
  handoff: AgentDispatchHandoff;
  /** The pinned lesson is still being prepared: its tutor waits in the room alone meanwhile (`sessionRoomOptions`). */
  lessonPreparing?: boolean;
}) {
  // The server and browser deliberately use different URLs in the phone rig:
  // Next.js reaches LiveKit on localhost/the Compose network, while the phone
  // reaches it through Caddy over wss://. Returning the internal URL makes
  // 127.0.0.1 point at the phone and mixed-content policy blocks ws://.
  const apiKey = serverEnv.LIVEKIT_API_KEY;
  const apiSecret = serverEnv.LIVEKIT_API_SECRET;
  const serverLivekitUrl = serverEnv.livekitUrl;
  const clientLivekitUrl = livekitUrlForClient();
  const roomName = roomNameFor(opts.tenantId, opts.sessionId);

  const rooms = new RoomServiceClient(livekitHttpUrl(serverLivekitUrl), apiKey, apiSecret);
  try {
    await rooms.createRoom(sessionRoomOptions(roomName, opts.lessonPreparing === true));
  } catch (error) {
    // A session pinned to a lesson is dispatched by reference and must have its room.
    if (opts.handoff.launch.lesson !== undefined) throw error;
    // Room may already exist, or the local SFU may be down — token still minted.
    console.warn("[session] createRoom " + roomName + ": " + String(error));
  }
  const handoff = AgentDispatchHandoffSchema.parse(opts.handoff);
  if (handoff.launch.lesson !== undefined) {
    // A session pinned to a stored lesson is dispatched through its durable intent, the
    // same one the bootstrap and the redispatch route retry from. Recording the launch's
    // own dispatch there is what tells the bootstrap, seconds later, that a tutor is
    // already starting and must not be asked for twice.
    await ensureTutorDispatch(handoff, { lessonPreparing: opts.lessonPreparing === true });
    console.info("[session] dispatched tutor room=" + roomName + " session=" + opts.sessionId);
  } else {
    try {
      await createTutorDispatch(roomName, handoff);
      console.info("[session] dispatched tutor room=" + roomName + " session=" + opts.sessionId);
    } catch (error) {
      // Explicit dispatch is best-effort here; the browser's tutor watchdog asks again.
      console.error("[session] tutor dispatch FAILED room=" + roomName + ": " + String(error));
    }
    // Kept so the browser can ask again if no tutor joins (see dispatchRegistry.ts).
    rememberDispatch(opts.sessionId, { roomName, handoff });
  }

  const at = new AccessToken(apiKey, apiSecret, {
    identity: opts.identity,
    ttl: LIMITS.livekit.tokenTtlSeconds,
  });
  at.addGrant({
    roomJoin: true,
    room: roomName,
    canSubscribe: true,
    canPublish: true,
    canPublishSources: [TrackSource.MICROPHONE],
    canPublishData: true,
    canUpdateOwnMetadata: false,
  });
  const token = await at.toJwt();
  return {
    roomName,
    token,
    identity: opts.identity,
    livekitUrl: clientLivekitUrl,
    expiresAt: Math.floor(Date.now() / 1000) + LIMITS.livekit.tokenTtlSeconds,
  };
}

/** One explicit dispatch of the `tutor` agent into `roomName`, carrying the handoff. */
export async function createTutorDispatch(
  roomName: string,
  handoff: AgentDispatchHandoff,
): Promise<void> {
  const dispatch = new AgentDispatchClient(
    livekitHttpUrl(serverEnv.livekitUrl),
    serverEnv.LIVEKIT_API_KEY,
    serverEnv.LIVEKIT_API_SECRET,
  );
  const validated = AgentDispatchHandoffSchema.parse(handoff);
  // A session pinned to a stored lesson is dispatched BY REFERENCE: the metadata names
  // the session, and the worker reads the launch back over the session context route.
  const metadata = JSON.stringify(
    validated.launch.lesson !== undefined
      ? {
          contractVersion: LIMITS.session.blueprint.dispatchVersion,
          sessionId: validated.sessionId,
          tenantId: validated.tenantId,
        }
      : validated,
  );
  if (metadata.length > DISPATCH_METADATA_WARN_CHARS) {
    // Say so before the SFU rejects the metadata.
    console.warn(
      "[session] dispatch metadata is " +
        metadata.length +
        " chars (warn above " +
        DISPATCH_METADATA_WARN_CHARS +
        ") room=" +
        roomName,
    );
  }
  await dispatch.createDispatch(roomName, serverEnv.LIVEKIT_AGENT_NAME, { metadata });
}

/**
 * LiveKit caps job/dispatch metadata at roughly 64 KiB. This is our own early
 * warning below that ceiling — a transport fact about the SFU, not a tunable
 * this repo owns, which is why it is not a limits.json entry.
 */
const DISPATCH_METADATA_WARN_CHARS = 60000;

/**
 * Ask the SFU for the tutor again, for a session `initialize` already built.
 *
 * `livekitToken` is the caller's own room token: it is verified with the API
 * secret and must grant exactly the room this session was minted for, so a
 * browser can only re-dispatch into its own room. Rate limit and attempt cap
 * are `redispatchVerdict`. Returns the verdict, plus `"unauthorized"` when the
 * token does not prove room membership.
 */
export async function redispatchTutor(
  sessionId: string,
  livekitToken: string,
): Promise<RedispatchVerdict | "unauthorized"> {
  const entry = lookupDispatch(sessionId);
  const verdict = redispatchVerdict(entry);
  if (verdict !== "ok" || entry === undefined) {
    return verdict;
  }
  try {
    const verifier = new TokenVerifier(serverEnv.LIVEKIT_API_KEY, serverEnv.LIVEKIT_API_SECRET);
    const claims = await verifier.verify(livekitToken);
    if (claims.video?.room !== entry.roomName || claims.video?.roomJoin !== true) {
      return "unauthorized";
    }
  } catch {
    return "unauthorized";
  }
  noteRedispatch(entry);
  await createTutorDispatch(entry.roomName, entry.handoff);
  return "ok";
}
