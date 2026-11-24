{{- define "telco-revenue-assurance.fullname" -}}
{{ printf "%s-telco" .Release.Name }}
{{- end }}
