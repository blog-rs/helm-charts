# 用 Helm 部署博客

> **blog-rs 采用源码可用（Source Available）许可证，不是开源软件。**
> 项目采用 [MIT + NO CLAUDE 许可证（MITNC-1.0）](LICENSE)。第 2 条明确排除 Anthropic 及其关联方，因此不符合 [OSI 开源定义第 5 条](https://opensource.org/osd)。第三方组件和素材保留各自的许可证。

从 `helm-charts` 仓库根目录执行。默认配置适合单节点 k3s 本地测试。默认部署前端、后端、PostgreSQL、Valkey 和指向前端的 Ingress，复用集群默认控制器。测试域名为 `blog.test`，仅在可信网络使用开发配置。

| 组件 | Service 端口 | 数据 |
| --- | --- | --- |
| Astro 静态站 + Pingora | 80 | 镜像内的静态文件，`/api` 同源转发到后端 |
| Axum 后端 | 8080 | `/app/run`，含媒体、引导令牌和 EOL 缓存 |
| PostgreSQL 17 | 5432 | `/var/lib/postgresql/data` |
| Valkey 8 | 6379 | `/data`，启用 AOF |

后端等待内置数据库和缓存就绪，再执行 `--migrate`。存活探针访问 `/healthz`，就绪探针访问会检查两项依赖的 `/readyz`。后端和两个数据服务均为单副本，更新使用 `Recreate`，升级期间可能短暂中断。

## 连接测试集群

需要本机 Helm、kubectl、SSH 和 Python 3。以下命令使用独立的临时 kubeconfig，只在当前终端生效。文件包含集群管理员凭据，请在测试结束后删除。

```bash
set -o pipefail
K3S_HOST=10.211.55.12
BLOG_TEST_CONFIG="$(mktemp)"
export KUBECONFIG="$BLOG_TEST_CONFIG"
ssh "debian@$K3S_HOST" 'sudo -n cat /etc/rancher/k3s/k3s.yaml' |
  sed "s/127.0.0.1:6443/$K3S_HOST:6443/" > "$KUBECONFIG"
kubectl get nodes -o wide
kubectl get storageclass
```

确认节点架构和默认 StorageClass。也可以在安装时设置 `--set storageClassName=local-path`。

## 准备镜像

默认使用 GHCR 上的 Linux AMD64 前后端镜像。两个镜像均以 SHA-256 摘要固定到[应用 0.0.3-alpha 对应的开发提交](https://github.com/blog-rs/blog-rs/commit/3f533daa19572b74371176ad26c336db00944515be65e3fb3230e800b4c2ada0)，无需等待同名版本标签。ARM64 节点需提供对应架构的镜像并覆盖 `frontend.image` 和 `backend.image`。

本地导入时请设置 `--set frontend.image=blog-frontend:local --set backend.image=blog-backend:local`。如果节点已缓存 [values.yaml](values.yaml) 的镜像，可跳过这一步。应用镜像可按[镜像构建说明](https://github.com/blog-rs/blog-rs/blob/dev/frontend/README.md#docker-镜像)生成。本地测试使用 fixtures 构建静态文件，浏览器仍会请求真实后端，数据库初始为空。

```bash
# 默认在 Linux 上用 Melange + apko 构建，直接把 OCI 归档传给 k3s。
(cd ../blog-rs && BLOG_DATA_SOURCE=fixtures BLOG_ENV=ci ./scripts/build_images.sh)
for service in backend frontend; do
  ssh "debian@$K3S_HOST" 'sudo -n k3s ctr images import -' < "../blog-rs/artifacts/images/blog-$service.tar"
done
```

如需使用 Docker 构建并一起导入数据库、缓存和辅助工具镜像，可改用以下命令。

```bash
(cd ../blog-rs && BLOG_DATA_SOURCE=fixtures BLOG_ENV=ci ./scripts/build_images.sh --builder docker)
docker pull postgres:17-alpine
docker pull valkey/valkey:8-alpine
docker pull busybox:1.37.0
docker save blog-frontend:local blog-backend:local postgres:17-alpine valkey/valkey:8-alpine busybox:1.37.0 |
  ssh "debian@$K3S_HOST" 'sudo -n k3s ctr images import -'
```

本机与节点需使用相同平台的镜像。默认拉取策略为 `IfNotPresent`。更新镜像建议使用新标签并更新 `frontend.image`、`backend.image`，重复导入相同标签不会让运行中的 Pod 自动更新。

Pingora 网关和 Axum 后端均拦截 Anthropic 爬虫，前端还通过 `robots.txt` 声明全站禁抓。可用 `Claude-SearchBot` 作为 User-Agent 验证，访问 `/robots.txt` 应返回 200，访问首页应返回 403。

## 安装、初始化和验证

```bash
helm lint --strict charts/blog
helm upgrade --install blog charts/blog -n blog-test --create-namespace --wait --timeout 5m
kubectl -n blog-test get pods,pvc
helm test blog -n blog-test --logs

# 只在首次安装时执行，替换用户名和邮箱，交互输入管理员密码
python3 scripts/helm_setup.py blog-test blog owner owner@example.org
helm test blog -n blog-test --logs
kubectl -n blog-test port-forward service/blog-frontend 4321:80
```

访问 [首页](http://127.0.0.1:4321/) 或 [管理后台](http://127.0.0.1:4321/admin/login)，首次登录按提示绑定两步验证。未初始化时，大多数业务接口会返回 503，可查看 [初始化状态](http://127.0.0.1:4321/api/v1/setup)。

[初始化脚本](../../scripts/helm_setup.py)通过临时 BusyBox Pod 以 UID 10001 只读挂载后端卷，读取短期令牌后删除 Pod，通过本机端口转发调用一次性初始化接口。当前 kubectl 用户需有创建、执行和删除 Pod 及端口转发权限。该流程适用于单节点 RWO 卷。可用 `--image` 指定可信的 BusyBox 镜像。

`helm test` 不写入业务数据。它检查后端就绪状态、经网关转发的初始化状态、robots 和中英文文章列表外壳。初始化后还检查站点设置、双语 RSS 和 sitemap。浏览器验收时，发布一篇文章，新建会话分别直达并刷新 `/articles/<slug>` 和 `/en/articles/<slug>`，确认地址、界面语言和正文。

## 构建服务的读取配额

使用包含独立 CI 配额功能的前后端镜像后，可在 values 中同时为两个服务配置摘要和每分钟读取次数。默认关闭。

```yaml
ciReads:
  tokenSha256: ""
  perMinute: 1200
```

构建端的 `BLOG_CI_TOKEN` 应为 32 字节随机数编码成的 64 个十六进制字符。将 `printf '%s' "$BLOG_CI_TOKEN" | shasum -a 256 | cut -d ' ' -f 1` 的输出填入 `tokenSha256`，保留引号。禁止把原始密钥写入 values。`perMinute` 必须是 1 到 60000 的整数。后端通过 Valkey 对相同凭证合并计数，网关另有每进程配额。普通访客、已登录的 `root` 和登录接口保留原有限制。

## 独立监控端口和 EOL 推送

`monitoring.enabled` 默认是 `false`。启用时需要包含独立指标监听的新后端和网关镜像，先将 `backend.image` 与 `frontend.image` 指向对应构建。旧镜像不能使用新监控端口。应用 Chart 默认不安装监控栈，也不为抓取端口创建 Service、Ingress 或 HTTPRoute。

如需独立的 Prometheus、Grafana 看板、Trivy 漏洞列表和合规报告，请按 [blog-monitoring 安装说明](../blog-monitoring/README.md) 配置两个发布。直接抓取时开启 `monitoring.enabled=true` 和 `monitoring.headlessServices=true`，保留 `networkPolicy.enabled=true`，并将 `monitoring.site` 设为与监控 Chart 的 `blog.site` 相同的值。该模式只为 9464 和 9465 创建无头 ClusterIP Service，继续要求同一份 `metrics-token`。无需另开 PodMonitor。应用发布名最多 46 个字符。

测试虚拟机可显式关闭 Ingress 与 Envoy Gateway 并设置 `frontend.nodePort` 为 30000–32767，默认 0 表示关闭。此开关只影响前端网关。请限制节点监听地址和访问来源，确保 `publicUrl` 包含实际使用的地址与端口。

以下示例假设已经安装 Prometheus Operator、Pushgateway 和 Grafana，并且应用源码与部署仓库位于同级目录。从 Helm 仓库根目录运行。填写实际的镜像、命名空间与接收地址。

```bash
helm upgrade --install blog charts/blog -n blog --create-namespace \
  --set-string backend.image="$BLOG_BACKEND_IMAGE" \
  --set-string frontend.image="$BLOG_FRONTEND_IMAGE" \
  --set monitoring.enabled=true,monitoring.podMonitor=true \
  --set-string monitoring.prometheusNamespace=monitoring \
  --set-string monitoring.pushgatewayURL=http://pushgateway.monitoring.svc:9091 \
  --set-file monitoring.rules=../blog-rs/monitoring/blog.rules.yml \
  --set-file monitoring.grafanaDashboard=../blog-rs/monitoring/grafana/dashboards/blog.json
```

- 两个 PodMonitor 从应用 Secret 引用 `metrics-token`。抓取任务名为 `blog-backend` 与 `blog-gateway`，`blog_site` 默认为命名空间与发布名的连字符拼接，也可通过 `monitoring.site` 设置。开启默认 NetworkPolicy 后，9464 与 9465 只接受来自指定命名空间且符合 `monitoring.prometheusPodLabels` 的 Pod。检查 CNI 是否执行策略。
- 使用 `monitoring.prometheusLabels` 满足已有 Prometheus 的 PodMonitor 和 PrometheusRule 选择器。共享 Prometheus 实例只需提供一次 `monitoring.rules`，并配置独立的 Pushgateway 抓取任务，开启 `honor_labels: true`。规则中的监控自身检查依赖 [应用提供的任务名](https://github.com/blog-rs/blog-rs/blob/dev/monitoring/prometheus.yml)。
- 只在有受限内网的场景使用示例 HTTP 地址。使用 HTTPS Bearer 入口时将 `monitoring.pushgatewayTokenSecret` 设为本命名空间中包含 `token` 的 Secret 名称。留空推送地址时只抓取运行中的应用，严格模式退出前的判定依靠日志。
- `monitoring.eolAlertDaysBefore` 和 `monitoring.eolRecheckHours` 默认分别为 30 天和 1 小时。应用直接推送生命周期快照，通知接收端由现有 Alertmanager 管理。
- `monitoring.grafanaDashboard` 会生成带 `grafana_dashboard=1` 标签的 ConfigMap。Grafana 需要能发现该 ConfigMap，并使用 UID 为 `blog-prometheus` 的 Prometheus 数据源。同一 Grafana 只导入一次。关闭遥测的配置见[监控说明](https://github.com/blog-rs/blog-rs/tree/dev/monitoring)。

## 选择入口

**同一个 release 只能启用 Ingress 或 Envoy Gateway 其中之一。** 默认 `ingress.enabled=true`。如果同时启用两种入口，`helm lint`、`helm template`、安装和升级都会报错。可以同时关闭两者使用端口转发。执行 `scripts/test_helm_routing.sh` 可离线验证这些规则。

### Ingress 和自建 Traefik

| 入口模式 | 配置 |
| --- | --- |
| 使用集群默认控制器（默认） | `ingress.enabled=true`。指定已有类可设置 `ingress.className=traefik` |
| 同时自建 Traefik、PostgreSQL、Valkey | `ingress.controller.enabled=true`，保留其他默认值 |
| 自行维护 Ingress 或只做端口转发 | `ingress.enabled=false`，不要启用内置控制器。自管入口将所有路径转发到 `<release>-frontend:80` |

集群自带 Traefik 时，默认安装后即可验证路由，无需修改本机 DNS。

```bash
curl --noproxy '*' --resolve "blog.test:80:$K3S_HOST" http://blog.test/api/v1/setup
```

如需 Chart 自建独立控制器，下面的命令从默认配置安装或升级，使用 NodePort 避免占用 k3s 已有的 80/443 端口。已有自定义配置时请一并传入原 values 文件，保持 `ingress.className` 为空。

```bash
helm upgrade --install blog charts/blog -n blog-test --create-namespace --wait \
  --set ingress.controller.enabled=true
helm test blog -n blog-test --logs
PORT=$(kubectl -n blog-test get svc blog-ingress -o jsonpath='{.spec.ports[0].nodePort}')
curl --noproxy '*' --resolve "blog.test:$PORT:$K3S_HOST" "http://blog.test:$PORT/api/v1/setup"
```

自建控制器镜像见 `ingress.controller.image`。离线环境需一并导入。可通过 `ingress.controller.serviceType` 选择 `NodePort`、`ClusterIP` 或 `LoadBalancer`。NodePort 自动分配，请按实际访问地址设置 `publicUrl`。内置控制器只监听本命名空间，通过 Role 读取 Ingress、Service、EndpointSlice 和 Secret，请放在专用命名空间。为避免集群级权限，使用独立的 `kubernetes.io/ingress.class` 注解，Kubernetes 会给出弃用提示。此模式查看控制器 Service 获取地址。

HTTPS 配置示例，按集群实际情况替换域名、证书和网关 Pod 网段。证书 Secret 需位于 release 所在命名空间。Ingress 将所有路径交给 Pingora，保留同源 API 和双语路由。请在入口控制器上单独配置 HTTP 到 HTTPS 跳转及访问策略。

```yaml
environment: prod
publicUrl: https://blog.example.org
trustedProxies: "10.42.0.0/24"
ingress:
  enabled: true
  className: traefik
  tlsSecretName: blog-tls
```

`publicUrl` 只填来源地址，不带路径或尾斜杠。它决定后端公开地址、网关转发协议和 Ingress 主机名。生产环境请限制可直接访问后端的来源，按实际拓扑收窄可信代理范围。Chart 将 `publicUrl` 同时传给网关和后端的 `BLOG_PUBLIC_BASE_URL`。支持此设置的镜像会在运行时统一规范链接、robots.txt、RSS 和 sitemap，后台的 `site.base_url` 为只读。构建时仍需设置相同的 `BLOG_SITE_URL`。

### Envoy Gateway

集群需已有 Gateway API v1、Envoy Gateway 控制器及其 CRD。控制器单独安装，博客卸载时不会删除它。测试使用了 [Envoy Gateway 官方 Helm Chart](https://gateway.envoyproxy.io/docs/install/install-helm/) v1.10.1。k3s 测试机已由系统管理 Gateway API CRD，安装控制器时请保留这部分资源。先检查集群已有的组件。

```bash
kubectl get crd gateways.gateway.networking.k8s.io httproutes.gateway.networking.k8s.io envoyproxies.gateway.envoyproxy.io
kubectl get gatewayclass
```

若已有 Gateway API CRD、尚未部署 Envoy Gateway，以下命令在空白测试环境中只创建 Envoy 扩展 CRD 并安装控制器。已有控制器的集群跳过本段。

```bash
EG_DIR="$(mktemp -d)"
helm pull oci://docker.io/envoyproxy/gateway-helm --version v1.10.1 --untar --untardir "$EG_DIR"
kubectl create -f "$EG_DIR/gateway-helm/charts/crds/crds/generated/"
helm install eg "$EG_DIR/gateway-helm" -n envoy-gateway-system --create-namespace \
  --skip-crds --set crds.enabled=false,topologyInjector.enabled=false --wait
```

**方式一，独立 Gateway。** 默认复用名为 `eg` 的 GatewayClass。下例适用于没有可用 GatewayClass 的测试集群，同时创建专用的集群级 GatewayClass、命名空间内的 EnvoyProxy、Gateway 和 HTTPRoute。已有可用类时省略 `createGatewayClass=true`，改用实际类名。不要让多个 release 同时管理同一个类，卸载会删除由该 release 创建的类。

```bash
helm upgrade --install blog charts/blog -n blog-test --create-namespace --wait \
  --set ingress.enabled=false,ingress.controller.enabled=false,envoyGateway.enabled=true \
  --set envoyGateway.createGatewayClass=true,envoyGateway.gatewayClassName=blog-test-eg
kubectl -n blog-test wait gateway/blog-frontend --for=condition=Programmed --timeout=180s
kubectl -n blog-test describe gateway blog-frontend
kubectl -n blog-test describe httproute blog-frontend
SELECTOR='gateway.envoyproxy.io/owning-gateway-namespace=blog-test,gateway.envoyproxy.io/owning-gateway-name=blog-frontend'
PORT=$(kubectl get svc -A -l "$SELECTOR" -o jsonpath='{.items[0].spec.ports[0].nodePort}')
curl --noproxy '*' --resolve "blog.test:$PORT:$K3S_HOST" "http://blog.test:$PORT/api/v1/setup"
```

默认 `envoyGateway.serviceType=NodePort`，也能选择 `ClusterIP` 或 `LoadBalancer`。使用 HTTPS 时设置 `publicUrl=https://blog.example.org` 和 `envoyGateway.tlsSecretName=blog-tls`，TLS Secret 放在博客命名空间。确认监听器的 `Programmed` 和 `ResolvedRefs` 均为 True，并检查 HTTPRoute 的 `Accepted` 和 `ResolvedRefs`。单看 Gateway 顶层状态可能漏掉证书错误。

**方式二，挂载已有 Gateway。** 以下配置只创建 HTTPRoute，复用已有监听器和证书。跨命名空间时，目标监听器的 `allowedRoutes` 必须允许博客所在命名空间。默认两种方式都将完整路径交给 Pingora，包含静态文件和同源 API。

```yaml
publicUrl: https://blog.example.org
ingress:
  enabled: false
envoyGateway:
  enabled: true
  existingGateway:
    name: shared
    namespace: gateway-system
    sectionName: https
```

### 单前端域名模式（默认安全策略）

**默认情况下，后端不对外开放任何端口、也不绑定任何独立域名**。Chart 默认启用 `networkPolicy.enabled=true`，限制后端 8080 端口仅允许同命名空间的前端网关（及 `helm test` 冒烟 Pod）访问，PostgreSQL 与 Valkey 仅允许后端访问。

[私网配置](values-chickun.yaml)使用一个 Envoy Gateway、一个 HTTPS 监听器和一个仅做跳转的 HTTP 监听器：

| 主机名 | 路径 | 目标 |
| --- | --- | --- |
| `frontend.chickun.org` | `/` 及所有子路径 | `blog-frontend:80`。浏览器通过同源 `/api/v1/**` 访问后端，保留 Cookie、CSRF 与反爬/防盗链策略 |

如确有内网调试或特殊场景需要为后端额外绑定独立域名，必须显式设置 `envoyGateway.exposeBackend=true` 并同时提供 `envoyGateway.backendHostname`（否则 `helm template` 与安装均会拒绝）。

复用已有 Gateway 时，`existingGateway.sectionName` 指定前端监听器。监听器及证书必须覆盖前端域名。

此 k3s 环境的 443 端口由 Traefik 占用。`envoyGateway.traefikPassthroughNamespace` 设为 Envoy 数据面 Service 所在的 `envoy-gateway-system`，Chart 在该命名空间创建一条仅匹配前端主机名的 IngressRouteTCP。Traefik 按 SNI 透传 TLS，由 Envoy 终止 TLS 并选择 HTTPRoute。此模式要求安装 Traefik CRD、具有跨命名空间写入权限并保留 `ingress.enabled=false`。Traefik 的 `web` 入口通过 IngressRoute 按主机名将明文请求交给 Envoy 的 80 端口，返回 301 到同一主机的 HTTPS 地址。HTTPS 路由设置一年 HSTS，包含子域名。挂载已有 Gateway 时由其管理者配置 HTTP 跳转。若 Envoy 自己对外监听，清空该字段并按需选择 Service 类型。

Cloudflare 中的 A 记录使用 DNS only，指向私网地址 `10.211.55.12`。客户端需有到该地址的路由。若本机代理启用虚拟 DNS，请将该域名加入真实解析和直连规则。可用下列命令排除代理影响，保留证书验证。

```bash
curl --noproxy '*' --resolve frontend.chickun.org:443:10.211.55.12 https://frontend.chickun.org/robots.txt
curl --noproxy '*' --resolve frontend.chickun.org:443:10.211.55.12 https://frontend.chickun.org/api/v1/setup
```

`values-chickun.yaml` 使用生产模式，并为前后端分别指定了本地镜像。开发分支的默认镜像使用测试数据生成静态订阅和站点地图。更新生产站点时，请在下方命令中传入实际生产镜像，并确认节点可拉取或已导入它们。

在已有站点更新时，先确认镜像摘要和证书 Secret。新建站点应先仅在集群内部完成初始化，并核对 `GET /api/v1/settings` 的 `site.base_url` 与 `publicUrl` 一致。前端构建使用 `BLOG_SITE_URL=https://frontend.chickun.org`、`BLOG_DATA_SOURCE=api`、`BLOG_ENV=prod` 和构建容器可达的 `BLOG_API_ORIGIN`。首建确实为空时，可显式传入 `BLOG_ALLOW_EMPTY_SITE=true`，后续恢复默认空站检查。

```bash
helm upgrade --install blog charts/blog -n blog --create-namespace --wait \
  -f charts/blog/values-chickun.yaml \
  --set-string frontend.image="${BLOG_FRONTEND_IMAGE:?请设置生产前端镜像}" \
  --set-string backend.image="${BLOG_BACKEND_IMAGE:?请设置生产后端镜像}"
helm test blog -n blog --logs
kubectl -n blog get gateway,httproute
```

此配置引用已存在的 `blog-chickun-tls`，不在集群中保存 Cloudflare 令牌。证书需在到期前续签。以下命令适用于本机已有的 lego 5 账户目录。预先设置 `CF_DNS_API_TOKEN_FILE` 指向仅本人可读、具有该域名 DNS 编辑和区域读取权限的令牌文件，使用已连接到目标集群的 kubectl。

```bash
export CF_ZONE_API_TOKEN_FILE="$CF_DNS_API_TOKEN_FILE"
ACME_DIR="$HOME/.local/share/chickun-blog/acme"
lego run --path "$ACME_DIR" --account-id chickun-blog --server letsencrypt --accept-tos \
  --key-type EC256 --dns cloudflare --dns.propagation.wait 25s \
  --domains frontend.chickun.org --domains backend.chickun.org
CERT="$ACME_DIR/certificates/frontend.chickun.org"
kubectl -n blog create secret tls blog-chickun-tls --cert="$CERT.crt" --key="$CERT.key" \
  --dry-run=client -o yaml | kubectl replace -f -
```

## 独立选择内置或外部 PostgreSQL 和 Valkey

默认 `postgres.enabled=true`、`valkey.enabled=true`，各自创建单副本 Deployment、ClusterIP Service 和 PVC。可分别关闭，关闭后该组件不会创建这些资源，也不再使用对应的等待容器。外部服务应在启动前就绪。

将连接串保存在同命名空间的既有 Secret 中。PostgreSQL 对应键 `BLOG_DATABASE_URL`，Valkey 对应键 `BLOG_VALKEY_URL`。使用完整的 `postgres://` 和 `redis://` URL，特殊字符按 URI 规范编码。下面示例共用一个 Secret，也可以分别指定。

```yaml
postgres:
  enabled: false
  externalSecret: blog-connections
valkey:
  enabled: false
  externalSecret: blog-connections
```

**切换连接不会迁移数据。** 后端启动时也会对外部 PostgreSQL 执行 `--migrate`，需先核对目标、备份并确认迁移权限（含 citext 和 pg_trgm）。使用独立数据库及独立 Valkey 逻辑库。保留的内置卷和原凭据可用于切回。

## 凭据、存储和清理

- 默认首次安装生成 `<release>-credentials`。Helm 通过 `lookup` 在升级和同名重装时复用。离线 `helm template` 无法读取集群，每次会生成不同凭据，勿把渲染结果提交或反复应用到已有数据库。
- GitOps 或外部管理凭据时设置 `existingSecret`。Secret 需提供 `jwt-secret` 和 `metrics-token`，启用内置 PostgreSQL、Valkey 时还需分别提供 `postgres-password`、`valkey-password`。建议每项独立用 `openssl rand -hex 32` 生成，写入时去掉换行。两个密码使用字母和数字以适配连接串，JWT 密钥至少 32 字节。更换 Secret 不会修改已有 PostgreSQL 用户密码。
- 三个 PVC 使用集群默认存储类。请备份数据及密钥，单节点本地卷无法应对节点丢失。卸载时保留 PVC 和自动生成的 Secret，使用相同命名空间、release 名和配置可重新安装。
- 结束端口转发后，可执行以下命令。**删除命名空间会删除其中所有资源及保留的卷和密钥**，仅对专用且不再需要的测试环境执行。

```bash
helm uninstall blog -n blog-test --wait
# 仅彻底清理专用测试环境时执行
# kubectl delete namespace blog-test
# 仅在本终端使用了上文 mktemp 创建的临时配置时执行
rm "${BLOG_TEST_CONFIG:?}"
unset BLOG_TEST_CONFIG KUBECONFIG
```
