# 云舟 · AI 完整接入规范

请直接在当前仓库按以下规范完成云舟接入，交付可运行代码、配置定义、数据库迁移、打包与检查脚本、测试和运维手册。先读项目约定、依赖、启动入口、构建方式和现有测试，列出简短计划后继续实施。不要停在分析或输出方案。

验收目标是 GitHub 代码 + 数据库 + 云舟配置足以让同一提交在干净机器上构建并运行。所有可调配置与程序运行参数必须有明确归属。保留现有本地启动与构建方式。无需先登记应用、指定服务器或向我索取任何配置值。

只改当前项目，保留用户已有工作，重复执行不破坏已有数据。用公开定义和虚构值验证。不要读取真实私密文件、访问真实业务库、连接生产依赖、登录云舟、提交推送或执行线上发布。只有项目范围不明、接口不兼容或必须做破坏性变更时才提问。

## 三类来源与重构边界

交付 config/README.md，逐项记录旧来源与读取点、新归属、路径或表字段、类型、缺省策略、作用范围、生效时机、维护人和校验方式。每个参数都要说明维护位置和取值优先级，同名时按下文的云舟覆盖规则合并。先判断谁在什么时候修改它，再决定存在哪里。

1. GitHub 仓库。提交程序配置文件、框架绑定、跨环境安全默认值、依赖与锁文件、构建入口、模板和必要静态资源、配置 Schema、脱敏样例、数据库结构迁移及必要初始化数据。版本控制的程序配置可包含参数引用。禁止写入环境专属地址、账号和凭据。静态约束、协议常量保留在代码中。
2. 数据库。持久化业务数据和运行中由业务人员调整的参数，如租户策略、审批阈值、业务字典、动态任务规则。优先复用现有领域表和配置服务。约束类型、范围、作用域和唯一性，记录变更人和时间，提供事务、并发检查、缓存失效和恢复办法。禁止靠手工改表或开发机上的历史数据完成初始化。数据库自身的连接参数不能存放在需要该连接才能读取的位置。无数据库需求的项目注明不适用，不额外引入数据库。
3. 云舟配置。维护运维可调的通用配置、各环境连接信息和私密项。直接使用云舟内置配置编辑器进行维护。所有依赖在配置字典中列明，无须将数据库业务值复制进云舟。禁止把密钥写进 Git、普通配置、前端资源、制品、镜像层、命令行或日志。
4. 排查被忽略的本地文件名、IDE 运行参数、用户目录、绝对路径、启动脚本、本机私服、缓存、手工生成文件、证书路径、系统时区和默认端口。改为可重复生成、显式声明或托管注入。不得依赖开发机残留。上传文件等持久业务内容须有可恢复的存储和明确引用，缓存可重建。把所需外部服务、数据恢复及资源条件写清，缺少时报告阻塞，不能声称仅凭配置即可还原业务数据。

## 目录约定与制品归属

以下路径均相对于当前服务的 Git 仓库根目录。复用项目现有工具和框架。如果迁移或资源目录已有约定，保留唯一原目录并在文档中写出实际路径。云舟的根构建入口与制品命名必须一致。

```text
scripts/package                 标准入口，单次只构建一种制品
scripts/cloudship-config        按范围导出可导入的普通项和私密键名
config/cloudship-import.json    项目公开默认值与私密键名，分通用、测试和正式
scripts/config                  只读诊断配置来源与有效性，不回显值
scripts/preflight               上线前检查，失败返回非零
scripts/verify-clean            干净环境验收，不依赖开发机
config/README.md                参数归属、对应的云舟键或数据库字段
db/migrations/                  按顺序应用的结构与数据迁移
db/seeds/                       必需初始化数据，与演示数据隔离
docs/cloudship.md               构建、部署、重启、恢复和排障说明
docs/release-checklist.md       运维上线核对表
dist/cloudship/                 本次本地制品输出，忽略且不得提交
```

- 给出每个支持类型的准确命令与文件名。Maven 的 target/ 只是构建中间目录。验证本次退出码、非空产物、内部结构、提交号和 SHA-256。镜像同时核对 ID。失败不得拿上次遗留文件冒充成功。禁止把整个 dist/ 作为发布输入。
- 本地 dist/cloudship/ 与云舟的制品库分开。平台在隔离构建目录取回本次制品，按 SHA-256 保存为 .state/artifacts/<摘要>.jar、.war 或 .tar，记录提交、配置号、版本和镜像 ID。业务脚本不读写平台目录、不自行上传或推送。
- 目标机目录由云舟管理，为部署账号的 ~/.cloudship/cs-<空间>.<应用>.<环境>/。releases/ 保存发布目录，current 指向生效版本。JAR 使用 current/app.jar，WAR 使用 current/webapps/ROOT.war。镜像导入 Docker 后按 ID 运行。程序不得依赖某次临时目录，业务数据不能放在可替换的发布目录。

## 确认交付方式

为用户提供一个统一入口，支持在发布时从项目兼容的 JAR、WAR、Docker 镜像中明确选择一种。逐项检查下方三种约定，在 docs/cloudship.md 标清每种是否可用、约束和验证结果。能用现有工具链实现的方式都接入同一 scripts/package。用户明确指定时尊重选择。未指定时按已有发布约定选默认项，独立 Java 服务优先 jar，外置 Servlet 容器用 war，已有容器链路或其他可容器化服务用 image。非 Java 服务禁止伪造 Java 包。

每次构建只接受 jar、war、image 中的一个。多服务仓库先确定服务和根构建入口。Maven 若同时支持 jar 与 war，须保证当前根 pom.xml 的默认 clean verify 能产生所选目标。标准脚本不传 Maven 类型参数，不能假定自动选择 Profile。不能兼容的方式要说明原因，防止静默切换。

### JAR · sh scripts/package jar
- 根目录提供 pom.xml，使用 Maven 3.9 和 JDK 17 执行 clean verify。target/ 只产生一个可独立运行的 JAR，包含 Main-Class 与运行依赖。用 java -jar 验证。
- 在 Maven 的 process-resources 阶段生成 classpath:cloudship/defaults.json。普通 JAR 放在 cloudship/，Spring Boot 可执行 JAR 放在 BOOT-INF/classes/cloudship/。从类路径流读取。交付 dist/cloudship/app.jar。

### WAR · sh scripts/package war
- 根目录 pom.xml 使用 war 打包，Maven 3.9 和 JDK 17 执行 clean verify。按项目 Tomcat 版本匹配 Servlet API，容器依赖用 provided。target/ 只产生一个含 WEB-INF/ 的 WAR。
- 在 process-resources 阶段生成 WEB-INF/classes/cloudship/defaults.json 对应的类路径资源，从类路径流读取。交付 dist/cloudship/app.war，按 ROOT.war 根路径验证，在容器连接器配置中应用 SERVER_PORT。

### Docker 镜像 · sh scripts/package image
- 根目录提供 Dockerfile 和 .dockerignore。多阶段构建，锁定依赖并运行测试。排除 .git、.env、密钥、本地配置和输出目录。最终阶段以非 root 用户前台运行，监听 0.0.0.0 和 SERVER_PORT。
- 在生成配置的构建阶段逐个声明允许的 ARG，把生成的 defaults.json 复制到最终镜像的 /opt/cloudship/defaults.json，应用从此处读取。输出单平台 dist/cloudship/image.tar 与 dist/cloudship/image.id，无需推送镜像。

## 生成打包脚本

将文末代码块原样保存为 scripts/package，使用 UTF-8、LF、末尾换行，并赋予执行权限。已有 scrips/package 时复用该路径并相应替换下方命令，只保留一个标准入口。已有同名自定义脚本先报告冲突并保留原件。云舟逐字校验带标识的模板，项目逻辑应放到 pom.xml 或 Dockerfile。无需下载 CLI。

在仓库根目录用 sh scripts/package <kind> 验证。将 <kind> 替换成选定的 jar、war 或 image。需要 Git、tar、Docker 和 Buildx。只打包 Git HEAD 里的文件，未提交的改动请在隔离的临时 Git 副本中验证，勿改用户仓库的历史。忽略 dist/cloudship/。本地标准脚本默认不会转发宿主环境变量，测试入包参数时请在隔离构建中显式传入模拟环境变量或 --build-arg。

## 通用配置与环境配置

运维人员只在云舟「应用管理 → 应用配置」维护值。请改造应用的启动加载入口，让它直接消费云舟下发的环境变量。无需为运行环境同步配置副本、单独下载密钥、手工同步多个环境、登录平台或在应用内增加管理接口。

### 按键取并集，重复键以云舟为准

1. 先按项目原有约定加载内置默认值、包内公开默认值、现有配置文件、local 及启动参数，形成项目本地配置。没有云舟注入时保留原行为。云舟没有这个键，就保留项目原值。只有云舟有的键也必须生效。
2. 优先级从高到低是云舟当前环境配置、云舟通用配置、项目本地配置。云舟按同一应用的通用项和当前环境项生成快照，重名由环境项覆盖，测试和正式互不读取。删除环境覆盖后回退通用，云舟两层都没有才用项目原值。处理普通项与私密项用同一优先级。
3. 运行进程的 CS_CONFIG_KEYS 是云舟注入的运行键名清单，以逗号分隔，值从同名进程变量读取。它只列键名，不包括保留变量和公开编译参数。在应用启动最早阶段捕获注入值，防止 .env 加载器、框架配置、JVM 参数或默认对象反向覆盖。禁止遍历并导出全部进程变量。键名在清单中但注入值缺失时明确报错。没有清单时仍兼容项目原来的环境变量加载方式。
4. 针对现有字段建立明确的逻辑键映射，例如 chatgpt.apiKey 对应 CHATGPT_API_KEY。将嵌套对象按已登记的叶子路径覆盖，保留同级未覆盖字段，数组按完整字段替换。同一逻辑键的别名需归一化处理。空串、false、0 都算存在，不能使用真假判断回退。合并后统一做类型转换、范围约束、跨字段校验和必填检查，非法值只报告键名与原因，不能静默使用本地值。
5. 必测示例。项目 local 已有 chatgpt.apiKey、chatgpt.model，云舟通用层新增 CHATGPT_API_KEY 与 HTTP_TIMEOUT_MS。最终保留本地模型名，使用云舟密钥并增加超时。测试环境单独配置密钥后只覆盖测试，移除该覆盖项后恢复通用密钥。通用密钥也移除后恢复项目原有来源。所有测试只用虚构字符串，不输出任何真实值。

以下为等价逻辑。请按项目语言实现，local 的键已统一映射，结果再还原到应用原字段。使用框架原生配置绑定时也必须证明最终优先级。

```python
def resolve_config(local, environ):
    """local uses canonical keys. Convert to application types after merging."""
    result = dict(local)
    for key in environ.get("CS_CONFIG_KEYS", "").split(","):
        if not key:
            continue
        if key not in environ:
            raise ValueError("Missing injected key: " + key)
        result[key] = environ[key]
    return result
```

### 项目 AI 的改造任务

- 清点全部读取点，涉及框架配置、命令行、硬编码、启动脚本、数据库、中间件、队列、外部 API、路径、缓存、重试、开关、定时任务和日志。保留原本合法的本地启动路径，统一配置绑定，清除绕过合并结果的重复读取。实际值只在运行进程内解析，禁止打进 Git、前端、编译参数、镜像、制品、健康响应和日志。
- 输出一张不含实际值的参数表，列逻辑键、原字段、云舟键、类型、单位、取值限制、作用范围、是否私密、缺失行为和生效方式。通用项可在测试和正式分别覆盖。数据库、Redis、队列、缓存前缀和回调地址建议按环境设置。上线前检查最终目标，禁止串用资源。不能假定不同地址必然隔离。
- 云舟普通配置和私密配置合并后每环境最多 100 项。环境变量名限大写字母、数字和下划线，字母开头，最多 64 个字符。CS_*、SERVER_PORT 与进程控制变量保留。运行值为无首尾空白的单行 UTF-8 文本，每项最多 4096 字节，普通和私密集合分别限 48 KiB。需要结构化值时按字段约定使用单行 JSON 并校验。超限要准确报告，不截断。
- 请在 docs/cloudship.md 写明维护步骤。在「通用配置」新增共享键，在「测试环境」或「正式环境」添加同名覆盖。API Key、密码、令牌用私密配置。用「模拟合并」只输入本地键名核对来源，用「环境对比」检查两套下发值。保存生成版本，部署或重启后生效。独立运行的开发机没有云舟注入时不会自动联网读取线上密钥。

### 必须生成环境配置导入脚本

在提交给云舟的分支中交付以下两个文件。此功能用于初始化和按需更新，运行时继续使用云舟下发的配置。保留 scripts/config show 与 check 的只读诊断行为。

1. 原样生成 scripts/cloudship-config，UTF-8、LF、末尾换行，赋予执行权限。模板由云舟校验，不能增加任何其他逻辑。如有同名自定义脚本，先保留并报告冲突。
2. 根据项目实际读取点生成 config/cloudship-import.json。只放可公开提交的普通默认值和私密键名。common 只列共享项，test 和 prod 只列各自的差异或独有项。禁止填写真实地址、账号、令牌、密钥、私密值、虚构配置或占位值。不要读取本机 .env、运行环境或外部服务。空范围保留空对象 values 和空数组 privateKeys。保持现有自定义值，键名不可重复。values 中的值均为字符串。
3. 分别执行 python3 scripts/cloudship-config common、python3 scripts/cloudship-config test、python3 scripts/cloudship-config prod。验证标准输出为包含 scope、values、privateKeys 的单个 JSON 对象，范围一致且不串用。无效参数应失败。说明在云舟「应用配置」选定范围后点击「导入」，核对后保存，私密项另行加密填写。

scripts/cloudship-config 标准模板

```python
#!/usr/bin/env python3
# Cloudship config v1
import json
from pathlib import Path
import sys


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError()
    return result


if len(sys.argv) != 2 or sys.argv[1] not in ("common", "test", "prod"):
    sys.exit("Usage: python3 scripts/cloudship-config common|test|prod")
scope = sys.argv[1]
try:
    path = Path(__file__).resolve().parents[1] / "config/cloudship-import.json"
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    if not isinstance(data, dict) or set(data) != {"common", "test", "prod"}:
        raise ValueError()
    section = data[scope]
    if not isinstance(section, dict) or set(section) != {"values", "privateKeys"}:
        raise ValueError()
    print(json.dumps({"scope": scope, **section}))
except (OSError, ValueError, TypeError, RecursionError):
    sys.exit("Invalid config/cloudship-import.json")
```

config/cloudship-import.json 结构示例。按项目实际键替换，不得照抄示例数据。

```json
{
  "common": {
    "values": {
      "HTTP_TIMEOUT_MS": "5000"
    },
    "privateKeys": []
  },
  "test": {
    "values": {
      "LOG_LEVEL": "INFO",
      "CACHE_TTL": "30"
    },
    "privateKeys": [
      "DB_PASSWORD"
    ]
  },
  "prod": {
    "values": {
      "LOG_LEVEL": "WARN",
      "CACHE_TTL": "300"
    },
    "privateKeys": [
      "DB_PASSWORD"
    ]
  }
}
```

## 云舟配置如何进入安装包

1. 根据配置字典定义入包白名单，校验键名、类型、边界并关联原有默认来源。只允许跨环境通用的公开值。不得枚举并复制整个环境。
2. 云舟根据所选应用与环境，在打包时传入普通配置中以 BUILD_PUBLIC_ 开头的键。Maven 在构建容器内读同名环境变量，Docker 在实际使用的阶段声明同名 ARG。项目不用调用平台 API，也不能要求平台执行自定义宿主机命令。
3. 将匹配清单的 BUILD_PUBLIC_<KEY> 映射成逻辑键 <KEY>，由字典关联到同一运行项，如 BUILD_PUBLIC_PAGE_SIZE 对应运行键 PAGE_SIZE。只在变量存在时做类型转换和校验，用 JSON 序列化生成 UTF-8 对象 defaults.json，放到所选制品的指定位置。缺少的键不写入，无匹配项时生成 {}。禁止改写受版本控制的源配置。无效值让构建失败，报错只显示键名。
4. 示例仅用于测试。若 PAGE_SIZE 原值为 20，构建输入 BUILD_PUBLIC_PAGE_SIZE=50，则包内资源为 {"PAGE_SIZE":50}。启动时设置 PAGE_SIZE=80，最终用 80。不要向实际业务添加示例键。
5. 普通运行配置、密码、令牌、私钥、连接凭据及环境专属地址不随包交付。不得写入 Docker ARG、镜像层、制品、Git 或日志。云舟部署时把对应应用、对应环境的运行值注入进程。测试包晋级时不重编，BUILD_PUBLIC_ 只用于构建，不要在运行时再次解析此前缀。

## 安装后怎样修改配置

- 云舟托管应用由维护者在控制台修改、取消覆盖、查看变更并恢复历史版本。程序不改写平台生成的 app.env，不要求维护另一份本地文件。普通运行项与私密项下次部署或重启时逐键覆盖。修改公开构建默认值需要重新构建，禁止修改云舟登记的原包。
- 提供随包可用的只读 sh scripts/config show 与 sh scripts/config check。展示键名、来源为云舟或本地、是否通过校验，禁止输出值。给出无源码提取和运行方法。JAR 与 WAR 在 META-INF/cloudship/scripts/config 中提供工具，镜像使用 /opt/cloudship/scripts/config。运行时使用同一套绑定规则。
- 独立安装仍保留项目原有启动和调整默认值的方式，优先使用运行参数。确需永久调整包内公开默认值时，从原工程重建并按原规则签名，生成新包并验证摘要，保留原包以便恢复。

## 运行与统一日志

- 使用 SERVER_PORT，没有时沿用项目端口。复用已有就绪路径，缺失时实现 GET /health。真正就绪后返回 HTTP 200 和小于 16 KiB 的 JSON，status 为 UP，version、config、digest 分别原样取 CS_VERSION、CS_CONFIG、CS_DIGEST。未就绪返回 503。不要写死版本或回显配置值。本地没有云舟变量时保留独立启动能力。
- 在应用端口提供仅供主机采集的 GET /metrics，使用 Prometheus text/plain 0.0.4，网关禁止外网访问。按实例统计已完成的业务请求，排除探活和采集。每个滚动时段 window="1m"、"5m"、"15m" 各输出 cloudship_http_requests、cloudship_http_duration_seconds_sum、cloudship_http_duration_seconds_min、cloudship_http_duration_seconds_max、cloudship_http_slow_requests。耗时单位为秒，慢请求阈值为 1 秒（含）。空时段计数为零并省略极值。慢接口按最大耗时取前五，示例 cloudship_http_slow_max_seconds{window="5m",method="GET",operation="orders.list"} 1.25。操作名使用预设的短标识，禁止用户数据、路径参数或原始 URL。用有界内存计算，验证窗口过期、无请求与并发场景。指标故障不影响就绪检测。
- 复用原日志框架，向 stdout 或 stderr 输出 UTF-8 JSON Lines。每行包含 timestamp（ISO 8601 UTC）、level（TRACE、DEBUG、INFO、WARN、ERROR 或 FATAL）、service（项目稳定服务名）、env、version、config、message。其中 env、version、config 分别来自 CS_ENV、CS_VERSION、CS_CONFIG，本地可用 local、dev、local。保留已有 trace_id 和 span_id，异常栈转义为单行，屏蔽凭据和个人信息。

## 运维上线核对与发布部署

让操作人员能在一页内决定能否发布。实现 scripts/preflight 和 docs/release-checklist.md。以 sh scripts/preflight --env <test或prod> --kind <制品类型> 运行。只接受一个明确的环境和类型，校验项目是否支持、目标制品是否来自本次构建。按项目补充已授权的只读检查方式。默认离线，严禁自动连接真实资源、执行迁移或触发上线。将离线预检与放行分开，离线通过只能表示静态项通过，现场核对缺失时放行状态必须为待验证。

- 核对表列出检查项、来源、目标环境、预期、实测状态、修复方法和责任方。表头写清 Git 提交、制品类型与摘要、云舟配置号、迁移版本。通用项集中展示一次，环境项按 test 与 prod 并排列出，区分一致、按预期隔离、缺失、冲突、未验证和不适用。只列路径、键名和脱敏标识，不打印配置值或私密内容。
- 逐项检查数据库实例、库名与账号权限，Redis 实例及前缀，消息队列、主题和消费组，对象存储、回调域名、第三方服务和实际依赖的版本。校验环境与批准的资源标识相符，禁止串用测试与正式依赖。地址不同不代表隔离。正式环境禁止开发地址、示例域名、占位值、模拟服务和调试开关。
- 核对必填项、私密键是否已提供、网络可达性、证书有效期、架构、磁盘、端口、目录权限和数据库迁移兼容性。区分静态校验与现场探测，引用存在不能证明密钥可用。缺失、冲突或必需项未实测时阻止放行并返回非零。不要伪造成功。云舟不会自动执行仓库自定义预检脚本，文档要标明由谁、在哪里、何时检查。
- 在云舟「构建设置 → 部署与打包方式」选择一种并保存，再发起构建。记录选定分支的实际提交与配置号，先构建并部署到测试，校验真实就绪与关键业务。晋级正式时复用同一制品摘要，重新注入正式运行参数，不重编、不带入测试连接信息。公开编译参数变化必须重新构建和验收。若平台允许直接构建正式包，需独立执行同等检查。
- 给出适配项目的 JDK、Tomcat 或 Docker 前置条件、端口和启动命令。先部署一台，核对版本、配置号、摘要、日志及读写行为，再逐台放行。失败即停，说明恢复上一制品与配置、复查健康的方法。数据库迁移需有备份和独立恢复方案，应用回滚不会撤销数据库变更。只向维护者提供上线步骤。

## 在干净环境证明可复现

1. 实现 sh scripts/verify-clean --kind <制品类型>。每个声称支持的类型都在临时目录或全新容器单独验证。用指定 Git 提交和锁定依赖，空 HOME、空缓存、仅允许清单中的环境变量。禁止挂载工作副本、读取本机 .env、IDE 设置、私有目录、已有构建结果或依赖开发机后台服务。只有已提交内容能进入平台构建，未提交的改动用临时 Git 副本验证。
2. 按文档准备所需运行时和隔离的临时中间件。数据库验证两条路径，空库按序迁移并幂等初始化，以及从脱敏旧版快照升级。重复运行不得产生重复记录、重置已有业务参数或破坏数据。验证应用重启后数据与动态参数仍有效。生产迁移必须与多实例启动分开，采用兼容旧版的变更顺序。
3. 从同一份制品分别加载模拟 test 和 prod 配置，验证通用参数一致、数据库和中间件互不串用。校验进程启动、探活、关键业务读写、结构化日志和重启。主动移除必填项、混用两套依赖或引入未提交文件，证明检查能发现问题。所有验证仅使用临时资源。
4. 输出复现步骤、依赖版本、实际命令、制品路径、摘要、通过项与阻塞项。无法完成实测时写明原因和可复现命令，禁止把仅在本机运行成功当作验收通过。

## 验收与交付

- 提交配置覆盖清单和缺口数量，未覆盖项必须逐一说明。测试本地与云舟的并集、同名私密项覆盖、嵌套字段不丢失、清单缺失、错误类型、越界值和必填校验。验证安装者无需源码就能核对来源。示例中与实际业务无关的字段不要添加。
- 用虚构数据写自动化测试，至少验证无云舟时原样启动、公开项入包、缺失键回退、空值与类型校验、运行值优先、外部修改与撤销。解开或检查最终制品，核对默认资源和配置工具，确认模拟私密标记未出现在制品、镜像层、日志或健康响应里。
- 验证从安装包提取工具、修改一个公开值、重新启动、还原，再验证原包摘要未变。核对就绪响应和日志字段。缺少构建依赖时报告未执行项和可复现命令，不要宣称通过。
- 提交上述接入说明和上线核对表。交付时列出修改文件、选定类型、端口、探测路径、配置键映射、打包及改配置命令、已执行测试与结果。只列键名和虚构示例。

## scripts/package 标准模板

SHA-256 `62db924523107f888ec6ebc35373b8a1371dbe92e4c51a0de470536f68a99483`

```sh
#!/bin/sh
# Cloudship package v1
set -eu
umask 077
out=
case ${1-} in
  jar|war|image) kind=$1 ;;
  docker) kind=image ;;
  *) echo "Usage: sh scripts/package jar|war|image" >&2; exit 64 ;;
esac
shift

# The worker supplies its own isolated checkout and temporary output directory.
if [ "${1-}" = --worker ]; then
  tmp=$2
  shift 2
else
  [ "$#" = 0 ] && [ "$(git rev-parse --show-toplevel)" = "$PWD" ] || exit 64
  out="$PWD/dist/cloudship"
  [ ! -L dist ] && [ ! -L "$out" ] || exit 65
  mkdir -p "$out"
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  mkdir "$tmp/src"
  git archive --format=tar -o "$tmp/repo.tar" HEAD
  tar -xf "$tmp/repo.tar" -C "$tmp/src"
  cd "$tmp/src"
fi

if [ "$kind" = image ]; then
  [ -f Dockerfile ] && [ ! -L Dockerfile ] || exit 65
  set -- docker build --pull --iidfile "$tmp/image.id" "$@" \
    --output "type=docker,dest=$tmp/image.tar" .
else
  [ -f pom.xml ] && [ ! -L pom.xml ] || exit 65
  security=$(docker info --format '{{json .SecurityOptions}}')
  case "$security" in
    *rootless*) user=0:0 ;;
    *) user="$(id -u):$(id -g)" ;;
  esac
  registry=${1-}
  if [ "$#" -gt 0 ]; then shift; fi
  set -- docker run --rm --user "$user" "$@" \
    --env "MAVEN_OPTS=-Xmx320m -XX:ActiveProcessorCount=1" --env MAVEN_CONFIG=/tmp/m2 \
    -v "$PWD:/work" -w /work "${registry}maven:3.9-eclipse-temurin-17" \
    mvn -B -Duser.home=/tmp -Dmaven.repo.local=/tmp/m2 clean verify
fi
if [ -z "${out-}" ]; then exec "$@"; fi
"$@"
if [ "$kind" = image ]; then
  mv "$tmp/image.tar" "$tmp/image.id" "$out/"
else
  set -- target/*."$kind"
  [ "$#" = 1 ] && [ ! -L target ] && [ ! -L "$1" ] && [ -f "$1" ] && [ -s "$1" ] || {
    echo "Expected a single target/*.$kind" >&2; exit 66
  }
  mv "$1" "$out/app.$kind"
fi
echo "Output: $out"
```
