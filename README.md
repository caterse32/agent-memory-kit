# agent-memory-kit

**给 AI 编程代理用的轻量级长期记忆工具**：把项目约定、踩坑经验、用户偏好存进本地 SQLite，跨会话随时召回。零第三方依赖，一个文件就能跑。

> 参考高热度方向：AI Agent 持久记忆类项目（如 `claude-mem` 等）在 GitHub 上已获得 10 万+ Star，说明「让代理记住上下文」是强需求。

## 特性

- **零依赖**：仅用 Python 标准库（`sqlite3`，需要 Python 3.9+）
- **全文检索**：SQLite FTS5 + BM25 排序；无 FTS5 或中文子串时自动回退 `LIKE`
- **作用域与标签**：`scope` 区分项目/全局，逗号分隔多标签，支持过滤
- **提示词注入**：`context` 子命令直接输出可粘贴给模型的 Markdown 记忆块
- **导入导出 / 清理**：JSON / JSONL 互转、按天数清理旧记忆
- **可当库用**：`MemoryStore` 类可直接嵌入你自己的 Agent

## 快速开始

```bash
# 1. 记住一条经验
python memory_kit.py add "本仓库测试统一用 pytest，禁用 unittest" -t testing,convention

# 2. 搜索
python memory_kit.py search "pytest"

# 3. 生成可直接放进系统提示词的记忆块
python memory_kit.py context "测试怎么跑"

# 4. 查看统计
python memory_kit.py stats
```

输出示例：

```text
## Relevant memory (agent-memory-kit)
- [2026-12-16][project][convention,testing] 本仓库测试统一用 pytest，禁用 unittest
```

## 常用命令

| 命令 | 说明 |
| --- | --- |
| `add "内容" -t a,b --scope project` | 添加记忆（`--source` 标记来源） |
| `search "关键词" [-t TAG] [--scope S] [-n 10] [--json]` | 全文检索，FTS5 优先 |
| `list [--scope S] [-t TAG] [-n 20] [--json]` | 按时间倒序列出 |
| `context [关键词] [-n 8]` | 输出 Markdown 记忆块 |
| `delete ID` | 删除一条 |
| `prune --days 90` | 删除 N 天前的旧记忆 |
| `export [out.json]` / `import file.json` | 导出 / 导入（自动去重） |
| `stats [--json]` | 数量、作用域、标签 Top、数据库大小 |
| `--db PATH` | 全局参数，默认 `~/.agent-memory/memory.db` |

环境变量：`AGENT_MEMORY_DB`（数据库路径）、`AGENT_MEMORY_SCOPE`（默认 scope）。

## 接入你的 AI 代理

在项目根目录的 `AGENTS.md` / `CLAUDE.md` 里加几行，让代理自动读写记忆（示例见 [`examples/AGENTS-snippet.md`](examples/AGENTS-snippet.md)）：

```markdown
## Memory
- 开始任务前：`python path/to/memory_kit.py context "<当前任务关键词>"`
- 踩坑/约定确认后：`python path/to/memory_kit.py add "<经验>" -t <tags>`
```

## Python API

```python
from memory_kit import MemoryStore

store = MemoryStore("~/.agent-memory/memory.db")
store.add("发布前要跑 make check", tags=["release"], scope="project")
for hit in store.search("发布"):
    print(hit["id"], hit["content"], hit["score"])
print(store.build_context("发布流程"))
```

## 测试

```bash
python -m unittest discover -s tests -v
```

## License

MIT