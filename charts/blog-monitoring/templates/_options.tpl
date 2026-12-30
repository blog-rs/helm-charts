{{- define "ops.options.prometheus" -}}
args:
  - --config.file=/etc/blog-config/prometheus.yml
  - --web.config.file=/etc/blog-auth/prometheus-web.yml
  - --storage.tsdb.path=/prometheus
  - --query.lookback-delta=90s
  - --storage.tsdb.retention.time={{ .Values.prometheus.retention }}
  - --storage.tsdb.retention.size={{ .Values.prometheus.retentionSize }}
{{- end }}

{{- define "ops.options.alertmanager" -}}
args:
  - --config.file=/etc/blog-config/alertmanager.yml
  - --web.config.file=/etc/blog-auth/alertmanager-web.yml
  - --storage.path=/alertmanager
  - --cluster.listen-address=
{{- end }}

{{- define "ops.options.pushgateway" -}}
args:
  - --persistence.file=/pushgateway/metrics
  - --persistence.interval=15s
{{- end }}

{{- define "ops.options.grafana" -}}
env:
  - {name: HOME, value: /tmp}
  - name: GF_SECURITY_ADMIN_PASSWORD__FILE
    value: /etc/blog-auth/grafana-admin-password
  - name: GF_SECURITY_SECRET_KEY__FILE
    value: /etc/blog-auth/grafana-secret-key
  - name: BLOG_PROMETHEUS_PASSWORD
    valueFrom:
      secretKeyRef:
        name: {{ .Values.existingSecret }}
        key: prometheus-password
  - {name: GF_ANALYTICS_ENABLED, value: "false"}
  - {name: GF_ANALYTICS_REPORTING_ENABLED, value: "false"}
  - {name: GF_ANALYTICS_CHECK_FOR_UPDATES, value: "false"}
  - {name: GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES, value: "false"}
  - {name: GF_PLUGINS_PREINSTALL_DISABLED, value: "true"}
  - {name: GF_PLUGINS_PREINSTALL_AUTO_UPDATE, value: "false"}
  - {name: GF_AUTH_ANONYMOUS_ENABLED, value: "false"}
{{- end }}

{{- define "ops.testOptions" -}}
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities:
    drop: [ALL]
resources:
  requests: {cpu: 10m, memory: 32Mi}
  limits: {cpu: 500m, memory: 384Mi}
volumeMounts:
  - {name: config, mountPath: /etc/blog-config, readOnly: true}
  - {name: cases, mountPath: /cases, readOnly: true}
  - {name: fixtures, mountPath: /etc/blog-auth, readOnly: true}
  - {name: fixtures, mountPath: /etc/blog-webhook, readOnly: true}
  - {name: tmp, mountPath: /tmp}
{{- end }}
