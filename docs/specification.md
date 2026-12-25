# Cloudship v1 打包、脚本与探测规范

## 1. 应用描述

以下记录示例对应空间 trade、应用 order-api。源码与授权由应用管理维护。配置和版本在服务器之间共享同一应用定义，测试和正式独立保存配置。

```json
{
  "ns": "trade",
  "key": "order-api",
  "name": "订单服务",
  "port": 8080,
  "path": "/health",
  "src": {
    "repo": "git@code.example.com:trade/order-api.git",
    "branch": "main",
    "credential": "trade-read",
    "kind": "image"
  }
}
```

- 从开发池确认后，平台按分支导出源码并记录基线提交。研发输出独立的源码归档，构建回执的 commit 对应归档 SHA-256。镜像项目使用 Dockerfile 和独立测试层，优先执行 scripts/cloudship-test，其次是 Python unittest、npm test 或 Node 测试文件。测试层禁用网络，请在镜像内预备依赖。Maven 执行 clean verify。测试失败不会部署。
- 兼容已有清单授权引用时，由清单约束命名空间和仓库前缀，对应私钥只驻留构建机。新建 GitHub 应用采用下述专属密钥模式。不要在地址、普通配置、Dockerfile 或源码中写口令、令牌。
- 每个版本只含一种制品。切换方式时，先修改「构建设置」再发起新构建。已发布版本始终使用当时的制品类型。端口和探测路径为固定的应用契约。

### GitHub 专属密钥模式

credential 为 @app 时，应用保存 publicKey、fingerprint 和 keyCreatedAt。服务端根据命名空间和应用标识决定密钥目录，拒绝客户端替换公钥、跨应用复用和缺失时自动重建密钥。应用绑定不依赖 inventory.sources 中的手动引用。

新建表单在标识和地址有效后自动调用 sourceKey 获取或生成专属密钥对。该操作只准备密钥，不创建应用。用户自行向对应仓库添加只读 Deploy key。返回页面或修改分支时，sourceCheck 使用相同身份执行 [git ls-remote](https://git-scm.com/docs/git-ls-remote)，比对完整的 refs/heads/ 分支名。只有匹配到提交号才报告该分支可读。返回码 2 表明分支不存在。权限、网络、主机指纹校验失败分别提示，不回传 SSH 错误原文。检测不检查写权限，不申请 GitHub 令牌，不推送代码。等待期间页面最多自动重试 30 次，可随时手动重新检测。

控制机使用本应用的 SSH 身份验证 GitHub 主机并拉取指定分支。Git 主机公钥固定在 github_known_hosts，轮换时需按 [GitHub 官方主机指纹](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints) 核对更新。构建时只将该次提交的 git archive 源码流、提交号、类型、环境、配置版本和明确公开的构建参数传给构建机。构建机需要 Python 的 tarfile.data_filter。省略 inventory.builder 或设为空字符串时，在本机执行。指定 SSH 别名仅用于远程构建。执行环境需要 Docker 和 Buildx。专属私钥不随源码、镜像或应用 API 返回。

## 2. 交付物

| kind | 项目根目录 | 构建约定 | 分发与运行 |
|---|---|---|---|
| jar | pom.xml、src/ | Maven 3.9 / JDK 17 执行 clean verify，target 下仅一个 JAR，清单含 Main-Class | 摘要.jar，专属 systemd 用户服务运行 java -jar app.jar |
| war | pom.xml、src/main/webapp 等 | 同一 Maven 流程，target 下仅一个 WAR，包含 WEB-INF/ | 摘要.war，部署为独立 Tomcat 的 ROOT.war |
| image | Dockerfile、.dockerignore、源码及锁文件 | Buildx 输出 docker 格式单平台镜像 tar，记录配置摘要 | 摘要.tar，目标机校验后导入，按不可变镜像 ID 启动 |

这里只支持以上三种约定。多模块 Maven、Git 子模块、私有依赖源、多架构镜像和非默认 JDK 需先扩展构建模板。Dockerfile 自行负责项目编译和测试，建议多阶段构建、锁定基础镜像、最终使用非 root 用户。镜像中不嵌入环境专属配置。镜像导出与导入见 [Docker 导出](https://docs.docker.com/build/exporters/oci-docker/) 和 [Docker load](https://docs.docker.com/reference/cli/docker/image/load/)。

lc 使用本机专用账号及 [Rootless Docker](https://docs.docker.com/engine/security/rootless/)。本机启用 CLOUDSHIP_OFFICIAL_ECR 时，常见官方镜像的静态 FROM 名称通过 [Buildx 命名上下文](https://docs.docker.com/build/concepts/context/#example-pin-or-override-images)解析到 [Docker 在 ECR Public 发布的同名镜像](https://www.docker.com/blog/news-from-aws-reinvent-docker-official-images-on-amazon-ecr-public/)。仅处理 builder.py 中的白名单和默认 Maven 工具镜像，标签保持不变。带摘要、变量、其他仓库地址以及非白名单镜像保持原引用。需要复现特定制品时请固定摘要，并确认源仓库可达。部署按配置 ID 或与该配置匹配的清单 ID 启动。

构建机标准输出第一行为 JSON，包含 commit、size 和镜像类型专用的 image 字段，随后发送恰好 size 字节。构建控制器校验传输长度和归档结构，计算原文件 SHA-256，并在 SQLite 版本记录中保存清单。镜像 ID 与整个 tar 的文件摘要是两种不同标识。

```json
{
  "schema": 1,
  "v": "1.1.3",
  "kind": "image",
  "commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "digest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "image": "sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
  "ref": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.tar",
  "size": 92037120
}
```

上例为字段示意。控制台另存构建时间、源码设置和说明。正式晋级记录测试包号 source，历史直接构建正式包标记 direct，里程碑记录 milestone。校验和用于发现传输损坏，可信来源仍依赖构建机、仓库保护和 SSH 身份校验。

## 3. 生成与执行脚本

`remote.script` 将固定版本的 Python 执行器与 JSON 任务合成脚本。控制台只允许选择受支持的动作，不接收任意 shell 命令。发布记录中可下载仍可完整还原计划的成功任务脚本。脚本使用当前执行器模板重新生成，适用于核对步骤，不是历史执行器的逐字归档。演示脚本带有退出保护。

| 阶段 | 规则 |
|---|---|
| 选择 | 与应用同空间、匹配环境、非待接入的目标。可选单台或多台，按选择列表依次执行。 |
| 冻结 | 固定版本、摘要、目标配置和各机旧计划 expected。版本晋级只创建正式引用，不改包。 |
| 传输 | 控制机先校验本地文件。SSH 非交互、严格校验主机身份、禁用 agent 转发。脚本从标准输入读取制品。 |
| 预检 | 在目标机按应用和环境加锁，检查 current/plan.json 等于 expected。新目录写入归档、校验摘要，检查 systemd 单元或导入镜像，写入 app.env 和 plan.json。 |
| 切换 | 停旧服务，原子替换 current 符号链接，启动新服务。链接切换原子化不代表流量无中断。 |
| 就绪 | 本机 HTTP 端点每次超时 2 秒，最多 30 轮，间隔 2 秒，连续两次匹配才算成功。 |
| 失败 | 新版本启动或探测失败时尝试恢复前一个目录，重新探测。首次安装失败则清理激活链接。失联或恢复不确定时标记待核对。停止后续主机，保留逐台结果。 |

每个发布任务单独记录构建步骤，每个目标独立记录上传、部署、启动、验活结果。执行脚本通过 SSH 返回分行 JSON 阶段事件和最终回执。控制台核对健康状态、版本、配置与制品摘要后才开始下一台。失败、失联或回执不匹配都会跳过剩余主机。正式晋级复用验活通过的测试包，需人工验收和确认发布。

应用首次发布前的游标为 `1.0`。服务端提供下一测试号、普通正式号和里程碑号的只读预览。测试构建的请求无须指定编号。正式晋级用 `promote`，所有新版本都要先完成测试部署和人工验收。仅新正式发布接受布尔值 `milestone`，默认关闭。手填 `base` 和 `release` 会被拒绝。首台正式机验活后才登记制品并推进游标。普通发布如 `1.3 → 1.4`，里程碑发布如 `1.3 → 2.0`。新游标下的测试序号从 1 开始。

制品列表按应用保留最近 10 条正式制品信息。包文件保留当前及最近 5 个历史正式版本。按应用和主机从成功记录选择回滚快照，恢复原配置号。过期版本不再进入发布和回滚列表。目标机每次成功切换后只清理该应用该环境的历史目录，其他应用和待核实的文件不受影响。

每个单元名为 `cs-<namespace>.<app>.<env>`，其中 env 为 test 或 prod。发布目录布局如下。

```text
~/.cloudship/cs-trade.order-api.test/
  lock
  current -> releases/tmpXXXX/
  releases/tmpXXXX/
    plan.json
    app.env
    app.jar  或 webapps/ROOT.war
```

Docker tar 导入并检查 ID 后移除远端临时归档。容器使用同名 ownership 标签，端口仅映射到目标机 127.0.0.1。应用在容器内监听 0.0.0.0 和 SERVER_PORT，外部访问通过目标机上已配置的代理。使用 [Docker run 的 env-file 与端口选项](https://docs.docker.com/reference/cli/docker/container/run/)。

## 4. 直接部署接入

1. 每个应用、每个环境使用独立的 systemd 用户服务。将 [JAR 示例](../examples/jar.service) 或 [WAR 示例](../examples/war.service) 复制为目标机部署用户的 `~/.config/systemd/user/cs-trade.order-api.test.service` 等对应文件。替换命名空间、应用、环境和路径。确保用户管理器能在 SSH 非交互会话中运行，按运维要求配置开机后持续运行。
2. JAR 服务从 current 目录执行。应用读取 SERVER_PORT。首次发布前只加载单元，不提前启动不存在的包。需要开机恢复时对部署好的单元启用开机启动。
3. 每个 WAR 使用独立 CATALINA_BASE、端口、工作目录、日志和临时目录。复制与实际 Tomcat 版本匹配的配置，避免不同实例争用 shutdown、HTTP 或 AJP 端口。Host 的 appBase 指向 current/webapps 的绝对路径，启用启动部署并关闭热部署和自动展开。确认应用兼容对应 Servlet API。参考 [Tomcat 部署说明](https://tomcat.apache.org/tomcat-10.1-doc/deployer-howto.html)。

```xml
<Host name="localhost"
      appBase="/home/deploy/.cloudship/cs-trade.order-web.test/current/webapps"
      deployOnStartup="true" autoDeploy="false" unpackWARs="false" />
```

4. 部署用户执行 `systemctl --user daemon-reload`，检查 `systemctl --user cat cs-trade.order-web.test.service`。建议将部署账号、应用运行权限和数据权限进一步隔离，启用资源限制。应用持久化数据、上传内容与日志不得写入临时发布目录。

## 5. 运行配置和探测

### 应用配置和私密配置

1. 在「管理 → AI 接入规范」复制完整规范或配置接入规范给项目 AI。由项目 AI 将所有参数登记在同一份字典中。平台只提供已配置的键，可选项可用安全默认值，缺少必填项时停止启动。显式空串是配置值。新增应用初始配置为空。已有应用保留原记录。
2. 普通项每行 KEY=VALUE，可出现在浏览器、部署计划和数据库。运行项支持单行 UTF-8，包括中文和 JSON，公开编译参数仍限 512 个简单字符。私密项在「应用配置 → 新增配置」选择私密存储，或批量导入，选择本地文件并勾选键名。仅在点击保存时提交选中值。未勾选的已有键继续保留。不要把私密文件交给 AI。普通项转为私密项不会删除历史明文，误填过的实际密钥需在来源轮换。
3. 导入文件为 UTF-8 .env。按第一个等号分隔，整行 # 注释和空行跳过，剥离一对外围引号，不执行替换或转义。无首尾空白或控制字符，单值不超过 4096 字节，总文件及私密 JSON 分别不超过 48 KiB。多行证书先约定单行编码和应用解码。键名最长 64 字符，以大写字母开头，只用大写字母、数字、下划线。每环境最多 100 项，CS_ 前缀、SERVER_PORT 和进程控制变量由平台保留。
4. 保存前校验当前版本和全局修订号。每个范围有独立版本，修改通用项在同一事务内为受影响的环境生成新的有效快照。恢复会预览影响的键，确认后新建版本并记录来源。保存不触发部署。构建、部署或重启在任务提交时锁定对应版本，单独部署已有制品时锁定当次所选环境的最新配置。正式回滚按目标机原快照重新下发。
5. 构建时控制器只发送配置号、环境以及普通配置中的 BUILD_PUBLIC_* 公开编译参数。Maven 通过环境变量读取，Dockerfile 通过同名 ARG 读取。它们可能出现在制品、构建参数或镜像元数据中，必须适合所有环境且可公开。修改编译结果需要重新构建，测试包晋级正式不重编。运行配置按环境注入，不因测试包晋级带入测试值。
6. 私密项按应用、环境、版本加密并与公开记录同事务保存。页面和审计只展示键名或数量，私密值不能回读。部署时使用 SSH 标准输入传输，目标机写入该应用独立目录的 0600 app.env。健康切换后清除上一版私密文件，失败优先恢复原版。含私密配置的下载脚本仅供审阅。应用进程、子进程、运行账号、容器管理人员和主机管理员有读取运行值的能力，须隔离运行账号并只部署可信代码。

### 开发 AI 和命令行接入

打开[AI 接入规范](https://ops.light-circle.cn/#/cli)，点击「全部复制」即可将[完整规范](cloudship-ai.md)交给项目 AI。在任意标签点击「全部复制」都包含 JAR、WAR、Docker、配置、发布、日志、预检和干净环境验证，内置脚本只出现一次。「复制本项」按专项处理。所有入口都使用相同的通用约定，不读取当前应用或环境。规范含标准脚本和验收要求。项目 AI 负责实现配置加载、随包工具及其测试，不需要获得云舟账号或真实配置。

规范约定把白名单内的 BUILD_PUBLIC_* 公开参数生成包内 defaults.json。安装者可用项目提供的 scripts/config 核对来源和校验结果，修改托管值请使用云舟内置编辑器。原包保持不变。只有完成此规范改造的应用才提供该工具。密码、密钥等敏感项仅在应用运行时注入。

### 验收目标与交付目录

- GitHub 保存程序配置、非敏感默认值、依赖、构建入口和数据库迁移。数据库保存动态业务参数与业务数据。云舟维护运维值和私密配置。项目 AI 用干净环境验证三类输入足以复现，单独列出必须提前准备的基础设施、数据恢复及第三方资源。
- 在「构建设置 → 部署与打包方式」保存一种兼容类型后构建。项目根目录脚本 `scripts/package` 本地输出 `dist/cloudship/app.jar`、`dist/cloudship/app.war` 或 `dist/cloudship/image.tar` 与 `dist/cloudship/image.id`。云舟隔离构建后按摘要管理制品。晋级时同一制品使用正式环境配置。
- 项目 AI 交付 `scripts/preflight`、`scripts/verify-clean` 和 `docs/release-checklist.md`。上线前核对提交、配置号、摘要、数据库迁移、依赖隔离及恢复路径，缺少必需验证时不放行。这些命令由项目实现，平台没有自动执行任意仓库脚本的步骤。

### 通用配置与环境配置

维护者在「应用管理 → 应用配置」直接管理通用配置、测试环境和正式环境。支持搜索、筛选、批量编辑普通项、按键导入私密项和查看历史。通用配置仅对本应用生效。原有记录均视为所属环境的专属项，不自动提升为通用。

合并按键取并集。项目先保持原有配置加载顺序，再叠加云舟通用项和所选环境的覆盖项。环境覆盖通用，云舟覆盖本地。空串仍是已设置。取消覆盖后优先回退通用，云舟两层都没有时保留本地。云舟下发的 `CS_CONFIG_KEYS` 只包含运行键名，以逗号分隔。应用在启动时按清单从同名环境变量读取，优先级必须高于本地加载器。独立开发机不自动读取云舟密钥。

- 例如将 `chatgpt.apiKey` 映射到 `CHATGPT_API_KEY`，在通用范围选择私密配置录入。测试环境可覆盖这个键，不影响正式环境。本地其他键如模型名仍然保留。云舟没有配置的本地值不会被采集。
- 「模拟合并」只在浏览器内使用输入的键名推演来源。「环境对比」显示云舟两套快照及继承关系，不比较私密值。保存不会改变运行中的实例，需要部署或重启。恢复环境历史只恢复原专属项，再合并最新通用项。需要恢复共用值时在通用历史操作。发布回滚仍使用原始冻结快照。
- 分层覆盖参考 [Azure App Configuration](https://learn.microsoft.com/en-us/azure/azure-app-configuration/howto-labels-aspnet-core)，私密项与普通项分离参考 [Kubernetes Secrets](https://kubernetes.io/docs/concepts/configuration/secret/)。云舟在控制台直接保存各层配置，并对合并快照进行版本管理。

### 从项目脚本导入配置

1. 复制「配置接入规范」给项目 AI，或者在仓库根目录运行 `python3 cloudship.py config init`。常规 `init jar`、`init war` 和 `init image` 也会生成所需文件。已存在的清单保留原内容，同名自定义脚本不会被覆盖。
2. 提交标准脚本 `scripts/cloudship-config` 和 UTF-8 清单 `config/cloudship-import.json`。完整结构见 [AI 接入规范](cloudship-ai.md)。清单必含 common、test、prod，每段各有普通值字典 values 和私密键名数组 privateKeys。普通值使用字符串。只填写适合公开提交的默认值，禁止把真实私密值写进仓库。通用项只需填写一次。环境段只列独有项和覆盖项。用 `python3 scripts/cloudship-config test` 核对单一范围的 JSON 输出。
3. 在「应用配置」中选中范围，点击「导入」。测试范围优先使用正在验收或部署失败的研发快照。已验收待发布的快照适用于三个范围。没有匹配快照时读取当前应用分支，已发布的研发快照若与分支基线一致则优先沿用。预览会标明来源。控制台仅复制校验通过的模板和数据文件，在临时目录中隔离运行。脚本不读取本机环境和项目其他文件。
4. 预览有效期 15 分钟。勾选要添加或覆盖的普通项并确认，未选项、私密项和已有继承关系保持不变。未设置的私密键会显示提示，请使用单独的私密配置入口。只保存新版本，部署或重启后生效。公开构建项需重新构建。

### 离线命令行与日志

也可以下载 cloudship.py，在应用仓库根目录使用 Python 3.9+ 离线运行。以下以 Docker 为例，直接部署时用 jar 或 war 替换 image。

```sh
python3 cloudship.py prompt all
python3 cloudship.py prompt image
python3 cloudship.py init image
# 将 scripts/package、Dockerfile 和 .dockerignore 提交到目标分支后
python3 cloudship.py check image
sh scripts/package image
python3 cloudship.py prompt config
python3 cloudship.py config example
python3 cloudship.py config check --file .env.local
python3 cloudship.py logs check < app.log
```

标准入口为 scripts/package，也能识别 scrips/package。单个脚本支持三类制品。请将 dist/cloudship/ 加入忽略清单。本地用 Git、tar 和 Docker 从 HEAD 导出干净源码，产出 app.jar、app.war 或 image.tar 与 image.id。平台核对脚本与内置模板一致后执行受信任副本，禁止自定义宿主机脚本。项目自身的打包逻辑放入 pom.xml 或 Dockerfile。没有模板标识的老项目保留原始流程。

应用向 stdout/stderr 写 UTF-8 JSON Lines，日志应在输出前脱敏。每行需要 UTC timestamp、level、service、env、version、config、message。可选 trace_id 为 32 位十六进制，span_id 为 16 位且须提供 trace_id。命令仅校验脱敏样本，平台未接管应用的日志存储。

```json
{"timestamp":"2026-01-15T09:30:00Z","level":"INFO","service":"order-api","env":"test","version":"1.2.3","config":"C3","message":"服务已就绪"}
```

设计依据包括 [Vault KV v2 版本管理](https://developer.hashicorp.com/vault/docs/secrets/kv/kv-v2)、[十二要素配置](https://12factor.net/config)、[Docker 构建机密](https://docs.docker.com/build/building/secrets/)、[OWASP 机密管理](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html) 和 [OpenTelemetry 日志模型](https://opentelemetry.io/docs/specs/otel/logs/data-model/)。云舟使用自己的 SQLite 存储和简化日志字段，不要求启动 Vault 或 OpenTelemetry 服务。

### 运行探测

应用从环境读取 CS_VERSION、CS_CONFIG、CS_DIGEST、CS_ENV、SERVER_PORT。在指定路径提供无重定向 HTTP GET。只有真正可接流量后才返回 HTTP 200 与以下 JSON，响应应小于 16 KiB。可运行参考见 [示例应用](../examples/health-app/app.py)。

```json
{
  "status": "UP",
  "version": "1.1.3",
  "config": "C2",
  "digest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "rps": 135.5,
  "p95": 62,
  "errors": 0.08,
  "uptime": 16200
}
```

前三个身份字段 version、config、digest 必须与本次计划完全一致。版本为进程上报值，摘要来自启动注入，不等同于运行时文件完整性证明。可选指标分别为最近一分钟请求数每秒、P95 毫秒、5xx 百分比和进程存活秒数。未提供的指标留空。旧版 rps、p95 仅用于近 1 分钟的兼容展示。

真实模式每轮采集后等待 30 秒。CPU 来自 /proc/stat 两次采样，内存基于 MemAvailable，磁盘统计部署用户主目录所在文件系统，负载是一分钟平均值。探测非 200 或不可用时标记异常，回执无法验证或超过 90 秒时标记待核对，身份字段不一致标记版本不符。探测仅显示状态，不自动反复重启异常实例。

## 应用服务器与流量

测试和正式环境各自维护服务器清单。控制台使用 `/api/action` 的 `addAppServers`、`removeAppServers` 和 `moveAppServers`，传入最新 `rev`、`ns`、`app`、`env` 和服务器 ID 数组 `hosts`。与应用一起持久化，旧实例自动计入清单。一次操作在同一事务中校验空间、重复关联和移出条件，任一项失败时整批不生效。同一应用的两套环境不可重复关联同一台服务器。移动时 env 指当前环境，只有没有实例、待核对任务或进行中任务的关联可以移动。加入或移动后，部署使用应用指定的环境及其配置，保留原有主机信息。执行前核对机器状态、空间及 SSH 清单或本机部署服务。

### Prometheus 请求指标

采集程序在实例所在主机通过应用端口访问 `127.0.0.1` 上的 `GET /metrics`。使用 Prometheus 文本格式 0.0.4，响应类型 `text/plain`，限制 512 KiB，网关须禁止公网访问。采集失败不影响发布验活。探测程序在本机过滤无关指标和标签，控制台使用随包分发的 [Prometheus 官方 Python 解析库](https://prometheus.github.io/client_python/parser/) 0.26.0 读取白名单指标，授权文件随原始 wheel 提供。此方式无需另开监控端口或运行独立的时序数据库。

业务应用按实例统计已经完成的业务请求，排除探活、静态监控和采集本身。每个滚动时段分别输出以下瞬时统计，`window` 可取 `1m`、`5m` 和 `15m`。耗时单位为秒，空时段返回计数 0，省略极值和分位数。参见[示例应用](../examples/health-app/app.py)。

```text
cloudship_http_requests{window="5m"} 500
cloudship_http_duration_seconds_sum{window="5m"} 42.4
cloudship_http_duration_seconds_min{window="5m"} 0.003
cloudship_http_duration_seconds_max{window="5m"} 1.25
cloudship_http_duration_seconds_p95{window="5m"} 0.182
cloudship_http_slow_requests{window="5m"} 2
cloudship_http_slow_max_seconds{window="5m",method="GET",operation="orders.list"} 1.25
```

慢请求指耗时至少 1 秒。按操作最慢耗时降序最多返回 5 个操作，`operation` 只允许稳定的接口代号，符合 `[A-Za-z][A-Za-z0-9_.-]{0,47}`。禁止原始 URL、路径参数、请求内容和身份信息。P95 与慢接口明细可选。

若应用仅提供累计计数器，优先使用 `http_server_request_duration_seconds`、`http_server_requests_seconds` 或 `http_request_duration_seconds` 的 `_count`、`_sum`，其次使用 `http_requests_total`。采满所选时段后，按边界线性插值估算请求数和平均响应。发现计数回退、进程启动时间变化或采样间隔超过 90 秒会重新累计。累计计数无法还原真实极值，缺失项显示横线。

环境平均响应为总耗时除以总请求数，QPS 为总请求数除以时段秒数。最快和最慢取有流量的实例上报的最小值和最大值。实例流量占比为该实例请求数除以所有实例总请求数。缺少任何一台的请求计数或没有流量时，均不计算占比。资源使用率按主机查看，服务器列表展示 CPU 核数和内存容量。
