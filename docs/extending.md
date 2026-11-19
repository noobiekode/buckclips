# Extending buckclips

> Step-by-step guides are added as each extension point lands. Planned guides:

- Add a pipeline stage (A1)
- Add a download source (A2)
- Add a chat source plugin (A2 / A11)
- Add a signal to the highlight scorer (A4)
- Add a layout (A9)
- Add a caption style (A8)

Extension points are discovered through Python entry points ([ADR 0010](decisions/0010-job-queue-and-plugin-entry-points.md)), so you can ship extensions as separate packages without forking.
