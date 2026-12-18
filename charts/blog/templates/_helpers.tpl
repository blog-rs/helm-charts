{{/* Return stable labels for pod selectors. */}}
{{- define "blog.selector" -}}
app.kubernetes.io/name: {{ .root.Chart.Name }}
app.kubernetes.io/instance: {{ .root.Release.Name | quote }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{/* Add chart and release metadata to selector labels. */}}
{{- define "blog.labels" -}}
{{ include "blog.selector" . }}
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
helm.sh/chart: {{ .root.Chart.Name }}-{{ .root.Chart.Version }}
{{- end }}

{{/* Choose the supplied or generated credentials Secret. */}}
{{- define "blog.secret" -}}
{{ default (printf "%s-credentials" .Release.Name) .Values.existingSecret }}
{{- end }}

{{/* Configure pull secrets and pod-wide security defaults. */}}
{{- define "blog.pod" -}}
automountServiceAccountToken: {{ .apiAccess | default false }}
enableServiceLinks: false
{{- with .root.Values.imagePullSecrets }}
imagePullSecrets: {{- toYaml . | nindent 2 }}
{{- end }}
securityContext:
  runAsNonRoot: true
  runAsUser: {{ .uid }}
  runAsGroup: {{ .gid }}
  fsGroup: {{ .gid }}
  seccompProfile:
    type: RuntimeDefault
{{- end }}

{{/* Restrict container privileges and Linux capabilities. */}}
{{- define "blog.security" -}}
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities:
    drop: ["ALL"]
{{- end }}

{{/* Derive an ingress class unique to the release and namespace. */}}
{{- define "blog.ingressClass" -}}
{{- printf "blog-%s" (printf "%s/%s" .Release.Namespace .Release.Name | sha256sum | trunc 12) -}}
{{- end }}
