# Mapping Studio V0.1

## Install

Extract the ZIP in the root of `data-transformation-poc` (the folder containing
`backend/` and `frontend/`). The archive uses paths relative to that root.
Allow replacement of the two existing navigation files. No dependency installation
or environment change is required beyond the existing project setup.

Run the existing backend as usual, then in `frontend/` run:

    npm run dev

Open Mapping Studio from the sidebar. Focus mode remains available.

## What is included

- Load saved SourceConfig and TargetConfig using the existing API clients; select
  explicit saved versions. Changing a loaded schema clears the draft with confirmation.
- Read-only schema panels with search and expand/collapse. Select multiple source
  fields in the desired order and a target field.
- Direct connect (one source + one target), including dragging a source field onto
  a target field. Or choose a transformation and add a node.
- All 81 enabled registry entries are available from the exact supplied
  `transformation_registry(1).json`, copied unchanged as a public read-only snapshot.
- Contextual selection based on input/output type where inferable; turn off the
  filter to browse the whole registry.
- Named input ports, variadic input rows, order controls, literal JSON inputs,
  references to earlier nodes, parameter forms, null/error policy choices,
  registry examples and handler hints.
- Assign an output to a target field or keep it as an intermediate result.
  Use **Chain another transformation** or choose an earlier node output.
- Basic draft checks (required inputs and parameters, type hints, duplicate and
  overlapping target assignment, selected constraints). Inspect the draft JSON
  with **View draft**. Navigation within the app preserves the session draft.

## Registry source

The current backend has no transformation registry API. The immutable snapshot
is used by default, with no new Python or Node dependencies. Later, once the
backend exposes the same complete registry shape, optionally set
`VITE_TRANSFORMATION_REGISTRY_URL` in the frontend's environment file to that
endpoint and restart Vite. The UI uses that response instead of the snapshot.

This is a frontend design release. All registry handlers are marked planned.
MappingConfig serialization, S3 persistence, compiler and execution are not included.
The inspectable draft is local UI state, not an agreed backend data model.

Nested object fields can be selected; array values can be mapped as whole
collections or composed with array/object functions. Implicit array iteration,
array-item field mapping and union-branch scopes are deliberately not inferred.
Exact logical descriptor validation and Spark type resolution require the future
backend/data-type registry; complex parameters can be edited as JSON.
Registry filters and draft checks are advisory, not a guarantee of executable
or FHIR-conformant output. Refreshing the browser loses the session draft.

## Verification

- Compared the replaced navigation files against GitHub main tree
  `5c61260c4d28b30fa46782d69ce5edaf4458c406`.
- `npm run build` and `npm run lint` passed.
- Local unit checks: all 81 definitions, defaults, port cardinalities, field
  scopes, concatenate, split/extract type resolution, date parameters, cast
  descriptors and parameter validation.
- Interactive browser verification could not run: the environment's Chromium
  executable is missing. Real AWS API calls and Glue execution were not tested.

No existing frontend schema model, backend model, backend file, API client,
package manifest, lockfile, or configuration module was changed.
