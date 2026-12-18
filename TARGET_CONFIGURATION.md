# Target Configuration

TargetConfig is an independent, versioned output JSON Schema contract. It does not
reference an input dataset or a mapping. The backend assigns UUIDs and timestamps.

## API

All endpoints use `/api/target-configs`.

| Method | Route | Purpose |
| --- | --- | --- |
| POST | /validate | Validate an imported or edited `{"schema": {...}}` draft; no write |
| GET | /templates | Retrieve editable built-in templates |
| GET | /templates/{template_id} | Retrieve one template |
| POST | / | Create revision 1 (201) |
| GET | / | List the latest revision of each configuration |
| GET | /{target_id}?version=1 | Read a revision; omit version for latest |
| GET | /{target_id}/versions | List revision summaries, newest first |
| POST | /{target_id}/versions | Save a new immutable revision (201); unchanged contract returns 200 |

Create body:

```json
{
  "name": "Patient output",
  "description": "Illustrative output contract",
  "schema": {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {"patientId": {"type": "string", "minLength": 1}},
    "required": ["patientId"],
    "additionalProperties": false
  }
}
```

A revision request adds `base_version` and optional `change_note` to the same body.
A stale base or conditional S3 write conflict returns 409. A malformed JSON Schema
or invalid UUID returns 422. Previous revisions are never overwritten.
Artifacts are stored in `metadata/target_configs/<target_id>/v1.json` etc.
Override the prefix with `S3_TARGET_CONFIG_PREFIX`; ensure the IAM policy allows
list/get/put for the target prefix. Source configuration data is not modified.

## Local setup

From backend: install `pip install -r requirements.txt` and run
`python -m uvicorn app.main:app --reload`. Use the existing AWS configuration;
add the target prefix variable if overriding the default. For tests, install
`pip install -r requirements-test.txt` and run
`python -m unittest discover -s tests -v`.

From frontend: run `npm ci` then `npm run dev`. Select Target Configuration.
Blank schemas, imports (JSON Schema object only, up to 2 MB in the UI), built-in
templates and saved revisions are independent starting points. Apply validation
keywords in the selected-field inspector, then save the configuration. Schema
export exports only the contract, not UUID or history.

## Scope

Only object-root Draft 2020-12 schemas are supported. Backend validation checks
schema syntax, not transformed records. Required and nullability use native
JSON Schema semantics; constraints such as bounds, patterns, enum, additional
properties and formats are stored in the canonical schema. Format and default
are annotations unless later execution explicitly enforces/applies them.
References and advanced keywords may be preserved by imports but aren't resolved
or fully editable by the tree. Starter templates are examples, not official FHIR
profiles; the runtime mapping/validation engine and custom template publishing
are outside this increment.

API tests use in-memory S3-compatible storage. Live AWS permissions and S3
behavior still need environment-specific verification.
