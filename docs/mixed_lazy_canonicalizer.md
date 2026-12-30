# 模型级 Lazy Canonicalizer 产物与加载

> 状态：核心实现已完成。本文对应当前代码；统一 CLI 的其他重构不属于本改动。

## 1. 目标与边界

本仓在可信侧生成并绑定 `mixed_canonicalizer.json`，使 llguidance exact v2 能对实际 mixed forced bytes 做 canonical tokenization，而不再为每个请求生成 `forced_state_map`。

本改动：

- 复用 llguidance 的结构化组件解析、共轭和执行实现；
- 将 canonicalizer 纳入 tokenizer deployment 文件哈希；
- 让 one-shot 与 `TrustedBuildContext` 两条编译路径生成 exact lgram v2；
- 让部署侧 registry/compiler 校验 artifact 与 canonicalizer 双重绑定。

本改动不修改 xgrammar `mgram`、grammar profile、vLLM YAML、LWD 消息、replay code 或 model runner，也不在云端恢复原 tokenizer、原词表明文或逆置换。

## 2. 实际部署布局

对支持的 HF 模型，`build_superset_tokenizer_deployment()` 生成：

```text
tokenizer/
├── mixed_tokenizer.json
├── mixed_canonicalizer.json
├── tokenizer.json
├── tokenizer_config.json
├── deployment.json
└── grammar_profile.json
```

`deployment.json` 的格式升级为 `mixed-vllm-deployment-v3`，`files_sha256` 必须包含 `mixed_canonicalizer.json`。

可信 `TrustedBuildContext` 从原 tokenizer、mixed artifact 和可信 permutation 编译 canonicalizer，并在模型上下文中缓存同一份 bytes。它不新增 runtime 文件或用户路径参数。one-shot 构建使用同一编译函数，但按调用重新编译。

未新增 `build.py`/`build_bundle()` 流程，也不要求调用方手工复制 runtime canonicalizer。现有 superset/service 入口通过 `build_tokenizer_deployment(..., canonicalizer=...)` 携带产物。

## 3. 格式与摘要

canonicalizer 文件格式为 `mixed-lazy-canonicalizer-v1`，包含：

```text
format
compiler_abi
binding { profile_id, artifact_sha256, permutation_commitment }
program_sha256
program { kind, utf8_byte_classes, normalizer, regex_builder, split_roots, split_modes }
```

文件由 llguidance 输出 canonical JSON：

```text
canonicalizer_sha256 = SHA256(mixed_canonicalizer.json 原始字节)
```

该摘要同时进入：

- deployment v3 的 `files_sha256`；
- exact lgram v2 的 `binding.canonicalizer_sha256`。

lgram handle 仍是 prepared 文件字节摘要，因此 canonicalizer 改变会自然产生新 handle。`mgram` 和 xgrammar cache 不变。

程序只包含 mixed UTF-8 分类、mixed NFC 表、共轭 regex wire 和 roots。BPE 数据继续只由 `mixed_tokenizer.json` 提供；canonicalizer 不包含原 tokenizer JSON、原词表明文、permutation、逆置换或请求级 suffix 表。

## 4. 组件支持门禁

`src/mixed_tokenizer/canonicalizer.py` 提供：

```python
compile_canonicalizer(mixed_artifact, native_tokenizer_json, permutation) -> bytes
canonicalizer_sha256(raw) -> str
```

当前 llguidance 执行器认证：

- plain HF ByteLevel BPE；
- Qwen3 NFC + 指定七分支 Split + plain ByteLevel；
- Qwen3.6 对应的 `\p{M}` 组合符 Split 变体，使用同一程序种类和独立严格 pattern 匹配。

未知 normalizer、pre-tokenizer、pattern、behavior 或 BPE 选项在构建时明确失败。代码不会捕获所有异常后静默退回 v1，也不会改用 relaxed、mask-only、greedy 或 suffix-only exact 语义。

TikToken 是独立的 legacy 能力分支：不生成 canonicalizer，deployment 保持 v2，exact lgram 保持 v1。其他尚未认证的 HF normalizer/pre-tokenizer 组合需要新增正式转换和差分验证后才能使用 exact v2。

## 5. Deployment v2/v3 兼容

`src/mixed_tokenizer/deployment.py` 保留：

```python
DEPLOYMENT_FORMAT = "mixed-vllm-deployment-v2"
CANONICALIZER_DEPLOYMENT_FORMAT = "mixed-vllm-deployment-v3"
CANONICALIZER_FILE = "mixed_canonicalizer.json"
```

`build_tokenizer_deployment()` 只有收到非空 canonicalizer bytes 时才写 v3；通用旧调用和 TikToken 仍写 v2。`load_deployment()` 按 manifest 格式严格校验文件集和每个文件 SHA-256。v3 缺 canonicalizer、额外未声明哈希或文件篡改均失败。

这是一套显式版本隔离：

| deployment | exact lgram | 行为 |
| --- | --- | --- |
| v1/v2，无 canonicalizer | v1 | legacy exact 继续可读 |
| v3，有 canonicalizer | v2 | 新 exact lazy 路径 |
| v3，有 canonicalizer | v1 | 明确拒绝，要求重建 lgram |
| 任意 | relaxed v1 | 仅通过独立 relaxed API/格式使用 |

资产错误不会触发 auto 后端切换或 relaxed 降级。

## 6. 可信请求级编译

`TrustedBuildContext.llguidance_canonicalizer()` 对每个模型上下文只编译一次。`TrustedBuildContext.llguidance()` 对 HF 调用：

```python
LLScheme3Env.trusted_native(
    mixed_artifact,
    native_tokenizer_json,
    permutation,
    canonicalizer=canonicalizer,
)
```

同一个 canonicalizer 同时安装到 trusted probe 和后续部署环境。`build_llguidance_grammar()` 的 HF 默认 semantics 为：

```text
llguidance-mixed-prepared-grammar-v2
```

- reusable context 调 `prepare_lazy_grammar()`；
- one-shot 调 `prepare_scheme3_grammar_lazy()`；
- TikToken 自动保留 exact v1；
- 显式 legacy 测试/工具仍可请求 v1。

发布前检查返回格式与请求 semantics 一致。v2 prepared binding 由 Rust 导入器再次校验 canonicalizer 摘要，wire 不允许 forced-map/collector 状态。现有内容寻址和原子发布方式不变。

## 7. 部署加载

`MixedVllmTokenizer` 从已验证的 deployment blobs 计算并暴露：

```python
mixed_canonicalizer_sha256
```

`lgram_runtime.py` 的 registry 将它绑定到 tokenizer、进程和目录身份。`_read_prepared()` 在构造 matcher 前校验：

- prepared format、payload digest 和 compiler ABI 字段；
- profile/artifact/permutation commitment；
- v2 必填 canonicalizer 摘要；
- v2 不含 forced map/collector；
- v3 环境拒绝 legacy exact v1。

`MixedLLGuidanceCompiler` 使用：

```python
LLScheme3Env(
    mixed_tokenizer_json,
    canonicalizer=mixed_canonicalizer_json,
    terminal_policy=...,
)
```

runtime template 继续共享不可变模型环境和 prepared factory，matcher 仍按请求创建。relaxed 格式/API 独立，不借用 exact v2 的身份。

## 8. 升级与回滚

支持的 HF 模型需要作为一个兼容集升级：

```text
支持 lazy ABI 的 llguidance wheel
+ 更新后的 mixed-tokenizer
+ deployment v3 / mixed_canonicalizer.json
+ 重新生成的 exact lgram v2
```

边云使用相同 profile/artifact/canonicalizer 摘要。启动前清理或隔离旧 `lgram_*.json` cache；`mgram_*` 无需失效。vLLM 和 vllm-ascend 继续通过现有 mixed-tokenizer API 加载，预计零代码改动。

回滚到旧 wheel/工具时，需要同时恢复旧 deployment 和旧 lgram，不能只删除 canonicalizer 文件。

## 9. 本地验证范围

已执行：

- deployment v3 文件集和摘要、v2 legacy 文件集；
- toy Qwen3.6 `\p{M}` Split 变体在 identity/reverse permutation 下与 native HF 完整 token IDs 一致；
- exact v2 canonicalizer 缺失/错误、forced-map 注入和 v3 下 v1 混用拒绝；
- one-shot 与 reusable context prepared bytes 完全一致；
- 真实 Qwen3-0.6B deployment v3 canonicalizer 为 `1,863,613 B`；
- v20 Python 端到端 exact v2 prepared 为 `670,218 B`，编译约 `1.80 s`，无 forced map；
- 只使用 mixed artifact + canonicalizer 创建部署 matcher，`{"name":"abc"}` 的 IDs 与原生 HF 完全一致，逐 token mask 允许并成功 consume，最终 accepting；
- 真实 Qwen3 structural-tag direct trigger 后接 JSON schema，v2 保留 direct mask 且无 forced map；回放 IDs 为 `[151644, 4913, 957, 788, 16, 92]`，与原生 HF 一致并最终 accepting。

本机未安装完整 vLLM，因此上述 Python 端到端脚本只对 JSON nesting validator 做了 no-op stub；grammar 编译和部署执行使用真实代码。Qwen3.6-27B、完整 vLLM 集中式服务、LWD V1/V2、MTP、边云 replay 和黄区端到端矩阵仍需目标环境验证。
