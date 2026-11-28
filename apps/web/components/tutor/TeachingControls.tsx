"use client";

/**
 * The control bar over the board, bottom-left.
 *
 * Five round controls, left to right, and nothing else:
 *
 *   mic · pause/resume · tutor volume · download notes · hang up
 *
 * The mic is a filled circle while the student is live; the hang-up is the red
 * one and it ends the session (the header carries no End button). Chat has its
 * own panel and the paperclip lives in that panel's input row, so neither is a
 * control here; raise-hand is gone.
 *
 * Labels are the contract the acceptance tests hold onto (mic, pause, exit and
 * the rest keep their W1 names). Icons are lucide, sized for a 44 px tap target
 * (`--tap`).
 */
import React from "react";
import {
  Download,
  Mic,
  MicOff,
  Pause,
  Phone,
  Play,
  Volume2,
  VolumeX,
  type LucideIcon,
} from "lucide-react";

type IconName =
  | "pause" | "play" | "volume" | "muted" | "download" | "hangup" | "mic" | "micOff";

const ICONS: Readonly<Record<IconName, LucideIcon>> = Object.freeze({
  pause: Pause,
  play: Play,
  volume: Volume2,
  muted: VolumeX,
  download: Download,
  hangup: Phone,
  mic: Mic,
  micOff: MicOff,
});

function Icon({ name }: { name: IconName }) {
  const Glyph = ICONS[name];
  return <Glyph className="teaching-control__glyph" size={21} strokeWidth={2.1} aria-hidden="true" />;
}

function Control({ label, icon, active = false, danger = false, live = false, disabled = false, onClick }: {
  label: string; icon: IconName; active?: boolean; danger?: boolean; live?: boolean; disabled?: boolean; onClick: () => void;
}) {
  const classes = [
    "teaching-control",
    active ? "teaching-control--active" : "",
    danger ? "teaching-control--danger" : "",
    live ? "teaching-control--live" : "",
  ].filter(Boolean).join(" ");
  return (
    <button
      type="button"
      className={classes}
      aria-label={label}
      title={label}
      aria-pressed={active || undefined}
      disabled={disabled}
      onClick={onClick}
    >
      <Icon name={icon} />
    </button>
  );
}

export interface TeachingControlsProps {
  joined: boolean;
  busy: boolean;
  micMuted: boolean;
  paused: boolean;
  volumeMuted: boolean;
  notesReady: boolean;
  onPause: () => void;
  onVolume: () => void;
  onDownload: () => void;
  /** Hang up: ends the session. */
  onExit: () => void;
  onMicrophone: () => void;
}

export function TeachingControls(props: TeachingControlsProps) {
  return (
    <nav className="teaching-controls" aria-label="Lesson controls">
      <Control
        label={!props.joined ? "Allow microphone and start lesson" : props.micMuted ? "Unmute microphone" : "Mute microphone"}
        icon={props.micMuted ? "micOff" : "mic"}
        active={props.micMuted}
        live={props.joined && !props.micMuted}
        disabled={props.busy}
        onClick={props.onMicrophone}
      />
      <Control label={props.paused ? "Resume tutor audio" : "Pause tutor audio"} icon={props.paused ? "play" : "pause"} active={props.paused} disabled={!props.joined} onClick={props.onPause} />
      <Control label={props.volumeMuted ? "Turn tutor sound on" : "Mute tutor sound"} icon={props.volumeMuted ? "muted" : "volume"} active={props.volumeMuted} disabled={!props.joined} onClick={props.onVolume} />
      <Control label="Download lesson notes" icon="download" disabled={!props.notesReady} onClick={props.onDownload} />
      <Control label="Exit lesson" icon="hangup" danger onClick={props.onExit} />
    </nav>
  );
}
