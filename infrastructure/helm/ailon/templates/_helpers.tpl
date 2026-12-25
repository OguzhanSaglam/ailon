{{- define "ailon.labels" -}}
app.kubernetes.io/name: ailon
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}
{{- define "ailon.image" -}}
{{ .Values.global.imageRegistry }}{{ .Values.image.repository }}:{{ .Values.image.tag | default .Chart.AppVersion }}
{{- end }}
{{- define "ailon.podSecurity" -}}
runAsNonRoot: true
runAsUser: 10001
seccompProfile: { type: RuntimeDefault }
{{- end }}
{{- define "ailon.containerSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities: { drop: [ALL] }
{{- end }}
{{- define "ailon.env" -}}
- { name: ENV, value: production }
- { name: STORAGE_BACKEND, value: s3 }
- { name: PUBLIC_URL, value: {{ printf "https://%s" .Values.domain | quote }} }
{{- range $k, $v := .Values.config }}
{{- if $v }}
- { name: {{ $k }}, value: {{ $v | quote }} }
{{- end }}
{{- end }}
{{- range list "JWT_SECRET" "MASTER_KEY" "DATABASE_URL" "REDIS_URL" "NATS_URL" "S3_ACCESS_KEY" "S3_SECRET_KEY" }}
- name: {{ . }}
  valueFrom: { secretKeyRef: { name: {{ $.Values.existingSecret }}, key: {{ . }} } }
{{- end }}
- name: OIDC_CLIENT_SECRET
  valueFrom: { secretKeyRef: { name: {{ .Values.existingSecret }}, key: OIDC_CLIENT_SECRET, optional: true } }
{{- end }}
