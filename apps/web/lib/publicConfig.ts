/** Client-safe configuration. Never import the server's environment loader here. */
export const publicEnv = {
  NEXT_PUBLIC_LIVEKIT_URL: process.env.NEXT_PUBLIC_LIVEKIT_URL,
} as const;
