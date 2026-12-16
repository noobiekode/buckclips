"use client";

/** Safe zones (ADR 0033): the parts of a 9:16 short that an app covers with its own
 *  buttons, channel name and description. The measurements come from the engine
 *  (`/settings` → `safe_zones`), so these drawings match what the renderer avoids. */

export type SafeZoneId = "all" | "tiktok" | "shorts" | "reels" | "none";
export interface Zone {
  top: number;
  bottom: number;
  left: number;
  right: number;
}

export const SAFE_ZONE_OPTIONS: { id: SafeZoneId; name: string; hint: string }[] = [
  { id: "all", name: "All apps", hint: "Clear of TikTok, Shorts and Reels at once" },
  { id: "tiktok", name: "TikTok", hint: "Only TikTok's buttons and caption" },
  { id: "shorts", name: "YouTube Shorts", hint: "Only Shorts' buttons and title" },
  { id: "reels", name: "Instagram Reels", hint: "Only Reels' buttons and caption" },
  { id: "none", name: "Off", hint: "Captions stay where they're set" },
];

const pct = (n: number) => `${(n * 100).toFixed(2)}%`;

/** A tiny phone with the covered edges shaded, for the picker tiles. */
function MiniPhone({ zone }: { zone: Zone | undefined }) {
  const z = zone ?? { top: 0, bottom: 0, left: 0, right: 0 };
  return (
    <span className="mini-phone" aria-hidden="true">
      <span className="cover" style={{ top: 0, left: 0, right: 0, height: pct(z.top) }} />
      <span className="cover" style={{ bottom: 0, left: 0, right: 0, height: pct(z.bottom) }} />
      <span className="cover" style={{ top: pct(z.top), bottom: pct(z.bottom), right: 0, width: pct(z.right) }} />
      <span className="cover" style={{ top: pct(z.top), bottom: pct(z.bottom), left: 0, width: pct(z.left) }} />
      <span className="text-line" style={{ top: pct(z.top + (1 - z.top - z.bottom) * 0.72), left: pct(z.left + 0.08), right: pct(z.right + 0.08) }} />
    </span>
  );
}

export function SafeZonePicker({
  value,
  onChange,
  zones,
  disabled = false,
}: {
  value: SafeZoneId;
  onChange: (id: SafeZoneId) => void;
  zones: Record<string, Zone> | undefined;
  disabled?: boolean;
}) {
  const chosen = SAFE_ZONE_OPTIONS.find((o) => o.id === value);
  return (
    <div>
      <div className="zone-options" role="radiogroup" aria-label="Keep captions clear of">
        {SAFE_ZONE_OPTIONS.map((o) => (
          <button
            key={o.id}
            role="radio"
            aria-checked={value === o.id}
            className={`zone-option ${value === o.id ? "on" : ""}`}
            disabled={disabled}
            onClick={() => onChange(o.id)}
            title={o.hint}
          >
            <MiniPhone zone={zones?.[o.id]} />
            <b className="small">{o.name}</b>
          </button>
        ))}
      </div>
      {chosen && <p className="tiny faint style-hint">{chosen.hint}</p>}
    </div>
  );
}

/** Shades what an app covers on top of a 9:16 video, with mock buttons and text. */
export function PhoneOverlay({ zone, app }: { zone: Zone; app: SafeZoneId }) {
  const label = SAFE_ZONE_OPTIONS.find((o) => o.id === app)?.name ?? "";
  const buttons = app === "reels" ? 4 : 5;
  return (
    <div className="phone-overlay" aria-hidden="true">
      <div className="cover band" style={{ top: 0, left: 0, right: 0, height: pct(zone.top) }}>
        <span className="mock-top" />
      </div>
      <div className="cover band" style={{ bottom: 0, left: 0, right: 0, height: pct(zone.bottom) }}>
        <span className="mock-text">
          <span className="mock-line strong" />
          <span className="mock-line" />
          <span className="mock-line short" />
        </span>
      </div>
      <div className="cover" style={{ top: pct(zone.top), bottom: pct(zone.bottom), right: 0, width: pct(zone.right) }} />
      <div className="cover" style={{ top: pct(zone.top), bottom: pct(zone.bottom), left: 0, width: pct(zone.left) }} />
      {zone.right > 0 && (
        <div className="mock-buttons" style={{ right: 0, width: pct(Math.max(zone.right, 0.1)), bottom: pct(zone.bottom) }}>
          {Array.from({ length: buttons }, (_, i) => (
            <span key={i} className="mock-button" />
          ))}
        </div>
      )}
      <span className="zone-label">Covered by {label}</span>
    </div>
  );
}
