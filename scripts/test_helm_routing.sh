#!/bin/bash
#
# Verify route selection and mutually exclusive values without a cluster.

set -euo pipefail

CHART="$(dirname "$0")/../charts/blog"
readonly CHART
readonly PROFILE="${CHART}/values-chickun.yaml"

#######################################
# Checks the sorted route kinds in a release.
# Globals:
#   CHART
# Arguments:
#   Expected kinds, then additional Helm flags.
# Returns:
#   Nonzero on rendering failure or an unexpected set of routes.
#######################################
check_routes() {
  local expected="$1" actual
  shift
  actual="$(helm template demo "${CHART}" "$@" \
    | awk '/^kind: / {print $2}' \
    | awk '/^(Ingress(Route(TCP)?)?|Gateway(Class)?|HTTPRoute|EnvoyProxy)$/' \
    | LC_ALL=C sort | paste -sd ' ' -)"
  if [[ "${actual}" != "${expected}" ]]; then
    echo "Expected [${expected}], got [${actual}] for $*" >&2
    return 1
  fi
}

#######################################
# Checks that Helm rejects an invalid Envoy configuration.
# Globals:
#   CHART
# Arguments:
#   Additional Helm flags.
# Returns:
#   Nonzero if rendering succeeds or the error is unrelated to Envoy.
#######################################
reject_config() {
  local output
  if output="$(helm template demo "${CHART}" "$@" 2>&1)"; then
    echo "Expected rejection for $*" >&2
    return 1
  fi
  grep -q 'envoyGateway' <<<"${output}"
}

main() {
  local eg=envoyGateway
  local envoy=(--set ingress.enabled=false --set "${eg}.enabled=true")
  local expose=(--set envoyGateway.exposeBackend=true)
  local shared=(--set envoyGateway.existingGateway.name=shared)
  local host='envoyGateway.backendHostname'
  local tls='EnvoyProxy Gateway GatewayClass HTTPRoute HTTPRoute'
  local defaults routes bindings
  check_routes Ingress
  check_routes Ingress --set ingress.controller.enabled=true
  check_routes '' --set ingress.enabled=false
  check_routes 'EnvoyProxy Gateway HTTPRoute' "${envoy[@]}"
  check_routes "${tls}" "${envoy[@]}" --set "${eg}.createGatewayClass=true" \
    --set publicUrl=https://blog.test --set envoyGateway.tlsSecretName=blog-tls
  check_routes HTTPRoute "${envoy[@]}" "${shared[@]}"
  check_routes "${tls} IngressRoute IngressRouteTCP" -f "${PROFILE}"
  check_routes 'HTTPRoute HTTPRoute' "${envoy[@]}" "${shared[@]}" \
    "${expose[@]}" --set "${host}=api.blog.test"

  defaults="$(helm template demo "${CHART}")"
  grep -Fq 'kind: NetworkPolicy' <<<"${defaults}"
  grep -Fq 'name: demo-backend-internal' <<<"${defaults}"

  routes="$(helm template demo "${CHART}" -f "${PROFILE}")"
  bindings="$(awk '/^kind:/ {route=($2=="HTTPRoute")}
    route && /sectionName:/ {section=$2}
    route && /hostnames:/ {getline; host=$2}
    route && /value: \// {prefix=$2}
    route && /backendRefs:/ {
      getline; name=$3; getline; print host, section, prefix, name, $2
    }' <<<"${routes}")"
  [[ "${bindings}" == '"frontend.chickun.org" https / demo-frontend 80' ]]
  grep -Fq 'name: Strict-Transport-Security' <<<"${routes}"
  grep -Fq 'type: RequestRedirect' <<<"${routes}"
  grep -Fq 'entryPoints: [web]' <<<"${routes}"
  grep -Fq 'statusCode: 301' <<<"${routes}"

  reject_config "${envoy[@]}" --set "${host}=api.blog.test"
  reject_config "${envoy[@]}" "${expose[@]}"
  reject_config "${envoy[@]}" "${expose[@]}" --set "${host}=blog.test"
  reject_config "${envoy[@]}" "${expose[@]}" --set "${host}=https://a.test"
  reject_config "${envoy[@]}" --set "${eg}.traefikPassthroughNamespace=infra"
  reject_config --set ingress.enabled=true,envoyGateway.enabled=true
  reject_config "${envoy[@]}" --set ingress.controller.enabled=true
  reject_config "${envoy[@]}" --set publicUrl=https://blog.test
  reject_config "${envoy[@]}" --set envoyGateway.existingGateway.namespace=infra
  echo "Helm routing checks passed"
}

main "$@"
