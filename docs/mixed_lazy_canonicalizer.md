# 模型级 Lazy Canonicalizer 离线产物与加载设计

> 状态：设计待实现。本文定义 mixed-tokenizer 对 `mixed-lazy-canonicalizer-v1`、deployment v3 和 exact lgram v2 的生成、绑定、发布及加载方式。
>
> 配套运行时设计：`llguidance/docs/mixed_lazy_canonicalizer.md`。

## 1. 目标与范围

在现有可信离线构建流程中新增模型级 `mixed_canonicalizer.json`，使部署侧可以按需把实际 mixed forced bytes 转成原生 canonical token IDs。

本仓负责：

- 从原生 tokenizer 和可信 byte permutation 生成版本化 canonicalization 程序。
- 在发布前调用 llguidance 的执行器做原生 token ID 差分验证。
- 将 canonicalizer 与 profile、mixed artifact、permutation commitment 和 compiler ABI 绑定。
- 将同一模型级产物复制到现有 tokenizer deployment，并纳入文件哈希清单。
- 可信请求编译和部署请求加载都显式传入同一份 canonicalizer。
- 发布不再包含 `forced_state_map` 的 exact lgram v2。

本仓不负责：

- 修改 xgrammar 的 `mgram`、grammar profile 或 mask 编译算法。
- 修改 vLLM YAML、LWD 消息、artifact chunk/status 或 replay code。
- 在云端恢复原 tokenizer、原词表明文或逆置换。
- 用 relaxed、mask-only、greedy 或 suffix-only tokenization 替代 exact canonicalization。

## 2. 为什么产物边界需要调整

当前 `mixed_tokenizer.json` 已包含：

- mixed token bytes；
- 单字节到 token ID 的初始化映射；
- BPE merge rank 和结果 ID；
- ordinary token 字节索引；
- special/control token 元数据。

llguidance 已能用这些数据执行 `encode_segment()`，但它要求输入已经完成 canonical normalizer/pre-tokenizer 分段，即：

```text
canonical-presegmented-bytes-v1
```

当前 exact 编译器为弥补部署侧缺失的分段能力，将 `(last_token_id, forced_bytes)` 的 native tokenization 全量写入每个 lgram。有限长度字符串使该表随“词表 × suffix 种类”膨胀。

本设计把缺失的分段能力独立成每模型一份的程序：

```text
mixed_canonicalizer.json
    = 共轭后的 normalizer/pre-tokenizer 执行程序
    + 模型绑定与版本信息

mixed_tokenizer.json
    = 现有 mixed token bytes 和 BPE 数据

lgram v2
    = byte-conjugated grammar + direct map + 模型/canonicalizer 绑定
    - forced_state_map
```

## 3. 固定目录与部署形态

模型本地资产布局调整为：

```text
<model_path>/mixed-tokenizer/
├── runtime/
│   ├── mixed_tokenizer.json
│   └── mixed_canonicalizer.json
├── trusted/
│   └── byte_permutation.json
└── tokenizer/
    ├── mixed_tokenizer.json
    ├── mixed_canonicalizer.json
    ├── tokenizer.json
    ├── tokenizer_config.json
    ├── deployment.json
    └── grammar_profile.json
```

用途：

| 位置 | 使用方 | 说明 |
| --- | --- | --- |
| `runtime/mixed_canonicalizer.json` | 可信边侧/离线构建 | 请求级 exact lgram v2 编译和 probe 使用 |
| `trusted/byte_permutation.json` | 仅可信侧 | 继续由原边界保护，不进入云端 |
| `tokenizer/mixed_canonicalizer.json` | 集中式部署与 LWD 云端 | 与 mixed artifact 一起执行 lazy tokenization |
| `tokenizer/deployment.json` | 两侧加载入口 | v3 清单包含 canonicalizer 文件哈希 |
| `tokenizer/grammar_profile.json` | xgrammar | 内容和算法不因本设计改变 |

同一 canonicalizer 的两个部署副本必须字节一致。它们不是分别生成的不同产物。

集中式 mixed guidance 和 LWD 云端都通过现有 tokenizer deployment 加载。边侧可信 planner 通过现有 runtime 资产路径加载，因此无需在 vLLM 增加新路径配置。

## 4. Canonicalizer 文件格式

建议新增 `src/mixed_tokenizer/canonicalizer.py`，集中定义生成、解析、校验和摘要规则。

### 4.1 顶层结构

```json
{
  "format": "mixed-lazy-canonicalizer-v1",
  "compiler_abi": "<llguidance canonicalizer ABI>",
  "binding": {
    "profile_id": "<uuid>",
    "artifact_sha256": "<sha256>",
    "permutation_commitment": "<sha256>"
  },
  "native_components": {
    "tokenizer_kind": "hf_bytelevel_bpe",
    "normalizer": ["<certified component IDs>"],
    "pre_tokenizer": ["<certified component IDs>"]
  },
  "program": {
    "isa_version": 1,
    "normalizer_ops": [],
    "segmenter_ops": [],
    "tables": []
  },
  "validation": {
    "generator_version": 1,
    "corpus_sha256": "<sha256>",
    "case_count": 0
  }
}
```

实际 schema 使用 `deny_unknown_fields` 等价的严格校验。`validation` 是构建证据，不参与用测试结果替代组件支持门禁。

### 4.2 摘要和身份

- 文件以现有 `canonical_json()` 序列化。
- `canonicalizer_sha256 = SHA256(文件原始字节)`。
- deployment v3 的 `files_sha256` 包含该摘要。
- exact lgram v2 的 prepared binding 包含该摘要。
- lgram handle 仍是 prepared 文件字节摘要；由于 prepared binding 包含 canonicalizer 摘要，不同 canonicalizer 会自然产生不同 handle。
- `mgram` 不包含 canonicalizer 摘要，格式和 handle 不变。

不要在 `mixed_tokenizer.json` 内增加可选 canonicalizer 字段来隐式兼容。三个产物通过明确摘要绑定，避免旧加载器忽略新语义。

### 4.3 部署内容限制

`program` 只包含转换后的执行 opcode、分类/归一化表和分段表。禁止写入：

- 原生 tokenizer JSON；
- 原词表 token 字符串或 merge 明文；
- 256 项 byte permutation 或逆置换；
- source schema/grammar；
- 请求级 `(last_token_id, forced_bytes)` tokenization 表。

BPE 数据继续只由 `mixed_tokenizer.json` 提供，canonicalizer 不重复复制一份词表。

## 5. 生成算法

### 5.1 可信输入

生成器只从现有可信上下文读取：

- `NativeReference`，包括 `effective_tokenizer_json`；
- `MixedTokenizer` runtime artifact；
- `load_trusted_mapping()` 返回的 byte permutation；
- `NativeSourceOptions` 和现有 source identity。

不新增让用户手工指定的 normalizer、regex 或 canonicalizer 路径。

### 5.2 转换顺序

```mermaid
flowchart TD
    J[effective_tokenizer_json] --> I[识别并严格解析 native 组件]
    I --> S[支持的组件语义白名单]
    S --> B[构造原始字节域 normalizer / segmenter IR]
    B --> C[按可信 permutation 共轭输入、输出、分类表和转移]
    C --> V[序列化为 mixed-lazy-canonicalizer-v1]
    V --> R[llguidance 解析并执行]
    N[原生 TokEnv tokenization oracle] --> D[token ID 差分验证]
    R --> D
    D -->|全部通过| P[发布 runtime 产物]
    D -->|任一失败| X[构建失败，不发布 exact 资产]
```

顺序不能颠倒成“直接在 mixed bytes 上运行 Unicode regex”。置换后的字节通常不是 UTF-8，必须先得到原字节域语义，再共轭其执行规则。

### 5.3 组件支持门禁

第一版只认证 Qwen3 当前使用的 HF ByteLevel BPE normalizer/pre-tokenizer 组合。

每个支持的组件必须同时具备：

1. 对 tokenizer JSON 类型和全部影响语义的属性进行严格解析。
2. 到原始字节域 IR 的语义保持转换。
3. 到 mixed 字节域的共轭转换。
4. llguidance 对应 opcode 的正式执行实现。
5. 原生 token ID 差分回归。

任一条件不满足就在构建时失败，并给出组件类型和所在 normalizer/pre-tokenizer 位置。禁止忽略未知字段或退化为近似程序。

post-processor、chat template、BOS/EOS 添加逻辑不属于 forced suffix canonicalization；oracle 必须与当前 `TokEnv` forced-tokenization 一致，不能调用用户 prompt 的高级 `encode()` 后额外加入特殊 token。

### 5.4 构建时验证

生成器通过 llguidance 提供的独立只读执行 binding 验证：

```python
LLMixedCanonicalizer(
    mixed_artifact_bytes,
    canonicalizer_bytes,
).tokenize_bytes_marker(mixed_input)
```

该接口只包含 mixed 执行能力；原生 tokenizer 仅由 mixed-tokenizer 可信构建代码持有并作为对照。

差分输入至少覆盖：

- 全部单字节和关键双字节组合；
- 合法/非法 UTF-8；
- NFC、组合字符和 Unicode 空白边界；
- JSON 结构字符、转义、数字和常见 forced suffix；
- 不同 last token 字节与 suffix 的拼接；
- 完整 tokenization 和 suffix-only tokenization；
- segment 边界、空输入和空 segment。

比较 `(token_ids, num_fixed)`，而不是只比较文本。构建结果记录实际 case 数、corpus 摘要、耗时和产物大小。

完整词表 × 代表 suffix 的 Qwen3 扫描放在真实资产发布验证/nightly 中；不能用少量随机样本宣称证明未知组件等价。

## 6. 现有构建入口改动

### 6.1 `build.py`

`build_bundle()` 在生成 mixed artifact 和可信 mapping 后：

1. 生成 canonicalizer document。
2. 校验 profile/artifact/permutation commitment。
3. 调用 llguidance 解析器和差分验证。
4. 将 `runtime/mixed_canonicalizer.json` 与现有产物一起发布。
5. 在 `BuildResult` 和 CLI JSON 输出中增加 canonicalizer path、SHA-256、大小和验证统计。

现有 `--source-dir`、`--output-dir` 和 native options 不变，不新增 canonicalizer 路径参数。

发布顺序必须避免“runtime artifact 已可见但 canonicalizer 尚未完成”的半成品目录。优先在新建 staging 目录完成所有校验后原子发布；失败时不得留下可被服务加载的完整 manifest。

### 6.2 `deployment.py`

新增：

```text
DEPLOYMENT_FORMAT = mixed-vllm-deployment-v3
DEPLOYMENT_FILES = (
    mixed_tokenizer.json,
    mixed_canonicalizer.json,
    tokenizer.json,
    tokenizer_config.json,
)
```

`build_tokenizer_deployment()`：

- 从 artifact 同目录派生 `mixed_canonicalizer.json`；内部 API 可显式接收已校验 bytes，但用户 CLI 不增加路径配置。
- 读取并校验 canonicalizer binding 与 runtime artifact 一致。
- 将原始字节复制到 deployment，不重新序列化。
- 把文件 SHA-256 写入 `deployment.json`。
- 缺少、超限、摘要不匹配或 ABI 不支持时构建失败。

`load_deployment()` 按 manifest 声明的文件集严格读取和校验。生产 mixed structured output 采用 v3 原子升级；旧 v1/v2 只能由明确的迁移/历史测试工具读取，不能作为新 exact guidance 的运行时回退。

这样现有边云资产加载入口会在启动或可信上下文创建时暴露缺失文件，而不是等首个 forced suffix 才失败。

### 6.3 `deployment_bindings.py`、`service.py` 和 `cli.py`

- `build_superset_tokenizer_deployment()` 继续接收相同参数，内部把 artifact 同目录的 canonicalizer 交给 deployment builder。
- parser bindings、chat template 和 reasoning IDs 的生成不变。
- `service.py` 的集中式打包通过同一 deployment builder 自动携带 canonicalizer。
- `build-superset` 不增加用户路径参数。
- `inspect` 可以增加 canonicalizer binding/摘要的只读输出，但不能把私有 permutation 暴露到 runtime 输出。
- 正在开发的统一 CLI 应调用本文内部 API，不另建第二套生成流程。

## 7. 可信请求级编译改动

### 7.1 `grammar_build.py`

`TrustedBuildContext` 增加一次性加载的 canonicalizer bytes 和摘要：

- 从 `self.artifact` 同目录读取。
- 校验 runtime artifact、profile 和 permutation commitment。
- 将同一 bytes 传给 `LLScheme3Env.trusted_native()` 或 `trusted_tiktoken()`。
- 缓存的只是不可变模型级环境；请求 grammar、direct map、matcher 和结果 cache 仍按现有生命周期隔离。

可信 native oracle 与 lazy canonicalizer 同时存在时：

- native oracle 用于原生 grammar lowering 和差分验证；
- mixed probe/direct replay 使用 lazy canonicalizer，确保编译时观察到的行为与部署一致；
- 不得让 probe 继续使用非 canonical `encode_segment()` 而部署使用 lazy canonicalizer。

### 7.2 `llguidance_build.py`

one-shot 和 reusable context 两条路径都必须传 canonicalizer，不能只修常驻 worker 路径。

`prepare_grammar()` 返回 exact lgram v2 后：

- 校验 `format == llguidance-mixed-prepared-grammar-v2`；
- 校验 prepared binding 中的 canonicalizer 摘要；
- 校验 payload 中不存在 forced map；
- 按原始 prepared 字节计算 `lgram_` handle；
- 保留现有原子发布和内容寻址语义。

结果元数据增加：

- `canonicalizer_sha256`；
- canonicalizer ABI；
- prepared format；
- canonicalizer 构建/验证版本。

`prepare_and_export_seconds` 继续覆盖真实请求编译总耗时，不把 canonicalizer 模型级加载时间藏到未报告的初始化阶段；冷/热时间应分别记录。

auto 只在现有明确能力错误上从 xgrammar 回退 guidance。canonicalizer 缺失、摘要不符、执行失败或 ABI 不符属于资产/运行时错误，不得触发后端切换或 relaxed 降级。

## 8. 部署侧加载改动

### 8.1 `lgram_runtime.py`

`_LGramRegistry` 和 `MixedLLGuidanceCompiler` 从现有：

```python
tokenizer.deployment_directory
```

读取 deployment v3，无需 vLLM 传入新路径。

初始化流程：

```mermaid
sequenceDiagram
    participant T as MixedVllmTokenizer
    participant R as LGramRegistry
    participant C as MixedLLGuidanceCompiler
    participant L as LLScheme3Env

    T->>R: deployment_directory
    R->>R: load_deployment(v3)，校验全部文件哈希
    R->>R: 缓存 canonicalizer_sha256 与目录身份
    C->>R: 复用同一 deployment binding
    C->>L: mixed_tokenizer.json + mixed_canonicalizer.json
    L->>L: 校验 profile/artifact/ABI/canonicalizer binding
    C->>L: 导入 exact lgram v2
    L->>L: 校验 prepared canonicalizer_sha256
```

要求：

- `_read_prepared()` 增加 v2 binding 校验，不能只依赖后续 Rust import。
- `validate_lgram_handle()` 也能检查 canonicalizer 身份。
- `MixedLLGuidanceCompiler` 将 canonicalizer bytes 传给 `LLScheme3Env`。
- runtime template 共享不可变模型环境和 prepared factory；matcher 仍每请求创建。
- 进程、目录或 tokenizer 身份变化沿用现有 registry 防护。
- 文件继续使用有界读取、regular-file 和 digest 校验。
- v1 exact lgram 与新 v3 环境混用时明确提示重建资产；不能自动查旧 forced map 继续运行。

relaxed prototype 保持独立 format/API。它不能借用 exact v2 的 canonical 标志，也不能成为 exact 资产错误时的回退。

### 8.2 vLLM / vllm-ascend 接线

预期代码改动为零，原因：

- 边侧可信 planner 已调用 mixed-tokenizer 的 grammar build API。
- 云侧 structured output 已调用 `MixedLLGuidanceCompiler`。
- 云侧 tokenizer 已暴露 `deployment_directory`。
- lgram handle 对 LWD 仍是不透明字符串。
- 文件布局和摘要变化由 mixed-tokenizer 内部加载器处理。

需要在联调中核对实际调用栈，而不是新增一层 vLLM wrapper。若发现某个旧入口绕过上述 API，应修正该入口复用现有加载器，避免复制 canonicalizer 读取逻辑。

以下均不变：

- `feature_ctrl.mixed_structured_output` 及默认值；
- `mixed-grammar-handle-v1`；
- artifact chunk/status 和 32 MiB LWD 请求产物上限；
- per-DP auto 后端锁；
- allowed-ordinal replay；
- model runner V1/V2。

lgram 去掉大 forced map 后，不能顺手提高 LWD artifact 限额；限额继续约束真实异常产物。

## 9. 兼容、发布与缓存

### 9.1 原子升级单元

以下版本必须作为一个兼容集发布：

```text
支持 lazy ABI 的 llguidance wheel
+ 生成 v3 deployment 的 mixed-tokenizer
+ mixed_canonicalizer.json
+ exact lgram v2
```

发布顺序：

1. 构建并发布包含 canonicalizer 执行器的 llguidance wheel。
2. 更新 mixed-tokenizer，重新生成模型本地资产。
3. 边云同时部署相同 profile/artifact/canonicalizer 摘要。
4. 清理或隔离旧请求级 grammar cache，再启动服务。
5. 重新生成 lgram；不要复用 v1 exact 文件。

### 9.2 缓存身份

- 新 canonicalizer 摘要进入 lgram v2 payload，因此新请求不会与旧 handle 冲突。
- 旧 `lgram_*.json` 文件即使仍在磁盘，也不是合法 v2 输入。
- `mgram_*` 和 xgrammar cache 不需要因本设计失效。
- 部署 manifest v3 防止旧 mixed artifact 与新 canonicalizer 的静默拼接。
- 跨边云仍使用现有 profile/artifact/handle 校验；无需新增握手字段。

### 9.3 不支持的模型

第一版未认证 TikToken 或其他 normalizer/pre-tokenizer 组合。新 exact v2 资产对这些模型应在离线构建时明确失败。

这不改变 xgrammar 的能力判断，但也不能在用户请求时悄悄退到 xgrammar 来掩盖“资产没有按承诺同时支持两个后端”。若产品只允许单后端，应作为独立部署能力另行定义，不属于本次原子升级。

## 10. 测试与验收

### 10.1 单元测试

`canonicalizer.py`：

- 严格 schema、摘要、binding、opcode 和大小校验；
- 支持组件转换；
- 未知组件/字段/opcode 失败；
- 无私有 permutation、原 tokenizer 或原词表字段泄漏；
- 序列化确定性和相同输入摘要稳定。

`build.py` / `deployment.py`：

- 固定目录生成；
- v3 文件集与哈希完整；
- 缺文件、错 digest、错 profile、错 ABI、部分发布均失败；
- runtime 与 deployment 中 canonicalizer 字节一致；
- v1/v2 生产回退被拒绝。

`grammar_build.py` / `llguidance_build.py`：

- one-shot 与 reusable context 使用同一摘要；
- probe 与 deployed tokenization 一致；
- v2 无 forced map；
- auto 不吞掉资产错误；
- 新 handle 随 canonicalizer 改变。

`lgram_runtime.py`：

- 启动加载和 handle 预校验都检查 canonicalizer；
- v1/v2 混用、跨进程、跨目录和篡改失败；
- template 共享但 matcher 请求隔离；
- relaxed 与 exact API 不互通。

### 10.2 真实 Qwen3 资产发布验证

- 对原生 TokEnv 与 mixed canonicalizer 做 token ID 差分。
- 覆盖完整词表中代表性 last token 与 JSON forced suffix 的组合。
- 覆盖 NFC、Unicode、空白、转义和 segment 边界。
- 记录生成时间、验证时间、文件大小和摘要。
- 确认部署目录不存在原 tokenizer、原词表明文和置换/逆置换文件。

### 10.3 问题 B 与性能

在同一可信构建入口分别跑：

- v20 `maxLength=12`；
- v21 `minLength=1,maxLength=3`；
- 完整 `json_nested`；
- 去掉长度约束的对照 schema。

要求全部生成 exact lgram v2、成功部署导入和生成，且 forced collector 调用/entry 数均为零。报告：

- 模型级 canonicalizer 冷加载；
- 每 schema prepare/export；
- handle 上传和云端 import；
- runtime template 构建；
- 首次与稳态 forced tokenization；
- lgram raw/gzip 大小。

同时由黄区对相同 schema 跑 xgrammar，作为独立后端性能对照；不能用 xgrammar 结果替代 guidance 验收。

### 10.4 集中式与 LWD 端到端

集中式 mixed guidance：

- 无原 tokenizer/逆置换部署；
- canonical mask 与原生一致；
- structured output 内容和 token 序列回归。

LWD：

- 两边一云、auto/xgrammar/guidance 锁；
- 网关/无网关路由；
- V1/V2、MTP、流式、普通/thinking 混合 batch；
- 云 sampled 与边 replayed 逐 seqno 一致；
- 生产消息不含 token ID；
- 后端或资产不匹配只拒绝对应请求，不打崩引擎。

## 11. 实施拆分

1. **生成器骨架与格式**：新增 `canonicalizer.py`、严格 schema、绑定和失败测试。
2. **Qwen3 程序生成与等价验证**：接入 llguidance 执行 binding，完成真实资产 token ID 差分。
3. **构建与 deployment v3**：更新 `build.py`、`deployment.py`、superset/service 入口，保证原子发布。
4. **可信 exact lgram v2**：更新 reusable/one-shot 编译路径和结果元数据。
5. **部署加载**：更新 registry/compiler，完成摘要绑定和旧格式拒绝。
6. **真实资产重建与联调**：集中式先行，再跑 LWD V1/V2 和黄区性能矩阵。
7. **清理**：确认无生产调用后删除 legacy forced-map 构建分支和过时文档，不保留双套语义。

每个阶段先验证 tokenization 和格式正确性，再验证性能；不能以提高超时、放大 artifact 限额或降级语义作为通过条件。
