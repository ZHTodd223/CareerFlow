import { onMounted, onUnmounted, ref } from 'vue'

/** Keeps the local date and time greeting fresh without a reload. */
export function useClock() {
  const now = ref(new Date())
  let timer: number | undefined

  onMounted(() => {
    timer = window.setInterval(() => {
      now.value = new Date()
    }, 30_000)
  })

  onUnmounted(() => {
    if (timer !== undefined) window.clearInterval(timer)
  })

  return { now }
}
