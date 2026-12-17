# SchemaCanvas V2.1 — Source Configuration editor

Apply this ZIP to the repository root, merging its `frontend/` directory with the existing frontend. Replace the supplied files only. It preserves your package.json, package-lock.json, Vite proxy, main.tsx and all backend files. Based on the V1 archive; keep a copy of any local changes to files included here before replacing them.

## Run

Backend (from backend, with its virtual environment): `python -m uvicorn app.main:app --reload`

Frontend (from frontend): `npm run dev`. Existing V1 dependencies are sufficient. Open http://localhost:5173.

## Edit a schema

1. Choose an NDJSON dataset, enter sample count, and click Infer Schema. The response is standard JSON Schema.
2. Select Root or an object, then Add field. The toolbar identifies the destination object. Select an array's object item to add properties within that array. Empty arrays with no item definition offer Define items; an existing unconstrained item can be given a type through Replace type.
3. The three-dot action control on a property offers Rename, Duplicate, Replace type, and Remove. The selected field inspector also exposes relevant actions and editable required, nullable, type and description controls. Primitive unions can be edited using checkboxes. Replace type deliberately rebuilds the selected node and requires confirmation. Root is not replaceable/removable.
4. Undo/Redo maintain up to 100 prior edits. Reset restores the inferred schema and is itself undoable. New inference starts a fresh editing session.
5. View JSON or Export to download the current edited JSON Schema to your device. The export is a schema document, not a saved SourceConfig wrapper. Reloading the app discards in-memory state.
6. Focus mode in the top-right hides the sidebar and gives the editor extra space. It is not a network health indicator.

## V2.1: SourceConfig draft details

Use Name configuration in the persistence panel to enter a required name (1–100 characters after trimming) and an optional description. Apply details stores them in React state and updates the panel. Edit configuration details reopens the dialog. Cancel discards unapplied changes. New successful inference starts a new draft and asks before replacing existing details or edits. Schema undo/redo/reset operate on the schema only, not the metadata. Reload discards the draft. Export remains a raw JSON Schema export. Save SourceConfig remains disabled; no new API requests or S3 writes.

## Scope and limitations

- No S3 writes. Save SourceConfig is disabled until the persistence API exists.
- No health polling or new API endpoints. Existing GET /api/sources and POST /api/source-configs/infer are unchanged.
- Inference status shows requested sample count, not actual count.
- Schema operations target GenSON's standard subset (properties, required, type, items). Combined/boolean schema branches are shown where present, but general JSON Schema authoring (references, conditional schemas, full validation, etc.) is not implemented. Structural replacement preserves descriptive annotations, but replaces existing structure and validation constraints.
- All TypeScript/TSX files were syntax checked with the TypeScript compiler; structural utility code passed strict TypeScript compilation and Node assertion checks. V2.1 files were syntax checked; the full React/Vite build and browser-to-backend integration were not run in the local project environment.
