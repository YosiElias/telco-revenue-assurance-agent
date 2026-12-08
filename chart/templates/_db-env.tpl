{{/*
Shared database env block, included identically by every DB consumer: the
backend Deployment, the migration Job and the seed Job.

POSTGRES_* arrive via secretKeyRef from the Secret the pgvector subchart
creates (name pgvector, keys host/port/dbname/user/password) — never as
literals. The connection string itself is assembled application-side in
packages/data (config.py), never as a Helm-templated URL.
*/}}
{{- define "telco.dbEnv" -}}
- name: POSTGRES_HOST
  valueFrom:
    secretKeyRef:
      name: {{ include "telco.pgvector.secretName" . }}
      key: host
- name: POSTGRES_PORT
  valueFrom:
    secretKeyRef:
      name: {{ include "telco.pgvector.secretName" . }}
      key: port
- name: POSTGRES_DB
  valueFrom:
    secretKeyRef:
      name: {{ include "telco.pgvector.secretName" . }}
      key: dbname
- name: POSTGRES_USER
  valueFrom:
    secretKeyRef:
      name: {{ include "telco.pgvector.secretName" . }}
      key: user
- name: POSTGRES_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ include "telco.pgvector.secretName" . }}
      key: password
- name: DB_POOL_SIZE
  value: {{ .Values.database.pool.size | quote }}
- name: DB_MAX_OVERFLOW
  value: {{ .Values.database.pool.maxOverflow | quote }}
- name: DB_STATEMENT_TIMEOUT
  value: {{ .Values.database.pool.statementTimeoutMs | quote }}
- name: EXPECTED_MIGRATION_VERSION
  value: {{ .Values.database.expectedMigrationVersion | quote }}
{{- end -}}
