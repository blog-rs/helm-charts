{{/* Validate the gateway configuration before rendering any HTTPRoute. */}}
{{- define "blog.validateEnvoy" -}}
{{- $eg := .Values.envoyGateway }}
{{- if or .Values.ingress.enabled .Values.ingress.controller.enabled }}
{{- fail "ingress.enabled and envoyGateway.enabled are mutually exclusive. Disable ingress.enabled and ingress.controller.enabled to use Envoy Gateway." }}
{{- end }}
{{- $host := (urlParse .Values.publicUrl).hostname }}
{{- $https := hasPrefix "https://" .Values.publicUrl }}
{{- $existing := $eg.existingGateway }}
{{- if $eg.backendHostname }}
{{- if not $eg.exposeBackend }}
{{- fail "envoyGateway.backendHostname requires envoyGateway.exposeBackend=true; backend is internal-only by default" }}
{{- end }}
{{- $dnsLabel := "[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?" }}
{{- $hostnamePattern := printf "^%s([.]%s)+$" $dnsLabel $dnsLabel }}
{{- if or (eq (lower $host) (lower $eg.backendHostname)) (gt (len $eg.backendHostname) 253) (regexMatch "^[0-9.]+$" $eg.backendHostname) (not (regexMatch $hostnamePattern $eg.backendHostname)) }}
{{- fail "envoyGateway.backendHostname must be a distinct lowercase DNS name without a scheme, port or path" }}
{{- end }}
{{- else if $eg.exposeBackend }}
{{- fail "envoyGateway.exposeBackend=true requires envoyGateway.backendHostname" }}
{{- else if $existing.backendSectionName }}
{{- fail "envoyGateway.existingGateway.backendSectionName requires envoyGateway.backendHostname" }}
{{- end }}
{{- if regexMatch "^[0-9.]+$" $host }}
{{- fail "envoyGateway.enabled requires a DNS hostname in publicUrl" }}
{{- end }}
{{- $proxyService := printf "%s-%s-envoy" .Release.Namespace .Release.Name }}
{{- if and $eg.traefikPassthroughNamespace (or (not $https) $existing.name (gt (len $proxyService) 63)) }}
{{- fail "envoyGateway.traefikPassthroughNamespace requires a chart-managed HTTPS Gateway and a proxy service name of at most 63 characters" }}
{{- end }}
{{- if $existing.name }}
{{- if or $eg.createGatewayClass $eg.tlsSecretName }}
{{- fail "when attaching to an existing Gateway, configure the GatewayClass and TLS on that Gateway" }}
{{- end }}
{{- else }}
{{- if or $existing.namespace $existing.sectionName $existing.backendSectionName }}
{{- fail "envoyGateway.existingGateway.name is required with namespace or sectionName" }}
{{- end }}
{{- if ne $https (not (empty $eg.tlsSecretName)) }}
{{- fail "a chart-managed HTTPS Gateway requires envoyGateway.tlsSecretName and an HTTPS publicUrl together" }}
{{- end }}
{{- if not (has $eg.serviceType (list "NodePort" "LoadBalancer" "ClusterIP")) }}
{{- fail "envoyGateway.serviceType must be NodePort, LoadBalancer or ClusterIP" }}
{{- end }}
{{- $class := required "envoyGateway.gatewayClassName is required" $eg.gatewayClassName }}
{{- end }}
{{- end }}

{{/* Share the exact host and service bindings across Envoy and Traefik. */}}
{{- define "blog.envoyRoutes" -}}
{{- $eg := .Values.envoyGateway }}
{{- $host := (urlParse .Values.publicUrl).hostname }}
{{- $existing := $eg.existingGateway }}
{{- $routes := list (dict "component" "frontend" "host" $host "section" $existing.sectionName "port" 80 "path" "/") }}
{{- if $eg.backendHostname }}
{{- $routes = append $routes (dict "component" "backend" "host" $eg.backendHostname "section" (default $existing.sectionName $existing.backendSectionName) "port" 8080 "path" "/api") }}
{{- end }}
{{- toYaml $routes }}
{{- end }}
