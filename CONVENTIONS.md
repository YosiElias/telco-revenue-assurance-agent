# Conventions

Only what lint and type checking cannot enforce. Everything else is a rule in
`packages/configs/` — a package never redefines a shared lint, type, or format
rule; it extends the shared config.

## Repo shape

- **Make targets are the only supported entry point.** Anything worth running
  twice is a Make target, never a command in a README. No target — and no
  engineer — runs `oc` or `kubectl`; cluster interaction is Helm.
- **Adding a Python package**: drop a `pyproject.toml` under `packages/`
  (hatchling, `src/<name>/` layout, dist name = import name). The uv workspace
  glob picks it up automatically — no root edit needed. Node packages get a
  `package.json` and join the pnpm workspace the same way.
- **Shared configuration** lives in `packages/configs/` only: ruff, mypy,
  prettier, eslint base, tsconfig base. A package references them (Makefile
  flags, `extends`, or import) and may add to them, never override a rule.
- **Workspace-level files** (root `pyproject.toml`, `package.json`, `Makefile`,
  lockfiles) are owned by the foundation. Route a needed change there through
  the foundation owner rather than editing shared files from a component.

## Domain naming

Dataset columns keep their **source-verbatim names** (`CustomerID`,
`TotalBillAmount`, `Plan_Type` on transactions). Quickstart-added fields are
**snake_case** (`run_id`, `dollar_weight`, `plan_type` on customers). Never
rename a source column on its way through a DTO — the contracts froze these
names.

## Where logic lives

- `packages/data` owns **all** SQL, the entire schema, and the single Alembic
  chain. No other package writes SQL or touches an ORM model; consumers use
  its public API (`API.md`) and the shipped fake.
- The backend owns the HTTP surface and the agent loop, and no SQL. Prediction
  tools hide serving protocols behind their frozen signatures; the agent loop
  and OGX never see an endpoint URL or a wire format.
- A cycle between two packages means the shared part belongs in `common`.

## Errors across boundaries

- Raise the types from `common.errors` — never a bare `Exception`. Mapping them
  onto the HTTP envelope (`contracts/errors.md`) is the backend's job alone.
- **Tool failures become data**, never exceptions through the agent loop:
  malformed arguments, unknown tools, and per-item batch failures come back as
  `role: tool` error results or in-place error slots so the model can recover.
- Availability failures are the exception: an unreachable model endpoint or
  database fails loudly (503 semantics), it is never silently bypassed and
  never retried inside the prediction tools — the cache absorbs repeats, and
  bounded retry/backoff (only where a constraint asks for it) goes through
  `common.resilience`.

## Async and settings

- Async everywhere below the route layer; no sync database calls on request
  paths. The one sanctioned sync surface is the Alembic migration entrypoint.
- Settings subclass `common.settings.BaseAppSettings`, one class per package.
  Required variables are fields without defaults, and the class is instantiated
  inside startup code (lifespan, Job `__main__`) — never at import — so a
  missing variable fails at startup with an error naming it.
- Every configurable value is an env var declared in the owning work unit's
  `env_vars` and rendered from Helm values; endpoint URLs are cluster
  configuration, never user input.

## Secrets

No secret literals anywhere — committed defaults are empty strings, and
`.env.example` carries names and descriptions only. In the cluster, secrets
arrive via `secretKeyRef` from a Kubernetes Secret. The forbidden-string scan
(`make scan-forbidden`) and `make verify-secrets` enforce this mechanically.

## Tests

- Per-package `tests/` directory **with an `__init__.py`** (mypy needs unique
  module names across packages), `conftest.py` for fixtures, one behaviour per
  test, observable behaviour only — a test that asserts internal structure
  blocks the next refactor.
- Packages with consumers ship an in-memory fake satisfying the same Protocol
  as the real implementation, and every consumer keeps a conformance test
  pinning the fake to the contract. No test requires a live service, a cluster,
  or a local runtime.
- Fixtures record wire-level responses (KServe V2, Flask, OGX) once and replay
  them; tests never call a real endpoint.

## The shared library

`packages/common/API.md` is the index of everything public in `common`. If a
symbol is not there, it is private — do not import it. Consume `common` (and
any sibling package) through its `API.md` and shipped fakes only, never its
source.
