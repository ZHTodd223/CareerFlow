<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { ArrowRight } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import type { DailyQuote } from '@/data/quotes'
import { formatHeroDate, getGreeting } from '@/lib/date'

const props = defineProps<{
  now: Date
  pendingCount: number | null
  quote: DailyQuote
}>()

const emit = defineEmits<{
  handleToday: []
}>()

const dateLine = computed(() => formatHeroDate(props.now))
const greeting = computed(() => getGreeting(props.now))
</script>

<template>
  <section class="welcome-banner" aria-labelledby="welcome-greeting">
    <svg class="welcome-texture" viewBox="0 0 1200 240" preserveAspectRatio="none" aria-hidden="true">
      <g fill="none" stroke="currentColor" stroke-width="1" vector-effect="non-scaling-stroke">
        <path d="M-60 230 C 170 105 325 260 545 108 S 900 28 1260 158" opacity="0.085" />
        <path d="M-35 176 C 230 28 420 248 650 94 S 990 18 1280 96" opacity="0.06" />
        <path d="M70 270 C 280 146 470 214 680 132 S 1010 88 1310 172" opacity="0.045" />
        <circle cx="1042" cy="22" r="146" opacity="0.075" />
        <circle cx="1042" cy="22" r="214" opacity="0.04" />
        <circle cx="96" cy="230" r="182" opacity="0.035" />
      </g>
    </svg>

    <div class="welcome-layout">
      <div class="welcome-copy">
        <p class="welcome-date">{{ dateLine }}</p>
        <h2 id="welcome-greeting" class="welcome-greeting">{{ greeting }}</h2>
        <p v-if="pendingCount !== null && pendingCount > 0" class="welcome-summary">
          当前有 <strong>{{ pendingCount }}</strong> 项求职事务需要你关注
        </p>
        <p v-else-if="pendingCount === 0" class="welcome-summary">今日暂无需要处理的求职事务</p>
        <p v-else class="welcome-summary welcome-summary--unavailable">待办数量暂不可用，请稍后重新读取。</p>
        <div class="welcome-actions">
          <Button
            v-if="pendingCount !== null && pendingCount > 0"
            class="h-[35px] rounded-[9px] px-4 text-[12.5px] shadow-[0_5px_14px_rgba(99,102,241,0.2)]"
            @click="emit('handleToday')"
          >
            处理今日事务
            <ArrowRight :size="14" :stroke-width="1.9" aria-hidden="true" />
          </Button>
          <Button
            variant="outline"
            as-child
            class="h-[35px] rounded-[9px] border-[#D7DAF5] bg-white/70 px-4 text-[12.5px] text-[#494C79] shadow-none hover:bg-white"
          >
            <RouterLink to="/jobs">探索岗位</RouterLink>
          </Button>
        </div>
      </div>

      <div class="welcome-quote">
        <span class="welcome-quote__mark" aria-hidden="true">&ldquo;</span>
        <p class="welcome-quote__en">{{ quote.en }}</p>
        <p class="welcome-quote__zh">{{ quote.zh }}</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.welcome-banner {
  position: relative;
  isolation: isolate;
  overflow: hidden;
  border: 1px solid #e1e2fa;
  border-radius: 14px;
  background: linear-gradient(120deg, #f1efff 0%, #e9e9ff 55%, #e3e7ff 100%);
  box-shadow: 0 1px 2px rgba(36, 36, 56, 0.02);
}

.welcome-texture {
  position: absolute;
  inset: 0;
  z-index: 0;
  width: 100%;
  height: 100%;
  color: #6366f1;
  pointer-events: none;
}

.welcome-layout {
  position: relative;
  z-index: 1;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  padding: 20px;
}

.welcome-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
}

.welcome-date {
  margin: 0;
  color: #62668d;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.34;
  letter-spacing: 0.12em;
}

.welcome-greeting {
  margin: 7px 0 0;
  color: #242438;
  font-size: 28px;
  font-weight: 600;
  line-height: 1.22;
  letter-spacing: -0.025em;
}

.welcome-summary {
  margin: 5px 0 0;
  color: #5f628b;
  font-size: 12.5px;
  line-height: 1.6;
}

.welcome-summary strong {
  color: #343552;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.welcome-summary--unavailable {
  color: #8f4452;
}

.welcome-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 16px;
}

.welcome-quote {
  position: relative;
  display: flex;
  min-width: 0;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  overflow: hidden;
  margin-top: 18px;
  padding-top: 18px;
  border-top: 1px solid rgba(99, 102, 241, 0.12);
  text-align: left;
}

.welcome-quote__mark {
  position: absolute;
  top: -16px;
  right: 2px;
  z-index: 0;
  color: #6366f1;
  font-family: Georgia, "Times New Roman", serif;
  font-size: 80px;
  line-height: 1;
  opacity: 0.12;
  pointer-events: none;
}

.welcome-quote__en {
  position: relative;
  z-index: 1;
  max-width: 100%;
  margin: 0;
  overflow-wrap: anywhere;
  color: #494582;
  font-family: Georgia, "Times New Roman", "Songti SC", serif;
  font-size: 21px;
  font-style: italic;
  font-weight: 400;
  line-height: 1.38;
  letter-spacing: -0.012em;
  text-wrap: balance;
}

.welcome-quote__zh {
  position: relative;
  z-index: 1;
  max-width: 100%;
  margin: 8px 0 0;
  overflow-wrap: anywhere;
  color: #515078;
  font-size: 12.5px;
  line-height: 1.65;
  letter-spacing: 0.01em;
}

@media (min-width: 640px) {
  .welcome-greeting {
    font-size: 31px;
  }
}

@media (min-width: 768px) {
  .welcome-layout {
    grid-template-columns: minmax(0, 55fr) minmax(0, 45fr);
    align-items: stretch;
    padding: 22px 26px;
  }

  .welcome-quote {
    align-items: flex-end;
    margin-top: 0;
    padding-top: 0;
    padding-right: 16px;
    padding-left: 28px;
    border-top: 0;
    border-left: 1px solid rgba(99, 102, 241, 0.12);
    text-align: right;
  }

  .welcome-quote__en {
    font-size: 24px;
  }
}

@media (min-width: 1280px) {
  .welcome-layout {
    padding: 24px 28px 23px;
  }

  .welcome-quote {
    padding-right: 22px;
    padding-left: 32px;
  }

  .welcome-quote__en {
    font-size: 25px;
    line-height: 1.36;
  }
}
</style>
