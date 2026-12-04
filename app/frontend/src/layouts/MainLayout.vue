<script setup lang="ts">
/**
 * 主框架：无边框页面 + 右缘自动隐藏导航（macOS 侧栏式）。
 * 导航默认隐藏，鼠标移到窗口最右侧热区时滑出图标条，移开后延迟收起；
 * 单字图标与路由 name 对应，activeKey 由当前路由推导，刷新/直达 URL 高亮不丢。
 */
import { computed, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NButton, NLayout, NLayoutContent } from 'naive-ui'
import IndicatorHelp from '../components/IndicatorHelp.vue'

const route = useRoute()
const router = useRouter()

// 菜单 key 与路由 name 一致；窗口窄时单字图标更稳
const navItems = [
  { key: 'dashboard', label: '看板', mark: '看' },
  { key: 'signals', label: '今日机会', mark: '机' },
  { key: 'calendar', label: '期权日历', mark: '历' },
  { key: 'notes', label: '研究笔记', mark: '记' },
  { key: 'strategies', label: '策略与参数', mark: '参' },
  { key: 'backtest', label: '回测', mark: '测' },
]

// 导航显隐：热区立刻展开，移出延迟收起，避免鼠标路过时抖动
const navOpen = ref(false)
let hideTimer: number | undefined

const activeKey = computed(() => String(route.name ?? 'dashboard'))

function openNav() {
  window.clearTimeout(hideTimer)
  navOpen.value = true
}

function scheduleHide() {
  window.clearTimeout(hideTimer)
  hideTimer = window.setTimeout(() => {
    navOpen.value = false
  }, 260)
}

function onMenuSelect(key: string) {
  void router.push({ name: key })
}

onBeforeUnmount(() => window.clearTimeout(hideTimer))
</script>

<template>
  <n-layout class="app-shell">
    <n-layout-content
      class="app-content"
      content-style="padding: 10px; height: 100vh; overflow: auto;"
    >
      <router-view />
    </n-layout-content>
  </n-layout>

  <!-- 窗口最右缘热区：鼠标触到右缘即弹出导航 -->
  <div class="edge-hotzone" @mouseenter="openNav" />
  <transition name="nav-rail">
    <nav
      v-if="navOpen"
      class="nav-rail"
      @mouseenter="openNav"
      @mouseleave="scheduleHide"
    >
      <n-button
        v-for="item in navItems"
        :key="item.key"
        quaternary
        class="nav-item"
        :class="{ active: activeKey === item.key }"
        :title="item.label"
        @click="onMenuSelect(item.key)"
      >
        {{ item.mark }}
      </n-button>
    </nav>
  </transition>

  <!-- 全站右下角指标说明悬浮球 -->
  <IndicatorHelp />
</template>

<style scoped>
.app-shell {
  height: 100vh;
}

/* 右缘热区：只占最后几个像素，不挡内容交互 */
.edge-hotzone {
  position: fixed;
  top: 0;
  right: 0;
  width: 5px;
  height: 100vh;
  z-index: 1001;
}

/* 悬浮导航条：垂直居中、毛玻璃圆角，从右侧滑入 */
.nav-rail {
  position: fixed;
  right: 10px;
  top: 50%;
  transform: translateY(-50%);
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 6px;
  border-radius: 14px;
  background: rgba(18, 26, 34, 0.78);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  border: 1px solid rgba(255, 255, 255, 0.06);
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.45);
  z-index: 1002;
}

.nav-item {
  width: 36px;
  height: 36px;
  padding: 0;
  border-radius: 9px;
  font-size: 13px;
  color: #8b97a6;
}

.nav-item.active {
  color: #9cc0ff;
  background: rgba(76, 141, 255, 0.18);
}

.nav-rail-enter-active,
.nav-rail-leave-active {
  transition: opacity 0.16s ease, transform 0.16s ease;
}

.nav-rail-enter-from,
.nav-rail-leave-to {
  opacity: 0;
  transform: translateY(-50%) translateX(14px);
}
</style>
