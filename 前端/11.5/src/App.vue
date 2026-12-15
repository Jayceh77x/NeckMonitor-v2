<script setup>
import { ref, defineAsyncComponent } from 'vue'
import { DEFAULT_MOCK, DEPLOYED_DASHBOARD, LOCAL_AI, LOCAL_AI_SOURCE_LABEL, REPORT_DATE } from './api'
import PersonalView from './components/PersonalView.vue'

/**
 * 布局说明
 * - 桌面（>768px）：顶部双视图导航 + 内容区
 * - 手机（≤768px）：底部标签栏
 *
 * 图标说明：原来用 👤 / 👥 emoji 当导航图标。emoji 在不同系统上字形、基线、
 * 颜色全不一样（Windows 是彩色平面体、macOS 是立体感、安卓又是另一套），
 * 同一套界面在评委的三台设备上会长得不一样，这是「模板感」最明显的来源之一。
 * 改为内联 SVG 线性图标：统一 16px、1.5 描边、跟随文字色，任何平台渲染一致。
 */

const source = ref(DEFAULT_MOCK ? 'sample' : 'cloud')
const activeTab = ref('personal')

// 群体视图按需加载：首屏不下载它的代码，减少关键路径体积
const GroupView = defineAsyncComponent(() => import('./components/GroupView.vue'))

const TABS = [
  { key: 'personal', label: '个人视图', icon: 'person' },
  { key: 'group', label: '群体视图', icon: 'group' }
]

function switchTab(key) {
  if (activeTab.value === key) return
  activeTab.value = key
  // 切视图后回到顶部，避免带着上一个页面的滚动位置
  window.scrollTo({ top: 0, behavior: 'auto' })
}
</script>

<template>
  <div class="app" :class="{ 'personal-shell': activeTab === 'personal' }">
    <header class="topbar" :class="{ 'production-topbar': DEPLOYED_DASHBOARD }">
      <div class="brand">
        <!-- 品牌标记：一条竖线 + 一道前倾的短划，抽象「挂脖终端测到的低头角」 -->
        <svg class="brand-mark" viewBox="0 0 18 18" aria-hidden="true" focusable="false">
          <path
            d="M9 2.5v13"
            fill="none"
            stroke="currentColor"
            stroke-width="1.5"
            stroke-linecap="round"
          />
          <path
            d="M9 6.5l4 1.6"
            fill="none"
            stroke="currentColor"
            stroke-width="1.5"
            stroke-linecap="round"
          />
        </svg>
        <h1 class="logo">颈护 · 姿态健康看板</h1>
      </div>
      <nav class="desktop-tabs" aria-label="视图切换">
        <button
          v-for="tab in TABS"
          :key="tab.key"
          class="view-tab"
          :class="{ active: activeTab === tab.key }"
          :aria-current="activeTab === tab.key ? 'page' : undefined"
          @click="switchTab(tab.key)"
        >
          <svg
            v-if="tab.icon === 'person'"
            class="nav-icon"
            viewBox="0 0 16 16"
            aria-hidden="true"
            focusable="false"
          >
            <circle cx="8" cy="5.25" r="2.75" fill="none" stroke="currentColor" stroke-width="1.5" />
            <path
              d="M2.75 13.5c0-2.6 2.35-4.15 5.25-4.15s5.25 1.55 5.25 4.15"
              fill="none"
              stroke="currentColor"
              stroke-width="1.5"
              stroke-linecap="round"
            />
          </svg>
          <svg v-else class="nav-icon" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
            <circle cx="6" cy="5.25" r="2.5" fill="none" stroke="currentColor" stroke-width="1.5" />
            <path
              d="M1.5 13.5c0-2.4 2-3.85 4.5-3.85s4.5 1.45 4.5 3.85"
              fill="none"
              stroke="currentColor"
              stroke-width="1.5"
              stroke-linecap="round"
            />
            <path
              d="M10.9 3.1a2.5 2.5 0 0 1 0 4.3M12.1 9.9c1.6.35 2.4 1.6 2.4 3.6"
              fill="none"
              stroke="currentColor"
              stroke-width="1.5"
              stroke-linecap="round"
            />
          </svg>
          {{ tab.label }}
        </button>
      </nav>

      <form v-if="DEPLOYED_DASHBOARD" class="report-date" method="get">
        <input type="date" name="date" :value="REPORT_DATE" aria-label="选择日报日期">
        <button type="submit">查看日报</button>
      </form>
      <select v-else v-model="source" class="source-select" aria-label="数据来源">
        <option value="cloud">{{ LOCAL_AI ? LOCAL_AI_SOURCE_LABEL : '真实云端' }}</option>
        <option value="sample">样例数据</option>
      </select>
    </header>
    <div class="layout">
      <main class="content">
        <PersonalView
          v-show="activeTab === 'personal'"
          :active="activeTab === 'personal'"
          :key="'personal-' + source"
          :is-mock="source === 'sample'"
        />
        <GroupView v-if="activeTab === 'group'" :key="'group-' + source" :is-mock="source === 'sample'" />
      </main>
    </div>

    <!-- 移动端底部标签栏 -->
    <nav class="tabbar" aria-label="视图切换">
      <button
        v-for="tab in TABS"
        :key="tab.key"
        class="tab-item"
        :class="{ active: activeTab === tab.key }"
        :aria-current="activeTab === tab.key ? 'page' : undefined"
        @click="switchTab(tab.key)"
      >
        <svg
          v-if="tab.icon === 'person'"
          class="tab-icon"
          viewBox="0 0 16 16"
          aria-hidden="true"
          focusable="false"
        >
          <circle cx="8" cy="5.25" r="2.75" fill="none" stroke="currentColor" stroke-width="1.5" />
          <path
            d="M2.75 13.5c0-2.6 2.35-4.15 5.25-4.15s5.25 1.55 5.25 4.15"
            fill="none"
            stroke="currentColor"
            stroke-width="1.5"
            stroke-linecap="round"
          />
        </svg>
        <svg v-else class="tab-icon" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
          <circle cx="6" cy="5.25" r="2.5" fill="none" stroke="currentColor" stroke-width="1.5" />
          <path
            d="M1.5 13.5c0-2.4 2-3.85 4.5-3.85s4.5 1.45 4.5 3.85"
            fill="none"
            stroke="currentColor"
            stroke-width="1.5"
            stroke-linecap="round"
          />
          <path
            d="M10.9 3.1a2.5 2.5 0 0 1 0 4.3M12.1 9.9c1.6.35 2.4 1.6 2.4 3.6"
            fill="none"
            stroke="currentColor"
            stroke-width="1.5"
            stroke-linecap="round"
          />
        </svg>
        <span class="tab-label">{{ tab.label }}</span>
      </button>
    </nav>
  </div>
</template>

<style scoped>
.personal-shell {
  color-scheme: light;
  background: #f2f4f8;
}
.personal-shell .topbar,

.personal-shell .tabbar {
  --bg: #fff;
  --line: #d6dce5;
  --text: #1c2942;
  --text-2: #445472;
  --text-3: #596981;
  --surface-2: #eaf0fa;
}
.personal-shell .brand-mark {
  width: 28px;
  height: 28px;
  padding: 4px;
  color: #fff;
  background: #263a62;
  border-radius: 8px;
}
.personal-shell .logo { font-weight: 650; }
 .desktop-tabs { display: flex; align-self: stretch; gap: 6px; margin-left: clamp(16px, 4vw, 64px); }
.view-tab { display: inline-flex; align-items: center; gap: 7px; padding: 0 16px; background: transparent; color: var(--text-2); font: inherit; font-size: 14px; border: 0; border-bottom: 3px solid transparent; cursor: pointer; }
.view-tab.active { color: var(--text); border-bottom-color: currentColor; font-weight: 650; }
.view-tab:hover { background: var(--surface-2); }
@media (max-width: 768px) { .desktop-tabs { display: none; } }
@media (min-width: 769px) { .content { max-width: 1320px; padding-inline: clamp(24px, 4vw, 60px); } }
</style>

<style scoped>
.source-select, .report-date input, .report-date button {
  flex: none;
  padding: 6px 8px;
  border: 1px solid var(--line);
  border-radius: 6px;
  background: var(--bg);
  color: var(--text);
  font: inherit;
  font-size: 13px;
}
.report-date { display: flex; gap: 4px; min-width: 0; }
.report-date input { min-width: 0; flex: 1; }
.report-date button { cursor: pointer; white-space: nowrap; }
@media (max-width: 430px) {
  .production-topbar { flex-wrap: wrap; height: auto; min-height: var(--topbar-h); padding-block: 6px; gap: 6px; }
  .report-date { flex: 1 0 100%; }
}
</style>
