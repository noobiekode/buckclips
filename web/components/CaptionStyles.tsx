"use client";

import { CAPTION_STYLES } from "@/lib/api";

/** The caption style gallery: a preview card per style, rendered by buckclips itself
 *  (scripts/caption_previews.py), and the chosen style's description underneath. */
export function CaptionStyles({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  const chosen = CAPTION_STYLES.find((c) => c.id === value);
  return (
    <div>
      <div className="styles" role="radiogroup" aria-label="Caption style">
        {CAPTION_STYLES.map((c) => (
          <button
            key={c.id}
            role="radio"
            aria-checked={value === c.id}
            className={`style-card ${value === c.id ? "on" : ""}`}
            onClick={() => onChange(c.id)}
            title={c.hint}
          >
            <div className="sample">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={`/captions/${c.id}.webp`} alt={`${c.name} captions: ${c.hint}`} loading="lazy" />
              {value === c.id && <span className="style-check" aria-hidden="true">✓</span>}
            </div>
            <div className="meta">
              <b className="small">{c.name}</b>
            </div>
          </button>
        ))}
      </div>
      {chosen && <p className="tiny faint style-hint">{chosen.hint}</p>}
    </div>
  );
}
