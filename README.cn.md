# darwin-collector

[English](https://github.com/darwinalpha/darwin-collector/blob/main/README.md) · 简体中文

一个只做**数据采集**的库：注册数据源适配器，把一次采集任务跑完，返回统一的结果对象。

它不读配置文件、不写文件、不清洗数据、不做跨源路由和故障切换。调度、配置解析、写入落盘由上层负责。

- **小而稳定的接口**：一个 `collect()` 入口，一套请求与结果契约
- **无配置**：凭证与参数由调用方传入，库不读环境变量或 `adapter.json`
- **策略可注入**：重试、限流、分页与 API key 轮换都是显式的 `Policies`
- **统一异常**：类型化错误携带数据源、方法和尝试次数上下文
- **不绑定任何 vendor**：硬依赖只有 `pandas`，适配器与它的 SDK 都留在消费者项目里

Python >= 3.10。

```bash
pip install darwin-collector          # 核心（仅 pandas）
pip install 'darwin-collector[test]'  # 含 pytest
```

没有 SDK extra：vendor 适配器属于「知道这个 vendor 的项目」（见 §4），
所以它的 SDK 是那个项目的依赖，不是本库的。

---

## 1. 设计边界

| 负责 | 不负责 |
| --- | --- |
| 适配器注册与查找 | 读取 `adapter.json` 或任何配置文件 |
| 初始化 / 登录 | Writer 写入 |
| 单次 SDK 调用 `collect_once()` | 清洗 / 去重 |
| 重试、限流、分页策略 | 跨源路由 / 故障切换 |
| 多 API key 拆分与轮换 | Worker 进程管理（仅预埋扩展点） |
| 类型化异常与 `CollectResult` | 环境变量加载 |

内置默认值是 `defaults.py` 中的代码常量，其余参数由调用方传入。执行链与适配器契约见[开发指南](docs/development-guide.cn.md)。

---

## 2. 最小用法

```python
from darwin_collector import AdapterManager, CollectRequest
from my_project.adapters.vendor import VendorAdapter   # 你自己的适配器，见 §4

manager = AdapterManager()
manager.register("vendor", VendorAdapter)

request = CollectRequest(
    source="vendor",
    method="daily",
    params={"symbol": "000001.SZ", "start_date": "2024-01-01", "end_date": "2024-01-31"},
    credentials={"token": "<your token>"},  # 由调用方解析后传入
)
result = manager.collect(request)
df = result.to_dataframe()
print(result.row_count, result.chunk_count, result.elapsed_ms)
manager.close()
```

`fake=True` 会跳过 `collect_once()` 并返回空 DataFrame，但 `ensure_ready()` 仍会执行。要完全离线演练，请用轻量自定义适配器：

```python
from darwin_collector import AdapterManager, CollectRequest
from darwin_collector.adapters.base import BaseAdapter

class DemoAdapter(BaseAdapter):
    def get_source_name(self):
        return "demo"

    def collect_once(self, method, **kwargs):
        raise AssertionError("not called in fake mode")

manager = AdapterManager()
manager.register("demo", DemoAdapter)
result = manager.collect(CollectRequest(source="demo", method="daily", fake=True))
assert result.fake and result.row_count == 0
```

未注册的数据源抛 `AdapterNotRegisteredError`；不支持的 SDK 方法抛 `MethodNotSupportedError`。

---

## 3. 核心契约

| 对象 | 职责 |
| --- | --- |
| `AdapterManager` | 注册工厂、缓存适配器实例，提供 `collect()` 与 `close()` |
| `CollectRequest` | `source`、`method`、`params`、`options`、`credentials`、`policies`、`fake` |
| `CollectResult` | `frames`、`attempts`、`elapsed_ms`、`fake`，以及 `to_dataframe()`、`to_records()`、`row_count`、`chunk_count` |
| `Policies` | 可选的 `RetryPolicy`、`RateLimitPolicy`、`Paginator`、`pagination_mode`、`KeyRotationPolicy` |
| `BaseAdapter` | 实现 `get_source_name()` 与 `collect_once(method, **kwargs)`；可选 `ensure_ready()`、`reauth()`、`close()` |

`CollectResult` 不含文件路径、写入状态或清洗配置：拿到 DataFrame 后如何处理由调用方决定。

执行链：

```text
AdapterManager.collect(request)
  -> resolve_backend(source)             # 当前恒为 direct
  -> get_adapter(source)                 # 复用缓存实例
  -> Executor.execute(adapter, request)
       -> configure(policies)
       -> ensure_ready(credentials)
       -> 按 pagination_mode 选择分页器
       -> rate_limit.before_call() + retry.run(collect_once)
       -> framework 模式下分页
       -> CollectResult
```

适配器实例按 manager 缓存，可跨多次 `collect()` 复用；`close()` 由宿主调用，用于释放会话。`resolve_backend()` 是唯一的后端选择点，当前恒为 `direct`（本进程直连），worker 分支已预埋但未实现。

---

## 4. 接一个数据源

本库**不内置任何适配器**。唯一的判据是：这条知识只对某一个源成立，还是对任意源都成立？

| 知识 | 归属 |
| --- | --- |
| 接口路由、业务错误码 → 异常、响应信封、认证头、base_url / timeout 默认值 | 消费者 |
| 新的翻页策略、通用重试/退避规则、key 池、chunk 切分 | 本库 |

在自己的项目里继承 `BaseAdapter` 并注册即可 —— 不需要 fork，也不需要提 PR：

```python
from typing import Any

import pandas as pd

from darwin_collector import AdapterAuthError, AdapterManager, CollectRequest, PaginationMode
from darwin_collector.adapters import BaseAdapter


class VendorAdapter(BaseAdapter):
    pagination_mode = PaginationMode.NONE
    key_fields = ("token",)          # 哪些凭证字段装这个源的 key，按优先级

    def get_source_name(self) -> str:
        return "vendor"

    def ensure_ready(self, credentials=None) -> None:
        pool = self._init_key_pool(credentials)      # 逗号分隔的多 key 自动拆
        if pool is None or pool.size == 0:
            raise AdapterAuthError("vendor 需要 credentials['token']")
        self._warm_client(self._build_client)        # 每个 key 一个 client
        self._initialized = True

    def collect_once(self, method: str, **kwargs: Any) -> pd.DataFrame:
        def invoke(key):
            client = self._cached_client(key, self._build_client)
            return pd.DataFrame(client.get(method, **kwargs))
        return self._run_with_keys(invoke)


manager = AdapterManager()
manager.register("vendor", VendorAdapter)
```

包外子类能力对等：`_run_with_keys` / `_cached_client` / `_init_key_pool` /
`_to_dataframe` 都在契约内，key 轮换与结果规整的行为完全一致。

完整的参考消费者是
[darwin-fetcher](https://github.com/darwinalpha/darwin-fetcher)：十个 vendor 适配器
（tushare、baostock、ftshare、zzshare、tickflow、ohlcvault、finzdata、yfinance、
massive、fuyao），它们的凭证、翻页模式和踩过的坑都在那边的 `docs/adapters.md`。

---

## 5. 策略与默认值

在 `CollectRequest` 中传入 `Policies`；为 `None` 的字段使用 `defaults.py` 中的常量。

| 策略 | 默认值 |
| --- | --- |
| `RetryPolicy` | 3 次尝试，基础延迟 500 ms，退避系数 2.0，认证失败重新登录一次 |
| `RateLimitPolicy` | 每次调用间隔 500 ms，冷却 5000 ms（分页器自身不 sleep） |
| 分页 | 最多 100 次迭代 / 页，页大小 500，日期字段 `trade_date`，连续 3 个空片后停止 |
| `KeyRotationPolicy` | 限流冷却 30 s，认证冷却 300 s，最多轮换 3 次，两类错误都触发轮换 |

只有限流和网络错误会重试；认证错误先 `reauth()` 一次，随后直接抛出；数据错误不重试。

```python
from darwin_collector import CollectRequest, Policies
from darwin_collector.policies import RateLimitPolicy, RetryPolicy

request = CollectRequest(
    source="tushare", method="daily",
    params={"ts_code": "000001.SZ"},
    policies=Policies(
        retry=RetryPolicy(max_attempts=5, base_delay_ms=200, backoff=1.5),
        rate_limit=RateLimitPolicy(interval_ms=100, cooldown_ms=2000),
    ),
)
```

`pagination_mode` 决定由谁翻页：

| 模式 | 行为 |
| --- | --- |
| `none` | 单次 `collect_once()` 调用，不分页 |
| `adapter` | SDK 已返回完整结果，executor 只调用一次 |
| `framework` | `collect_once()` 只返回一页 / 一片，分页器循环调用 |

`framework` 模式下，`CollectRequest.options` 的触发键决定策略（按检查顺序）：

| 选项 | 策略 |
| --- | --- |
| `max_lines` | 反向日期分页，替换 `start_date` / `end_date` |
| `chunk_months` | 自然月切片，替换 `since_ts_millis` / `until_ts_millis` |
| `chunk_ms` | 按天切毫秒时间戳，替换 `start_time` / `end_time` |
| `paginate` | 正向页码翻页，替换 `page` |
| `chunk_days` | 按天切片，替换 `start_date` / `end_date` |

所有切片策略都有 `max_iterations` / `max_pages` 上限，并在连续 `max_empty_chunks` 个空结果后停止。

---

## 6. 多 API key 与轮换

需要 key 的数据源（tushare / ftshare / tickflow / finzdata）共享库级 key 池。凭证值中的逗号会自动拆分，列表也支持：

```python
credentials={"token": "key1, key2, key3"}     # 拆成 3 个 key
credentials={"api_keys": ["k1", "k2"]}        # 等价
```

- 遇到限流或认证失败时轮换到下一个 key；失败的 key 进入冷却，到期自动恢复，不会永久拉黑。
- 轮换状态保存在适配器实例上，常驻进程跨 `collect()` 复用同一个池；冷却基于单调时钟，无需外部协调。
- 单 key 时保持原有行为：不做内部轮换，交由框架重试层处理。
- 可通过 `Policies` 注入自定义的 `KeyRotationPolicy`：

```python
from darwin_collector import KeyRotationPolicy, Policies

request = CollectRequest(
    source="tushare", method="daily",
    credentials={"token": "key1, key2"},
    policies=Policies(key_rotation=KeyRotationPolicy(
        cooldown_seconds=30,
        auth_cooldown_seconds=300,
        max_rotations=3,
    )),
)
```

### 并行执行（每个请求一个 key）

同一个源需要加速下载时，由调用方把日期区间拆成多个子请求，每个子请求只带一个 key，再并发执行：

```python
results = manager.collect_parallel([
    CollectRequest(
        source="tushare", method="daily",
        params={"ts_code": "000001.SZ", "start_date": "20240101", "end_date": "20240110"},
        credentials={"token": "key1"},
    ),
    CollectRequest(
        source="tushare", method="daily",
        params={"ts_code": "000001.SZ", "start_date": "20240111", "end_date": "20240120"},
        credentials={"token": "key2"},
    ),
])
```

- 每个 key 使用独立的 adapter 实例与会话；区间拆分与结果合并由调用方负责。
- 返回结果与输入顺序一致；多 key 或无 key 的请求会被拒绝，因此串行轮换与并行分键不会混用。
- 任一 lane 失败时，等待已启动的 lane 结束后抛出首个异常。默认并发数为 `min(请求数, 8)`，可用 `max_workers=` 覆盖。
- 仅支持带 key 的数据源（tushare / ftshare / tickflow / finzdata）。

错误映射属于适配器契约：FinzData 的 `401` 映射认证错误、`429` 映射限流、`5xx` 映射网络错误，`403` 映射为不重试的数据错误；Massive 沿用同样的 HTTP 状态码映射；yfinance 的 `YFRateLimitError` 映射限流，数据缺失或参数无效映射数据错误，连接 / 超时映射网络错误。

---

## 7. 文档与示例

- [开发指南](docs/development-guide.cn.md)：执行链、新增数据源、策略与 key 池细节
- [示例](examples/README.cn.md)：六个无需真实 SDK 与网络即可运行的脚本

| 示例 | 说明 |
| --- | --- |
| `01_custom_adapter.py` | 实现 `BaseAdapter`，从内存数据源采集 |
| `02_fake_mode.py` | 用 `fake=True` 在未安装 SDK 时校验请求 |
| `03_policies.py` | 为不稳定数据源注入重试与限流策略 |
| `04_key_rotation.py` | 拆分多个 key，并在模拟 429 时轮换 |
| `05_framework_pagination.py` | 由 `options` 驱动的正向页码分页 |
| `06_multi_source.py` | 注册多个数据源并复用适配器实例 |

---

## 8. 测试

```bash
uv run --extra test python -m pytest tests -q
# 或：python -m pytest tests -q
```

测试覆盖单元行为、端到端采集、适配器行为、示例脚本执行、公开导出与双语文档契约。

---

## 9. 许可

MIT，见 [LICENSE](LICENSE)。
