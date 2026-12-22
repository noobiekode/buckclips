"use client";

import { useEffect, useState } from "react";

/** Store only the explicitly supplied presentation settings in this browser. */
export function Presets<T>({ label, value, apply }: { label: string; value: T; apply: (v: T) => void }) {
  const key = "buckclips:v1:" + label;
  const [items, setItems] = useState<[string, T][]>([]);
  const [error, setError] = useState(false);
  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(key) ?? "[]");
      if (Array.isArray(saved)) setItems(saved);
    } catch { setError(true); }
  }, [key]);

  function persist(next: [string, T][]) {
    try {
      localStorage.setItem(key, JSON.stringify(next));
      setItems(next);
    } catch { setError(true); }
  }

  return (
    <div className="row preset-list">
      <button className="btn small" onClick={() => {
        const name = window.prompt("Name this " + label)?.trim();
        if (!name) return;
        if (items.some(([n]) => n === name) && !window.confirm("Replace “" + name + "”?")) return;
        persist([...items.filter(([n]) => n !== name), [name, value]]);
      }}>Save {label}</button>
      {items.map(([name, settings]) => (
        <span className="row tight" key={name}>
          <button className="btn small ellipsis" onClick={() => apply(settings)}>{name}</button>
          <button className="btn small ghost" aria-label={"Delete " + name} onClick={() => {
            if (window.confirm("Delete “" + name + "”?")) persist(items.filter(([n]) => n !== name));
          }}>×</button>
        </span>
      ))}
      {error && <span role="alert">Browser storage unavailable</span>}
    </div>
  );
}
