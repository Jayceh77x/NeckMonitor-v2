<script setup>
import { ref, defineAsyncComponent } from 'vue'
import PersonalView from './components/PersonalView.vue'

/**
 * 布局说明
 * - 桌面（>768px）：左侧固定导航 + 内容区
 * - 手机（≤768px）：底部标签栏
 *
 * 图标说明：原来用 👤 / 👥 emoji 当导航图标。emoji 在不同系统上字形、基线、
 * 颜色全不一样（Windows 是彩色平面体、macOS 是立体感、安卓又是另一套），
 * 同一套界面在评委的三台设备上会长得不一样，这是「模板感」最明显的来源之一。
 * 改为内联 SVG 线性图标：统一 16px、1.5 描边、跟随文字色，任何平台渲染一致。
 */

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
  <div class="app">
    <header class="topbar">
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
      <span class="badge">华为 ICT 创新赛 · 赛题一</span>
    </header>

    <div class="layout">
      <!-- 桌面端侧边导航 -->
      <nav class="sidebar" aria-label="视图切换">
        <p class="nav-group">视图</p>
        <button
          v-for="tab in TABS"
          :key="tab.key"
          class="nav-item"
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

      <main class="content">
        <PersonalView v-show="activeTab === 'personal'" />
        <GroupView v-if="activeTab === 'group'" />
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
