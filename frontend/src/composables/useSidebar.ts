import { ref } from 'vue'

const STORAGE_KEY = 'offerpilot.sidebar.collapsed'
const collapsed = ref(false)
let initialized = false

function readPreference() {
  try {
    collapsed.value = window.localStorage.getItem(STORAGE_KEY) === 'true'
  } catch {
    collapsed.value = false
  }
}

export function useSidebar() {
  if (!initialized) {
    initialized = true
    if (typeof window !== 'undefined') readPreference()
  }

  function toggleSidebar() {
    collapsed.value = !collapsed.value
    try {
      window.localStorage.setItem(STORAGE_KEY, String(collapsed.value))
    } catch {
      // Preference persistence is optional; the toggle still works in memory.
    }
  }

  return { collapsed, toggleSidebar }
}
