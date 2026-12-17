# SchemaCanvas V2.2 — SourceConfig persistence

Merge the archive's `frontend/` folder into the existing repository, replacing supplied files. This is the complete V2.1 frontend overlay with persistence changes; package.json, package-lock.json, Vite proxy, main.tsx and backend files are not included or modified. Preserve any local changes before replacing files.

## Run

Use the existing backend and frontend (`python -m uvicorn app.main:app --reload` in backend, `npm run dev` in frontend). No new dependencies.

## Save a SourceConfig

Infer a schema, edit it, and name the configuration. Save SourceConfig submits the name, description and current schema to POST /api/source-configs. If the name is missing, the details dialog opens first; its Save configuration action submits the request. The name is required (1–100 characters), description optional (up to 2,000 characters). The backend generates ID, version and timestamps. During a save, edits and duplicate submissions are disabled. Success displays the returned ID, version and UTC creation time. Errors retain the draft and show that the save was not confirmed.

The last confirmed request snapshot is retained in memory. Editing it changes the status to Unsaved changes; Save as new configuration asks for confirmation and creates a new UUID rather than updating the original. Identical current content cannot be saved twice in the same session. Network retries can still create duplicate artifacts; there is no server-side idempotency. If a save fails, retry requires confirmation. Selecting different inference inputs disables saving until the inputs match the displayed result or a new inference completes. New successful inference clears local save state; previously persisted S3 artifacts remain intact. Reload clears in-memory state. Listing and loading saved configs and creating subsequent versions are future work.

## Existing editor

Select objects or Root to add fields. Three-dot field actions and the inspector support renaming, duplicating, removing and replacing fields, defining array items, editing required/nullable flags and descriptions. Undo/redo hold up to 100 edits; reset restores the inferred schema and is undoable. Export downloads raw JSON Schema, not the stored SourceConfig wrapper. Focus mode hides the sidebar. Inference status reports requested sample count rather than actual count. Editing targets the standard JSON Schema subset returned by GenSON; general JSON Schema authoring and full metaschema validation remain out of scope.

## Verification

TypeScript/TSX syntax checked; API client and schema types compiled with strict TypeScript. Mocked fetch assertions cover create request, returned metadata and API errors. Full Vite build and live browser/S3 integration were not executed in the user's environment.
