/** The board's frame scheduler, held still for tests. */
import type { FrameScheduler } from "@/lib/canvas/NativeSvgAdapter";

/** Never fires on its own; the test drives frames with flushFrame(). */
export const manualFrames: FrameScheduler = { request: () => 1, cancel: () => {}, now: () => 0 };
