/**
 * 复盘图下方附图指标。
 *
 * 指标定义集中在 SUB_GROUPS：颜色、线型、刻度方式、悬停格式和默认显隐都从这里读。
 * 多条指标共用一块画布，每条按自身可见范围内的极值映射到同一高度，
 * 和旧 web/index.html #subChart 的叠加方式一致；0 值由 zeroGap 决定是否视为缺失。
 */
import type { SubchartPoint } from '../../api/client'

export interface SubSeries {
  color: string
  value: (point: SubchartPoint) => number
  width?: number
  dash?: number[]
  alpha?: number
  /** bar 画柱状，line 画折线 */
  kind?: 'line' | 'bar'
  /** 柱状按正负着色（绿正红负） */
  sign?: boolean
  /** 柱状叠加时的底部数值（默认 0），GEX 红绿拼接用 */
  stack?: (point: SubchartPoint) => number
  /** 柱宽占满整格（相邻日相接、不露背景），默认半格 */
  wide?: boolean
  /** 刻度方式：auto 按极值，symmetric 以 0 对称，positive 从 0 起 */
  scale?: 'auto' | 'symmetric' | 'positive'
  /** 共用刻度的标识；不填默认用 group.key */
  scaleId?: string
  /** 0 视为缺失并断开（旧页对大部分期权字段这样处理） */
  zeroGap?: boolean
}

export interface SubGroup {
  key: string
  label: string
  color: string
  /** 悬停显示文案 */
  format: (point: SubchartPoint) => string
  series: SubSeries[]
}

export type SubVisibility = Record<string, boolean>

const UP = '#5cd85a'
const DOWN = '#ff6b6b'

function signed(value: number, digits = 0) {
  const text = value.toFixed(digits)
  return value > 0 ? `+${text}` : text
}

function hand(value: number) {
  return `${signed(Math.round(value))}手`
}

export const SUB_GROUPS: SubGroup[] = [
  {
    key: 'gex',
    label: 'GEX(C绿/P红)',
    color: '#a55eea',
    // 卖方净空Gamma恒为负，柱高=绝对值；柱以 50% 中线（零轴）上下居中：
    // 红=卖出看跌(对冲为空期货)从 -|GEX|/2 向上，绿=卖出看涨(对冲为多期货)填到 +|GEX|/2；
    // 拼接点在中线上方=卖P占比>50%，在下方=卖C占比>50%
    format: (point) => {
      const total = Math.abs(point.gex)
      const call = Math.abs(point.gex_c)
      const share = total > 0 ? Math.round((call / total) * 100) : 50
      return `卖方净空GEX ${Math.round(total).toLocaleString('zh-CN')} · 卖C ${share}% / 卖P ${100 - share}% · 归一 ${Math.abs(point.gex_norm).toFixed(3)}`
    },
    series: [
      {
        // 卖C 用亮青绿、卖P 用深朱红，明度差让拼接处轮廓更清楚
        color: '#2ed8b6',
        value: (point) => Math.abs(point.gex_c),
        kind: 'bar',
        alpha: 1,
        scale: 'symmetric',
        zeroGap: true,
        wide: true,
        // 绿柱底=拼接点：-|GEX|/2 + 卖P 分量，顶=+|GEX|/2
        stack: (point) => Math.abs(point.gex_p) - Math.abs(point.gex) / 2,
      },
      {
        color: '#c0392b',
        value: (point) => Math.abs(point.gex_p),
        kind: 'bar',
        alpha: 1,
        scale: 'symmetric',
        // 红柱底=-|GEX|/2，顶=拼接点
        stack: (point) => -Math.abs(point.gex) / 2,
        zeroGap: true,
        wide: true,
      },
      {
        color: '#ffffff',
        value: (point) => Math.abs(point.gex_norm),
        width: 1,
        scale: 'positive',
        scaleId: 'gex_norm',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'skewVal',
    label: 'OI偏度',
    color: '#fdcb6e',
    format: (point) => `OI偏度 ${signed(point.skew * 100, 1)}%`,
    series: [
      {
        color: '#fdcb6e',
        value: (point) => point.skew,
        scale: 'symmetric',
        scaleId: 'skew',
      },
    ],
  },
  {
    key: 'oiNet',
    label: 'OI净差',
    color: UP,
    format: (point) => `OI净差 ${signed(point.oi_net)}`,
    series: [
      {
        color: UP,
        value: (point) => point.oi_net,
        kind: 'bar',
        sign: true,
        scale: 'symmetric',
        scaleId: 'oi_net',
      },
    ],
  },
  {
    key: 'skew',
    label: '偏度差',
    color: '#48dbfb',
    format: (point) => `偏度差 ${signed(point.skew_delta * 100, 2)}%`,
    series: [
      {
        color: '#48dbfb',
        value: (point) => point.skew_delta,
        dash: [2, 2],
        scale: 'auto',
        scaleId: 'skew_delta',
      },
    ],
  },
  {
    key: 'vr',
    label: '量比',
    color: '#ff9f43',
    format: (point) => `量比 ${point.vr.toFixed(2)}`,
    series: [
      {
        color: '#ff9f43',
        value: (point) => point.vr,
        dash: [2, 2],
        scale: 'auto',
        scaleId: 'vr',
      },
    ],
  },
  {
    key: 'iv',
    label: 'IV偏度',
    color: '#2ecc71',
    format: (point) => `IV偏度 ${signed(point.iv * 100, 2)}%`,
    series: [
      {
        color: '#2ecc71',
        value: (point) => point.iv,
        dash: [4, 3],
        scale: 'auto',
        scaleId: 'iv',
        zeroGap: true,
      },
    ],
  },
  {
    // 涨跌幅与 ATM IV 日变化各取 60 日 z-score：
    // 同侧 = 同向（涨+IV升=追涨 / 跌+IV升=恐慌），异侧 = 正常负相关（涨+IV降=压波 / 跌+IV降=阴跌）
    key: 'ivDiv',
    label: '期现背离',
    color: '#f9ca24',
    format: (point) => {
      const tag =
        point.ret === 0 || point.iv_chg === 0
          ? ''
          : `${point.ret > 0 ? '涨' : '跌'}+${point.iv_chg > 0 ? 'IV升' : 'IV降'} `
      // 附上近 60 日分位：80 分位是同向背离的统计门槛
      const ret = point.ret_pct > 0
        ? `${signed(point.ret, 2)}%/${Math.round(point.ret_pct * 100)}分位`
        : `${signed(point.ret, 2)}%`
      const iv = point.iv_pct > 0
        ? `${signed(point.iv_chg, 2)}点/${Math.round(point.iv_pct * 100)}分位`
        : `${signed(point.iv_chg, 2)}点`
      const level = point.atm_iv > 0
        ? ` · IV ${(point.atm_iv * 100).toFixed(1)}%`
        : ''
      return `期现背离 ${tag}收 ${ret} · ΔIV ${iv}${level}`
    },
    series: [
      {
        // IV 绝对水平，单独刻度只作背景参考，不参与 z 门槛判断
        color: '#82ccdd',
        value: (point) => point.atm_iv,
        width: 1,
        alpha: 0.75,
        scale: 'auto',
        scaleId: 'iv_level',
        zeroGap: true,
      },
      {
        color: UP,
        value: (point) => point.z_ret,
        kind: 'bar',
        sign: true,
        scale: 'symmetric',
        scaleId: 'iv_div',
        zeroGap: true,
      },
      {
        color: '#f9ca24',
        value: (point) => point.z_iv,
        width: 1,
        scale: 'symmetric',
        scaleId: 'iv_div',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'futVol',
    label: '期货成交量',
    color: '#54a0ff',
    format: (point) => `期货成交量 ${Math.round(point.fut_vol).toLocaleString()}`,
    series: [
      {
        color: '#54a0ff',
        value: (point) => point.fut_vol,
        kind: 'bar',
        alpha: 0.85,
        scale: 'positive',
        scaleId: 'fut_vol',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'futOi',
    label: '期货持仓量',
    color: '#f368e0',
    format: (point) => `期货持仓量 ${Math.round(point.fut_oi).toLocaleString()}`,
    series: [
      {
        color: '#f368e0',
        value: (point) => point.fut_oi,
        scale: 'auto',
        scaleId: 'fut_oi',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'atr',
    label: 'ATR/TR',
    color: '#e84393',
    format: (point) => `ATR ${point.atr.toFixed(1)} / TR ${point.tr.toFixed(1)}`,
    series: [
      {
        color: '#ff9ecd',
        value: (point) => point.tr,
        width: 1,
        alpha: 0.4,
        scale: 'auto',
        scaleId: 'atr',
        zeroGap: true,
      },
      {
        color: '#e84393',
        value: (point) => point.atr,
        width: 1,
        scale: 'auto',
        scaleId: 'atr',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'mpConf',
    label: 'MP置信',
    color: '#00b894',
    format: (point) => `MP置信 ${(point.mp_conf * 100).toFixed(1)}%`,
    series: [
      {
        color: '#00b894',
        value: (point) => point.mp_conf,
        scale: 'auto',
        scaleId: 'mp_conf',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'noise',
    label: '噪音',
    color: '#0f9b8e',
    format: (point) =>
      `噪音 多 ${point.noise_l.toFixed(1)}% / 空 ${point.noise_s.toFixed(1)}%`,
    series: [
      {
        color: '#e74c3c',
        value: (point) => point.noise_l,
        scale: 'auto',
        scaleId: 'noise',
      },
      {
        color: '#27ae60',
        value: (point) => point.noise_s,
        scale: 'auto',
        scaleId: 'noise',
      },
    ],
  },
  {
    key: 'hdg',
    label: '净对冲',
    color: '#00d2d3',
    format: (point) => `净对冲 ${hand(point.hdg)}`,
    series: [
      {
        color: '#00d2d3',
        value: (point) => point.hdg,
        scale: 'symmetric',
        scaleId: 'hedge',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'dex',
    label: 'DEX方向',
    color: '#e17055',
    format: (point) => `DEX方向 ${signed(point.dex, 3)}`,
    series: [
      {
        color: '#e17055',
        value: (point) => point.dex,
        scale: 'symmetric',
        scaleId: 'dex',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'vanna',
    label: 'Vanna流',
    color: '#b388ff',
    format: (point) => `Vanna流 ${hand(point.vanna)}`,
    series: [
      {
        color: '#b388ff',
        value: (point) => point.vanna,
        scale: 'symmetric',
        scaleId: 'vanna',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'charm',
    label: 'Charm流',
    color: '#fd79a8',
    format: (point) => `Charm流 ${hand(point.charm)}`,
    series: [
      {
        color: '#fd79a8',
        value: (point) => point.charm,
        scale: 'symmetric',
        scaleId: 'charm',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'gflow',
    label: '再平衡流量',
    color: '#78e08f',
    format: (point) => `再平衡流量 ${hand(point.gflow)}/日`,
    series: [
      {
        color: '#78e08f',
        value: (point) => point.gflow,
        scale: 'positive',
        scaleId: 'gflow',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'gexp',
    label: '到期周Γ占比',
    color: '#8e44ad',
    format: (point) => `到期周Γ占比 ${point.gexp.toFixed(1)}%`,
    series: [
      {
        color: '#8e44ad',
        value: (point) => point.gexp,
        scale: 'positive',
        scaleId: 'gexp',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'exv',
    label: '行权量',
    color: '#d63031',
    format: (point) => `行权量 ${Math.round(point.exv).toLocaleString()}手`,
    series: [
      {
        color: '#d63031',
        value: (point) => point.exv,
        kind: 'bar',
        alpha: 0.85,
        scale: 'positive',
        scaleId: 'exv',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'liqp',
    label: '被动压力',
    color: '#fa8231',
    format: (point) => `被动压力 ${signed(point.liqp, 1)}`,
    series: [
      {
        color: '#fa8231',
        value: (point) => point.liqp,
        kind: 'bar',
        sign: true,
        scale: 'symmetric',
        scaleId: 'liqp',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'gam',
    label: 'Gamma场景',
    color: '#f6b93b',
    format: (point) => `Gamma场景 ±1% ${hand(point.gam)}`,
    series: [
      {
        color: '#f6b93b',
        value: (point) => point.gam,
        dash: [4, 2],
        scale: 'symmetric',
        scaleId: 'hedge',
        zeroGap: true,
      },
    ],
  },
  {
    key: 'veg',
    label: 'Vega',
    color: '#cddc39',
    format: (point) =>
      `Vega ${point.veg >= 10000 ? `${(point.veg / 10000).toFixed(1)}万` : Math.round(point.veg)} 元/1%IV`,
    series: [
      {
        color: '#cddc39',
        value: (point) => point.veg,
        scale: 'positive',
        scaleId: 'veg',
        zeroGap: true,
      },
    ],
  },
]

/** 旧页默认只开净对冲和 DEX，其余按需勾选。 */
export const DEFAULT_SUB_VISIBILITY: SubVisibility = Object.fromEntries(
  SUB_GROUPS.map((group) => [group.key, group.key === 'hdg' || group.key === 'dex']),
)

export interface SubFrame {
  start: number
  end: number
  left: number
  right: number
  top: number
  bottom: number
  slot: number
  xAt: (index: number) => number
}

interface ScaleRange {
  min: number
  max: number
  mode: 'auto' | 'symmetric' | 'positive'
}

function isValue(value: number | null | undefined): value is number {
  return value != null && Number.isFinite(value)
}

/** 汇总当前可见指标在可视范围内的刻度。 */
export function computeScales(
  points: readonly SubchartPoint[],
  show: SubVisibility,
  frame: SubFrame,
): Map<string, ScaleRange> {
  const scales = new Map<string, ScaleRange>()
  for (const group of SUB_GROUPS) {
    if (!show[group.key]) continue
    for (const series of group.series) {
      const id = series.scaleId ?? group.key
      for (let i = frame.start; i < frame.end; i += 1) {
        const point = points[i]
        if (!point) continue
        const value = series.value(point)
        if (!isValue(value)) continue
        if (series.zeroGap && value === 0) continue
        // 叠加柱按「底 + 顶」计入刻度，避免红绿拼接被截断
        const top = value + (series.stack ? series.stack(point) : 0)
        const current = scales.get(id)
        if (!current) {
          scales.set(id, {
            min: top,
            max: top,
            mode: series.scale ?? 'auto',
          })
        } else {
          current.min = Math.min(current.min, top)
          current.max = Math.max(current.max, top)
        }
      }
    }
  }
  // 统一加边距：跨 0 的刻度一律按 0 对称，保证零轴居中、多条指标叠加时零线重合；
  // symmetric 取绝对值最大，positive 从 0 起
  for (const range of scales.values()) {
    const crossesZero = range.min < 0 && range.max > 0
    if (range.mode === 'symmetric' || crossesZero) {
      const abs = Math.max(Math.abs(range.min), Math.abs(range.max)) * 1.15
      if (abs <= 0) {
        range.min = -1
        range.max = 1
      } else {
        range.min = -abs
        range.max = abs
      }
    } else if (range.mode === 'positive') {
      range.min = 0
      range.max = range.max > 0 ? range.max * 1.1 : 1
    } else {
      const pad = (range.max - range.min || 1) * 0.1
      range.min -= pad
      range.max += pad
    }
  }
  return scales
}

function drawSubLine(
  ctx: CanvasRenderingContext2D,
  points: readonly SubchartPoint[],
  series: SubSeries,
  frame: SubFrame,
  yAt: (value: number) => number,
) {
  ctx.save()
  ctx.beginPath()
  ctx.strokeStyle = series.color
  ctx.lineWidth = series.width ?? 1
  ctx.globalAlpha = series.alpha ?? 1
  ctx.setLineDash(series.dash ?? [])
  let started = false
  for (let i = frame.start; i < frame.end; i += 1) {
    const point = points[i]
    if (!point) {
      started = false
      continue
    }
    const value = series.value(point)
    if (!isValue(value) || (series.zeroGap && value === 0)) {
      started = false
      continue
    }
    const x = frame.xAt(i)
    const y = yAt(value)
    if (!started) {
      ctx.moveTo(x, y)
      started = true
    } else {
      ctx.lineTo(x, y)
    }
  }
  ctx.stroke()
  ctx.restore()
}

function drawSubBars(
  ctx: CanvasRenderingContext2D,
  points: readonly SubchartPoint[],
  series: SubSeries,
  frame: SubFrame,
  yAt: (value: number) => number,
) {
  // wide 柱加 0.5px 让相邻柱相接，避免亚像素缝露出底色
  const barW = series.wide
    ? Math.max(1, frame.slot + 0.5)
    : Math.max(1, frame.slot * 0.5)
  ctx.save()
  ctx.globalAlpha = series.alpha ?? 0.85
  for (let i = frame.start; i < frame.end; i += 1) {
    const point = points[i]
    if (!point) continue
    const value = series.value(point)
    if (!isValue(value) || (series.zeroGap && value === 0)) continue
    const base = series.stack ? series.stack(point) : 0
    const x = frame.xAt(i)
    const y0 = yAt(base)
    const y1 = yAt(base + value)
    ctx.fillStyle = series.sign
      ? value >= 0
        ? series.color
        : DOWN
      : series.color
    ctx.fillRect(x - barW / 2, Math.min(y0, y1), barW, Math.abs(y1 - y0))
  }
  ctx.restore()
}

export function drawSubchart(
  ctx: CanvasRenderingContext2D,
  points: readonly SubchartPoint[],
  show: SubVisibility,
  frame: SubFrame,
) {
  const height = frame.bottom - frame.top
  const scales = computeScales(points, show, frame)
  const yOf = (range: ScaleRange) => (value: number) =>
    frame.bottom - ((value - range.min) / (range.max - range.min || 1)) * height

  // 面板底色与横向网格
  ctx.save()
  ctx.fillStyle = '#09131c'
  ctx.fillRect(frame.left, frame.top, frame.right - frame.left, height)
  // 柱状指标从 0 起画，0 不在刻度内时不能溢出到日期轴
  ctx.beginPath()
  ctx.rect(frame.left, frame.top, frame.right - frame.left, height)
  ctx.clip()
  ctx.strokeStyle = '#22313f'
  ctx.lineWidth = 1
  for (let g = 0; g <= 4; g += 1) {
    const y = frame.top + (height * g) / 4
    ctx.beginPath()
    ctx.moveTo(frame.left, y)
    ctx.lineTo(frame.right, y)
    ctx.stroke()
  }

  // 有正负刻度的指标画零轴，多条线重合时只画一次；GEX 的中线单独画成细实线
  const zeroYs = new Set<number>()
  for (const [key, range] of scales) {
    if (key === 'gex') continue
    if (range.min >= 0 || range.max <= 0) continue
    const y = Math.round(yOf(range)(0))
    if (zeroYs.has(y)) continue
    zeroYs.add(y)
    ctx.setLineDash([3, 3])
    ctx.strokeStyle = 'rgba(255,255,255,0.26)'
    ctx.beginPath()
    ctx.moveTo(frame.left, y)
    ctx.lineTo(frame.right, y)
    ctx.stroke()
    ctx.setLineDash([])
  }

  // GEX 50% 中线：细实线、与横向网格同色，画在柱之下当背景
  const gexRange = scales.get('gex')
  if (gexRange && gexRange.min < 0 && gexRange.max > 0) {
    const y = Math.round(yOf(gexRange)(0))
    ctx.save()
    ctx.strokeStyle = '#22313f'
    ctx.lineWidth = 0.5
    ctx.beginPath()
    ctx.moveTo(frame.left, y)
    ctx.lineTo(frame.right, y)
    ctx.stroke()
    ctx.restore()
  }

  // 期现背离组的统计门槛：±0.7 虚线（约近 60 日的 80 分位，两线同侧越过才有效）
  const divRange = scales.get('iv_div')
  if (divRange) {
    const divY = yOf(divRange)
    ctx.setLineDash([2, 3])
    ctx.strokeStyle = 'rgba(249,202,36,0.5)'
    ctx.fillStyle = 'rgba(249,202,36,0.8)'
    ctx.font = '10px sans-serif'
    for (const value of [-0.7, 0.7]) {
      const y = divY(value)
      if (y < frame.top || y > frame.bottom) continue
      ctx.beginPath()
      ctx.moveTo(frame.left, y)
      ctx.lineTo(frame.right, y)
      ctx.stroke()
      ctx.fillText(value > 0 ? '+0.7' : '-0.7', frame.left + 4, y - 3)
    }
    ctx.setLineDash([])
  }

  for (const group of SUB_GROUPS) {
    if (!show[group.key]) continue
    for (const series of group.series) {
      const range = scales.get(series.scaleId ?? group.key)
      if (!range) continue
      const yAt = yOf(range)
      if (series.kind === 'bar') {
        drawSubBars(ctx, points, series, frame, yAt)
      } else {
        drawSubLine(ctx, points, series, frame, yAt)
      }
    }
  }

  // GEX 50% 中线标签：柱画完再写，避免被柱裁断
  if (gexRange && gexRange.min < 0 && gexRange.max > 0) {
    const y = Math.round(yOf(gexRange)(0))
    ctx.fillStyle = 'rgba(255,255,255,0.35)'
    ctx.font = '10px sans-serif'
    ctx.fillText('50%', frame.left + 4, y - 3)
  }
  ctx.restore()
}

/** 悬停面板用：只返回当前开启且有数据的指标。 */
export function subchartReadouts(
  point: SubchartPoint,
  show: SubVisibility,
): { label: string; color: string; value: string }[] {
  return SUB_GROUPS.filter((group) => {
    if (!show[group.key]) return false
    return group.series.some((series) => {
      const value = series.value(point)
      return isValue(value) && !(series.zeroGap && value === 0)
    })
  }).map((group) => ({
    label: group.label,
    color: group.color,
    value: group.format(point),
  }))
}
