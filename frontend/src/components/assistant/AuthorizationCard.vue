<script setup lang="ts">
import { computed } from 'vue'
import { Ban, CheckCircle2, ShieldCheck } from 'lucide-vue-next'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { DATA_SCOPE_META } from '@/data/assistant'
import { dataScopeIconMap } from '@/lib/icons'
import { IS_MOCK_ASSISTANT } from '@/config/assistantMode'
import type { AuthorizationState } from '@/types/assistant'

const props = defineProps<{
  authorization: AuthorizationState
}>()

const emit = defineEmits<{
  decide: [decision: 'allow' | 'deny']
}>()

const meta = computed(() => DATA_SCOPE_META[props.authorization.scope])
const icon = computed(() => dataScopeIconMap[props.authorization.scope])
const statusMeta = computed(() => {
  if (props.authorization.status === 'pending') return { label: '待确认', variant: 'amber' as const }
  if (props.authorization.status === 'authorized') return { label: '已允许', variant: 'teal' as const }
  if (props.authorization.status === 'denied') return { label: '已拒绝', variant: 'rose' as const }
  return { label: '未授权', variant: 'secondary' as const }
})
</script>

<template>
  <section class="auth-card" :aria-label="`${meta.label}数据授权`">
    <div class="auth-card__header">
      <span class="auth-card__icon" aria-hidden="true">
        <component :is="icon" :size="17" :stroke-width="1.8" />
      </span>
      <div class="min-w-0 flex-1">
        <p class="auth-card__eyebrow">需要你的授权</p>
        <h3 class="auth-card__title">读取「{{ meta.label }}」</h3>
      </div>
      <Badge :variant="statusMeta.variant" class="shrink-0">{{ statusMeta.label }}</Badge>
    </div>

    <p class="auth-card__lead">
      {{ IS_MOCK_ASSISTANT ? '为了继续当前演示任务，OfferPilot 需要读取这份数据。' : '为了继续当前任务，OfferPilot 需要读取或使用这份数据。' }}是否允许由你单独决定。
    </p>

    <div class="auth-card__details">
      <div class="auth-card__row">
        <span class="auth-card__label">访问数据</span>
        <span class="auth-card__value"><strong>{{ meta.label }}</strong> · {{ meta.description }}</span>
      </div>
      <div class="auth-card__row">
        <span class="auth-card__label">授权用途</span>
        <span class="auth-card__value">{{ authorization.purpose }}</span>
      </div>
      <div class="auth-card__row">
        <span class="auth-card__label">授权范围</span>
        <span class="auth-card__value">{{ authorization.scopeNote }}</span>
      </div>
    </div>

    <div v-if="authorization.status === 'pending'" class="auth-card__actions">
      <Button class="h-9 rounded-[9px] px-5 text-[12.5px]" @click="emit('decide', 'allow')">
        允许读取
      </Button>
      <Button
        variant="outline"
        class="h-9 rounded-[9px] border-[#C9CEF3] bg-white px-5 text-[12.5px] text-[#4F54C8] hover:border-[#B8BEF0] hover:text-[#3E43B7]"
        @click="emit('decide', 'deny')"
      >
        拒绝
      </Button>
      <span class="auth-card__actions-note">只允许这一项，不会同时开放其他数据。</span>
    </div>

    <div v-else-if="authorization.status === 'authorized'" class="auth-card__result is-authorized">
      <CheckCircle2 :size="15" :stroke-width="1.9" aria-hidden="true" />
      <span>已允许读取，仅用于本次对话。你可以在“上下文与授权”中撤销后续授权。</span>
    </div>

    <div v-else-if="authorization.status === 'denied'" class="auth-card__result is-denied">
      <Ban :size="15" :stroke-width="1.9" aria-hidden="true" />
      <span>你已拒绝读取这份数据。当前场景不会继续读取，也不会生成依赖该数据的结果。</span>
    </div>

    <div v-else class="auth-card__result">
      <ShieldCheck :size="15" :stroke-width="1.9" aria-hidden="true" />
      <span>这次授权请求已撤销。如需继续，请重新发起当前任务。</span>
    </div>
  </section>
</template>

<style scoped>
.auth-card {
  padding: 15px 16px 14px;
  border: 1px solid #e1e2fa;
  border-radius: 12px;
  background: #f4f3ff;
}

.auth-card__header {
  display: flex;
  align-items: center;
  gap: 10px;
}

.auth-card__icon {
  display: flex;
  width: 34px;
  height: 34px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 9px;
  background: #ffffff;
  color: #5b60d3;
  box-shadow: 0 1px 2px rgba(60, 62, 112, 0.05);
}

.auth-card__eyebrow {
  margin: 0;
  color: #62668d;
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1.4;
}

.auth-card__title {
  margin: 1px 0 0;
  color: #2d2f4c;
  font-size: 14px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.01em;
}

.auth-card__lead {
  margin: 11px 0 10px;
  color: #565a78;
  font-size: 12.5px;
  line-height: 1.65;
}

.auth-card__details {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 11px 12px;
  border: 1px solid #e4e6f5;
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.82);
}

.auth-card__row {
  display: grid;
  grid-template-columns: 62px minmax(0, 1fr);
  gap: 10px;
  align-items: start;
}

.auth-card__label {
  color: #62668d;
  font-size: 11.5px;
  font-weight: 500;
  line-height: 1.6;
}

.auth-card__value {
  color: #444863;
  font-size: 12px;
  line-height: 1.6;
}

.auth-card__value strong {
  color: #2f324c;
  font-weight: 600;
}

.auth-card__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 13px;
}

.auth-card__actions-note {
  margin-left: 2px;
  color: #686c83;
  font-size: 11px;
  line-height: 1.5;
}

.auth-card__result {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-top: 12px;
  padding: 9px 10px;
  border: 1px solid #e2e5f4;
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.72);
  color: #5f6380;
  font-size: 11.5px;
  line-height: 1.6;
}

.auth-card__result > svg {
  flex-shrink: 0;
  margin-top: 2px;
}

.auth-card__result.is-authorized {
  border-color: #cdece5;
  background: #f0fbf8;
  color: #356b60;
}

.auth-card__result.is-denied {
  border-color: #f0d8dc;
  background: #fff7f8;
  color: #8b444d;
}

@media (max-width: 639px) {
  .auth-card {
    padding: 13px 13px 12px;
  }

  .auth-card__row {
    grid-template-columns: 1fr;
    gap: 1px;
  }

  .auth-card__actions-note {
    flex-basis: 100%;
    margin-left: 0;
  }
}
</style>
