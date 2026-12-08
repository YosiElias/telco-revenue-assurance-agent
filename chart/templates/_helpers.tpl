{{/* Fullname of this chart's own resources (release-aware, 63-char safe). */}}
{{- define "telco.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/* Component fullname: <fullname>-<component>. */}}
{{- define "telco.component.fullname" -}}
{{- printf "%s-%s" (include "telco.fullname" .) .component | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/* Standard labels for this chart's resources. */}}
{{- define "telco.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{ include "telco.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: {{ .Chart.Name }}
{{- end -}}

{{/* Selector labels; expects .component (short workload name). */}}
{{- define "telco.selectorLabels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{/*
Name of the Secret the pgvector subchart creates. The subchart's default
fullnameOverride is "pgvector" and ogx-ai's own template hardcodes that
Secret name, so the default must not change — this helper resolves it from
the subchart values instead of repeating the literal everywhere.
*/}}
{{- define "telco.pgvector.secretName" -}}
{{- .Values.pgvector.fullnameOverride | default "pgvector" -}}
{{- end -}}

{{/*
Storage Service name, mirroring the aws-compatible-storage fullname logic
from the subchart's own helpers so no template hardcodes the storage name.
*/}}
{{- define "telco.storage.fullname" -}}
{{- if (index .Values "aws-compatible-storage").fullnameOverride -}}
{{- (index .Values "aws-compatible-storage").fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default "aws-compatible-storage" (index .Values "aws-compatible-storage").nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Name of the S4 credentials Secret: s3.existingSecret when set (this chart
points the subchart at its own KServe-annotated Secret), otherwise the
subchart's <fullname>-credentials default.
*/}}
{{- define "telco.storage.secretName" -}}
{{- (index .Values "aws-compatible-storage").s3.existingSecret | default (printf "%s-credentials" (include "telco.storage.fullname" .)) -}}
{{- end -}}

{{/*
The S3 API port of the storage Service (RGW behind S4 — 7480, not MinIO's
9000), resolved from the subchart's service values.
*/}}
{{- define "telco.storage.s3Port" -}}
{{- (index .Values "aws-compatible-storage").service.s3Port | default 7480 -}}
{{- end -}}

{{/*
Scheme-less namespace-qualified storage endpoint for the KServe s3
annotation: <service>.<namespace>.svc.cluster.local:7480. A scheme prefix, a
missing port, or a namespace mismatch breaks the storage initializer.
*/}}
{{- define "telco.storage.fqdnEndpoint" -}}
{{- printf "%s.%s.svc.cluster.local:%v" (include "telco.storage.fullname" .) .Release.Namespace (include "telco.storage.s3Port" .) -}}
{{- end -}}

{{/*
In-cluster storage URL for the training/upload Jobs' boto3 clients
(AWS_ENDPOINT_URL): scheme included, short in-namespace DNS.
*/}}
{{- define "telco.storage.serviceUrl" -}}
{{- printf "http://%s:%v" (include "telco.storage.fullname" .) (include "telco.storage.s3Port" .) -}}
{{- end -}}

{{/*
AWS_* env block for every workload that talks to S4 (the training/upload
Jobs). Credentials come from the KServe-annotated storage Secret.
*/}}
{{- define "telco.storageEnv" -}}
- name: AWS_ENDPOINT_URL
  value: {{ include "telco.storage.serviceUrl" . | quote }}
- name: AWS_DEFAULT_REGION
  value: {{ (index .Values "aws-compatible-storage").s3.region | default "us-east-1" | quote }}
- name: AWS_ACCESS_KEY_ID
  valueFrom:
    secretKeyRef:
      name: {{ include "telco.storage.secretName" . }}
      key: AWS_ACCESS_KEY_ID
- name: AWS_SECRET_ACCESS_KEY
  valueFrom:
    secretKeyRef:
      name: {{ include "telco.storage.secretName" . }}
      key: AWS_SECRET_ACCESS_KEY
{{- end -}}

{{/* ServiceAccount names owned by this chart. */}}
{{- define "telco.api.serviceAccountName" -}}
{{- printf "%s-api" (include "telco.fullname" .) -}}
{{- end -}}

{{- define "telco.ui.serviceAccountName" -}}
{{- printf "%s-ui" (include "telco.fullname" .) -}}
{{- end -}}

{{- define "telco.modelServing.serviceAccountName" -}}
{{- printf "%s-model-serving" (include "telco.fullname" .) -}}
{{- end -}}

{{/*
Name of the oauth-proxy cookie Secret (lookup-guarded generation lives in
secret-auth.yaml).
*/}}
{{- define "telco.authCookie.secretName" -}}
{{- printf "%s-oauth-cookie" (include "telco.fullname" .) -}}
{{- end -}}

{{/*
The upstream the UI's nginx /api proxy targets: the oauth-proxy sidecar when
auth is enabled, the api port otherwise. ALWAYS rendered — envsubst turns an
unset API_UPSTREAM into a runtime 502.
*/}}
{{- define "telco.ui.apiUpstream" -}}
{{- $api := printf "%s-api" (include "telco.fullname" .) -}}
{{- if .Values.auth.enabled -}}
{{- printf "http://%s:%v" $api .Values.auth.oauthProxy.port -}}
{{- else -}}
{{- printf "http://%s:%v" $api .Values.api.service.port -}}
{{- end -}}
{{- end -}}
