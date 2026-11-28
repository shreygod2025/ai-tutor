"use client";

import React, { useEffect, useRef, useState } from "react";
import { LIMITS, type MediaAsset } from "@tutor/contracts";
import { acknowledgeDecodedImage, lessonAssetUrl, MediaEventQueue, type LessonMediaEvent, type MediaStatus } from "@/lib/media/lessonMedia";

export interface QuestionMediaProps {
  asset: MediaAsset;
  disabled: boolean;
  onEvent: (event: LessonMediaEvent) => Promise<boolean>;
  onStatus: (assetId: string, status: MediaStatus) => void;
  tutorConnected?: boolean;
}

function timeLabel(seconds: number): string {
  const safe = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : 0;
  return `${Math.floor(safe / LIMITS.session.secondsPerMinute)}:${String(safe % LIMITS.session.secondsPerMinute).padStart(2, "0")}`;
}

/** Approved curriculum bytes only. Each instance belongs to one question attempt. */
export function QuestionMedia({ asset, disabled, onEvent, onStatus, tutorConnected = true }: QuestionMediaProps) {
  const audio = useRef<HTMLAudioElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const expandButton = useRef<HTMLButtonElement>(null);
  const events = useRef(new MediaEventQueue());
  const eventHandler = useRef(onEvent);
  const statusHandler = useRef(onStatus);
  eventHandler.current = onEvent;
  statusHandler.current = onStatus;
  const mounted = useRef(true);
  const playing = useRef(false);
  const desiredPlayback = useRef(false);
  const [status, setStatus] = useState<MediaStatus>("loading");
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const generation = useRef(0);
  const [pending, setPending] = useState(false);
  const [position, setPosition] = useState(0);
  const [duration, setDuration] = useState(0);
  const src = lessonAssetUrl(asset.assetId);

  const update = (next: MediaStatus) => {
    statusHandler.current(asset.assetId, next);
    if (mounted.current) setStatus(next);
  };
  const send = (action: LessonMediaEvent["action"]) => events.current.send({ action, assetId: asset.assetId }, (event) => eventHandler.current(event));
  const fail = async (message: string) => {
    desiredPlayback.current = false;
    playing.current = false;
    audio.current?.pause();
    update("error");
    if (mounted.current) setError(message);
    await send("media_error").catch(() => false);
  };
  const ready = async () => {
    try {
      const sent = await send("media_ready");
      if (!sent) throw new Error("Your tutor could not confirm this media is ready. Check your connection and retry.");
      if (mounted.current) { update("ready"); setError(null); }
    } catch (reason) { await fail(reason instanceof Error ? reason.message : "Could not load the question media."); }
  };

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      desiredPlayback.current = false;
      if (playing.current) {
        playing.current = false;
        // A cursor/attempt change must not leave the tutor microphone locked.
        void send("media_pause").catch(() => false);
      }
      audio.current?.pause();
    };
    // Instance is keyed by the immutable asset and question attempt.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const stop = async (ended = false) => {
    desiredPlayback.current = false;
    audio.current?.pause();
    if (!playing.current) return;
    playing.current = false;
    setPending(true);
    try {
      if (!await send(ended ? "media_ended" : "media_pause")) throw new Error("Your clip is paused, but your tutor could not be resumed. Check your connection and retry.");
      update("ready");
    } catch (reason) { update("error"); setError(reason instanceof Error ? reason.message : "Could not resume your tutor."); }
    finally { if (mounted.current) setPending(false); }
  };

  const play = async (replay = false) => {
    const player = audio.current;
    if (!player || disabled || pending || status === "loading" || status === "error") return;
    desiredPlayback.current = true;
    playing.current = true;
    setPending(true);
    try {
      // SessionShell silences tutor audio synchronously, then suspends microphone
      // capture and tells the worker before this player becomes audible.
      if (!await send("media_play")) throw new Error("Could not pause your tutor for this clip. Check your connection and retry.");
      if (!mounted.current || !desiredPlayback.current) { await send("media_pause"); return; }
      if (replay) player.currentTime = 0;
      await player.play();
      update("playing");
    } catch (reason) { await fail(reason instanceof Error ? reason.message : "Playback was blocked. Press retry, then play again."); }
    finally { if (mounted.current) setPending(false); }
  };

  useEffect(() => { if (disabled && playing.current) void stop(); }, [disabled]); // eslint-disable-line react-hooks/exhaustive-deps

  return <figure className={`question-media question-media--${asset.kind}`} aria-label={asset.title} data-media-status={status}>
    <figcaption><span>{asset.kind === "audio" ? "Listening clip" : "Question image"}</span><strong>{asset.title}</strong></figcaption>
    {asset.kind === "image" ? <>
      <button ref={expandButton} type="button" className="question-media__image" disabled={status !== "ready"} aria-label={`Expand ${asset.title}`} onClick={() => dialog.current?.showModal()}>
        {/* Authenticated same-origin image; decoding is the readiness boundary. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img key={version} src={src} alt={asset.alt ?? asset.title} onLoad={async (event) => {
          const image = event.currentTarget;
          try { await acknowledgeDecodedImage(image, ready, () => mounted.current && generation.current === version); }
          catch { if (mounted.current && generation.current === version) await fail("This question image could not be decoded. Retry loading it."); }
        }} onError={() => void fail("This question image could not be loaded. Retry loading it.")} />
        <span className="question-media__expand">Expand image ↗</span>
      </button>
      <dialog ref={dialog} className="question-image-dialog" aria-label={asset.title} onClose={() => expandButton.current?.focus()}>
        <header><strong>{asset.title}</strong><button type="button" onClick={() => dialog.current?.close()} autoFocus aria-label="Close enlarged image">Close ×</button></header>
        <div tabIndex={0} aria-label="Enlarged question image. Scroll to inspect.">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={src} alt={asset.alt ?? asset.title} />
        </div>
      </dialog>
    </> : <>
      <audio ref={audio} key={version} src={src} preload="metadata" onLoadedMetadata={(event) => { if (generation.current !== version) return; setDuration(event.currentTarget.duration); void ready(); }} onTimeUpdate={(event) => setPosition(event.currentTarget.currentTime)} onEnded={() => void stop(true)} onError={() => void fail("This listening clip could not be loaded or played. Retry loading it.")} />
      <div className="question-media__transport">
        <button type="button" className="question-media__play" disabled={disabled || pending || status === "loading" || status === "error"} onClick={() => void (playing.current ? stop() : play())}>{pending ? "Please wait…" : status === "playing" ? "Pause clip" : "Play clip"}</button>
        <button type="button" disabled={disabled || pending || status === "loading" || status === "error"} onClick={() => void play(true)} aria-label={`Replay ${asset.title}`}>↺ Replay</button>
        <span aria-label="Playback position">{timeLabel(position)} / {timeLabel(duration)}</span>
      </div>
      <input className="question-media__seek" type="range" aria-label={`Seek in ${asset.title}`} min={0} max={Number.isFinite(duration) ? duration : 0} step="any" value={position} disabled={disabled || pending || status === "loading" || status === "error" || !Number.isFinite(duration)} onChange={(event) => { const value = Number(event.target.value); if (audio.current) audio.current.currentTime = value; setPosition(value); }} />
      <p className="question-media__hint">{tutorConnected ? "Your tutor and microphone pause while you listen." : "Playback preview. No tutor or microphone is connected."}</p>
    </>}
    {status === "loading" ? <p role="status">Loading {asset.kind === "image" ? "question image" : "listening clip"}…</p> : null}
    {error ? <div className="question-media__error" role="alert"><p>{error}</p><button type="button" disabled={disabled || pending} onClick={async () => {
      setPending(true);
      try {
        // A retry also releases any failed playback stop once connectivity returns.
        if (asset.kind === "audio" && !await send("media_pause")) throw new Error("Your tutor is still unreachable. Check your connection before retrying.");
        generation.current += 1;
        setError(null); update("loading"); setVersion(generation.current);
      } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not retry the media."); }
      finally { setPending(false); }
    }}>Retry media</button></div> : null}
  </figure>;
}
