<script setup>
/**
 * 群体视图 —— 多用户风险分布（静态占位）
 *
 * 契约现状：`GET /group/overview` 只登记了接口名，**未定义返回结构**（契约 3.1 表）。
 * 按契约 6.3「缺字段就在群里要，由 A 改契约」，这里用静态示意占位，
 * 不编造字段、不假装已接真实数据。
 *
 * ⚠️ 修正记录：原静态图把柱高和人数画反了——18 人的「良好」只有 20px 高，
 *    3 人的「高风险」却画了 130px，视觉上等于说「高风险的人最多」。
 *    对评委演示是硬伤，这里按真实比例重画（最高柱对应 18 人）。
 */

// 占位数据：仅用于示意版式，非真实统计
const DIST = [
  { label: '良好', value: 18, color: '#34d399' },
  { label: '关注', value: 12, color: '#fbbf24' },
  { label: '预警', value: 5, color: '#f97316' },
  { label: '高风险', value: 3, color: '#f87171' }
]

const TOTAL = DIST.reduce((s, d) => s + d.value, 0)
const MAX = Math.max(...DIST.map((d) => d.value))

// 画布几何：基线 y=170，可用高度 130
const BASE_Y = 170
const PLOT_H = 130
const SLOT = 75
const START_X = 44
const BAR_W = 44

const bars = DIST.map((d, i) => {
  const h = MAX > 0 ? Math.round((d.value / MAX) * PLOT_H) : 0
  const cx = START_X + SLOT * i + SLOT / 2
  return {
    ...d,
    height: h,
    y: BASE_Y - h,
    x: cx - BAR_W / 2,
    cx,
    pct: TOTAL > 0 ? Math.round((d.value / TOTAL) * 100) : 0
  }
})

// y 轴刻度 0 / 6 / 12 / 18
const ticks = [0, 6, 12, 18].map((v) => ({
  v,
  y: BASE_Y - (v / MAX) * PLOT_H
}))
</script>

<template>
  <div class="group-view">
    <div class="group-header">
      <h2 class="group-title">群体视图</h2>
      <p class="group-sub">校医 / 康复师视角 · 多用户姿态风险分布</p>
    </div>

    <section class="card">
      <div class="card-head">
        <h3 class="card-title">风险等级分布</h3>
        <span class="mock-tag">静态占位 · 非真实数据</span>
      </div>

      <div class="chart-wrap">
        <svg viewBox="0 0 360 200" class="chart-svg" role="img" aria-label="风险等级人数分布占位图">
          <!-- 网格线与 y 轴刻度 -->
          <g>
            <template v-for="t in ticks" :key="t.v">
              <line
                :x1="START_X"
                :y1="t.y"
                x2="344"
                :y2="t.y"
                stroke="#1e293b"
                stroke-width="1"
              />
              <text
                :x="START_X - 6"
                :y="t.y + 3.5"
                text-anchor="end"
                fill="#475569"
                font-size="9"
              >{{ t.v }}</text>
            </template>
          </g>

          <!-- 柱子 -->
          <g v-for="b in bars" :key="b.label">
            <rect
              :x="b.x"
              :y="b.y"
              :width="BAR_W"
              :height="b.height"
              :fill="b.color"
              rx="4"
              opacity="0.9"
            />
            <text
              :x="b.cx"
              :y="b.y - 7"
              text-anchor="middle"
              :fill="b.color"
              font-size="12"
              font-weight="700"
            >{{ b.value }}</text>
            <text
              :x="b.cx"
              :y="BASE_Y + 16"
              text-anchor="middle"
              fill="#94a3b8"
              font-size="11"
            >{{ b.label }}</text>
            <text
              :x="b.cx"
              :y="BASE_Y + 29"
              text-anchor="middle"
              fill="#475569"
              font-size="9"
            >{{ b.pct }}%</text>
          </g>

          <!-- 基线 -->
          <line
            :x1="START_X"
            :y1="BASE_Y"
            x2="344"
            :y2="BASE_Y"
            stroke="#334155"
            stroke-width="1"
          />
        </svg>
      </div>

      <p class="total-line">共 {{ TOTAL }} 人 · 单位：人</p>
    </section>

    <!-- 待 A 补充契约的字段，保持显式，避免被当成已实现 -->
    <section class="card">
      <h3 class="card-title">接真实数据前需确认</h3>
      <ul class="todo-list">
        <li><span class="todo-num">1</span>返回结构：是「风险等级 → 人数」聚合，还是用户明细列表？</li>
        <li><span class="todo-num">2</span>是否需要按班级 / 机构 / 时间段筛选？</li>
        <li><span class="todo-num">3</span>用户标识是否脱敏（昵称 / 匿名 ID）？</li>
        <li><span class="todo-num">4</span>群体视图是否需要鉴权（校医角色），还是复用当前 user_id？</li>
      </ul>
      <p class="todo-foot">
        以上确认后由 A 更新契约并升版本号，前端再替换本页占位图。
      </p>
    </section>
  </div>
</template>

<style scoped>
.group-view {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.group-header {
  padding: 2px 0;
}
.group-title {
  font-size: 17px;
  font-weight: 700;
  color: #f1f5f9;
  margin: 0 0 3px;
}
.group-sub {
  font-size: 12px;
  color: #94a3b8;
  margin: 0;
}
.card {
  background: var(--surface);
  border: 1px solid #1e293b;
  border-radius: 12px;
  padding: 14px;
}
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.card-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text);
  margin: 0 0 10px;
}
.card-head .card-title {
  margin: 0;
}
.mock-tag {
  font-size: 11px;
  color: #fbbf24;
  background: rgba(251, 191, 36, 0.1);
  border: 1px solid rgba(251, 191, 36, 0.3);
  border-radius: 5px;
  padding: 2px 7px;
  white-space: nowrap;
}
.chart-wrap {
  display: flex;
  justify-content: center;
}
.chart-svg {
  width: 100%;
  max-width: 420px;
  height: auto;
}
.total-line {
  font-size: 11px;
  color: #64748b;
  text-align: center;
  margin: 8px 0 0;
}
.todo-list {
  list-style: none;
  padding: 0;
  margin: 0 0 10px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}
.todo-list li {
  display: flex;
  gap: 8px;
  font-size: 13px;
  color: #cbd5e1;
  line-height: 1.55;
}
.todo-num {
  flex-shrink: 0;
  width: 17px;
  height: 17px;
  border-radius: 50%;
  background: rgba(56, 189, 248, 0.12);
  color: var(--accent);
  font-size: 11px;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
  margin-top: 1px;
}
.todo-foot {
  font-size: 11px;
  color: #64748b;
  margin: 0;
  line-height: 1.6;
}
</style>
