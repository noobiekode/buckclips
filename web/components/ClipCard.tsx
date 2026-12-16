"use client";

import { useRef, useState } from "react";
import { Clip, fileUrl, fmtTime, scoreOf } from "@/lib/api";
import { useCopy } from "@/lib/hooks";

interface Props {
  project: string;
  clip: Clip;
  badge?: React.ReactNode;
  onEdit?: (clip: Clip) => void;
  onRender?: () => void;
}

export function ScoreBadge({ score }: { score: number | null }) {
  if (score == null) return null;
  const cls = score >= 75 ? "s-high" : score >= 50 ? "s-mid" : "s-low";
  return (
    <div className={`score ${cls}`} title="How strong this moment is (signals + AI review)">
      {score}
      <small>SCORE</small>
    </div>
  );
}

/** A clip: preview (plays on hover), score, text, copy and download. */
export function ClipCard({ project, clip, badge, onEdit, onRender }: Props) {
  const [copy, copied] = useCopy();
  const [playing, setPlaying] = useState(false);
  const videoRef = useRef<HTMLVideoElement>(null);
  const video = fileUrl(project, clip.video, clip.version);
  const poster = clip.thumbnail ? fileUrl(project, clip.thumbnail, clip.version) : undefined;
  const tags = clip.hashtags.map((t) => `#${t}`).join(" ");
  const k = (what: string) => `${clip.video}:${what}`;
  const name = `${clip.title.replace(/[^\p{L}\p{N} _-]+/gu, "").trim().slice(0, 60) || clip.id}.mp4`;
  const hoverPlay = (on: boolean) => {
    const v = videoRef.current;
    if (!v || playing) return;
    if (on) {
      v.muted = true;
      v.play().catch(() => undefined);
    } else {
      v.pause();
    }
  };

  return (
    <div className="card">
      <div className="clip-media" onMouseEnter={() => hoverPlay(true)} onMouseLeave={() => hoverPlay(false)}>
        <ScoreBadge score={scoreOf(clip)} />
        {clip.missing ? (
          <div className="missing">
            <div className="stack" style={{ alignItems: "center" }}>
              <span>The video file isn&apos;t on disk any more.</span>
              {onRender && (
                <button className="btn small" onClick={onRender}>
                  Render again
                </button>
              )}
            </div>
          </div>
        ) : (
          <>
            <video
              ref={videoRef}
              src={video}
              poster={poster}
              preload="metadata"
              playsInline
              loop={!playing}
              controls={playing}
              onClick={() => {
                if (!playing) {
                  setPlaying(true);
                  const v = videoRef.current;
                  if (v) {
                    v.muted = false;
                    v.currentTime = 0;
                    v.play().catch(() => undefined);
                  }
                }
              }}
              style={{ cursor: playing ? "default" : "pointer" }}
            />
            {!playing && <span className="dur">{fmtTime(clip.duration)}</span>}
          </>
        )}
      </div>
      <div className="body">
        <div className="ctitle">{clip.title}</div>
        {clip.caption && clip.caption !== clip.title && <div className="caption">{clip.caption}</div>}
        {tags && <div className="tags">{tags}</div>}
        <div className="chips">
          {badge}
          {clip.plan && <span className="chip">at {fmtTime(clip.plan.start)}</span>}
          {clip.categories.slice(0, 3).map((c) => (
            <span key={c} className="chip">
              {c}
            </span>
          ))}
          {clip.text_source === "fallback" && (
            <span className="chip warn" title="Written without an AI key">
              basic title
            </span>
          )}
        </div>
        {clip.why && (clip.why.reason || clip.why.signals.length > 0) && (
          <details className="why">
            <summary>Why this clip</summary>
            {clip.why.reason && <p>{clip.why.reason}</p>}
            {clip.why.hook && <p>Hook: “{clip.why.hook}”</p>}
            {clip.why.signals.length > 0 && <p>Signals that agreed: {clip.why.signals.join(", ")}</p>}
          </details>
        )}
        <div className="actions">
          <button className={`btn small ${copied === k("post") ? "done" : ""}`} onClick={() => copy(clip.post_text, k("post"))} title="Copy description and hashtags">
            {copied === k("post") ? "✓ Copied" : "Copy post"}
          </button>
          <button className={`btn small ${copied === k("title") ? "done" : ""}`} onClick={() => copy(clip.title, k("title"))}>
            {copied === k("title") ? "✓ Copied" : "Copy title"}
          </button>
        </div>
        <div className="actions" style={{ paddingTop: 0 }}>
          {!clip.missing && (
            <a className="btn small" href={video} download={name}>
              ⬇ Video
            </a>
          )}
          {onEdit && clip.plan && (
            <button className="btn small" onClick={() => onEdit(clip)}>
              ✎ Edit
            </button>
          )}
          {poster && (
            <a className="btn small icon" href={poster} download={`${clip.id}-thumbnail.jpg`} title="Download thumbnail">
              🖼
            </a>
          )}
        </div>
      </div>
    </div>
  );
}
