# Agent Hub：跨端、跨实例会话控制

当前已实现 P0/P1 与 P2 计算主路径：统一实例和会话目录、精确 prompt 路由、
幂等 turn、持久事件游标、取消请求，以及 CLI/TUI/Flutter Console 客户端。
P2 增加设备资源目录、授权选机、计算任务、Agent 调度工具与 Vault 证据归档；
配置和使用见 [COMPUTE.md](agent-hub/COMPUTE.md)。
排队计算任务可跨端查看设备阻塞原因，诊断与实际 Hub 筛选共用逻辑，见
[调度诊断](agent-hub/PLACEMENT.md)。
GPU 增量支持 NVIDIA 物理卡发现、逐卡显存选机、持久分配和启动前复核，
CLI/TUI/Console 接入说明见 [GPU.md](agent-hub/GPU.md)。
Vault 工作区增量支持固定版本输入、Runner 独立目录恢复和指定输出回传，
使用方式和容量边界见 [WORKSPACE.md](agent-hub/WORKSPACE.md)。
P3 增加 Aero ID 成员资格门禁、Aero IM 状态通知、Audit 账本回执与持久投递队列，
配置、恢复边界和运维命令见 [ECOSYSTEM.md](agent-hub/ECOSYSTEM.md)。
CLI/TUI 用户可通过 Snaplink 设备授权登录并共享私有短期会话，使用方式见
[USER_AUTH.md](agent-hub/USER_AUTH.md)；Gateway 自动续签见
[MACHINE_AUTH.md](agent-hub/MACHINE_AUTH.md)。
可选的 Hub 同源 Web 首页使用官方 Snaplink Python SDK 托管登录，默认提供
实例/会话只读窗口；显式控制配置和本人精确授权后可创建任务会话、发送指令、读取事件及
取消/关闭，使用流程见 [WEB_TASKS.md](agent-hub/WEB_TASKS.md)。Cookie 不授权原 Bearer API，
登录配置与边界见 [WEB_LOGIN.md](agent-hub/WEB_LOGIN.md)。
CLI/TUI/Console 可关闭空闲会话并在确认后释放容量，保留只读历史，见
[SESSION_CLOSE.md](agent-hub/SESSION_CLOSE.md)。
CLI/TUI/Console 也可选择在线实例按需新建会话：请求先持久化，Gateway 在固定
项目中创建成功后才可发送 prompt；容量、重试与重启边界见
[SESSION_CREATION.md](agent-hub/SESSION_CREATION.md)。
创建与关闭请求可在不同客户端重新查询，按实例查看最近记录、刷新结果并显式打开
会话，见[会话请求记录](agent-hub/SESSION_OPERATIONS.md)。
只读接入提供`fleet serve --check-config --json`离线预检及`fleet agent --observe-only`
观察模式（仅登记/心跳，不创建Agent或轮询命令），见[只读接入](agent-hub/READ_ONLY_ONRAMP.md)。
这两项不自动注册身份、写grant或完成生产验收。

实现采用一个 Hub 服务、SQLite WAL 和主动出站的实例 Gateway。
会话运行时继续属于 Gateway 所在设备，数据库默认位于用户级 runtime。
Hub/Gateway 当前使用 POSIX 文件锁，本轮运行验证在 Linux 完成。
Flutter 客户端共享 Web、桌面和移动端代码；本轮完成 Web 构建，
尚未验证 Android/iOS/桌面安装包，也未提供 Windows 原生 Gateway 文件锁适配。

## 数据所有权与部署边界

| 系统 | 本次职责 |
|---|---|
| Snaplink | 签发用户/机器 access token；Hub 验签并检查 issuer、audience、有效期、tenant、subject、client_id、scope |
| Agent Hub | 保存实例登记、会话索引、命令、事件和游标；按主体的实例授权过滤全部入口 |
| 实例 Gateway | 在操作员固定的 cwd 中拥有 AgentSession，执行指定会话的 prompt，报告受限事件 |
| snaplink-console | Flutter Web/桌面/移动端的 Agent 入口；使用独立 Hub resource audience |
| Aero ID | 按显式账户映射和配置的新鲜度窗口检查 active 成员投影；不保存运行时会话 |
| Aero IM | 可选的机器集成状态卡片接收端；普通聊天消息不直接成为执行命令 |
| Aero Vault | 固定版本执行证据归档与有界工作区输入/输出存储 |
| Audit Governance | 消费脱敏持久状态事实并返回经过核验的入账回执；不复制对话正文 |
| Device Fabric | Hub 授权选机、资源准入、幂等提交、排队任务重新调度、运行心跳、取消和结果回传 |

Snaplink 的登录 session、登录 device 与 Agent session、计算 Runner 分属不同域。
Hub 没有用户密码库，不签发人类用户令牌，不读取生态服务数据库。
初版授权由操作员配置明确的 tenant/subject/client_id → instance allowlist；
同时要求 access token 的 scope。尚未实现动态项目成员同步或 Snaplink
在线权限撤销推送，权限变更通过短期令牌到期和 Hub 配置重启生效。

## 持久化设计

业务模型为 Instance、SessionCreationRequest、AgentSession、Turn、SessionEvent；传输 DTO 不包含
数据库连接、Agent 对象、执行器路径或用户凭证。数据库表按 tenant 分区查询。

| 数据 | 身份与不变量 |
|---|---|
| Instance | `(tenant, instance_id)` 唯一；boot_id 标识进程；generation 用于拒绝旧 Gateway |
| SessionCreationRequest | `(tenant, subject, client_id, idempotency_key)` 唯一；创建期间预留容量，成功时原子登记会话，Gateway 换代将旧 pending 请求标为 lost |
| AgentSession | 全局 ID 由 `(tenant, instance_id, local_session_id)` 派生；三元组另有唯一约束 |
| Turn | prompt 原文进入私有命令记录；turn 查询不返回 prompt，授权事件流含脱敏后的用户输入；每会话至多一个非终态 turn |
| SessionEvent | 稳定 event_id + 持久递增 cursor；同 ID 同内容复用，同 ID 异内容冲突 |
| Gateway receipt/outbox | 在执行前写入本地收据；事件先持久化后发送，网络重试保留 ID 和内容 |

Hub 在事务内创建命令、检查幂等键、推进状态并记录事件；SQLite 使用 WAL、
FULL synchronous 和私有文件权限。支持批量事件的 Hub 在 Gateway 注册响应中声明
`event_batch_version: 1`；未声明时继续使用原单事件接口。版本字段非法或未知时失败关闭，
已经协商批量后不因超时、404 或无效确认自动切回其它写入方式。
HubClient 对成功、注册及错误响应统一拒绝重复 JSON 字段、非有限数值或无效 UTF-8；
错误码也须通过严格解析，不能用有歧义的拒绝响应丢弃事件。
定制 HubClient 若只在更具体的继承层或实例上覆盖单事件发送钩子，会在首次投递前保留原路径；
要启用批量，须在同层或更具体层明确提供相应批量钩子。该选择不作为请求失败后的降级机制。

批量接口为 `POST /api/v1/agent/gateway/events/batch`，只接收当前实例、generation 下的有序
连续前缀，每批最多 32 条、完整请求最多 64KiB。每条仍受原单事件合体请求 32KiB、
本地 outbox 与 Hub 规范化事件的既有 32KiB 限制。Hub 在同一个 FULL 事务内顺序接纳整批，
任一事件无效或被拒绝时整批回滚；只有完整提交后才返回逐条 ID/游标确认。
Gateway 完整核对确认后才用一个 FULL 事务标记本地投递。确认未知时保留原事件 ID 和内容，
事件的幂等重交不会再次执行任务指令。已知整批业务拒绝只在后续轮次通过同一批量接口逐条定位，
不会把其它有效事件一并丢弃。原每轮 0.5 秒窗口只约束是否继续发起请求，不是 HTTP 硬截止。

文件锁限制一个 Hub 进程拥有该库，
因此这不是多副本或跨地域数据库方案。列表使用有界分页，prompt 和事件大小
受限；事件历史在本机磁盘保存，目前没有自动归档/清理策略，运维需监控容量。
启动先接纳文件族与写锁，再只读检查版本，最后事务化初始化核心表；未知版本不先改库，
运行连接也不会因路径消失重建空库。路径/平台要求、失败保留与现有连接所有权见
[Hub 生命周期](agent-hub/LIFECYCLE.md)，不等于备份、恢复或生产切换批准。

Gateway 心跳过期后，UI 显示实例离线，会话不再可控。新的进程只能在旧实例
离线后接管；generation 递增，旧执行变为 lost、旧会话变为只读。
断线和进程崩溃不自动重放可能产生副作用的 prompt。当前没有运行中 Agent
会话迁移、任意本地 TUI 进程接管或历史 provider 会话的隐式恢复。

取消排队 turn 会直接变成 cancelled；运行中的 turn 先变成 cancel_requested，
实际停止由 Gateway 的终态事件确认。取消与自然完成可以竞争，终态不会倒退。

## 本地试用

安装开发依赖（含可选 Hub JWT 验证器）：

```bash
pip install -e '.[dev,hub]'
pi-batch fleet init --directory ~/.config/pbatch/hub-development --instances alpha beta
pi-batch fleet serve --config ~/.config/pbatch/hub-development/hub.json
```

`init` 仅创建新目录，目录权限 0700，随机令牌文件 0600，输出只有路径。
development 认证仅允许 Hub 绑定字面量 loopback 地址；不能把这份配置用于远端监听。

在两个终端中启动不同 Gateway；把 cwd 和 agent 换成确实存在且已授权的项目与 CLI：

```bash
PBATCH_HUB_TOKEN_FILE=~/.config/pbatch/hub-development/gateway-alpha.token \
pi-batch fleet agent --hub http://127.0.0.1:8788 --instance-id alpha \
  --cwd /path/to/project-a --agent pi --sessions 1

PBATCH_HUB_TOKEN_FILE=~/.config/pbatch/hub-development/gateway-beta.token \
pi-batch fleet agent --hub http://127.0.0.1:8788 --instance-id beta \
  --cwd /path/to/project-b --agent pi --sessions 1
```

客户端设置单个 Hub 地址；Gateway 地址由 Hub 管理：

```bash
export PBATCH_HUB_URL=http://127.0.0.1:8788
export PBATCH_HUB_TOKEN_FILE=~/.config/pbatch/hub-development/user.token
pi-batch fleet instances --json
pi-batch fleet sessions --json
pi-batch fleet send SESSION_ID '分析这个项目的入口' --idempotency-key request-001
pi-batch fleet events SESSION_ID --follow
pi-batch fleet cancel TURN_ID
pi-batch fleet tui
```

重试同一个 prompt 时沿用 idempotency key；新 prompt 使用新 key。
CLI 发送前会把请求 key 输出到 stderr，确认丢失后可用该 key 重试；
远程 TUI 按会话保留相同提交的 key，最多保存 128 个待确认请求；达到上限时
拒绝新提交，先重试已有请求以释放位置。TUI 显示最近 60 条事件。完整历史可通过
`fleet events` 的游标逐页读取。
手动提供的 access token 仅从环境变量或私有文件读取，不能放在 URL。CLI/TUI 也可
设置 `PBATCH_HUB_USER_CONFIG` 后运行 `pi-batch fleet auth login`，在浏览器中完成
设备批准；用户 token 保存在该配置绑定的私有目录，过期后重新登录。
`fleet auth status/logout` 查看或清理本地登录；退出不撤销已发出的请求或 Snaplink
token。网页/原生 Console 使用 Snaplink
登录获得 Hub audience 的 access token；开发令牌初始化不改变 Console 登录配置。

## Snaplink 与远端部署

生产配置样例：`examples/agent-hub.yaml`。先在 Snaplink 配置独立的 Hub resource、
客户端 allowed_scopes/allowed_resources、tenant 绑定及相应回调地址。
Hub 的 `grants` 必须匹配令牌中的真实 subject/client_id；示例占位值不会授予访问。
Console 请求 Hub resource 的 token，不能将给 IM 或 SSO admin 的 token 混用。

部署时建议选择固定 HTTPS resource URI，并让 Console 的
`SNAPLINK_AGENT_HUB_RESOURCE`、Snaplink 的 `allowed_resources` 和 Hub 的
`auth.audience` 完全一致。默认 `agent-hub` 与当前 Snaplink 实现兼容；
[RFC 8707](https://www.rfc-editor.org/rfc/rfc8707.html#section-2) 的 resource 参数要求绝对 URI。
Console 与 Gateway 客户端都必须配置非空 tenant，且共享 Hub 信任的 issuer/JWKS。
Console 用户的 `sub` 是 pairwise subject，不能直接用账户原始 ID 替代；
初版需为每个用户配置 grant，不会自动继承 tenant 成员权限。

用户 scopes：`agent.instances:read`、`agent.sessions:read`、
`agent.sessions:write`、`agent.turns:cancel`。
Gateway scope：`agent.gateway:connect`，一个机器主体只能绑定一个实例。
Gateway 不透传用户 token 给 AgentSession；provider 子进程的启动环境剥离
`PBATCH_HUB_*` 控制面变量，保留 provider 自身的模型服务凭据。

每个 Gateway 使用独立 confidential OAuth client，通过 `/token` 的
`client_credentials` grant 取得令牌，申请 `agent.gateway:connect` 与同一 resource。
该客户端必须允许此 grant/scope/resource；Hub gateway grant 的 `subject`、
`client_id` 均填机器客户端 ID，并绑定单个 instance。CLI/Gateway 从私有令牌文件
读取 access token，每次请求重新校验并读取该私有文件，支持部署侧原子替换令牌
而不重启会话。Gateway 也可通过 `--oauth-config` 或 `PBATCH_HUB_OAUTH_CONFIG`
使用 Snaplink `client_credentials` 自动获取并续签机器令牌，配置与恢复边界见
[机器认证](agent-hub/MACHINE_AUTH.md)。静态令牌与 OAuth 配置同时出现时明确拒绝。
若 Snaplink 开启全局 scope registry，还需注册上述五个 Agent scopes；
仅设置客户端 `allowed_scopes` 不够。启用计算时还需注册四个计算 scopes，
并更新用户与 Gateway 的令牌和 grant，详见 [计算配置](agent-hub/COMPUTE.md)。

### Aero IM 状态通知

`pbatch.hub_messaging.MessagingSink` 实现只出站的机器状态卡片适配器。它对
Hub 的持久 lifecycle fact 调用 `prepare(fact)`，仅接受终态计算任务和 turn
事件，并把固定接收 subject 与最小纯文本 Block 冻结在 Hub notification
outbox 中；`deliver(payload, delivery_id)` 只把 `target` 和 `blocks` 发给
IM，不发送 prompt、命令参数、Agent 输出或失败正文。事件字段只用于列出
状态、task/session/turn/instance/event 标识。IM 创建的是专用 bot 的普通状态
消息，继续使用消息 outbox 和跨设备实时扇出；通知消息本身不会被 Hub 当作
命令读取或执行。

Hub 在顶层 `integrations` 配置中按 tenant 配置独立 IM endpoint、integration
installation、0600 access token 文件及 `actor_subject -> IM OIDC subject` 显式映射。
例如：

```yaml
integrations:
  - kind: im
    name: tasks
    tenant_id: team-acme
    base_url: https://im.example.test
    installation_id: 00000000-0000-4000-8000-000000000001
    token_file: /etc/pbatch/aero-im.token
    recipient_subject_map:
      hub-pairwise-subject: im-pairwise-subject
    # Optional on first registration only. Omit to start at the current tail;
    # set to 0 to replay the durable event log from its beginning.
    start_cursor: 0
```

`start_cursor` 只在首次注册该 sink 时生效；默认从当前日志尾部开始，不补发历史。
两个 IdP 的 `sub`
可能是不同的 pairwise subject，不能直接复制或用 participant UUID 猜测。没有
映射的 actor 会得到永久 `recipient_unmapped` 错误；映射在 outbox 准备后发生
改变时，旧投递以 `recipient_binding_changed` 失败，不会悄悄改发给新用户。
Hub 自己不自动换取/刷新 IM token，部署端负责通过原子替换 token 文件轮换。

IM workspace 管理员须预先注册 Integration Installation：选定专用 bot、配置
Snaplink machine issuer/client_id 和 trusted human `user_identity_issuer`，并
启用 `allow_user_dm`。Hub 请求
`POST /api/integrations/v1/installations/{installation_id}/notifications`，使用
scope `aero.notify.publish` 的 machine access token；IM 服务端会用 installation
绑定的 issuer + human subject 映射 recipient，并按 installation workspace 检查
有效成员、阻断和信息屏障策略。Hub 不能在请求中自报 workspace 或 participant。

每条冻结通知使用 outbox 的稳定 UUID 作为 `Idempotency-Key`。IM 对相同目标和
Block 内容重放时返回原消息；同一 key 携带不同内容/目标会冲突。IM 幂等 receipt
保留 7 天，因此 Hub 只允许 first attempt 后 6 天内自动或手动重发；pending 409
须沿用同一 delivery ID 重试，其它授权/幂等冲突应按永久失败处理。

```bash
pi-batch fleet serve --config /etc/pbatch/agent-hub.yaml \
  --host 0.0.0.0 --port 8788 --cert-file /etc/pbatch/tls/server.crt \
  --key-file /etc/pbatch/tls/server.key
```

支持 EdDSA、RS256、ES256，JWKS 来源由操作员固定为 HTTPS，拒绝重定向，
有响应大小、key 数量、缓存寿命和请求超时限制。当前没有 DPoP、mTLS-bound
OAuth token 或委托 act-chain 的证明验证，携带这些约束的 token 会明确拒绝。
Hub 可置于可信同源反向代理后，通过 `/api/v1/agent/` 路由；
必须保留 Authorization 和 Idempotency-Key，并在 Hub 中配置精确 allowed_origins。

## API 契约与验收

详见 `docs/agent-hub/openapi.yaml`。所有业务响应为 `{data: ...}`，错误为
`{error: {code, message}}`，禁缓存。用户和 Gateway 使用不同路径及身份类型。
JSON polling 与有限 SSE replay page 使用相同持久 cursor；SSE 客户端通过
Last-Event-ID 重连。SSE 不是无限占用线程的长连接，客户端应按 retry 间隔重连。
事件页服务端上限 200，内置 Python 客户端和 CLI 上限 100。
Gateway 的消息正文每块最多 4 KiB UTF-8；每个运行时事件最多投影 256 KiB，
超出后设置 `truncated`。客户端按 cursor 排序、event_id 去重，按
`chunk_index/chunk_count` 拼接；`message.completed` 的第 0 块替换该消息的
delta 文本，后续块继续追加，并显式显示截断标记。单事件的序列化内容上限
32 KiB，内置 Gateway 客户端对完整事件请求体执行同一上限。
Gateway 事件回执还带当前 `turn_state`；重放同一 event_id 时该状态仍反映
当前 turn，可用于确认开始许可是否已被取消。

Gateway 主循环在事件积压时连续处理有界批次：每批最多 32 条，在请求之间检查
0.5 秒预算。只有已确认或已标记 obsolete 的事件实际推进、达到批次预算，且本轮
没有失败、未决启动确认或文件上传重试时，才省去批次间的固定等待。下一批仍先检查
心跳和命令，遵守各自原有间隔；空闲与失败保持原等待，事件 ID、正文和上传资格不变。
该时间预算不能中断正在进行的同步 HTTP 请求，不能据此承诺取消延迟小于 0.5 秒。
Gateway 已停止后，迟到的心跳拒绝不再改写停止状态；运行中的 fencing 拒绝仍立即阻断执行。

验收覆盖：两个实例拥有相同 local_session_id 仍不串会话；授权列表过滤；
读/写/取消/重调度分别授权；重复 prompt 幂等；错误 tenant/instance 被拒绝；
Gateway 换代 fencing；队列取消与运行中取消；消息游标重放；私有开发配置；
真实 JWT 验签、错误 audience/issuer/过期和 JWKS 轮换。
`tests/test_hub_integration.py` 通过真实 HTTP、SQLite、Gateway 与 AgentSession
验证两个实例路由和执行一次、运行中取消、开始确认丢失后的取消，以及取命令后
立即取消不阻塞下一个 turn；仅 provider 边界使用确定性替身，不调用付费模型。

工程门禁：`make ci`、`python quality.py --strict .`；
Console 运行其 Flutter 分析、测试与工程门禁。跨仓运行状态与实现证据应区别于
部署验收：未配置真实 Snaplink/远端主机前，不宣称已在用户设备上完成生态部署。
具体通过项、全仓既有样式问题和未执行项见
[`VERIFICATION.md`](agent-hub/VERIFICATION.md)。

## 共享只读任务入口（原生元数据，非全机聚合）

```bash
pi-batch fleet tasks --json
pi-batch fleet tasks --attention
pi-batch fleet tasks --source src-<完整24位hex> --tui
```

`GET /api/v1/agent/task-center` 在既有 user 身份、membership、tenant/instance grant
内提供共享 schema1 任务/关注投影，**同时**要求 `agent.instances:read` 和
`agent.sessions:read`。授权 SQL 过滤先于窗口限制；64 个实例、每类 512 个原生
session/turn、200 个任务显示/128 个关注引用，窗口裁剪后库内遗漏总量未知。source
是授权来源窗口中的完整 opaque ID，不是目录/URL/实例名；无权限和窗口外均不泄露记录。

这里只选择 session/turn 状态与标签、显式父子身份、已记录代际/时间；不选择 prompt、
event body、命令、actor/幂等键，不重新打开用户 runtime/历史。不新增 grant、写入、
控制、自动上传、进程探测或模型调用。未知消耗/验收/耗时/ETA 不变成零，登记时间
不冒充执行开始，冻结/代际/心跳不证明 lease 或活性；没有独立验证的本地记录映射。

`fleet tasks --tui` 是独立观察器，不包含原 Hub TUI 的发送/取消/计算控件。Python
客户端只读一次有界 2 MiB 响应，封闭投影冲突或读取期间凭据改变即拒绝，没有
其它端点/本地历史/旧缓存兜底。schema、预算、授权 fence 与详细限制见
[`TASK_CENTER.md`](TASK_CENTER.md#第七批第三个切片认证-hub-原生任务事实与远端共享入口)。

`/api/v1/agent/task-center/view` 是无凭据、无租户数据的公共静态 Web shell，**不是**
数据业务路由的认证豁免。所有事实仍由认证 GET 提供；bearer 不进 URL/storage，
仅留当前页内存；清除本页凭据不是服务端撤销。TLS/loopback/CORS 边界保持，hash CSP
与 no-store/no-referrer 限制生效。只用 literal 文本与限缩的公开显示字段，没有隐式
正文 fetch 或 mutation/上传按钮。这是 Console 可消费的 Web 入口，不代表 Flutter
Console 集成、真实 issuer/远端部署、跨设备/平台或无障碍验收完成。

### 独立的计算任务元数据观察

`fleet tasks --compute [--json|--attention|--tui]` 显式选择计算观察器；默认原生视图不变。
`GET /api/v1/agent/compute-task-center` 同时需要 `agent.instances:read` 和
`agent.tasks:read`，沿既有 user/membership/tenant 与 **source instance** grant 过滤，
不把 destination compute 权限当作其它来源读取权。窗口最多 64 来源/512 计算记录，
不选择或解析 private JSON、argv/workdir/result、device/actor/幂等键、session 标签。
不启动 schema/broker/Fabric/provider、不取消/重试/reschedule，不复位期限或预算。

其 source/task ID 与原生投影处于不同 namespace；不去重、合并计费或发明父任务。
已记录 session ID 未在原生窗口解析；登记时间不是执行开始，费用/耗时/独立验收/ETA
仍未追踪。Python 的单次有界 GET、封闭准入、credential fence、关注计数先于显示
裁剪，与独立 TUI/Web 的清旧事实/单 reader/literal 内容规则相同。公共无数据 shell
为 `/api/v1/agent/compute-task-center/view`，所有事实仍重新鉴权，无控制/上传入口。
详见 [`TASK_CENTER.md`](TASK_CENTER.md#第七批第四个切片显式计算任务元数据观察不调度不合并)。
这不是全机/全生命周期清单、Flutter 集成、真实设备或发布验收。

### 显式计算源会话身份引用（额外会话读权限，不是父子/等价证明）

`fleet tasks --compute --source-sessions [--json|--tui]` 选择第三个只读 profile；数据 GET
为 `/api/v1/agent/compute-task-center/source-sessions`，无数据 Web shell 为该路径加
`/view`。同时需要实例、计算任务、会话三类 read scope 与既有 user/tenant/source grant；
默认两类观察器不变，没有 grant 扩张或自动查本地账本。

一个 query-only 元数据事务在已授权 64 来源/各 512 计算与 session 记录窗口中核对
完整 instance/session/generation，仅匹配记录生成独立 namespace 的原生任务指针。
没有标签/正文/event/命令/结果/设备读取或窗口外单条查找；没有匹配则标记窗口内未解析，
不是缺失/删除/故障证明。计数先于显示裁剪，同一 session 的多个引用不作去重或计费相加。
代际/登记时间/事务不是活性、lease、执行父子关系、目标绑定或 local/native/compute
等价证明，所有执行/父子/去重/计费权标志仍 false，费用/耗时/验收/ETA 仍未知。

单次 2 MiB response、封闭投影、credential fence、TUI/Web 先清旧事实/单 reader/literal
引用规则沿用；不跟随指针 fetch，不回退其它 profile，不派发/修复/删除/上传或复位预算。
详细边界见 [`TASK_CENTER.md`](TASK_CENTER.md#第七批第五个切片显式计算源会话身份引用不是执行本地映射)。
该切片并未完成已验证本地账本映射、Flutter、真实设备、无障碍、部署或发布验收。

## 后续里程碑

1. GPU 探测/调度已实现；真实 CUDA 工作负载和跨设备部署仍需验收。
2. P2 工作区增量已实现：Vault 固定版本快照、任务绑定输入与输出摘要校验，以及原生客户端文件选择/保存通道；大文件传输和自动源目录合并待实现。排队中的计算任务现在可由创建者重新选择原始授权集合内的目标设备，或恢复自动调度；已派发任务仍不主动迁移，只有明确无启动证据的失联租约会按恢复契约重新排队。带启动证据的 `lost` 任务可由创建者显式确认可能重复副作用后重新入队，归档中的任务拒绝此动作。平台验证范围见 Console 的原生工作区说明。
3. P3 已实现：Aero ID 成员投影门禁、Aero IM 通知 outbox、Audit Governance 脱敏事件和 ledger 回执；生产部署另行验收。
4. P4：跨租户资源池策略、HA、区域路由和多控制面的高可用联邦；同一租户的多 Fabric 设备聚合与按设备路由已在 P2 计算路径中落地。
