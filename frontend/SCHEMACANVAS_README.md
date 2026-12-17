# SchemaCanvas V3 — Saved SourceConfigs and immutable version management

## Installation

Extract the ZIP into the existing `data-transformation-poc` repository root. Merge the `frontend/` directory and replace the supplied files (preserve any unrelated local edits first). This is a complete overlay based on SchemaCanvas V2.2, including the existing editor, styles and public icon. It does not include or modify your backend, package.json, package-lock.json, main.tsx or Vite proxy. No new dependencies.

Start the updated backend (`python -m uvicorn app.main:app --reload` in backend) and frontend (`npm run dev` in frontend). The existing Vite `/api` proxy is required.

## Workflows

- Schema Editor: infer a JSON Schema from a dataset, edit structure and configuration metadata, and save a new SourceConfig (POST /api/source-configs). The backend generates the UUID and version 1.
- Saved Configurations: the library loads one summary per UUID from GET /api/source-configs. Search by name, description or UUID; refresh the listing; open the latest revision. Open retrieves the complete configuration from GET /api/source-configs/{source_id}. No re-inference is necessary.
- Existing configuration: edit schema, name or description, optionally enter a revision note, then Save New Version. The frontend sends the loaded `base_version` to POST /api/source-configs/{source_id}/versions. The backend assigns the next version and preserves the UUID. An unchanged draft cannot be resubmitted as a revision. The API client accepts both 201 (created) and 200 (unchanged).
- Save as New Configuration: intentionally create a separate UUID and version 1, with confirmation. Duplicate names are permitted.
- Version history: expand the history panel to retrieve GET /api/source-configs/{source_id}/versions. Open a specific revision with GET /api/source-configs/{source_id}?version=N. Historical revisions are read-only. To restore a historical snapshot, explicitly choose Restore as new version. The frontend submits the historical contents with the latest version observed in history as `base_version` (and a revision note). The backend still checks that the base is current. If historical contents already match the latest revision, the backend returns the existing latest version without an extra write.
- Conflict: a 409 on a revision preserves the draft and prevents another ordinary revision attempt against the stale base. Reload the latest (confirm before discarding edits), inspect history, export the current raw schema or save a separate copy. No automatic merge or overwrite.
- Switching tabs preserves the editor draft. Opening another configuration, starting a new draft or re-inferring asks before discarding unsaved content. An unsuccessful load leaves the old editor intact. Unsaved drafts are in memory only; refreshing the browser clears them.

## Existing editor behaviour

Focus mode, field search, structural add/remove/rename/duplicate, array item editing, constraints, descriptions, undo/redo (100 edits), reset, and raw JSON export remain available. Reset restores the schema at the beginning of the current editing session (inferred or loaded), not necessarily the latest saved version, and is undoable. The current SourceConfig metadata and save baseline are separate from schema undo/redo. Export downloads the raw schema, not the metadata wrapper. Historical versions can be browsed/exported but not edited in place. The original graphite/ivory/teal/sage/amber visual identity is unchanged. No backend health placeholder or polling.

## Backend contract

| Method | Path | Response |
| --- | --- | --- |
| GET | /api/sources | {files, count} |
| POST | /api/source-configs/infer | {schema} |
| POST | /api/source-configs | complete saved config |
| GET | /api/source-configs | {count, configs} |
| GET | /api/source-configs/{source_id}?version=N | complete config |
| GET | /api/source-configs/{source_id}/versions | {source_id, latest_version, count, versions} |
| POST | /api/source-configs/{source_id}/versions | complete saved config |

The `version` query parameter is optional. The listing and history return summaries without schemas. The revision request includes name, description, schema, base_version, change_note. Existing v1 artifacts without parent_version or change_note are supported. S3 writes and revision allocation remain exclusively in the backend.

## Verification and limitations

All 14 TS/TSX files passed TypeScript transpilation syntax diagnostics. API client, schema types, schema utilities and snapshot utilities passed strict TypeScript compilation; mocked fetch assertions passed for listing, loading, version history, creation, 201/200 revision responses, 409 conflicts and invalid responses. A full Vite build/browser integration was not run because the container lacks the project's installed React dependencies and live backend/AWS access. No GitHub or AWS modifications were performed. Server-side create request idempotency, automated merging and full JSON Schema validation are not part of this release.
