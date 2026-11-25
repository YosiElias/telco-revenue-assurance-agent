{{- define "telco-revenue-assurance.fullname" -}}
{{ printf "%s-telco" .Release.Name }}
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
