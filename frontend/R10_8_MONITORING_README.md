# R10.8 — Native Spark Monitoring

This is a cumulative R10 frontend patch. Extract the archive into the project root, allow replacements, and restart the frontend development server. No backend files, schemas, dependencies, registries, Docker files or environment files are changed by this patch.

```cmd
cd frontend
npm run build
npm run dev
```

## Monitoring

The Monitoring navigation item provides two tabs, both showing native Apache Spark interfaces in an iframe:

- Live Spark UI: `/spark-live/` goes to `http://127.0.0.1:4040/`.
- Spark History Server: `/spark-archive/` goes to `http://127.0.0.1:18080/`.

Refresh reloads the selected native UI. Open native UI opens the actual Spark port in a new browser tab. Leaving the Monitoring page unmounts the iframe. No metrics are synthesized and there is no additional monitoring API.

The local Vite proxy keeps the iframe on the same origin as the application, forwards Spark's link-generation context, and rewrites local redirects. Spark's existing security headers are preserved. Both Vite dev and preview modes use these routes. The production static bundle by itself does not provide a reverse proxy; a deployed host would need equivalent routes.

## Runtime prerequisites (not changed by this ZIP)

The Spark application and History Server must actually run, on the same host as the Vite development server and browser.

- Publish container ports `4040` and `18080` to host loopback only. When recreating the manually managed container, add `-p 127.0.0.1:4040:4040 -p 127.0.0.1:18080:18080` to its existing docker run options. Docker cannot add these mappings to an already-created container. Do not recreate it while an execution is active.
- Live UI is available only while the Spark application is alive and has selected port 4040.
- For History Server, create a writable event log directory mounted persistently outside the temporary execution workspace, e.g. container path `/spark-events`. Enable event logging in the runner with `spark.eventLog.enabled=true` and `spark.eventLog.dir=file:///spark-events`. Configure History Server to read the same directory using `spark.history.fs.logDirectory=file:///spark-events` and start it separately. The History Server must have sufficient memory alongside the Spark driver.
- Keep the Spark ports and Vite dev server local to this POC. The Spark UI may expose execution and environment information and may offer job controls. Do not publish these services publicly.
- Previously completed apps without event logs do not appear in History Server.

Before testing the iframe, check that both native URLs work directly in the browser (while a Spark app is running for port 4040). Some Spark-native links may not respect a reverse-proxy prefix; the direct link remains available as a fallback.

Reference: Apache Spark 3.5.0 security documentation, https://dist.apache.org/repos/dist/release/spark/docs/3.5.0/security.html (frame policy and network ports).

## Validation

The production TypeScript/Vite build, lint for modified sources, the 23 previous R10 smoke tests and the mock proxy smoke test passed.

Optional offline proxy test, only when local ports 4040 and 18080 are free:

```cmd
node --test tests/monitoring-proxy-smoke.mjs
```

This tests routing, static paths, API paths, context headers and redirects with fake HTTP services. It does not run Spark. The actual iframe and Spark UI navigation still need to be tested on your machine after the runtime ports and event logging are configured.
