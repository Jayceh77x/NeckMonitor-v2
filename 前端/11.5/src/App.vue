<script setup>
import { ref, defineAsyncComponent } from 'vue'
import PersonalView from './components/PersonalView.vue'

/**
 * 布局说明
 * - 桌面（>768px）：左侧固定导航 + 内容区
 * - 手机（≤768px）：底部标签栏
 *
 * 原实现手机上用「汉堡按钮 + 抽屉侧栏 + 遮罩」，问题有三个：
 *   1) 侧栏 top 硬编码 53px，顶栏实际高度一变就错位；
 *   2) 只有两个视图却要点两次（开抽屉 → 选视图）才能切换；
 *   3) 抽屉 + 遮罩 + body 滚动锁定容易互相打架。
 * 两个视图用底部标签栏是移动端更自然的做法，一次点击直达。
 */

const activeTab = ref('personal')

// 群体视图按需加载：首屏不下载它的代码，减少关键路径体积
const GroupView = defineAsyncComponent(() => import('./components/GroupView.vue'))

const TABS = [
  { key: 'personal', label: '个人视图', icon: '👤' },
  { key: 'group', label: '群体视图', icon: '👥' }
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
        <span class="brand-mark" aria-hidden="true">颈</span>
        <h1 class="logo">颈护 · 姿态健康看板</h1>
      </div>
      <span class="badge">华为 ICT 创新赛</span>
    </header>

    <div class="layout">
      <!-- 桌面端侧边导航 -->
      <nav class="sidebar" aria-label="视图切换">
        <button
          v-for="tab in TABS"
          :key="tab.key"
          class="nav-item"
          :class="{ active: activeTab === tab.key }"
          :aria-current="activeTab === tab.key ? 'page' : undefined"
          @click="switchTab(tab.key)"
        >
          <span class="nav-emoji" aria-hidden="true">{{ tab.icon }}</span>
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
        <span class="tab-icon" aria-hidden="true">{{ tab.icon }}</span>
        <span class="tab-label">{{ tab.label }}</span>
      </button>
    </nav>
  </div>
</template>
