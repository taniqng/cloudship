# 云舟中间件

从「中间件 → 安装中间件」选择目标、产品和版本。查询最新会读取 Docker 官方镜像清单中与 latest 同组的数字版本，也支持直接输入版本号。「登记已有」只保留资产信息。控制台不会删除、覆盖或自动升级已安装的服务。

所有主机固定使用 /var/lib/cloudship-mid。Redis、MySQL、PostgreSQL 的子目录分别为 redis、mysql、postgres。每个目录含 data/、instance.conf 和初始密码文件 password，Redis 还有 redis.conf。目录权限为 0700，勿向其他用户开放。默认账号依次为 default、root、postgres，分别绑定目标机回环地址的 6379、3306、5432 端口。密码只能在目标机查看，控制台不读取密码。镜像由 Docker 管理。

每台主机每种产品可创建一个实例。安装完成前会通过 PING 或 SELECT 1 验证连接。对于中断或失败的任务，请先点「检测」，按详情核对目标机和容器。停止容器会保留数据。仅允许操作带有对应云舟实例标识的容器。不得手工将其他容器改成同名实例。数据库另行安排一致性备份。

## 运行环境

- 普通 SSH 主机须登记在清单中，运行 Docker，允许对应账号使用本机引擎，并确保账号拥有固定根目录。支持 Linux、macOS 和 x86_64、ARM64。macOS 需允许 Docker 挂载该目录。
- lc 专门使用不可登录的 cloudship-mid 账号和独立的 Rootless Docker。该用户切片限 80% CPU 和 440 MiB 内存，安装数据库前注意可用资源和同机其他实例。控制台只经 /run/cloudship-mid.sock 提交白名单操作。应用发布使用单独的 cloudship-app 账号。构建引擎、控制台凭据、应用和中间件运行环境各自隔离。
- 发布必须包含 middleware.py 和 middleware.sh，连同 controller.py、model.py、remote.py 及 web/ 一起更新。系统单元为 cloudship-mid.socket 和 cloudship-mid@.service。cloudship.service.d/local-middleware.conf 负责启用控制机的中间件通道。保留 /opt/cloudship/current/.state 到 /var/lib/cloudship/state 的链接。
- 日常检查包括 systemctl is-active cloudship.service cloudship-mid.socket、云舟健康检查、未登录接口拒绝、目标机 Rootless Docker 状态。不要启动旧 lc-ops 服务或改写正式站点路由。
