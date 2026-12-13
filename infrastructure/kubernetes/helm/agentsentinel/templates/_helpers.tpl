{{- define "as.image" -}}{{ .root.Values.image.registry }}{{ .name }}:{{ .root.Values.image.tag }}{{- end -}}
{{- define "as.labels" -}}
app.kubernetes.io/part-of: agentsentinel
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}
{{- define "as.env" -}}
- name: AS_ENV
  value: {{ .Values.env | quote }}
- name: AS_DATABASE_URL
  valueFrom: { secretKeyRef: { name: {{ .Values.database.existingSecret }}, key: url } }
- name: AS_OPA_URL
  value: http://{{ .Release.Name }}-opa:8181
- name: AS_PROVIDERS_URL
  value: http://{{ .Release.Name }}-providers:8090
- name: AS_COOKIE_SECURE
  value: "true"
{{- range $k := list "AS_SECRET_KEY" "AS_GATEWAY_HMAC_KEY" "AS_WEBHOOK_SECRET" "AS_AGENT_SECRET_PEPPER" }}
- name: {{ $k }}
  valueFrom: { secretKeyRef: { name: {{ $.Values.appSecrets.existingSecret }}, key: {{ $k | lower | trimPrefix "as_" }} } }
{{- end }}
{{- end -}}
{{- define "as.podSecurity" -}}
securityContext: { runAsNonRoot: true, seccompProfile: { type: RuntimeDefault } }
{{- end -}}
{{- define "as.containerSecurity" -}}
securityContext: { allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: { drop: ["ALL"] } }
{{- end -}}
