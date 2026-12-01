# 五页看板数据库完整字段设计（现行52张表及6张只读视图，经营基线30张）

2026-11-16售后RPA接入复用本文现有事实/版本/报告结构，未新增表列或权限；实际字段映射及原始输入归档见[M5接入设计](../implementation/m5-aftersales-implementation.md#2026-11-16-rpa本地接入本轮现行范围)。主键、版本FK和版本内行键UQ覆盖本次接收，现有索引满足本地实测；当次接源的两份schema SQL已校验与18迁移一致，不为接源重放建表SQL。

**经营基线维护用户已选定的30张表方案，原01共494个显式字段、50处正式外键；08为退款金额区间追加4列，22为 F01 原行追加2列，现经营30表共500字段，外键数不变。** 天气独立扩展`weather_publications`（8字段/1FK）通过Alembic07追加，退款目标08范围扩展见[target-ranges.sql](target-ranges.sql)及[M5专用设计](../implementation/m5-aftersales-implementation.md)，原01迁移保持不变，schema.sql统一包含现行完整迁移链；唯一字段/事务/权限设计见[M6专用方案](../implementation/m6-overview-implementation.md#天气对象数据库与发布专用设计)，派生审阅稿为[weather-publications.sql](weather-publications.sql)。 本轮已修正六处审查问题，删除7个逐行常量，并统一资料重放、标准/计分解耦及报告期间/修订选择，并补齐公共时间/金额/状态和查询索引设计。每张表列出含义、类型、主外键、可空、唯一约束和发布/删除边界；旧72表不再作为现行方案。结构由独立Alembic基线及派生审阅SQL维护；实际创建和验证状态见[TODO](../../TODO.md#当前任务与范围)及[执行记录](../validation/2026-10-28.md#database-v2-local-created)，不将空结构视为业务接入验收。

本机代码 head 为 `20261201_25`。经营30表（500字段）、天气发布1表（8字段）、来源检查1表（18字段）、保留维护6表（48字段）、内容复用8表（152字段）、每周对账1表（8字段）及预测知识与运行3表（22字段），另有认证2表（14字段），共52张应用表、770个字段和78处外键。另有1张迁移版本表、5张事实兼容视图（142列投影）和1张预测 SOP 当前视图（11列）。21 新增来源、修订和真实预测快照，22 扩充 F01 日报原值，23 在当前视图提供同版业务拒绝的章节引文。公司单账号空库初始化仍固定在20；受控增量按明确参数分别支持20→23及23/24→25，不自动升级。认证字段、约束和权限唯一见[登录设计](../implementation/feishu-login.md#数据库专用设计)。[预测 SOP 与运行设计](forecast-sop.md) · [F01 报表输入设计](forecast-gmv-input.md) · [每周对账状态](weekly-reconciliation.md)。

运维字段见[保留设计](database-retention.md)，内容块、成员及类型化共享事实见[内容复用设计](content-reuse.md)。20只增加地区回收进度、驻留约束与保护函数，不改经营字段、历史报告或当前指针；[专用回收规则](../implementation/database-retention.md#region-automatic-retention-20261118)要求完整证明后才删除旧物理表示。19仅补中文目录说明，结构和归档格式兼容18，详见[注释迁移](#schema-comments-19)。18仅替换两个保留保护函数，不改变表列索引；按[本地维护设计](database-retention.md#18本地业务库受控保留入口)验证。来源检查10—12的字段与约束见[source-checkpoints.md](source-checkpoints.md)。代码head不等于生产已升级，实际执行与验收以[部署记录](../implementation/deployment.md#region-schema-upgrade-20)为准。

数据库确定为PostgreSQL，前期无Redis。输入以[数据契约3.5中文展示字段](../data-contract.md#page-display-contracts)和指定新版`sites-current`五页原型为准；旧M1前后端/迁移不作为设计依据。来源仍是数仓、聚水潭、飞书表；天气按既定范围单独设计。业务答复、剩余参数和真实来源技术待验继续遵守契约，不因字段设计完成而变成已实现或验收。

来源监测另由Alembic10追加一张运行状态表（不改变经营30表），Alembic11追加成功观测、网页更新时间及核对时刻，Alembic12追加固定槽与来源接收状态。来源监测部分要求数据库结构至少达到`20261104_12`；完整代码head见上文：[source_checkpoints字段/权限/回退](source-checkpoints.md)，[建表审阅SQL](source-checkpoints.sql)，[时间字段审阅SQL](source-update-times.sql)，[调度字段审阅SQL](source-schedule.sql)。

## 完整字典入口与唯一表清单

| 字典                                           | 张数 | 字段数 | 本版全部表                                                                                                                                                                                                                                   |
| ---------------------------------------------- | ---- | ------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [01 店铺、链接及资料](01-master-data.md)       | 4    | 39     | `shops`、`listings`、`profile_source_records`、`profile_listing_links`                                                                                                                                                                       |
| [02 真实经营事实](02-business-facts.md)        | 10   | 241    | `product_daily_facts`、`shop_daily_facts`、`product_promotion_records`、`shop_channel_promotion_daily`、`shop_rating_daily`、`shop_refund_records`、`shop_region_daily`、`product_region_records`、`product_sales_records`、`return_records` |
| [03 目标、规则及必要结果](03-rules-results.md) | 11   | 155    | `sales_targets`、`sales_target_shops`、`refund_targets`、`refund_target_categories`、`refund_target_styles`、`rule_sets`、`score_standards`、`score_standard_items`、`product_scores`、`product_score_items`、`aftersales_reports`           |
| [04 版本、任务及覆盖](04-versioning.md)        | 5    | 65     | `dataset_versions`、`version_inputs`、`current_datasets`、`task_runs`、`coverage_records`                                                                                                                                                    |

每行代表的对象、1:1/1:N/N:M、FK具体放置及原因统一见[30表关系说明](../database-design.md#table-relationships)。字段字典维护业务含义；[独立初始迁移](../../apps/api/migrations_v2/versions/20261028_01_initial_30_tables.py)及冻结快照维护可执行结构，[schema.sql](schema.sql)为现行完整空库初始化文件，包含版本表、现有权限和空库保护；由迁移离线生成，不可手改，空库只执行此文件，已有库须增量升级。具体约束边界、审查与确认后顺序见[实施与审查计划](migration-plan.md)。不能运行历史M1迁移来实现本设计。

公司单账号首次部署使用[派生SQL](schema-songbing.sql)和[部署维护入口](../implementation/deployment.md)，保留monitor及登记的扩展对象；本机schema.sql与公司文件由同一迁移链生成。

内容复用8表/152字段及5视图的完整扩展字典：[content-reuse.md](content-reuse.md)。

## 持久化边界

- 保存独立业务输入：店铺和商品链接身份、资料原行及真实链接关系、十类不同粒度的经营事实、目标及实际范围成员。
- 保存必要审计产物：已确认规则包、实际标准/逐项四线、评分聚合特征与分项有效性、报告身份/比较绑定，以及不可变输入、任务和覆盖证据。
- 资料共识、榜单、趋势、漏斗、同比环比、目标达成、诊断、风险、SOP建议、售后完整分组/原因/质量/阶段/排名和中心摘要由固定输入的共享领域服务计算。没有额外摘要、命中、动作工单或通用对象关系表；前端只展示API结果。
- 页面上的运营是来源资料标签，建议岗位不是已指派人员；无真实认领、截止日和处理记录时显示未登记/待安排。当前没有人员管理、统一货品主数据维护、任意指标定义或人工任务闭环，不为它们提前建表。

<a id="统一字段规范"></a>

## 统一字段规范

### 命名、键和约束

| 项目        | 本版统一规则                                                                                                                                                           |
| ----------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 表/字段     | 英文小写snake_case；一列一含义。原字段以source_前缀或本表明确说明区分规范身份；原分类体系、原款码/SKU/地区不因为同名而跨源等同                                         |
| ID          | 所有本地及来源标识用`TEXT`；本地应用生成稳定字符串，不以店名/商品名作PK；来源ID不转数字、不丢前导零                                                                    |
| PK          | 每张表明确PK；行对象通常id，实际关系/固定指标分项采用明确复合PK；所有PK列非空                                                                                          |
| FK          | 字典`FK → 表.列`为正式外键。未建立分类/款式/地区主表时保留来源标量，不留下悬空的假FK；可空FK不代表可跳过匹配证据                                                       |
| FK删除/更新 | 默认ON DELETE RESTRICT、ON UPDATE NO ACTION；历史已封版输入、被引用实体和报告不级联删除。没有单表自动清理历史或重用来源ID的权限                                        |
| 唯一性      | 接收行`(dataset_version_id, source_row_key)`只防一份交付重复接收，不宣称已经找到业务唯一键。额外业务UQ只对已核粒度设定，未知店铺日/退款/款码粒度不硬设唯一             |
| 可空唯一    | 需要“空也视作同一范围”时明确`NULLS NOT DISTINCT`；可空来源原键不靠普通UQ误判去重。条件UQ、跨表归属和集合完整性分开说明                                                 |
| CHECK       | 非空白代码、有限枚举、金额有限性、成对日期和本行状态形状用CHECK；跨表匹配、无环、集合、完整性证明必须发布事务校验，实施时再落实数据库兜底，不能声称普通CHECK能跨表保证 |
| 默认值      | 不默认业务0、不自动补昨天、负责人、日期或成功状态；本地创建/更新时间按下方自动维护规范，纯并发revision可从0起步。所有其他默认在字段行明确，无说明即调用者显式提供      |

### 类型、时间和空值

| 数据              | 类型及解释                                                                                                                                                    |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 业务日期          | `DATE`，独立起止是含两端闭区间；source真实期间与请求/使用窗口分开。整个交付仅声明一个期间时放版本，不给每一行伪造日期                                         |
| 运行时刻          | `TIMESTAMPTZ`；来源本地时间必须有已核时区依据才可解析，缺依据保原文、解析值NULL。上游修改/创建、实际观察、本地接收、封版、任务成功五种时间分别表达            |
| 金额/源DOUBLE数量 | 有限`NUMERIC`，不预设会截断的精度/scale；显式拒绝NaN/Infinity。人民币元/正式金额最多2位按下方发布验收执行；数量精度和来源元分换算另核，不能从页面显示反推原值 |
| 已核整数计数      | 商品BWD已核整数原计数用`BIGINT`；其他来源DOUBLE计数保`NUMERIC`；样本数/记录数等确为整数才用BIGINT                                                             |
| 比率/增长/倍数    | 有限`NUMERIC`；比例用小数、ROI为倍数，两者不混。按相容范围合计分子分母后相除；分母无效返回NULL及原因，不平均日比率，不擅自限制退款率≤1                        |
| 文本/链接         | `TEXT`；必要原文保持证据，规范空白按冻结解释；外链只存实际可用定位，不存凭据、签名密钥或整行敏感参数                                                          |
| 空值状态          | 真0来自明确源值；字段NULL、无记录、未接收、失败、部分覆盖和不适用分别表达。无已知值合计仍为空，部分已知合计附缺项标记；事实可留未匹配原行，不造规范实体       |
| API边界           | 金额/数量/比率以精确十进制字符串返回，缺失用null并给状态/原因；后端负责正式计算，前端不能以格式化或近似图形值改变业务结果                                     |

<a id="common-field-policy"></a>

### 公共字段的本轮确定规范

以下是技术设计决定；不替代[业务答复与剩余补证登记](../data-contract.md#business-metric-questions)或[M3完成额权威选择](../data-contract.md#m3-completion-branch)。当前ID类型不变，避免仅为统一外观把来源标识改为数值或变更50处FK类型。

| 字段类别         | 类型与统一含义                                                           | 自动维护及边界                                                                                                                                                                                                                     |
| ---------------- | ------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 本地ID及其FK     | 延续TEXT，本地生成不含业务含义的UUID字符串；引用列与被引用列类型完全相同 | 来源店铺/商品/款号/SKU/原记录ID另用TEXT保原值、前导零，不能拿本地ID替代来源业务键；客户端不生成主键含义                                                                                                                            |
| created_at       | TIMESTAMPTZ NOT NULL，数据库DEFAULT transaction_timestamp()              | 本地记录真实创建事件，不等于来源创建、经营日期或实际上架日；首次写入后不允许改写                                                                                                                                                   |
| updated_at       | 可维护实体用TIMESTAMPTZ NOT NULL，初建等于created_at                     | shops/listings采用数据库BEFORE UPDATE触发器：实际业务属性发生变化才更新；使用数据库statement_timestamp()并保证不早于原updated_at/created_at；普通无效重试不刷新，客户端不能指定或伪造                                              |
| 其他本地事件时刻 | received_at/sealed_at及任务登记、开始、结束、租约等均TIMESTAMPTZ         | 由对应受控状态转换自动写入；current_datasets.updated_at只在实际切换成功时写入。没有新增事件不改时间，失败不伪造成功时刻                                                                                                            |
| 来源时刻         | source_created_at/source_updated_at/source_modified_at及观察时刻分别表达 | 仅按来源真值及已核时区解析，不套updated_at自动触发器；来源时间未知保原文/NULL，不能填本地now()                                                                                                                                     |
| 业务日期/期间    | DATE；含两端，必须有真实日期/窗口依据                                    | Asia/Shanghai用于已核当地日语义；不从接收时间、文件名或created_at猜业务日期                                                                                                                                                        |
| 人民币金额原值   | 有限NUMERIC、规范单位元；Decimal计算/API十进制字符串                     | 本轮按用户要求，来源人民币金额原值以数仓为准、最多2位有效小数。仅已核来源金额及其加总金额发布前检查value=trunc(value,2)，1.2300属于2位有效小数；超2位先保必要原值并隔离依赖该值的正式金额发布、补核来源依据，不静默round后冒充原值 |
| 数量、比率与单价 | 已核整数BIGINT；源小数计数、率/ROI/单价/UV价值、标准线用有限NUMERIC      | 比率和参照线保真实精度、按未舍入值汇总/判档，不能统一NUMERIC(20,2)或转分整数；金额显示2位，显示舍入不回写原值                                                                                                                      |
| deleted_at       | 仅shops/listings增加TIMESTAMPTZ NULL，默认NULL                           | 受控软删除事件由数据库时钟赋值，同时status=inactive、更新updated_at；恢复原身份清空deleted_at。其余版本化内容不加通用deleted_at，修订/上游删除通过新版本表达                                                                       |

**金额选择原因。** 以分为单位的BIGINT也能精确表达已核两位金额，但本项目要保留数仓/聚水潭实际精度、负额异常和标准阈值，统一NUMERIC更直接，也避免多源反复乘除100；不并存一套分值和一套元值。正式币种固定CNY/人民币，冻结在来源/版本解释，不给每行再加常量currency。NUMERIC不预设precision/scale，是为了在候选/原始层保留真实证据；二位金额验收发生在正式发布边界。后续如来源正式确认更高有效精度，先更新该字段契约再发布，不能悄降精度。来源DOUBLE已产生的误差不能通过改类型修复，必须按可读原值和来源证据核验。PostgreSQL的定scale NUMERIC会对超scale输入舍入，不能把它当作“拒绝多余小数”的校验；依据见[官方数值类型](https://www.postgresql.org/docs/17/datatype-numeric.html)。

**派生金额与舍入。** 退款超目标测算额、商品预警估算影响等由金额乘率计算的结果，内部使用Decimal及未舍入值比较、排序；中间/派生结果超过2位是正常计算，不套来源金额的两位校验，不误标来源精度异常。最终对外人民币金额值用Decimal按0.01、ROUND_HALF_UP舍入，API返回两位十进制字符串；UI直接格式化该结果，不再近似重算。来源原值不被该显示/输出结果覆盖，原输入和固定公式仍可复算。比率、ROI、单价/UV价值和标准线仍按各自精度契约返回，不因含“元”字就当现金金额截两位。此为本轮技术选择，不新增业务确认项。

**不把时间三件套加到所有30表。** 只有两类可维护身份有created_at/updated_at/deleted_at。原行、事实、目标/标准、评分和报告等内容封版后不原地更新，创建/接收/封版沿dataset_versions和真实任务事件追溯；成员/分项沿父版本取得，不复制整批相同时间。created_at/updated_at本身不能还原每次更改，deleted_at也只能定位软删除事件；真正后台操作须由受控身份、原因和日志留审计证据，不从资料运营标签伪造操作人。事件时钟语义参考[PostgreSQL时间函数](https://www.postgresql.org/docs/17/functions-datetime.html)。

**软删除读取。** 新建/维护选项默认只列deleted_at IS NULL且status=active的身份；历史事实/报告/评分读取原FK，不在公共JOIN中全局排除软删除身份，防止历史金额凭空消失。所有业务UQ继续覆盖软删除行，恢复用原id，不以部分唯一索引放行重复身份；父对象软删除不级联软删事实或另一身份。来源下架标签不自动写deleted_at。当前只设计，不执行删除或后台功能。

<a id="status-semantics"></a>

### 状态必须按对象分开

统一用TEXT加非空白、有限值CHECK及合法转换校验，不用0/1/2含混代码，也不建一个跨域万能status。各表完整枚举仍由01—04对应字段负责，以下说明边界：

| 负责字段                                        | 含义及允许状态/转换                                                                                                                 | 不应混淆的含义                                                                |
| ----------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| shops/listings.status                           | active启用、inactive停用；软删除要求inactive，恢复后仍由明确操作决定是否启用                                                        | 来源是否开店/上架、数据齐全程度、是否有历史成交                               |
| dataset_versions.state                          | draft候选→validated校验封版→published发布；未通过为rejected，不作为当前；修正新建版本                                               | published不是已证明全店齐数；不再当前不等于删除/拒绝                          |
| task_runs.status                                | queued登记、running执行、succeeded成功、failed失败、cancelled取消、abandoned租约失效后受控接管；终态不原地重跑                      | 任务成功不是来源完整；重试是新尝试，失败不更新成功水位                        |
| 匹配/date/relationship/日期适用状态             | 事实匹配、日期解析、资料关系成立及逐链接日期适用各用本字段枚举                                                                      | 已解析日期不等于已核业务归属；未匹配不等于缺记录；not_applicable不等于unknown |
| coverage_records两类state                       | availability区分observed/no_records/not_received/field_null/not_applicable；completeness区分unknown/partial/complete/not_applicable | 有记录不等于完整；无记录不自动等于0，失败由任务另行表达                       |
| signal_status、标准/规则确认状态、decision_code | 输入有效、标准线可用、规则确认/证据状态和建议分支分别表达；见03闭合集合                                                             | valid不等于已业务验收，建议不是已执行，观察不算已证异常                       |
| source_*原状态及原标签                          | 按来源保留原值/NULL；与本项目有限状态分列                                                                                           | 不从来源删除标签推定可以删除本地历史，不把未知映射为成功                      |

### JSON的有限使用

JSON只允许以下三类有冻结结构的文档值，均需schema修订、键白名单/类型校验；不得塞正式实体关联、目标名单、经营指标EAV或复制显式列。

1. `return_records.source_analysis_fields`：售后分类器确实读取、且没有显式列的必要额外原文本投影；只允许冻结键、原文本或NULL。实际配置未核时保留待验状态，不臆造备注等键，也不丢全量原因输入。
2. `product_score_items.evidence_context`：封闭的角色/字段码、真实缺失日期和必要说明，精确键/类型见03；不复制数值、权重、阈值或对象FK。
3. `rule_sets.parameters`：当前v1各业务域的有限结构，包含已核权重、门槛、词典/模板及启用门控，键/代码/单位/NULL与跨码引用逐项在03定义。未知实际词典/算法或13项未决分支保持禁用及证据状态，不建设任意规则DSL。

资料原格保留，解析诊断按关系版固定的解释/代码重放；不再保存完整词元JSON，也不为纯映射调整复制原行。逐链接日期适用性是正式关系属性，保存于profile_listing_links的两列中，日期值不重复。

### 范式与审计保存

- **第一范式：**正式店铺/链接/目标成员各自一行，实际N:M使用关系表；资料原格中的多ID文本是不可改写的来源证据，正式关系已经拆出，不能拿逗号列表直接JOIN。
- **第二范式：**关系表非键属性依赖完整关系键。目标值只在目标头，权重只在固定规则包，四线只在标准分项，不随成员、评分分项重复保存。
- **第三范式：**链接确定店铺，商品事实/评分不再重复规范shop_id；任务从结果版本追溯固定配置，输入关系不再复制来源/数据集/规则；报告头不保存可从完整固定输入重算的Q/A/S/P和多层汇总。
- **来源证据与计算输入：**原店铺/商品名及source原键描述交付本身，允许与已核规范身份并存；原值冲突不是自动用规范名覆盖。来源时刻原文与解析值的并存用于解释失败审计。
- **唯一需要持久化的计算特征：**product_scores的13个实际聚合特征是该次评分可追溯的输入产物，权威为所绑版本/窗口及冻结算法；封版时逐项复算校验，封版后不单独更新。分项仅保存有效性/原因，当前值、档位、得分、总分即时派生。保存目的为审计，不是未经实测的查询性能优化。

本版没有为推测性能新增反范式汇总/宽表或物化视图。将来如果实测需要物化，须先记录慢查询/容量、权威输入、刷新与失效机制、复算校验，再单独变更设计。

<a id="query-index-design"></a>

## 五页查询与索引设计

目标是让常用查询先固定版本，再缩小实际店铺/链接和日期范围，稳定分页；不把加索引数量当性能保证。索引、SQL、数据规模、并发和统计信息一起决定速度。2026-10-31已按31表真实规模核对执行计划，追加09日期索引；测量、逐表覆盖和限制见[全库索引与性能核验](../implementation/database-performance.md)，本机查询计时不是正式负载或响应时限承诺。前期无Redis，后续仅按架构中的实测条件评估。

PK/UQ会建立对应索引，不能再建同列同序普通索引；FK的引用端不会自动获得索引，按实际查找/更新检查需求补充。下表为01冻结迁移的**普通B-tree索引**，无UNIQUE者不改变业务唯一性；已有PK/UQ定义仍在各表字典，不在此另抄一份。凡写“无”表示先复用已有索引，而非漏设计。[官方约束与索引说明](https://www.postgresql.org/docs/17/ddl-constraints.html)及[多列索引规则](https://www.postgresql.org/docs/17/indexes-multicolumn.html)是技术依据。

| 表                           | 首期补充索引列序                                                                                                                                                 | 主要用途及边界                                                                                                                |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| shops                        | 无                                                                                                                                                               | 店铺少，PK定位；不为低选择性的status/deleted_at各建单列索引                                                                   |
| listings                     | (shop_id,id)；(platform_code,platform_product_id,shop_id)                                                                                                        | 店铺目录/反向FK查找；未选店铺时按平台商品ID精确检索。原业务UQ覆盖软删除行                                                     |
| profile_source_records       | 无                                                                                                                                                               | 复用版本—原行UQ前缀读取一份资料；原生记录条件UQ沿01，不另建词元/姓名索引                                                      |
| profile_listing_links        | (dataset_version_id,listing_id,profile_record_id)                                                                                                                | 按固定关系版一次取得链接的全部资料候选，另一方向复用原行组合UQ；不按首行优化掉冲突                                            |
| product_daily_facts          | (dataset_version_id,business_date,listing_id,id)                                                                                                                 | 五页共享日期范围/日明细稳定游标；单链接范围复用已核版本—链接—日条件UQ，查询显式满足非空条件；异常未匹配行仍可走版本日期索引   |
| shop_daily_facts             | (dataset_version_id,business_date,shop_id,id)                                                                                                                    | M3/M6同范围店铺日汇总和日期分页；不把待核店铺日设唯一                                                                         |
| product_promotion_records    | (dataset_version_id,source_granularity,period_end,listing_id,id)；(dataset_version_id,listing_id,source_granularity,period_end,id)                               | M1评分/M2推广的day范围及单链接查询；业务层仍校验真实完整日和起止，不把滚动行当日行                                            |
| shop_channel_promotion_daily | (dataset_version_id,business_date,shop_id,id)                                                                                                                    | M2/M3各渠道分别按其逻辑版本筛日聚合，不混成一个最新渠道版                                                                     |
| shop_rating_daily            | (dataset_version_id,shop_id,rating_date DESC,id)                                                                                                                 | 店铺评分最近有效观察/历史趋势                                                                                                 |
| shop_refund_records          | (dataset_version_id,business_date,shop_id,id)                                                                                                                    | 同店同期独立聚合及M3匹配；索引不证明M3-02口径已一致                                                                           |
| shop_region_daily            | (dataset_version_id,business_date,shop_id,id)                                                                                                                    | 后台地区成交按期间/店铺缩小后分省，不额外为每个省名建索引                                                                     |
| product_region_records       | (dataset_version_id,source_granularity,period_end,shop_id,id)                                                                                                    | 仅当真实逐行日期/期间可筛时使用；整交付只有版本期间时，复用版本UQ前缀，不给NULL原行补日期换性能                               |
| product_sales_records        | (dataset_version_id,source_style_code)                                                                                                                           | 售后单款精确候选过滤；全组汇总复用版本前缀，款码索引不是跨源组键，不能据此把粗分母扩散                                        |
| return_records               | (dataset_version_id,source_style_code)                                                                                                                           | 同上；原因/多标签在真实固定全量范围计算，不以TopN代替总量                                                                     |
| sales_targets                | 无                                                                                                                                                               | 复用版本原行UQ前缀读少量目标，再核实际期间/成员，不提前按月份唯一                                                             |
| sales_target_shops           | (shop_id,target_id)                                                                                                                                              | 店铺反查候选目标；目标→成员复用PK，金额不随成员复制                                                                           |
| refund_targets               | 无                                                                                                                                                               | 复用版本原行UQ前缀读17组定义及真实范围                                                                                        |
| refund_target_categories     | 无                                                                                                                                                               | 复用target_id开头PK/条件UQ；先定位固定目标，再检查全部条件                                                                    |
| refund_target_styles         | 无                                                                                                                                                               | 复用目标—命名空间—款码UQ；不为小清单增加多组反向索引                                                                          |
| rule_sets                    | 无                                                                                                                                                               | 明确包ID读取走PK，set_code/revision定位走UQ；没有“取最大修订即生效”的扫描                                                     |
| score_standards              | (dataset_version_id,listing_id)                                                                                                                                  | 固定标准批次内找原链接候选，并校验相容性；不只按类目取一条                                                                    |
| score_standard_items         | 无                                                                                                                                                               | standard_id/metric_code复合PK覆盖标准十项读取                                                                                 |
| product_scores               | 无                                                                                                                                                               | 复用结果版—链接UQ；按固定版本读取/联查分项，暂不重复存总分建排序索引                                                          |
| product_score_items          | 无                                                                                                                                                               | score_id/metric_code复合PK覆盖十项联查；不为每项状态建低选择性索引                                                            |
| aftersales_reports           | (report_type,period_end DESC,period_start DESC,revision_no DESC,id)                                                                                              | 分类型找最近实际期间和各期修订；全类型默认/近8期先按03选每期默认修订，再用既定类型顺序排序，小集合合并不制造同期间多期        |
| dataset_versions             | 无                                                                                                                                                               | PK按版本定位；dataset_code/content_fingerprint UQ复用语义幂等/数据集前缀，不额外建同列摘要索引                                |
| version_inputs               | (input_version_id,output_version_id)                                                                                                                             | 输入变更反查受影响评分/报告；输出→各角色复用PK                                                                                |
| current_datasets             | 无                                                                                                                                                               | dataset_code PK覆盖当前入口；revision由受控事务检查                                                                           |
| task_runs                    | (job_code,queued_at DESC,id)；(result_version_id,status,finished_at DESC,id)；(lease_expires_at,id) WHERE status='running'；(queued_at,id) WHERE status='queued' | 最近尝试/所读版本实际成功记录、过期运行恢复和排队领取；复用04既有running锁键条件UQ。索引谓词不包含now()，过期判断在查询中完成 |
| coverage_records             | 无                                                                                                                                                               | 复用既有版本—范围—字段—窗口NULLS NOT DISTINCT UQ；查询显式带scope_kind和该范围所需空/非空列，不把完整性缺口补0                |

**09追加日期查询索引。** `product_promotion_records`、`product_region_records`分别追加`(dataset_version_id,period_start)`普通B-tree；实际API按period_start查日期，01的粒度/period_end索引不能有效定位这一范围。保留01索引及所有约束。权威为[09迁移](../../apps/api/migrations_v2/versions/20261031_09_query_date_indexes.py)，派生审阅稿[query-performance.sql](query-performance.sql)，执行/回退及实测在[专用设计](../implementation/database-performance.md)。

**16设计：售后历史汇总期间索引。** 2026-11-11隔离发布验收复现旧API的固定版本/期间汇总超时，计划仅向legacy `return_records`追加非唯一`ix_return_records_summary_window`：键`(dataset_version_id,period_start,period_end)`，不含INCLUDE，谓词`row_kind='detail' AND period_start IS NOT NULL AND period_end IS NOT NULL`。不删现有款码索引，不改变字段、PK/FK/UQ、历史数据、RPA或shared表。revision为`20261111_16`，同时将两保留guard按冻结逻辑绑定现行head，生产写入硬关闭不变；仅已做本机随机隔离PG验证，不表示固定恢复副本或生产已建。唯一设计、实测基线、成本及实施/回退计划见[16专用设计](../implementation/database-performance.md#return-summary-index-16)；设计和本地实现已获准，固定恢复副本DDL仍须独立审查与明确授权。

**FK与删除检查。** links.shop_id及高频输入反查已补索引；其他大事实的实体FK不一律机械增建单列索引。日常查询携带固定dataset_version_id，优先复用版本+实体条件UQ/上述范围索引；已发布父对象禁止硬删除，父软删除不发起逐事实FK更新。实施时对未覆盖的反向引用、实际管理排障SQL和锁检查测量，确需时补以FK列为首的索引，不重复声称版本首列索引能覆盖任意不带版本的FK查找。

**查询执行约束。** 事实各自先聚合，资料先作每链接唯一共识，再关联，避免一对多放大；同请求复用相同范围结果，后端返回图表聚合点和分页明细，不把全量事实送前端。日明细采用固定版本下(business_date,listing_id,id)的升序、NULLS LAST确定顺序；含NULL键的诊断集合游标显式区分空值段，不用含NULL的裸元组比较跳漏行；深分页用同一完整排序键的游标，避免无界OFFSET。评分按派生总分排序无法靠原事实索引直接加速，先在固定结果版关联十项后一次计算/排序，再分页；仅在实测需要时按已批准规则物化，不为此重复存分数。

**有条件再加的索引。** 中文名称/原因“包含”搜索若实测慢，考虑pg_trgm GIN并逐列指定真实需要的文本，不启用整行JSON GIN；先对固定版本/范围过滤。资料共识名不等于某个原行名，候选过滤后仍须按正式共识/回退规则复核，不能用原文本预筛删掉应保留的经营事实。表达式/部分索引的查询须匹配其表达式/谓词，跨任意字段搜索不得假定普通B-tree有效；不先加GIN/BRIN/分区或大INCLUDE金额宽索引。

**实施验收。** 批量发布后维护ANALYZE统计，按五页真实查询和声明的数据量/并发，用EXPLAIN (ANALYZE, BUFFERS)核对扫描范围、估算/实际行数、排序/临时落盘、返回量与耗时，并测同步写入和索引体积；索引构建/回退方式随Alembic实施计划评审。全范围聚合仍需读取实际输入，索引不能把它变成零成本。未达到批准的响应目标继续优化SQL/索引/分页，必要物化另行说明刷新/失效，不以Redis遮住不合理查询。2026-10-31本机固定版本执行计划已核；未安装扩展，正式并发与同步容量仍按验收要求测量。

## 来源、版本和关联不放大事实

资料查询采用derived `profile_links`版沿唯一`version_inputs.input_role=profile_records`固定一份source原行版；对某链接的全部有效关系逐字段求唯一非空共识，冲突保留来源候选，不取第一/最后一行。资料投影每链接最多一行，以LEFT JOIN补展示，不丢缺资料的经营事实。当前资料归属与历史当时归属按契约区分。日期按每条原行—链接关系的适用状态/证据核验，未知/冲突不会被一条好日期掩盖；名称按01所定实际固定事实/窗口内规则回退，不能取任意首末行。

商品日、店铺日、商品推广、店铺渠道、店铺退款、两类地区及J1/J2/J3均按真实粒度各自聚合后组合。退款与成交按已核店铺/日期匹配；资料多行、推广多行和不同期间售后行不能直接明细互JOIN后SUM。相同款码只有命名空间及范围相容才可归组，不设置猜测订单或跨源SKU外键。售后各层完整组键、销售分母唯一归属/失败返回及跨期配对以[02](02-business-facts.md#aftersales-group-matching)为唯一设计正文；粗销售块不能复制给多个细售后组，零退货销售组仍在相容分母总体内。

一逻辑数据集一份当前生效版本；店铺概览和明星店铺是不同业务范围，分别用`shop_channel_product_promotion`、`shop_channel_star_shop`选择版本，共用同一事实表，分别汇总后按已确认渠道规则组合。切源先对账，不自动混源/回退。旧补齐记录如作为页面说明保留，读取对应历史必要事实版并与当前源范围比较，逐条给出实际来源、生效/已替换/范围外状态，不能将历史说明重新加进当前金额。各源更新时间、业务最新日、已核完整日和本地成功时间分别返回。有关发布、重试、水位、覆盖及一致读的完整规范见[04](04-versioning.md)。

售后报告按固定完整输入重算全量分组/原因/质量/尺码/阶段；Top只在展示时截取。J1确认期与J2/J3支付期即使同日也不是同批订单。历史报告、近8期Q趋势、同类型上期/去年和修订比较沿固定报告身份/输入读取；期间列表/趋势先按逻辑期间选有效修订，同期间旧修订不作为上期；替换当前入口不使历史版本失效，不用新回补悄改旧报告比较绑定。

### 即时查询也固定规则修订

不保存结果的商品风险/健康度、推广SOP及运营中心查询，由受版本管理的部署配置按domain指定明确的不可变`rule_sets.id`，并固定实际领域计算代码修订；不按`max(revision)`、最大确认时间或读取顺序找“最新包”。入口核验包ID存在、domain相符、结构相容且实际运行分支已确认；缺包/未确认时给规则不可用或待验证状态，不能输出正式判断。

一次响应固定“数据版本＋规则包ID＋领域代码修订＋解释/配置修订”的向量，分页、详情和跨区块复用这一向量；其中任何组成改变，按契约返回版本失效并整组重取。部署配置仅指定有限用途的实际ID及修订，不另建规则当前指针平台。评分与历史报告等保存产物继续只按其版本FK/输入固定规则，不能被当前配置改写。

## 关键中文展示的列级落点

下表只说明数据库承载，公式与可信状态仍以3.5为唯一业务正文；相同指标在卡片、详情、趋势和中心复用相同输入，不重复建列。

| 中文展示                                                        | 显式字段与关联                                                                                                                                                                                                                                                 | 查询/状态边界                                                                                         |
| --------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| 店铺、平台商品ID                                                | shops.shop_name；listings.shop_id/platform_code/platform_product_id；事实可空listing_id/shop_id及source原键                                                                                                                                                    | 名称不是身份，商品必须携带店铺；未匹配原行仍保留                                                      |
| 商品名称、品类、等级、新品、运营、款号、真实上架/上下架         | profile_source_records中13个source_*_raw原格；profile_listing_links.profile_record_id/listing_id/relationship_status/listed_date_applicability_status/listed_date_evidence_ref                                                                                 | 全部matched原行逐字段求共识，日期逐关系核验、名称固定窗口回退；首次观察日不填成上架日                 |
| 商品浏览、访客、收藏、买家、订单、件数、成交额                  | product_daily_facts.views/visitors/favorites/buyers/orders/units/product_revenue及business_date                                                                                                                                                                | 客单价/买家转化/订单转化不同分母，收藏区间仍受M1-01门控                                               |
| 四档、权重、样本、模型品类/季节/阶段、回退                      | score_standards原身份/上下文；score_standard_items的basic/good/excellent/outstanding_threshold、growth_base_floor、逐项参照/声明样本/回退证据；rule_sets.parameters固定十项权重                                                                                | 评分实际13特征在product_scores、逐项有效性在product_score_items；分数/总分/数量派生，不复制阈值和权重 |
| 商品推广花费、总/净/结算归因、曝光、点击、笔数                  | product_promotion_records.spend/transaction_spend、attributed_revenue/net_attributed_revenue/settled_attributed_revenue及各自*_deals、impressions/clicks、实际期间                                                                                             | ROI/CTR/CVR/CPC、漏斗、低ROI日及SOP两窗按对应分子分母；不混另一种曝光或店铺成交                       |
| 店铺渠道推广八指标、净额、来源、补齐说明                        | shop_channel_promotion_daily.channel_code/business_date/spend/attributed_revenue/net_attributed_revenue/attributed_deals/impressions/clicks；两个渠道独立版本                                                                                                  | 缺渠道与真零分开；旧补齐行从历史固定事实/证据读取，按当前生效范围说明状态，不重复加入金额             |
| 月/年目标、实际店铺范围、达成和缺口                             | sales_targets.target_amount/period_start/end/period_status/scope_status；sales_target_shops.target_id/shop_id                                                                                                                                                  | 金额存一次，完整成员确定事实范围；完成额M3-01已选A，由店铺日成交按相同店铺/月年范围派生，不存入目标头 |
| 店铺成交、访客、买家、转化、客单、退款匹配                      | shop_daily_facts.shop_revenue/shop_visitors/buyers及business_date；shop_refund_records.reported_refund_amount/source_platform/source_department/business_date                                                                                                  | 独立店铺口径；分别聚合再按已核店铺日匹配，匹配外金额/日期、全店贡献与缺口即时计算                     |
| 店铺原评分、评分日、采集/创建时间及趋势                         | shop_rating_daily.source_score/rating_date/source_created_time_raw/source_created_at                                                                                                                                                                           | 原值与0～1换算分开，旧口径/无行/NULL分别显示；不回找旧日充当同日评分                                  |
| 后台省份成交、订单、买家及份额/客单                             | shop_region_daily.source_region_name/business_date/transaction_amount/transaction_orders/transaction_buyers                                                                                                                                                    | 与聚水潭地区口径、日期、完整性分别表达，不按原率平均                                                  |
| 产品地区的原分类/虚拟分类、款/SKU/名称/规格、实发实退           | product_region_records相应source_*、period_start/end、actual_shipped_amount/qty、actual_returned_amount/qty                                                                                                                                                    | 已知小计/四列缺值逐项说明；款码命名空间、排除与日期依据不猜，金额率不当同批订单最终退款               |
| 售后Q/A/S/P、数量/行数、分类/单款/子分类、原因/尺码/质量        | return_records.actual_returned_qty/actual_inbound_amount、source_return_reason/source_subcategory/source_analysis_fields及其他原分类/款码；product_sales_records.sales_amount/source_sales_qty/row_kind                                                        | J1确认期、J2已发货与J3已取消支付期分别固定；G/T/三率、完整分组/多标签/Top从未截断输入派生；没有订单FK |
| 17组退款率目标、分类并集/排除、14款与补集                       | refund_targets目标率/范围算子/期间/状态；refund_target_categories与refund_target_styles的target_id、命名空间/原条件/effect                                                                                                                                     | 名单完整、范围及期间相容才应用；不平均目标率，混合总体与滚动期沿M5-03                                 |
| 报告选择、真实期间、生成、文档/表格、近8份历史、上期/去年       | aftersales_reports.report_type/period_start/end/revision_no/source_label/source_generated_*/document_url/sheet_url/previous_report_id/yoy_report_id及比较状态；dataset_versions.sealed_at                                                                      | 每份报告固定自己的J1/J2/J3/目标/规则输入；本地生成与原生成时间分开，旧报告不读当前事实                |
| 风险、根因假设、建议、验证方向、P级、中心四域与计数             | 上述固定事实/目标/评分/报告、rule_sets的已确认分支/模板、版本及覆盖                                                                                                                                                                                            | 领域共享服务计算；不同窗口/域不套同一分；中心旧假分、真实负责人/期限/进度及AI没有证据则未启用         |
| 来源名、最新业务日、网页更新时间、成功时间、完整日和缺数        | dataset_versions.source_system/source_locator/interpretation_ref；task_runs.result_version_id/source_updated_*/source_update_observed_at/finished_at/status；coverage_records的scope、窗口、字段、availability_state/completeness_state/complete_through及证明 | 最新业务日/实际条数/缺日从固定事实查询；按真实关联成功记录取时间，不能把最大日/网页时间当完整日       |
| 日期/下拉/搜索、独立筛选、重置、选中、分页/滚动、导航/折叠/说明 | API请求、固定业务字段和页面有限配置，无额外事实列                                                                                                                                                                                                              | 前后端各自职责明确，独立区块不相互覆盖；统计条数从同一查询集派生，交互状态无需建表                    |

## 五页展示覆盖核对

对齐3.5的**49个区块、363行展示清单**：M1 91、M2 96、M3 49、M5 64、M6 63。清单包括总结/细分重复、计算结果、状态和交互，不是363个独立数据库列。天气12行仍单独设计，其余351行逐区块核对承载路径；字段实际落点在01—04，计算和待决权威在data-contract。下表不把“字段有归属”写成“真实数据已验收”。

| 页面 | 3.5原区块                                              | 清单行 | 本版承载与状态                                                                                              |
| ---- | ------------------------------------------------------ | ------ | ----------------------------------------------------------------------------------------------------------- |
| M1   | 页头、筛选与统计范围                                   | 6      | 资料原行/链接＋版本/覆盖；日期、筛选为请求，共识状态及候选由完整原行派生。                                  |
| M1   | ① 经营核心结论（`product-brief`）                      | 6      | 商品日＋资料共识＋共享规则；Top/健康度/两期金额与建议按同窗计算。                                           |
| M1   | ②A 十项评分输入                                        | 10     | 商品日/商品推广＋评分标准/规则包；十项基础特征与门控保留。                                                  |
| M1   | ②B 卡片、详情与列表展示                                | 9      | 评分两表＋标准两表＋固定资料/事实输入；含样本、阶段、回退、状态与计数，标准与计分包按定义相容。             |
| M1   | ②C 怎样判档和计分                                      | 7      | 固定标准/权重及逐项状态计算档位/得分；不新增档位/总分表。                                                   |
| M1   | ②D 怎样派生放量建议（按表中先后顺序判断）              | 6      | 同一评分服务按既有六分支判断；建议不是预算写操作。                                                          |
| M1   | ③ 经营总览·七主指标（`overview`）                      | 7      | 商品日七原值；客单/买家转化、同比环比用对应分子分母。                                                       |
| M1   | ③ 共同期间、比较与辅助展示                             | 8      | 商品日＋实际窗口/覆盖；趋势/链路/比较共享计算，非独立事实。                                                 |
| M1   | ④ 经营诊断（`product-diagnosis`） — 与趋势并排         | 5      | 商品日＋规则包计算诊断；生成方式/时间真实标识，AI未接保留状态。                                             |
| M1   | ⑤ 异常与建议展示（`risk`）                             | 11     | 商品日＋资料共识＋规则；窗口/基准/趋势/估算影响即时计算，人工字段未启用。                                   |
| M1   | ⑤ 首版风险触发规则（用户确认沿用线上）                 | 5      | 既有风险规则参数＋商品日，不额外持久化命中关系。                                                            |
| M1   | ⑥ 全量明细（`product-days`） — 独立筛选、后端分页      | 11     | 商品日＋一行资料投影；独立请求、九列/总数/稳定分页。                                                        |
| M2   | ① 页头、筛选与覆盖结论                                 | 5      | 店铺渠道推广＋版本/覆盖；含缺店铺渠道日和来源时间。                                                         |
| M2   | ② 八张指标卡（当前模式无“较前期”增长率附注）           | 8      | 店铺渠道原值，八指标共享计算，不与商品推广相加。                                                            |
| M2   | ③ 核心指标趋势                                         | 4      | 店铺渠道日＋去年窗口及覆盖，趋势不落库。                                                                    |
| M2   | ④ 净交易额与净投产（趋势下方单独展示）                 | 2      | 店铺渠道净归因原值；净ROI按对应花费，未提供保持空。                                                         |
| M2   | ⑤ 缺日与历史覆盖提示（有缺日才展开入口）               | 2      | 店铺渠道缺日查询＋覆盖证据；来源切换一范围一源。                                                            |
| M2   | ⑥ 店铺渠道明细（十列）及页尾                           | 12     | 店铺渠道事实＋来源/覆盖；十列、计数/分页与口径说明。                                                        |
| M2   | ① 页头、统一筛选与当前结论                             | 7      | 商品推广＋资料共识＋版本；商品日汇总行数是查询计数。                                                        |
| M2   | ② 八张指标卡及卡片附注                                 | 9      | 商品推广总/净金额、花费、曝光/点击/笔数；变化按相容两期。                                                   |
| M2   | ③ 多指标趋势                                           | 4      | 商品推广日聚合＋去年输入；单位来自固定定义。                                                                |
| M2   | ④ 推广漏斗                                             | 5      | 商品推广曝光/点击/归因笔数及派生CTR/CVR。                                                                   |
| M2   | ⑤ 低投产日期Top5                                       | 4      | 商品推广按实际日ROI排序，不新增排名表。                                                                     |
| M2   | ⑥ SOP经营诊断：窗口、三块摘要与启用规则                | 14     | 商品推广双7日＋规则包；本/前期、限制、分级与证据计算。                                                      |
| M2   | ⑦ 四类对象清单、三列内容及数据说明（按页面顺序）       | 10     | 同一SOP服务按商品/店铺/品类聚合；四类清单、缺项数及建议共用规则。                                           |
| M2   | ⑧ 每日推广数据（八列）及分页                           | 10     | 商品推广日聚合；八列、结果日数、分页和滚动状态。                                                            |
| M3   | ① 页头、经营范围与覆盖                                 | 6      | 店铺日/退款/推广＋版本/覆盖；各区最新日、缺日及来源分别返回。                                               |
| M3   | ② 目标进度（`#targets`三张卡）                         | 3      | 销售目标/店铺成员＋完成额口径门控；M3-01已确认A：店铺日成交按月/年汇总，不重复扣退款/做单；无新增完成额表。 |
| M3   | ③ 经营表现（`#performance`，真实八张KPI及附注）        | 10     | 店铺日、退款行、渠道推广分别聚合匹配；八KPI及排除金额/日期附注。                                            |
| M3   | ④ 店铺评分、评分趋势及展开明细                         | 5      | 店铺评分事实＋固定来源解释；卡片、独立趋势、评分日/原值/换算。                                              |
| M3   | ⑤ 店铺销售贡献（`#shops`）及右侧数据说明               | 2      | 店铺日按全店分母计算贡献；选单店不改变贡献分母。                                                            |
| M3   | ⑥ 地区交易分布（来源店铺后台，`#regions`六列表）       | 8      | 店铺地区事实；省份金额/订单/买家、份额/客单及独立覆盖。                                                     |
| M3   | ⑦ 产品地区分布（来源聚水潭，`#product-regions`七列表） | 10     | 产品地区事实原品类/款码/规格和实发实退四值；缺项、候选/排除和地区率。                                       |
| M3   | ⑧ 底部完整店铺表（十列）与页尾                         | 5      | 同页三类事实共享服务；全店十列/份额及各源更新时间。                                                         |
| M5   | ① 页头、报告与筛选                                     | 9      | 报告头＋全量J1/J2/J3输入及规则；实际期间/生成/外链/选择，子分类和必要额外原文本显式保留，真实投影待核。     |
| M5   | ② 决策摘要：主风险、最多三项优先行动                   | 6      | 从完整分组派生风险/优先行动；M5-01/02门控，不落主风险/动作副本。                                            |
| M5   | ③ 折叠明细上部：风险总览、阅读口径与核心结论           | 11     | 独立Q/A/S/P＋目标范围/覆盖；三率、差距、风险/优化由同组输入派生。                                           |
| M5   | ④ 整改行动清单：八列及条数                             | 8      | 共享售后风险服务输出八列；自动分析状态区别人工状态，未有抽检实测不填。                                      |
| M5   | ⑤ 退款阶段结构与尺码拆分                               | 6      | P代理、原因线索及尺码词典按相容范围计算；签收后缺证据仍空，不能宣称真实物流阶段。                           |
| M5   | ⑥ 九张指标卡与全部附注/提示                            | 10     | 全量J1/J2/J3先独立聚合；九卡及各自分母/行数/覆盖附注。                                                      |
| M5   | ⑦ 两张图（折叠区之后）                                 | 2      | 各期间先选有效报告修订，再从固定输入计算近8期Q及全量原因结构，Top仅在展示截取。                             |
| M5   | ⑧ 六个分析标签与逐列内容                               | 12     | 完整分类/单款/原因/质量集合＋相容比较报告；六标签全部列及历史/缺失提示，同期间修订不冒充期间变化。          |
| M6   | ① 导航、各域日期与读取状态                             | 6      | 各域当前版本、任务与覆盖＋前端导航/标题；没有中心独立事实表。                                               |
| M6   | ② 顶部经营摘要、优先提示及四张状态卡                   | 9      | 复用销售目标/事实及风险服务；计数单位M6-01未决，真实负责人未登记不伪造。                                    |
| M6   | ③ 经营总览四域卡片：含每个子指标、标记、来源和日期     | 14     | 复用四域服务及各自日期/金额/比率/来源，非实时快照说明保留。                                                 |
| M6   | ④ 经营预警中心                                         | 8      | 复用商品/推广/售后共享规则结果和证据，域内计数/优先级不另建统一评分图。                                     |
| M6   | ⑤ 本日经营动作（八列及组装边界）                       | 9      | 规则建议模板＋实际对象/验证方向；无真实认领/期限/进度，显示未启用。                                         |
| M6   | ⑥ 全国关键天气：发布文本，不是城市数值看板             | 12     | 天气12行：按用户既定范围另行设计，当前30表不冒充已覆盖天气交付。                                            |
| M6   | ⑦ 默认折叠的统一筛选与指标口径（五段全部保留）         | 5      | 来自同一来源/规则/日期定义和前端折叠状态，不额外建文案/筛选表。                                             |

<a id="database-design-review"></a>

## 本轮审查修改结果与取舍

本节说明已落实的设计，完整字段以01—04为准，不再并列保留未应用的501字段稿或可选482字段方案。30表职责没有扩大，没有新建通用主数据、工单、规则平台或额外汇总表。

| 原问题                | 当前统一落点                                                                                                                                                                  |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| R01 报告期间/修订混淆 | 03明确逻辑报告键、四列修订UQ、每期有效修订、上期严格较早、同比端点及缺失/不相容；历史绑定固定，旧期补报不使默认入口倒退。04明确报告语义指纹与重试复用，修订号不制造假内容变化 |
| R02 日期逐链接适用性  | 01关系行增加listed_date_applicability_status与listed_date_evidence_ref；日期仅从固定原格解析，适用性逐关系有证据，unknown/conflict不会被另一条confirmed覆盖                   |
| R03 标准双重版本      | 03标准批次内standard_code唯一，取消本地revision和全局系列/修订UQ；没有变化的标准可进入新完整批次，不被迫改自身修订。真实来源版本仍保留在输入证据                              |
| R04 规则结构未闭合    | 03给出v1有限代码、参数键/类型/单位/状态/NULL及引用校验；未知词典/参数分支不启用。无实际定位对象的fallback_parameter_code删除，来源回退文字/证据继续保存                       |
| R05 细组销售分母复制  | 02唯一负责完整组键、各层S/P唯一归属、粗细不相容失败、零退货销售组和跨期配对；不复制/分摊/猜归属，Q/A和相容粗层级仍可独立展示                                                  |
| R06 同K多来源名       | 01明确资料共识优先、日明细当日唯一、期间卡片窗内最近原名日唯一；返回观察日/来源与原冲突，不能越过同日冲突取旧名，评分不读新当前事实                                           |
| R07 精简常量          | 删除五个专用日表的source_granularity和两目标表的metric_code共7列。day及GMV/总退款率由类型契约、版本解释和接收校验承担；允许多周期的两事实列保留                               |
| R08 解析副本取舍      | 删除资料parse_notes，保留13原格及必要源键；重解释只换关系版，诊断按固定代码/解释重放、必要错误留封版证据。未匹配原格与失败原因仍能查                                          |
| R09 代理键取舍        | 保留十事实表与资料关系表共11个独立id，便于固定短键的异常定位、日志/证据和稳定游标；版本/原行或版本/原行/链接UQ仍保证语义唯一，不把id当来源业务键                              |
| R10 标准/计分解耦     | 删除score_standards.rule_set_id；标准固定真实定义/单位/窗口/参照，评分版绑定实际计分包；按指标签名相容而非包ID相同。只改权重或建议不复制四线，不增加兼容关系平台              |

字段变动为：原501 − 7个常量 − 1个解析文档 − 1个标准本地修订 − 1个标准计分包引用 − 1个无实际回退参数码 ＋ 2个逐关系日期属性 ＋ 2个身份软删除时刻 ＝ **494个显式字段**。四组分别39、239、151、65；移除标准计分包FK后，正式FK由51处变50处。没有因推测查询性能增加反范式物化；原始来源值/时间、评分13个实际特征和必要判定仍按审计目的保留。

下列纸面场景均已有明确处理路径，后续实施须用真实PG及获准数据验证：同期间R1/R2不会互作上期；同原行L1/L2日期可分别confirmed/unknown；标准A未改而B更正不触发全局修订冲突；粗销售100不能重复计入两细组；无退货销售组保留分母；同日A/B多名称保持冲突；同语义报告重试不新造修订。它们是设计校验场景，不是本轮经营数据或数据库验收结果。

## 明确保留的缺口与门控

- [业务确认登记](../data-contract.md#business-metric-questions)共13项均已收到答复。已定口径、来源补证、待补整体目标与运行接入分别管理；本字典不重复维护答案，来源/完整性门禁仍限制各自依赖结果。
- **M3-01目标完成额：**已确认A，直接用固定数仓店铺日成交金额按月/年汇总，不重复扣退款和做单，不新增完成额表。目标、范围成员及店铺日输入沿现有30表承载，数据/范围/缺日仍验收。
- **M5基础投影：**source_subcategory及必要额外原文本已经有明确落点；实际分类配置键、原交付及完整集合仍待技术核实。J2/J3用单一sales_amount按版本角色分别聚合；没有现金退款/订单物流的真实证据，不推造已签收退款或去重订单数。
- **未接能力：**真实AI文案、人工处理状态及签收后阶段没有证据时明确未启用/未知；模板保留位置不等于已生成内容。天气的12行不在当前30表交付范围。
- **来源与性能：**真实业务键/修订删除、单位、完整日和查询容量继续技术验证。本轮不接来源、不测PG约束/性能，不把静态字段核对当成数据已齐。

后续实施必须先形成专用Alembic/回退、索引、事务、接入与验收方案，再按明确授权进行。文档检查证据见[验证记录](../validation.md)，当前进度仅在[TODO](../../TODO.md)维护。

数据库保留的五张运维表、字段与受控事务边界见[离线保留字典](database-retention.md)；经营字段保持原样，本地迁移13不执行生产清理。

## 公司已有RPA来源保护对象

2026-11-11用户确认`pdd_dashboard.public.aftersales_reports_rpa`为新来源表，要求完整保留。它由`dbrole_admin`拥有、注释为“RPA 抓取每周月售后报表”，不属于应用Alembic的46表，不在本次发布中新建、修改、重命名、接管权限或自动接入指标。固定7个非空字段为id bigint、start_date date、time_granularity text、json_data jsonb、updated_at timestamptz、class text、end_date date；主键为id（aftersale_reports_rpa_pkey），关联序列aftersale_reports_rpa_id_seq，同为dbrole_admin所有；未发现自定义触发器。维护入口只在结构/归属匹配时将其识别为受保护外部对象，其余未知对象继续拒绝。备份包含该表数据与序列；生产升级核对结构/归属/权限未变，不修改来源写入流程，来源自身新增记录不算本项目迁移写入。

**17设计：** 仅扩展每周对账来源CHECK，加入商品地区实发实退，表列索引数量不变；详见[对账状态](weekly-reconciliation.md)。本轮只在本机随机测试库验证，不代表生产升级。

**18设计：** 仅将保留归档上下文绑定18，并允许精确本地`pdd_operations`的`pdd_admin`会话进入既有维护guard；随机库保护和所有其他校验不变。迁移取得维护锁、锁定任务表并拒绝运行任务/离线版本；有18归档证据时拒绝降级。详见[保留设计](database-retention.md#18本地业务库受控保留入口)，升级步骤见[部署说明](../implementation/deployment.md#local-storage-upgrade-18)。

<a id="schema-comments-19"></a>

## 19：中文表、视图及字段说明

本地追加`20261116_19`，不改旧revision。补齐19个对象说明和364个字段说明，已有经营基线及天气/来源状态表说明保留；最终52个表／视图、862列都有中文COMMENT。表列、约束、关系、索引、权限和经营数据均不变。

| 对象                                                                                                                 | 补充内容与含义依据                                                                                                                                                                                |
| -------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `dataset_storage`、`dataset_publications`、`retention_archives`、`retention_operations`、`retention_operation_items` | 5表职责及35列；版本驻留、真实发布切换、归档证据、维护事务与逐版明细，按[保留字段](database-retention.md)                                                                                          |
| `fact_content_blocks`、`fact_content_manifests`、`fact_content_members`                                              | 3表职责及15列；不可变内容块、整版事实表示及完整成员集合，按[内容复用字典](content-reuse.md)                                                                                                       |
| 五张`shared_*`事实表                                                                                                 | 5表及137列；业务列说明引用冻结原事实字典，`source_row_key`为块内原行定位键，`block_id`引用不可变内容块；不是新业务事实口径                                                                        |
| 五张`read_*`视图                                                                                                     | 5视图及142列；旧事实与共享内容的只读统一投影，业务列沿原表；逻辑版本来自清单，ID分别为旧ID或版本/原行键生成的稳定ID                                                                               |
| `source_checkpoints`、`source_reconciliations`、`weather_publications`                                               | 保留原表说明，补18／8／8列，分别按[检查点](source-checkpoints.md)、[周对账](weekly-reconciliation.md)及[M6天气设计](../implementation/m6-overview-implementation.md#天气对象数据库与发布专用设计) |
| `alembic_version_v2`                                                                                                 | 版本管理技术表及`version_num`，记录已执行Alembic修订，不是数据集版本                                                                                                                              |

共享事实与视图说明从`baseline_20261028`冻结字典生成；不从实时数据库或应用模型推测业务含义。其余新增说明冻结于19迁移，SQL仅由生成器派生。升级拒绝覆盖不同说明；降级仅移除本revision的说明，遇到后续修改则原子拒绝，不删除业务行或证据。

19是18的说明兼容版：维护guard及归档格式继续绑定18，既有18归档与新导出包仍可按同一结构恢复。本地结构验证只接受明确登记的18／19，公司入口仍只接受18，不扩大生产写入范围。公司初始化和12／15／16／17→18增量显式固定18，并继续校验既有增量哈希；`schema.sql`及`schema-songbing.sql`完整展示当前19，仅供对应新空库审阅，不能重放到已有库或代替线上升级授权。顺序、回退和验收见[设计流程](../database-design.md#19数据库中文说明补齐本地)。
