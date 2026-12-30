# blog-monitoring

每个集群安装一次，默认只用 ClusterIP。Grafana 启动时自动配置 Prometheus 数据源和两套中文看板。启用 Pod 清单后还会提供容器与扫描覆盖看板。Trivy Operator 扫描集群内的工作负载，运行四套合规检查。可以单独部署，也可以接入同一集群的 [blog Chart](../blog/README.md)。

## 安装前检查

- 需要 Helm、kubectl、Python 3、`htpasswd` 和集群管理员权限。Kubernetes 版本至少为 1.36，需要启用稳定版 [MutatingAdmissionPolicy](https://kubernetes.io/docs/reference/access-authn-authz/mutating-admission-policy/)、ValidatingAdmissionPolicy、支持严格附加组策略的容器运行时，以及执行 NetworkPolicy 的 CNI。
- 需要可动态创建 RWO 卷的 StorageClass。四个监控服务与 Trivy 数据库默认分别申请 6、1、1、1 和 4 GiB。Prometheus 保留时间 15 天，保留大小 4 GB，先触及的限制生效。存储请求并不保证所有本地存储驱动都会强制执行容量上限。
- [上游 Trivy Operator](https://github.com/aquasecurity/trivy-operator/blob/v0.37.0/deploy/helm/values.yaml) 依赖固定集群资源名，安装前检查已有 Operator、CRD、准入策略与 RBAC 归属。使用独立且仅允许可信管理员写入的命名空间。节点采集器需要读取宿主机信息，命名空间强制执行 restricted 策略时应先评估其兼容性。不能通过将整个节点改成 SELinux Permissive 解决策略问题。
- 默认启用内置 Trivy Server。允许访问镜像仓库和漏洞数据库，首次下载需要时间。Grafana 禁用统计上报、更新和插件检查、插件预装、外部快照、匿名访问与自助注册。Trivy 禁用[使用遥测](https://github.com/aquasecurity/trivy/blob/main/docs/guide/advanced/telemetry.md)与版本检查，数据库更新仍启用。

从 Helm 仓库根目录执行。已打包的监控归档包含依赖，安装归档时可跳过构建步骤。CI 单独上传 `monitoring-chart-package`，应用 Chart 的 OCI 发布流程保持独立。

```bash
set -euo pipefail
kubectl config current-context
kubectl get nodes -o wide
kubectl get storageclass
helm repo add aqua https://aquasecurity.github.io/helm-charts/
helm dependency build --skip-refresh charts/blog-monitoring
(cd charts/blog-monitoring && shasum -a 256 -c upstream.sha256)
helm lint --strict charts/blog-monitoring
kubectl create namespace monitoring
```

单架构 ARM64 集群需在下方的监控安装命令中加上 `-f charts/blog-monitoring/values-arm64.yaml`，显式选择多架构镜像的 Linux ARM64 清单。默认客户端可能选择 amd64。混合架构集群须按实际架构核对报告，一份平台设置不能同时证明多个架构都完成扫描。

## 两种部署方式

### 独立安装

生成器用随机值分别创建密码和 Grafana 加密密钥，通过标准输入将密码交给 bcrypt。目标目录必须在仓库外且尚不存在。目录权限为 0700，文件权限为 0600。升级时保留原 Secret 和数据卷。

```bash
cred="$HOME/.local/share/blog-rs-monitoring"
python3 scripts/monitoring_credentials.py "$cred"
kubectl -n monitoring create secret generic monitoring-credentials --from-file="$cred/"
helm upgrade --install ops charts/blog-monitoring -n monitoring --wait --timeout 15m
```

### 同时监控博客

以下是另一种首次安装方式。应用发布名、命名空间和站点标识均为 `blog`，监控发布名为 `ops`，命名空间为 `monitoring`。先把支持独立指标端口的前后端镜像与站点配置写入应用 values 文件，再运行。为已有博客启用时保留原站点配置和 Secret，确认其中已有 `metrics-token`。自定义 Secret 名称时同步调整下方参数。

```bash
set -euo pipefail
helm upgrade --install blog charts/blog -n blog --create-namespace \
  -f "$BLOG_VALUES" \
  --set monitoring.enabled=true,monitoring.headlessServices=true,monitoring.site=blog \
  --set-string monitoring.pushgatewayURL=http://ops-pushgateway.monitoring.svc:9091
cred="$HOME/.local/share/blog-rs-monitoring"
kubectl -n blog get secret blog-credentials -o jsonpath='{.data.metrics-token}' |
  python3 scripts/monitoring_credentials.py --metrics-base64-stdin "$cred"
kubectl -n monitoring create secret generic monitoring-credentials --from-file="$cred/"
helm upgrade --install ops charts/blog-monitoring -n monitoring \
  --set blog.enabled=true --wait --timeout 15m
```

若先独立安装，接入博客只需将同一个 `metrics-token` 加到监控 Secret 并升级 `blog.enabled=true`。不要重新生成整套密码。多副本抓取通过两个无头 Service 的 DNS A 记录发现，默认端口为后端 9464 和网关 9465。指标端点需要 Bearer 令牌，Prometheus 不跟随重定向。非默认环境需对齐 `blog.namespace`、`blog.release`、`blog.site`、`clusterDomain` 和应用侧的 `monitoring.prometheusNamespace`、`monitoring.site` 与推送地址。

## 验收与访问

```bash
helm test ops -n monitoring --logs
kubectl -n monitoring get pods,svc,pvc
kubectl get vulnerabilityreports -A
kubectl get clustercompliancereports
kubectl -n monitoring port-forward --address 127.0.0.1 svc/ops-grafana 3000:3000
```

打开 [Grafana](http://127.0.0.1:3000)，用户名为 `admin`，首次密码读取本地 `grafana-admin-password` 文件。首次登录后修改密码会写入 Grafana 数据库。保留 `grafana-secret-key` 才能继续读取已加密的数据源设置。修改挂载的 Secret 后，在维护窗口滚动重启相关服务。Webhook 通过 `alertmanager.webhookSecret` 选用同命名空间中带 `url` 键的 Secret，优先使用 HTTPS。默认仅由集群内 Alertmanager 接收，未配置外部收件人。

| 服务 | 默认访问方式 | 认证 |
| --- | --- | --- |
| Grafana | ops-grafana:3000 | admin 和独立密码，可显式设置 `grafana.nodePort` 为 30000–32767 |
| Prometheus | ops-prometheus:9090 | monitor 和 `prometheus-password`，服务端 bcrypt 文件为 `prometheus-web.yml` |
| Alertmanager | ops-alertmanager:9093 | monitor 和 `alertmanager-password`，服务端 bcrypt 文件为 `alertmanager-web.yml` |
| Pushgateway | ops-pushgateway:9091 | 默认无口令，NetworkPolicy 限制为本发布的 Prometheus 和启用接入的博客后端 |
| Trivy | trivy-operator:8080、trivy-service:4954 | 指标仅供 Prometheus，扫描 API 仅供同命名空间的 Operator 与扫描工作负载 |

需要临时查看 Prometheus 时使用 `kubectl -n monitoring port-forward --address 127.0.0.1 svc/ops-prometheus 19090:9090`。监控 Chart 不支持为 Prometheus 开启公网端口。默认内部 HTTP 仅适合可信隔离网络。NodePort 会扩大可访问范围，公网上线前应配置 TLS、身份控制和防火墙。

## 看板和合规结果

- [漏洞与合规](http://127.0.0.1:3000/d/blog-security) 以 Trivy Operator 当前持有的报告为准。按命名空间、镜像和漏洞等级过滤。等级选择只改变漏洞表，统计卡仍展示各等级。可直接打开 [Low 列表](http://127.0.0.1:3000/d/blog-security?var-level=Low)。包含 Unknown、未修复项和初始化容器。表格可横向滚动和翻页。按报告、目标、包、版本等标签去重，同一编号影响不同包或容器时分别列出。已完成任务的报告会在过期前保留。
- 统计卡区分缺少报告与真正的零发现。凭据问题仅上报数量。另有配置审计、Role 和 ClusterRole 发现、控制器异常、工作负载审计明细。高基数环境须为逐漏洞指标预留内存和磁盘。
- 默认每 30 分钟生成 CIS Kubernetes v1.23、NSA、PSS Baseline 与 PSS Restricted 四份 [ClusterComplianceReport](https://aquasecurity.github.io/trivy-operator/latest/docs/crds/clustercompliance-report/)。采用 summary 格式以导出检查项级别指标。未给出 `totalFail` 的检查项不会出现在[自动判定指标](https://github.com/aquasecurity/trivy-operator/blob/v0.37.0/pkg/metrics/collector.go)中，看板用总数与自动判定数的差额显示待复核项。按标准查看具体要求与结果，例如 `kubectl get clustercompliancereport k8s-cis-1.23 -o yaml`。基准检查不等同于当前 K3s 版本的合规认证。
- [运行监控](http://127.0.0.1:3000/d/blog-rs-overview) 展示生命周期、请求、限流、依赖、后台任务及监控自身状态。应用抓取和推送只在接入博客后才有数据。PostgreSQL 和 Valkey 的 EOL 快照经 Pushgateway 进入 Prometheus，Alertmanager 负责通知。
- 对应文件位于 `files/dashboards/`、`files/rules/` 和 `files/tests/`。数据源 UID 固定为 `blog-prometheus`。看板由 Helm 管理，本地修改 JSON 后通过升级发布生效。

## 可选的运行中容器清单

默认关闭。首次安装时可追加 `--set podInventory.enabled=true`。已安装的集群应沿用原 values，示例为 `helm upgrade ops charts/blog-monitoring -n monitoring -f "$MONITORING_VALUES" --set podInventory.enabled=true --wait`。此功能还会安装一个独立的 [kube-state-metrics](https://github.com/kubernetes/kube-state-metrics/releases/tag/v2.21.0) 实例，按摘要锁定镜像。已有同类组件的集群可保持关闭。

- 专用 ServiceAccount 只能在集群范围 `list` 和 `watch` Pod。此权限可读取 Pod 规格，请避免在环境变量中直接写入敏感信息。只采集归属、状态、就绪、主容器与初始化容器的镜像、等待原因和主容器重启指标。服务仅发布集群内 8080，NetworkPolicy 只允许本发布的 Prometheus 抓取。8081 供节点探针使用。
- [运行中漏洞](http://127.0.0.1:3000/d/blog-security?var-scope=Running) 根据命名空间、控制器种类与名称、容器名、实际镜像摘要逐项关联，包含已完成初始化的容器。可以叠加 [Low 筛选](http://127.0.0.1:3000/d/blog-security?var-scope=Running&var-level=Low)。默认仍显示全部报告，包括已退役副本、已完成任务和待确认项。使用 [Pod 指标](https://github.com/kubernetes/kube-state-metrics/blob/v2.21.0/docs/metrics/workload/pod-metrics.md) 判定工作负载归属，控制器仍在但摘要不匹配时保持待确认。
- [容器与扫描覆盖](http://127.0.0.1:3000/d/blog-pods) 按工作负载、容器和摘要统计长驻副本的覆盖率。同一控制器的相同镜像副本只计一次。分母为已运行 Pod 的 ReplicaSet、DaemonSet、StatefulSet 和 ReplicationController 中已采集到的容器。短期 Job、无控制器 Pod、未启动的容器和宿主机组件不纳入此比例。没有数据时不会显示 100%。
- 只有清单正常、同一命名空间已有归属数据且控制器无非终态 Pod 时，已识别的历史报告才从当前 Critical 告警中排除。未启用此功能、采集失败或无法归类时仍按全量风险告警。原始报告按 Trivy 的保留期自然到期。另对清单失联、Pod 持续未就绪、主容器频繁重启、长驻容器缺少匹配摘要的报告发出告警。K3s 内置组件和第三方工作负载不豁免。
- `helm test` 额外运行 `files/tests/inventory.test.yml`，检查已退役副本、初始化容器、摘要不一致、采集失败和已完成任务等情况。采集与规则按周期刷新，升级后等待至少两个抓取周期再核对最新数据。

### 重启和副本切换

Prometheus 的即时查询回看窗口为 90 秒，覆盖常规抓取 6 个周期和 Trivy 抓取 3 个周期，避免重启后长时间沿用已退役副本的最后一次采样。后台任务告警要求样本在最近 60 秒内采集、任务超过 150 秒未成功且持续 1 分钟。抓取目标失联由独立规则判断。调整抓取间隔时请同步评估这些窗口。

Trivy 控制器告警要求 10 分钟内至少 3 次错误，且最近 3 分钟仍有错误，持续满足 5 分钟。一次性资源版本冲突仍记入错误指标。

## 维护

```bash
python3 -m pip install -r requirements-style.txt
python3 -m unittest discover -s scripts -p 'test_monitoring*.py'
python3 scripts/check_monitoring_scan.py
helm package charts/blog-monitoring
```

CI 扫描默认和接入博客两套渲染结果。上游 ConfigMap 有四个键名称中包含 SECRET 的开关。仅当 KSV-0109 命中相同的对象、规则、键集合和三个布尔字符串加空映射时接受，其他 High 和 Critical 会阻断流水线。完整检查逻辑和负向测试在 `scripts/check_monitoring_scan.py` 与 `scripts/test_monitoring_scan.py` 中。集群实际发现仍全部显示。

`helm test` 用只读挂载和占位文件验证 Prometheus 及 Alertmanager 配置、EOL 规则与 Trivy 告警，不读取运行凭据。实际凭据、DNS 和 NetworkPolicy 需要再检查 Prometheus Targets 和看板。准入策略只匹配本命名空间带 Trivy 扫描标签的新 Pod，强制注入并校验禁用遥测与版本检查的两个环境变量。扫描容器还挂载默认 `/trivy.yaml`，覆盖未传 `--config` 的 SBOM 子命令。

升级 Trivy 依赖时同时审查上游 RBAC、CRD 兼容性、标签、镜像架构和清单哈希，更新 Chart.lock 与 upstream.sha256。Helm 对已有 CRD 的升级需要额外处理。卸载前备份持久卷及独立管理的 Secret，避免直接删除其他应用依赖的 CRD。
