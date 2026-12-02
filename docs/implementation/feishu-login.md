# 飞书网页登录与会话

2026-12-01。用户授权按飞书网页登录流程实现登录并创建独立应用。沿用 React / FastAPI / PostgreSQL 和获准用户可看全部店铺的规则。用户确认公司所有员工可登录，登录态保持三天，按企业身份和飞书应用全员可用范围限制；2026-12-01用户认可最终视觉并明确要求接入真实系统上线，后续追加将原有飞书应用图标改为默认浅蓝色。

## 流程与职责

登录页只有“使用飞书登录”主操作。未登录不装载看板或助手；登录后回到原来的站内页面。用户信息位于左侧导航栏底部，显示飞书头像、姓名和退出；收起侧栏仍可查看头像并退出。头像缺失或加载失败时使用通用人物图标。网络故障可重试，拒绝授权、身份无权限、回调过期分别提示。退出清理查询及助手，其他标签页重新核验会话。

后端生成随机 state、浏览器绑定和 S256 PKCE；5 分钟内有效。回调先在数据库按 state、浏览器摘要及有效期同时匹配并原子消费尝试，再由连接器兑换令牌并获取用户信息。仅接受配置企业的身份，可选 open_id 白名单进一步收窄；飞书应用可用范围是另一道限制。身份以 tenant_key + open_id 识别，不用姓名、手机号、邮箱或客户端身份头。不会申请通讯录、手机号、邮箱或业务写权限。飞书令牌仅用于当次身份读取，不保存、不返回前端；用户确认平台登录态保持 3 天（259200 秒），从登录成功时起固定计算，退出立即撤销。飞书临时令牌仅用于当次身份校验，随后丢弃；平台会话独立保持三天，不申请 offline_access 或保存刷新令牌。企业人员变更不主动推送撤销已有会话，最迟三天后重新验证；本平台白名单移除、应用/企业配置变化及退出可立即拒绝旧会话。

依据：[接入指南](https://open.feishu.cn/document/sso/web-application-end-user-consent/guide.md)、[授权码与 PKCE](https://open.feishu.cn/document/authentication-management/access-token/obtain-oauth-code.md)、[v2 令牌接口](https://open.feishu.cn/document/authentication-management/access-token/get-user-access-token.md)、[用户信息](https://open.feishu.cn/document/server-docs/authentication-management/login-state-management/get.md)。授权码文档明确此 authorize 入口使用 PKCE 时暂须搭配 v2，后续才支持新版 Token 端点；真实 v3 联调返回20049已核。因而当前使用官方明确兼容的 S256 + v2 JSON 交换，保留配对 PKCE 校验。后续切换新版需连同授权入口重新核对及实测。

## 数据库专用设计

业务对象是一次登录尝试及一个有效浏览器会话，不另建人员、角色或店铺授权平台。两个对象互相独立，无经营表外键；一次尝试成功生成一个会话，消费后尝试删除，因此不保留失效关联。会话内姓名及头像是登录当时的展示快照，不作为用户主档。主数据库仍为 PostgreSQL，无 Redis、SQLite、进程内会话库或来源连接。

| 表 / 字段                                    | 类型与约束                         | 业务含义                                                             |
| -------------------------------------------- | ---------------------------------- | -------------------------------------------------------------------- |
| auth_login_attempts.state_hash               | TEXT PK，64位小写十六进制          | state 的 SHA-256；数据库不存明文 state                               |
| browser_hash                                 | TEXT NOT NULL，同上                | HttpOnly 浏览器绑定随机值的摘要                                      |
| code_verifier                                | TEXT NOT NULL，43–128字符          | 本次 PKCE verifier，消费或过期清理后删除                             |
| return_to                                    | TEXT NOT NULL                      | 经站内白名单校验的返回路径，最多2048字符                             |
| created_at / expires_at                      | TIMESTAMPTZ NOT NULL，截止晚于创建 | 创建与5分钟失效时刻；expires_at索引                                  |
| auth_sessions.token_hash                     | TEXT PK，64位小写十六进制          | 256位随机会话令牌的摘要                                              |
| app_id / tenant_key / open_id / display_name | TEXT NOT NULL，非空                | 颁发应用、企业及用户身份、展示名；验证当前配置，换应用后旧会话不可用 |
| created_at / expires_at                      | TIMESTAMPTZ NOT NULL，截止晚于创建 | 创建与固定截止，不滑动续期；expires_at索引                           |
| avatar_url                                   | TEXT，可空                         | 登录当时飞书头像HTTPS地址；无凭据、最多2048字符，不作为认证依据      |

两表各字段依赖完整主键，无多值集合、跨表冗余经营属性或传递业务依赖；满足第三范式。数据库约束保护摘要、非空及期限，应用约束保护回跳、企业与白名单。登录开始时清理已过期认证记录；仅删除可再生认证状态，不清经营数据。登录成功替换本浏览器旧会话；退出在数据库删除，复制的旧 Cookie 随即无效。并发回调通过 DELETE RETURNING 单次消费，失败不恢复旧授权码。

追加 Alembic `20261201_24`，不改已执行 revision。本机 pdd_app 仅获得两表 SELECT/INSERT/DELETE，pdd_ingest 不获访问；生产单账号沿对象所有权。已有权限、事实和版本不变。离线重新生成两份 schema；公司完整初始化仍固定已批准版本，不自动把本地 head 变成生产升级目标。

用户随后确认侧栏头像，追加 `20261201_25`，只为现有会话增加可空头像快照，无新关系、索引或权限。先生成SQL并在随机PG验证24→25→24→25，再升级本机；旧会话NULL正常显示人物图标，重新登录获取真实头像。线上受控登录升级接受23或24到25，仍须停认证写入并保留恢复安排；25→24只丢弃可再生头像快照，须配套回退API读取字段，无需删除会话或经营数据。

升级仅在隔离 PG 验证后进行。本轮先在随机测试库验证23→24、并发消费、退出、过期、降级再升级、权限和约束；本机项目库启用另记录。线上23/24→25须沿现行已批准恢复安排保留版本记录，停止 API 登录写入、原事务应用增量、配置并启动候选 API，验证登录及业务未登录拒绝后才能切流。受控升级要求无运行中任务，正式执行前暂停 Worker 并待任务退出；回退须保留飞书认证或经用户明确批准恢复 Basic 保护，再停认证写入；不得默默回到匿名兼容模式，24→23删除两表且让所有用户重新登录，不能恢复已消费授权码或旧会话。无生产发布授权时不执行。

## 接口与运行配置

所有接口前缀 `/api/v1/auth`，响应 `Cache-Control: no-store`。GET `/session` 返回 `data.enabled/authenticated/user/csrf_token`，user仅含name和可空avatar_url；GET `/feishu/start?return_to=` 重定向授权页，GET `/feishu/callback` 消费状态并颁发 Cookie，POST `/logout` 撤销会话。失败回到 `/login?reason=...`，不在 URL 中透传上游异常或令牌。返回页面仅允许五页及 `/store-sales` 兼容路径及其查询参数，拒绝外域、反斜线、控制字符和协议相对路径。

正式站已启用 `AUTH_MODE=feishu`，必须配置 `FEISHU_APP_ID`、`FEISHU_APP_SECRET`、`FEISHU_TENANT_KEY`、`AUTH_ORIGIN` 和数据库，缺项直接拒绝启动。`FEISHU_ALLOWED_OPEN_IDS` 是可选 JSON 白名单，正式站留空，按企业身份和应用全员可用范围授权。`AUTH_SESSION_SECONDS` 为 259200，支持范围为 300–259200。生产 origin 必须为 HTTPS，开发仅允许 localhost/127.0.0.1 使用 HTTP。回调固定为 origin + `/api/v1/auth/feishu/callback`。历史及本地兼容模式 `gateway` 将访问控制交给外层网关自身。[生产验收](../validation/2026-12-02.md#feishu-auth-production)

Cookie 为 HttpOnly、SameSite=Lax、Path=/、host-only，HTTPS 使用 Secure 及 `__Host-` 前缀。写操作校验固定 Origin 和从当前会话派生的 CSRF 请求头；全部业务 `/api/v1`（含助手、来源状态、系统状态和未知路径）统一校验会话。健康接口公开但无业务数据。401清除前端查询及助手并返回登录页。网关/Nginx/uvicorn访问日志对认证回调禁记查询参数；正式启用时必须确认所有流量均经过认证版本。

### 发布验收与回退认证保护

部署端以私有`.env.runtime`中的`AUTH_MODE`决定认证要求，不由旧容器决定。认证部署在预热及每次切流前真实请求候选API：匿名session必须明确启用认证，经营API与未知API必须401；正向、回退及`reverting`中断续做均执行。拒绝匿名旧镜像时保留当前认证实例和诊断材料，不自动恢复匿名访问。

首页准备完成后，容器内部通过现有认证仓储创建明确标记为“发布验收”的技术会话（`deployment-release-check`），不冒充员工，不改变员工白名单及会话。最长五分钟，随机令牌只在子进程内存，显式Cookie仅请求固定127.0.0.1的只读接口，禁止重定向，沿正常数据库认证。数据库仅存摘要；正常结束和失败时finally撤销，进程异常退出依短期限失效。白名单非空时拒绝生成，不增加请求头、IP或特殊身份放行。该探针不能代替真实飞书网页登录验收。

## 飞书应用配置

[拼多多运营平台应用](https://open.feishu.cn/app/cli_ab84c2e9b33adcf9)由本轮创建，用户已完成配置并发布1.0.1，审核通过，可用范围为所有员工。已核对正式站及127.0.0.1:5173的精确回调。后台另开通通讯录基本信息及用户部门路径两项权限，登录实现没有申请或调用它们；真实授权页只出现用户身份标识。平台生产切换与飞书应用发布分别验收。

2026-12-02只修改以上已有应用的图标，未新建应用。使用飞书默认`skyBlue + AppDefaultFilled`资源，浅蓝渐变#10C1FF→#00A6FD，保存为`docs/assets/feishu-app-icon-sky-blue.svg`。图形、渐变和内阴影沿[官方控制台构造](https://lf-package-cn.feishucdn.com/obj/feishu-static/developer/console/frontend/js/app-4915980a.js)与[官方立方体路径](https://lf-package-cn.feishucdn.com/obj/feishu-static/developer/console/frontend/js/vendors-8928c777-98d48575.js)，未自行重绘。默认配色选择器位于创建面板，查看后已关闭；将原版浅蓝资源上传至已有应用，并核对列表显示；随后发布原应用1.0.2使修改在线上生效，版本页显示已发布，权限变更为空、仍为所有员工可用。登录页和看板仍使用此前指定的平台favicon。

## 登录页视觉 Playground

开发环境入口 `/login?playground=1&variant=E`，保留A留白字境、B流光分屏、C深蓝静谧、D蓝色切面和E云雾悬浮五种独立布局供比较。主题沿看板蓝色（主色#1768d9、文字#142b49），文案大意保留“登录运营工作台／经营全貌，一处掌握／使用飞书登录／使用公司飞书账号继续”，不新增营销标语或英文装饰。

用户已认可E光雾背景，并以最新截图确定中间采用居中卡片布局：柔和圆角白卡内依次排列图标、完整标题、副标题、蓝色圆角按钮和公司账号提示。页面左上角使用用户指定的平台蓝色圆角图标，复用现有`/favicon.svg`；看板与正式登录页页头也已使用该资源。用户随后建议引入飞书标识，卡片顶部改用飞书彩色标识，避免与左上角平台图标重复。素材未经改形或改色，保存为`apps/web/public/feishu-logo.svg`，来自[官方指南](https://open.feishu.cn/document/sso/web-application-end-user-consent/guide)实际引用的[SVG资源](https://lf-package-cn.feishucdn.com/obj/feishu-static/lark/open/doc/frontend/favicon-logo.svg)。不使用旧的线框四宫格图标。E标题为一行“登录运营工作台”，不拆分小字“登录”。

预览可点方案、左右键切换、桌面/手机预览、放大和标记选择，URL保留方案字母；喜欢和选中仅在本次页面内保留，不写服务器。临时组件以 `.prototype` 命名，只在Vite开发模式按需装载，不进入生产构建。预览不查询经营数据或会话，不触发飞书授权；登录按钮仅展示预览提示。正式登录认证、三天会话及侧栏账户沿现有实现。用户已选定E，正式登录页独立落实该视觉，保留真实认证、三天会话和失败重试；开发预览不作为生产路由发布。

## 实施与验收顺序

使用 writing-plans、executing-plans、test-driven-development 技能，按用户已给的实施授权在当前干净的 `codex/sunny-dev` 分支完成。

1. 先写后端安全与真实PG测试并确认因缺少登录能力失败，再实现设置、连接器、认证仓储、路由和全局校验。
2. 先写前端未登录隔离/登录返回/退出和过期清理测试，再实现 AuthBoundary、登录页及导航账户入口，助手写请求携带 CSRF。
3. 飞书独立应用配置生产与本机回调，仅基本身份权限；人员范围按用户确认。应用发布需飞书管理员审核时保留具体状态，不替代管理员批准。
4. 运行 check、完整测试、build、真实PG迁移及浏览器登录/拒绝/退出核验，更新问题台账、验证和TODO。按已获上线授权走正式CI/CD；提交、推送及实际上线分别记录。
