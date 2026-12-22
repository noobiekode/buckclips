# buckclips web UI

Next.js with `output: "export"`: a static site served by `buckclips serve` next to the API (ADR 0014). All data comes from `/api/v1` in the browser; there is no Node server at runtime.

```bash
pnpm install
pnpm build          # → out/, which `buckclips serve` serves
pnpm dev            # http://localhost:3000; run `buckclips serve --dev-origin http://localhost:3000`
                    # and set NEXT_PUBLIC_API_BASE=http://127.0.0.1:8765
```

| Path | Page |
|---|---|
| `app/page.tsx` | Create clips with a link or upload, inline options and recent projects |
| `app/project/page.tsx` | A project: progress, clips, editor, live session screen, details |
| `app/live/page.tsx` | Start a live session; past sessions |
| `app/settings/page.tsx` | AI keys and environment checks (or the account, in the hosted edition) |
| `app/login/page.tsx` | Sign-in (only when the server reports `accounts: true`) |
| `lib/api.ts` | Typed API client; types mirror the server's JSON |

Dependencies are pinned to releases at least a few days old (pnpm's supply-chain policy rejects brand-new ones).

## Studio preferences

`components/Presets.tsx` stores creator presets and caption brand kits in localStorage. Video download naming is also browser-local. The empty Create screen uses `public/beat.mp4`, a synthetic 45-second audio spectrum with no third-party footage. Library exports contain metadata for the current filter.
