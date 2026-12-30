{{- define "ops.labels" -}}
app.kubernetes.io/name: {{ .app }}
app.kubernetes.io/instance: {{ .root.Release.Name | quote }}
{{- end }}

{{- define "ops.target" -}}
{{- printf "%s-%s" .root.Release.Name .app -}}
{{- end }}

{{- define "ops.webAuth" -}}
basic_auth:
  username: monitor
  password_file: /etc/blog-auth/{{ . }}-password
{{- end }}

{{- define "ops.prometheus" -}}
global:
  scrape_interval: 15s
  scrape_timeout: 10s
  evaluation_interval: 15s
rule_files:
  - /etc/blog-config/security.rules.yml
  - /etc/blog-config/blog.rules.yml
alerting:
  alertmanagers:
    - {{ include "ops.webAuth" "alertmanager" | indent 6 | trim }}
      static_configs:
        - targets: ['{{ .Release.Name }}-alertmanager:9093']
scrape_configs:
  - job_name: trivy-operator
    scrape_interval: 30s
    scrape_timeout: 25s
    static_configs:
      - targets: ['trivy-operator:8080']
  {{- if .Values.podInventory.enabled }}
  - job_name: blog-pods
    follow_redirects: false
    static_configs:
      - targets: ['{{ .Release.Name }}-pods:8080']
  {{- end }}
  - job_name: blog-prometheus
    {{- include "ops.webAuth" "prometheus" | nindent 4 }}
    static_configs:
      - targets: ['127.0.0.1:9090']
        labels: {blog_site: {{ .Values.blog.site | quote }}}
  - job_name: blog-alertmanager
    {{- include "ops.webAuth" "alertmanager" | nindent 4 }}
    static_configs:
      - targets: ['{{ .Release.Name }}-alertmanager:9093']
        labels: {blog_site: {{ .Values.blog.site | quote }}}
  - job_name: blog-pushgateway
    honor_labels: true
    static_configs:
      - targets: ['{{ .Release.Name }}-pushgateway:9091']
        labels: {blog_site: {{ .Values.blog.site | quote }}}
  {{- if .Values.blog.enabled }}
  {{- range $component, $port := dict "backend" 9464 "frontend" 9465 }}
  - job_name: {{ ternary "blog-backend" "blog-gateway" (eq $component "backend") }}
    authorization:
      credentials_file: /etc/blog-auth/metrics-token
    follow_redirects: false
    dns_sd_configs:
      - names:
          - {{ $.Values.blog.release }}-{{ $component }}-metrics.{{ $.Values.blog.namespace }}.svc.{{ $.Values.clusterDomain }}
        type: A
        port: {{ $port }}
        refresh_interval: 15s
    relabel_configs:
      - target_label: blog_site
        replacement: {{ $.Values.blog.site | quote }}
  {{- end }}
  {{- end }}
{{- end }}

{{- define "ops.grafana" -}}
apiVersion: 1
datasources:
  - name: Blog Prometheus
    type: prometheus
    uid: blog-prometheus
    access: proxy
    url: http://{{ .Release.Name }}-prometheus:9090
    isDefault: true
    editable: false
    basicAuth: true
    basicAuthUser: monitor
    secureJsonData:
      basicAuthPassword: $BLOG_PROMETHEUS_PASSWORD
    jsonData:
      httpMethod: POST
      timeInterval: 15s
      prometheusType: Prometheus
{{- end -}}
