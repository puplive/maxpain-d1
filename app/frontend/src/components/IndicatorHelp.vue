<script setup lang="ts">
/**
 * 指标说明悬浮球：右下角 ? 按钮，点开抽屉按「主图 / 附图」分组列出每个指标的口径和读法。
 * 文案为静态内容，颜色与 chart/derivatives.ts、chart/subchart.ts 及回测主图保持一致。
 * 用 Naive UI 的 NFloatButton + NDrawer，不额外引图标依赖。
 */
import { ref } from 'vue'
import { NDrawer, NDrawerContent, NFloatButton } from 'naive-ui'

const open = ref(false)

interface HelpItem {
  color: string
  name: string
  desc: string
}

interface HelpGroup {
  title: string
  items: HelpItem[]
}

const HELP_GROUPS: HelpGroup[] = [
  {
    title: '主图 · 价格与策略线',
    items: [
      { color: '#ffd93d', name: 'MP 痛点', desc: '最大痛点：按行权价汇总 Call+Put 持仓，期权买方到期总损失最小的价位。价格到期前倾向向 MP 收敛，也是策略方向和止损的参考；计算范围由「MP带%」控制。' },
      { color: '#e74c3c', name: 'BEC/BEP', desc: '盈亏平衡价位：红=BEC，近月 Call 买方按 OI 加权的总权利金被内在价值覆盖的价位（价格站上表示 Call 买方整体盈利）；紫=BEP，Put 的对应价位（价格跌破表示 Put 买方整体盈利）。' },
      { color: '#ff9f43', name: '止损', desc: 'ATR 追踪止损曲线：入场后按 prevClose ± ATR×追踪倍数 计算，第三天起沿锁定后的曲线走；悬停可看当日止损和次日止损。' },
      { color: '#ffffff', name: '开平仓', desc: '回测的开仓/平仓标记，标注方向、手数和出场原因。' },
      { color: '#48dbfb', name: '收益', desc: '回测权益曲线，按独立归一化刻度叠加；灰色虚线为初始本金。' },
      { color: '#e8c84a', name: '换月/到期', desc: '黄线=主力或近月合约切换的换月标记；蓝线=期权到期日标记。' },
    ],
  },
  {
    title: '主图 · 期权结构价位',
    items: [
      { color: '#ff6b81', name: 'Gamma峰值', desc: '显示带内 Γ×OI 最集中的行权价（按月链各自 dte 汇总）。价格接近时对冲需求会放大短线波动，需求释放后容易回落，可作止盈/压力参考；SHFE 缺少 IV 时无法计算。' },
      { color: '#ff8c42', name: 'Call Wall', desc: 'Call Γ×OI 最大的行权价。做市商对冲空头 Call 会在上涨时卖期货，形成上方阻力；放量突破则对冲方向反转。' },
      { color: '#2ecc71', name: 'Put Wall', desc: 'Put Γ×OI 最大的行权价。做市商对冲空头 Put 会在下跌时买期货，形成下方支撑；跌破后买盘消失可能加速。' },
      { color: '#b388ff', name: 'ZeroGamma', desc: 'Γ 翻转点（GEX Flip）：在现价 ±显示带% 内扫描假设价格，重算总 Γ（Call 正 / Put 负，按月链各自 dte 汇总），总 Γ 变号处为翻转点（取离现价最近）。价格在上方=稳定模式，下方=动量模式；带内同号则不画。' },
      { color: '#74b9ff', name: 'Magnet', desc: '显示带内 |Γ×OI| 加权平均行权价，理论引力中心；需要 Gamma，SHFE 无 IV 时不显示。' },
      { color: '#fdcb6e', name: 'Pin', desc: '显示带内 OI（Call+Put）最集中的行权价，持仓锚定/到期钉住的参考。' },
      { color: '#5cd85a', name: 'Δ25', desc: '最近月 Call Δ≈+0.25 / Put Δ≈−0.25 的行权价（绿上红下），常见对冲边界；配合 GEX 判断站上是回撤还是延续。' },
      { color: '#ffffff', name: 'OI重心', desc: '显示带内 OI 加权平均行权价：白=合计，青=Call，品红=Put。' },
    ],
  },
  {
    title: '附图 · 持仓与情绪',
    items: [
      { color: '#a55eea', name: 'GEX', desc: '做市商 Gamma 敞口代理 = Σ Γ×OI×乘数×S²×0.01×(Call +1 / Put −1)。绿柱>0 净多 Γ（稳定器），红柱<0 净空 Γ（放大器）；紫线为归一化 GEX，用独立刻度。' },
      { color: '#f9ca24', name: '期现背离', desc: '期货收盘日涨跌幅与 ATM IV 日变化各取 60 日滚动 z-score（截断 ±4）；绿柱=涨跌幅 z，黄线=IV 变化 z，浅蓝线=IV 绝对水平（仅背景参考）。两线同侧越过 ±0.7（约 80 分位）才有效：涨+IV升=追涨，跌+IV升=恐慌；异侧为正常负相关（涨+IV降=压波，跌+IV降=阴跌）。' },
      { color: '#fdcb6e', name: 'OI偏度', desc: '(Call OI − Put OI)/(Call+Put)。>0 Call 持仓占优，<0 Put 占优；持仓不代表涨跌方向，需结合期货对冲看。' },
      { color: '#5cd85a', name: 'OI净差', desc: 'Call 总持仓 − Put 总持仓（手）。绿柱=Call 占优，红柱=Put 占优。' },
      { color: '#48dbfb', name: '偏度差', desc: 'OI 偏度的日变化；>0 偏多程度增加，<0 偏空程度增加。' },
      { color: '#ff9f43', name: '量比', desc: 'Call 成交量 / Put 成交量；>1 看涨交易更活跃，<1 看跌更活跃。' },
      { color: '#2ecc71', name: 'IV偏度', desc: '虚值 Put IV − 虚值 Call IV；<0 Call 更贵（看涨情绪强），>0 Put 更贵（避险强）。SHFE 的 IV 由结算价反推，稳定性弱于交易所直接数据。' },
      { color: '#54a0ff', name: '期货成交量', desc: '标的期货成交量，验证期权信号是否有期货活跃度配合。' },
      { color: '#f368e0', name: '期货持仓量', desc: '标的期货持仓存量，观察资金沉淀/离场。' },
    ],
  },
  {
    title: '附图 · 波动与对冲流',
    items: [
      { color: '#00d2d3', name: '需对冲手数', desc: '附图2 OI 分布的「Δ对冲」模式：柱高=|Δ×OI|，即该行权价做市商需要买卖的期货手数；关闭时显示原始 Call/Put OI。绿柱=Call，红柱=Put。' },
      { color: '#00d2d3', name: '净对冲', desc: '当日全月份 Σ(Δ×OI)（Call + / Put −，手）；>0 做市商净买期货，<0 净卖期货。分位目标里上穿 0.95=多头对冲需求极端，下穿 0.05=空头极端。' },
      { color: '#e17055', name: 'DEX方向', desc: 'Σ(Δ×OI)/ΣOI，OI 加权平均 Δ，范围 [−1, 1]；>0 对冲盘偏买，<0 偏卖。' },
      { color: '#b388ff', name: 'Vanna流', desc: 'IV 降 1 个波动率点（0.01）时做市商净买入的期货手数（Call+/Put−）；>0 买盘推涨，<0 卖压。IV 越极端影响越大。' },
      { color: '#fd79a8', name: 'Charm流', desc: '时间流逝 1 天，做市商因 Δ 衰减需净买入的手数；>0 买盘，<0 卖压，临近到期影响更大。' },
      { color: '#78e08f', name: '再平衡流量', desc: 'ΣΓ×OI×S×当日 ATR 波幅（手/日）：按当日实际波动预期，做市商 Gamma 对冲需要再平衡的手数；越大说明对冲盘对波动的放大/稳定作用越强。' },
      { color: '#8e44ad', name: '到期周Γ占比', desc: 'dte≤7 的月份 Γ×OI 占全部月份的比例（%）。占比高说明 Gamma 集中在临近到期，对冲行为更敏感，到期钉住或波动放大的效应更强。' },
      { color: '#f6b93b', name: 'Gamma场景', desc: '价格 ±1% 时做市商需额外买卖的手数（涨 1% 买 / 跌 1% 卖），与净对冲共用刻度。' },
      { color: '#cddc39', name: 'Vega', desc: '期权持仓对 IV 变动的敏感度（元/1%IV），独立刻度，按做市商净卖期权估算。' },
      { color: '#d63031', name: '行权量', desc: '当日合计行权量（手）。CZCE/DCE/GFEX 原始文件有该字段；SHFE/CFFEX 没有，显示为 0 并断开。' },
      { color: '#fa8231', name: '被动压力', desc: '期货持仓量日减幅(%)×当日涨跌幅(%)，只统计减仓日并按涨跌方向带符号；大幅减仓叠加大幅波动=强平/被动减仓的代理，不假设保证金率。' },
      { color: '#e84393', name: 'ATR/TR', desc: 'ATR=平均真实波幅（Wilder 平滑，周期取 ATR 周期），TR=当日真实波幅；大=波动加剧，小=盘整。' },
      { color: '#00b894', name: 'MP置信', desc: 'MP 行权价的持仓占带内总持仓比例，越高说明共识越集中、价格越难偏离 MP。' },
      { color: '#0f9b8e', name: '噪音', desc: '近 Lookback 日下影合计（多头噪音）/上影合计（空头噪音），各自除以 ATR 合计；越高说明日内反向扫损越多。' },
    ],
  },
]
</script>

<template>
  <n-float-button
    type="primary"
    position="fixed"
    :right="18"
    :bottom="18"
    :width="44"
    :height="44"
    title="指标说明"
    aria-label="指标说明"
    @click="open = true"
  >
    <span class="fab-q">?</span>
  </n-float-button>

  <n-drawer v-model:show="open" width="min(560px, 94vw)" placement="right">
    <n-drawer-content title="指标说明" closable>
      <div class="help-note">
        颜色与图表对应。Γ/Δ 类指标为做市商代理口径：Call 正 / Put 负；OI
        不分多空，全部持仓归给做市商一侧，只作相对参考。悬停图表可看当日数值。
      </div>
      <div v-for="group in HELP_GROUPS" :key="group.title" class="help-group">
        <div class="help-group-title">{{ group.title }}</div>
        <div v-for="item in group.items" :key="item.name" class="help-item">
          <span class="help-dot" :style="{ background: item.color }" />
          <span class="help-name">{{ item.name }}</span>
          <span class="help-desc">{{ item.desc }}</span>
        </div>
      </div>
    </n-drawer-content>
  </n-drawer>
</template>

<style scoped>
.fab-q {
  font-size: 18px;
  font-weight: 700;
  line-height: 1;
}

.help-note {
  margin-bottom: 14px;
  padding: 9px 11px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: #16202a;
  color: var(--text-dim);
  font-size: 12px;
  line-height: 1.7;
}

.help-group + .help-group {
  margin-top: 18px;
}

.help-group-title {
  padding-bottom: 6px;
  margin-bottom: 2px;
  border-bottom: 1px solid var(--border);
  color: #7fb0ff;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.4px;
}

.help-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 7px 0;
  border-bottom: 1px dashed rgba(31, 43, 55, 0.6);
}

.help-item:last-child {
  border-bottom: none;
}

.help-dot {
  flex: 0 0 auto;
  width: 8px;
  height: 8px;
  margin-top: 5px;
  border-radius: 50%;
}

.help-name {
  flex: 0 0 78px;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.6;
  color: var(--text);
}

.help-desc {
  flex: 1;
  min-width: 0;
  font-size: 12px;
  line-height: 1.65;
  color: var(--text-dim);
}
</style>
