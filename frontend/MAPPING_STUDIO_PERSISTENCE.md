# Mapping Studio — S3 persistence (V0.2 frontend)

Extract the ZIP into the root of data-transformation-poc and overwrite the matching
frontend files. No backend files, registries, package dependencies, or lockfiles
are included. This patch assumes the V0.1 Mapping Studio is already installed.

## Run

1. Start the backend with the MappingConfig persistence endpoints.
2. Start the frontend as usual: `cd frontend`, `npm run dev`.
3. Open Mapping Studio, optionally enable Focus Mode.

## Save and load

- Load exact saved source and target schema versions. Schema editing remains outside Mapping Studio.
- Select a source and target field and use Direct connect, or choose a transformation and configure its inputs/parameters.
- Provide a mapping name. The save control stays visible and only enables when required target coverage and basic node checks pass.
- Unmapped optional target fields and unused source fields are permitted. Intermediate nodes must feed a later node.
- Save to create v1. Load a saved mapping/version to restore the exact pinned source and target schemas. Existing versions are immutable.
- Saving changes sends the current mapping ID and base_version. A stale base is rejected by the backend; reload the latest revision or save as a new MappingConfig.
- New mapping clears the editor's mapping identity and nodes but retains the selected schemas for convenience.
- Save as new mapping creates an independent ID. It requires confirmation.
- View JSON shows the canonical create payload (revisions additionally send base_version and change_note).

## Backend contract

GET/POST /api/mapping-configs
GET /api/mapping-configs/{mapping_id}?version=N
GET/POST /api/mapping-configs/{mapping_id}/versions

Registry versions come from the loaded transformation registry metadata. Literal
bindings contain JSON values, not editor strings. Source references are exact
schema field pointers; node references use prior node IDs. The frontend does
not send UI selection state, duplicate schemas, or draft-only fields.

## Validation boundaries

The frontend mirrors basic structural checks and required-property coverage of
the provided backend implementation. Whole-object assignments provisionally cover
descendants; an activated optional object requires its own required fields.
Unsupported coverage scopes are flagged. Type and parameter checks remain
approximate; the backend is authoritative. Compiler/runtime execution is not part
of this release. Loading a mapping pinned to an unavailable registry version
is rejected rather than silently migrating it.

## Verification

Production TypeScript/Vite build and lint of changed files passed. Local tests
passed for serialized payloads, literal null, nested required and optional object
coverage, escaped pointers, intermediate references, registry pins, five mocked
API routes, and forwarding backend validation errors. Browser smoke test could
not launch because the execution environment lacks a working Chromium binary.
Live FastAPI/S3 integration remains to be tested on the user's machine.
