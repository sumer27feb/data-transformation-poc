# SchemaCanvas R10 — Run workspace

## Install

Extract this ZIP in the **project root** (`data-transformation-poc/`), not inside `frontend/`. Allow replacement of the existing frontend files. The archive contains only changed/new frontend files; no backend, registry, environment, generated artifact, dependency or lockfile changes.

Base frontend: GitHub `sumer27feb/data-transformation-poc`, commit `bbfac1e1bb9aa9f4688e878b2d0cbc177b886c97`. The execution contract is based on your separately supplied R8 API tests and the R9 live run, because the latest GitHub commit does not yet register the executions router.

Start the existing backend with a single worker, and start the existing `spark-runtime` container manually. The frontend does not start or stop the Docker container.

From a Windows CMD prompt in the repository root:

```cmd
cd frontend
npm run build
node --test tests/run-api-smoke.cjs
npm run dev
```

Use `npm ci` first only if dependencies are not already installed.

## Use Run

- Open Run, or open an exact revision in Transform and click **Run artifact** to preselect it.
- Select a raw NDJSON object matching the artifact's source schema, give the execution a name and optionally a description, then submit.
- Follow the execution lifecycle. Only one execution runs at a time; the backend remains authoritative for conflicts and runtime blocking.
- Cancel a queued, preparing or running execution. Cancellation is a request until the backend confirms it. Persisting and terminal executions cannot be cancelled.
- Search/filter execution history and inspect Overview, Provenance, Outputs and Logs.
- Outputs shows accepted/rejected/input counts, the three S3 object keys, checksums and sizes. A SUCCEEDED job can still reject every record. Rejection is not the same as a Spark job failure.
- Logs are available when the backend has persisted a terminal log. Copy output keys or download the log. The current API provides output metadata, not output contents, and does not stream live logs.
- Polling pauses when leaving Run and resumes upon returning. Manual refresh reloads history and catalog data.

## Live check

For the existing complex healthcare artifact, select the matching `complex_healthcare_raw_test.ndjson` (the ten-record input previously tested in Databricks), if it has been uploaded to S3. That known test yielded 6 accepted / 4 rejected. The unrelated `hospital_c_complex.ndjson` has a different schema and yielded 0 accepted / 100 rejected during R9.

If execution history is not found, verify the actual backend OpenAPI includes `/api/executions` and the R8 router. The frontend cannot add missing backend endpoints.

## Tests and boundaries

The offline smoke suite verifies API response/request shapes, HTTP error handling, cancellation, results/logs, record reconciliation and initial/static rendering. A real browser interaction test and live S3/Docker execution must be verified on your machine; neither is claimed by these offline tests. No backend or persistence model is modified.
