# DataAgent Frontend (Nuxt 4)

本项目是 DataAgent 的前端部分，基于 Nuxt 4 框架构建，采用 TypeScript 开发，UI 库使用 Vuetify 3。

## 技术栈

- **框架**: [Nuxt 4](https://nuxt.com/docs/4.x/getting-started/installation) (基于 Vue 3 Composition API)
- **语言**: TypeScript (严格模式)
- **UI 库**: [Vuetify 3](https://vuetifyjs.com/getting-started/installation/)
- **图标库**: [Material Design Icons (MDI)](https://pictogrammers.com/library/mdi/)
- **状态管理**: Pinia
- **HTTP 客户端**: Axios
- **包管理器**: pnpm

## 目录结构

- `app/components/`: UI 组件。公共组件存放于 `common/` 目录下。
- `app/composables/`: 组合式 API (Hooks)。
- `app/services/`: 业务服务层，统一封装 API 调用。
- `app/stores/`: Pinia 状态管理。
- `app/pages/`: 页面路由。
- `docs/`: 前端重构计划等文档。
- `scripts/`: 工程脚本。

## 快速开始

### 前置条件
- Node.js 20.x 或更高版本
- 已安装 pnpm (`npm install -g pnpm`)

### 安装依赖
```bash
pnpm install
```

### 启动开发服务器
```bash
pnpm dev
```

### 构建生产版本
```bash
pnpm build
```

### 单元测试
```bash
pnpm test:unit
```

## 分支与提交规范

- 分支命名: `feature/<feature-name>`、`fix/<issue-name>`。
- 提交信息遵循 Conventional Commits（`feat:` / `fix:` / `refactor:` / `docs:` / `test:` / `chore:`）。
- 合并前请先与 `main` 同步（rebase），并保证 `pnpm test:unit` 通过。

## 开发规范摘要

- **组件命名**: 使用 PascalCase (如 `ModelConfig.vue`)。
- **插槽语法**: 统一使用 `#slot` 简写，禁止使用 `v-slot:`。
- **属性顺序**: `class` -> `其他属性` -> `v-if` -> `事件绑定 (@click)`。
- **严格类型**: 严禁使用 `any`，所有变量和函数必须有明确类型定义。
- **注释**: 公共类型、服务方法与组件 Props 保持 JSDoc 注释完整。

---

## License

本目录是 [data-agent-langgraph](https://github.com/xentire/data-agent-langgraph) 的一部分，
基于上游 [spring-ai-alibaba/DataAgent](https://github.com/spring-ai-alibaba/DataAgent) 的前端重构而来，
遵循 **Apache License 2.0**。上游版权与三方组件声明见仓库根目录 [`LICENSE`](../LICENSE)、
[`NOTICE`](../NOTICE) 与 [`docs/ATTRIBUTION.md`](../docs/ATTRIBUTION.md)。
