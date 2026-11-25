{{- define "telco-revenue-assurance.fullname" -}}
{{ printf "%s-telco" .Release.Name }}
{{- end }}

{{- define "telco-revenue-assurance.apiName" -}}
{{ printf "%s-api" (include "telco-revenue-assurance.fullname" .) }}
{{- end }}

{{- define "telco-revenue-assurance.uiName" -}}
{{ printf "%s-ui" (include "telco-revenue-assurance.fullname" .) }}
{{- end }}

{{- define "telco-revenue-assurance.authName" -}}
{{ printf "%s-auth" (include "telco-revenue-assurance.fullname" .) }}
{{- end }}

{{- define "telco-revenue-assurance.authSecretName" -}}
{{- if .Values.auth.oauthProxy.createSecret -}}
{{ include "telco-revenue-assurance.authName" . }}
{{- else -}}
{{ .Values.auth.oauthProxy.existingSecret }}
{{- end }}
{{- end }}

{{- define "telco-revenue-assurance.authServiceAccountName" -}}
{{- if .Values.auth.serviceAccount.name -}}
{{ .Values.auth.serviceAccount.name }}
{{- else -}}
{{ include "telco-revenue-assurance.authName" . }}
{{- end }}
{{- end }}

{{- define "telco-revenue-assurance.churnName" -}}
{{ printf "%s-churn" (include "telco-revenue-assurance.fullname" .) }}
{{- end }}

{{- define "telco-revenue-assurance.fraudName" -}}
{{ printf "%s-fraud" (include "telco-revenue-assurance.fullname" .) }}
{{- end }}

{{- define "telco-revenue-assurance.qoeName" -}}
{{ printf "%s-qoe" (include "telco-revenue-assurance.fullname" .) }}
{{- end }}

{{- define "telco-revenue-assurance.modelStorageSecretName" -}}
{{ .Values.modelStorage.secretName }}
{{- end }}
