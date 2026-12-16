# buckclips (CLI)

The command-line interface for buckclips. See the [project README](../README.md) for the quickstart.

```bash
buckclips doctor             # check ffmpeg, encoders, optional extras
buckclips run <url-or-file>  # full pipeline
buckclips run <url> --yes --max-cost 0.25 --max-height 720   # unattended, capped
buckclips --help
```

The CLI is a thin layer: every command calls `buckclips` core functions. Pipeline logic never lives here.
